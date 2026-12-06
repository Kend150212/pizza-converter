#!/usr/bin/env python3
"""
Pizza Converter - Torrent/Magnet download via aria2c tests (06/12/2026,
1.0.8.7, Ken order "Them torrent/magnet qua aria2c").

Ken picked torrent/magnet as the one Ghost Downloader 3 feature to add
(05/12/2026). Ghost itself was NOT integrated (GPL-3.0); aria2c is GPLv2
so it is never bundled - the app only calls the user-installed binary
found by find_aria2c() (WinGet/scoop/choco/PATH), exactly like the
existing aria2c use as yt-dlp's external downloader.

The real implementation is Rust (video_downloader.rs) + JS
(quick-download.js, settings.js, settings.html). There is no Python
module to import, so this file does two things:
  (1) A faithful Python mirror of the pure Rust helpers, tested with the
      SAME cases as the Rust unit tests - the mirror pins the contract
      (classify / display name / size + progress parse / args / errors).
  (2) Wiring checks: the Rust source really contains the routing,
      env-check, installer and CLI flag; the JS/HTML really contains the
      torrent input detection, badge, env row and Install button; and the
      real isTorrentInput() from quick-download.js is extracted and run
      under Node against the same cases.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
RUST_SRC = os.path.join(PROJECT_ROOT, "src-tauri", "src", "video_downloader.rs")
MAIN_RS = os.path.join(PROJECT_ROOT, "src-tauri", "src", "main.rs")
QD_JS = os.path.join(PROJECT_ROOT, "src", "quick-download.js")
SETTINGS_JS = os.path.join(PROJECT_ROOT, "src", "settings.js")
SETTINGS_HTML = os.path.join(PROJECT_ROOT, "src", "settings.html")

UBUNTU_TORRENT_URL = "https://releases.ubuntu.com/24.04/ubuntu-24.04.3-desktop-amd64.iso.torrent"
MAGNET_UBUNTU = ("magnet:?xt=urn:btih:ABCDEF1234567890ABCDEF1234567890ABCDEF12"
                 "&dn=Ubuntu+24.04+Desktop&tr=udp%3A%2F%2Ftracker.example.com%3A1337")
MAGNET_NO_DN = "magnet:?xt=urn:btih:abcdef1234567890abcdef1234567890abcdef12"


# ---------------------------------------------------------------------------
# Python mirror of the pure Rust helpers (same rules, same cases).
# ---------------------------------------------------------------------------

def classify_torrent_input(raw):
    """Mirror of Rust classify_torrent_input(). 'magnet' | 'torrent' | None."""
    if not raw or not isinstance(raw, str):
        return None
    trimmed = raw.strip()
    if not trimmed:
        return None
    lower = trimmed.lower()
    if lower.startswith("magnet:?"):
        idx = lower.find("xt=urn:btih:")
        if idx == -1:
            return None
        rest = lower[idx + len("xt=urn:btih:"):]
        m = re.match(r"[a-z0-9]+", rest)
        return "magnet" if m else None
    path_part = re.split(r"[?#]", trimmed)[0]
    if path_part.lower().endswith(".torrent"):
        if lower.startswith("http://") or lower.startswith("https://"):
            return "torrent"
        if os.path.isfile(trimmed):
            return "torrent"
    return None


def torrent_display_name(source):
    """Mirror of Rust torrent_display_name()."""
    trimmed = source.strip()
    lower = trimmed.lower()
    if lower.startswith("magnet:?"):
        if "?" in trimmed:
            query = trimmed.split("?", 1)[1]
            for pair in query.split("&"):
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    if k.lower() == "dn":
                        name = unquote(v).strip()
                        if name:
                            return name[:80]
        idx = lower.find("xt=urn:btih:")
        if idx != -1:
            rest = trimmed[idx + len("xt=urn:btih:"):]
            m = re.match(r"[a-z0-9]+", rest, re.I)
            if m:
                return "magnet btih:" + m.group(0)[:10]
        return "magnet link"
    path_part = re.split(r"[?#]", trimmed)[0]
    stem = os.path.splitext(os.path.basename(path_part))[0]
    return (stem or "torrent")[:80]


def parse_aria2c_size(token):
    """Mirror of Rust parse_aria2c_size(). Bytes or None."""
    t = (token or "").strip()
    if not t:
        return None
    mult = 1
    for suffix, m in (("TiB", 1024 ** 4), ("GiB", 1024 ** 3),
                      ("MiB", 1024 ** 2), ("KiB", 1024), ("B", 1)):
        if t.endswith(suffix):
            num_part, mult = t[:-len(suffix)], m
            break
    else:
        num_part = t
    try:
        value = float(num_part.strip())
    except ValueError:
        return None
    if value < 0:
        return None
    return int(value * mult)


def parse_aria2c_progress_line(line):
    """Mirror of Rust parse_aria2c_progress_line().
    Returns (percent, speed, eta, downloaded_bytes, total_bytes) or None."""
    trimmed = (line or "").strip()
    if not (trimmed.startswith("[#") and "%)" in trimmed and "DL:" in trimmed):
        return None
    left = trimmed.split("%)")[0]
    pct = float(left.rsplit("(", 1)[-1].strip()) if "(" in left else 0.0
    dl_speed = trimmed.split("DL:", 1)[1].split()[0] + "/s"
    eta = trimmed.split("ETA:", 1)[1].split()[0].rstrip("]") if "ETA:" in trimmed else "--:--"
    fields = trimmed.split()
    downloaded, total = 0, 0
    if len(fields) > 1 and "/" in fields[1]:
        down, tot = fields[1].split("/", 1)
        tot = tot.split("(", 1)[0]
        downloaded = parse_aria2c_size(down) or 0
        total = parse_aria2c_size(tot) or 0
    return (pct, dl_speed, eta, downloaded, total)


DEFAULT_MAGNET_TRACKERS = [
    "udp://tracker.opentrackr.org:1337/announce",
    "https://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
]


def magnet_with_default_trackers(source):
    """Mirror of Rust magnet_with_default_trackers()."""
    trimmed = source.strip()
    if not trimmed.lower().startswith("magnet:?"):
        return trimmed
    if "?" in trimmed:
        q = trimmed.split("?", 1)[1]
        for pair in q.split("&"):
            if "=" in pair and pair.split("=", 1)[0].lower() == "tr":
                return trimmed
    out = trimmed
    for tr in DEFAULT_MAGNET_TRACKERS:
        out += "&tr=" + tr
    return out


def build_aria2c_torrent_args(source, stage_dir):
    """Mirror of Rust build_aria2c_torrent_args()."""
    effective_source = magnet_with_default_trackers(source)
    return [
        "--dir=" + stage_dir,
        "--summary-interval=1",
        "--seed-time=0",
        "--file-allocation=none",
        "--bt-max-peers=55",
        "--allow-overwrite=true",
        # 06/12/2026: PC has no IPv6 default route; without this flag
        # aria2c aborts with "unreachable network" instead of using IPv4.
        "--disable-ipv6",
        # 06/12/2026 - 1.0.8.11: without an explicit entry point aria2c
        # never bootstraps DHT on this PC (0 DHT messages in 120s E2E).
        "--dht-entry-point=router.bittorrent.com:6881",
        effective_source,
    ]


def classify_aria2c_error(stderr_text, return_code):
    """Mirror of Rust classify_aria2c_error(). (category, message)."""
    lower = (stderr_text or "").lower()
    tail = " | ".join([l for l in stderr_text.splitlines() if l.strip()][-3:])
    if len(tail) > 500:
        tail = tail[:500] + "..."
    if "no such file or directory" in lower:
        return ("TorrentNotFound",
                "The .torrent file was not found. Check the file path or the link and try again.")
    if ("unrecognized uri" in lower or "unsupported uri" in lower
            or "unknown uri" in lower or "invalid uri" in lower):
        return ("InvalidTorrent",
                "aria2c did not recognize this magnet link or .torrent file. Check the link and try again.")
    if "timed out" in lower or "timeout" in lower or "connection timed out" in lower:
        return ("NetworkTimeout",
                "aria2c timed out waiting for peers/trackers. The torrent may have no seeders "
                "right now — try again later. " + tail)
    if ("name resolution" in lower or "getaddrinfo failed" in lower
            or "temporary failure in name resolution" in lower):
        return ("NetworkError",
                "Network connection failed or DNS lookup was unsuccessful. Check your internet connection.")
    if "permission denied" in lower or "cannot open" in lower:
        return ("WriteError",
                "aria2c could not write to the download folder (permission denied). "
                "Pick another destination folder. " + tail)
    detail = ("aria2c exited with code %d (no error detail)." % return_code
              if not tail else
              "aria2c exited with code %d: %s" % (return_code, tail))
    return ("DownloadFailed", detail)


class TestTorrentClassifyMirror(unittest.TestCase):
    def test_magnet_recognized(self):
        self.assertEqual(classify_torrent_input(MAGNET_UBUNTU), "magnet")
        self.assertEqual(classify_torrent_input(MAGNET_NO_DN), "magnet")
        self.assertEqual(classify_torrent_input("MAGNET:?XT=URN:BTIH:abcdef1234567890"), "magnet")

    def test_magnet_without_hash_rejected(self):
        self.assertIsNone(classify_torrent_input("magnet:?dn=NoHash"))
        self.assertIsNone(classify_torrent_input("magnet:?"))

    def test_torrent_url_recognized(self):
        self.assertEqual(classify_torrent_input(UBUNTU_TORRENT_URL), "torrent")
        self.assertEqual(
            classify_torrent_input("https://example.com/x.torrent?token=abc&dl=1"), "torrent")

    def test_local_torrent_file_recognized(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "movie.torrent")
            with open(f, "wb") as fh:
                fh.write(b"d8:announce0e")
            self.assertEqual(classify_torrent_input(f), "torrent")
            # Bare word ending in .torrent with no scheme and no file: not a download.
            self.assertIsNone(classify_torrent_input("something.torrent"))

    def test_ordinary_urls_rejected(self):
        self.assertIsNone(classify_torrent_input(
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ"))
        self.assertIsNone(classify_torrent_input("https://www.iq.com/play/1fkwu7785kk"))
        self.assertIsNone(classify_torrent_input("hello world"))
        self.assertIsNone(classify_torrent_input(""))
        self.assertIsNone(classify_torrent_input("   "))


class TestTorrentDisplayNameMirror(unittest.TestCase):
    def test_magnet_dn_percent_decoded(self):
        self.assertEqual(
            torrent_display_name(
                "magnet:?xt=urn:btih:ABCDEF1234567890&dn=Ubuntu%2024.04%20Desktop&tr=udp%3A%2F%2Ftracker"),
            "Ubuntu 24.04 Desktop")

    def test_magnet_no_dn_uses_short_hash(self):
        self.assertEqual(
            torrent_display_name("magnet:?xt=urn:btih:ABCDEF1234567890ABCDEF12"),
            "magnet btih:ABCDEF1234")

    def test_torrent_url_uses_file_stem(self):
        self.assertEqual(torrent_display_name(UBUNTU_TORRENT_URL),
                         "ubuntu-24.04.3-desktop-amd64.iso")
        self.assertEqual(
            torrent_display_name("https://example.com/x.torrent?token=1"), "x")


class TestParseAria2cMirror(unittest.TestCase):
    def test_sizes(self):
        self.assertEqual(parse_aria2c_size("147MiB"), 147 * 1024 * 1024)
        self.assertEqual(parse_aria2c_size("2.3GiB"), int(2.3 * 1024 ** 3))
        self.assertEqual(parse_aria2c_size("512KiB"), 512 * 1024)
        self.assertEqual(parse_aria2c_size("123"), 123)
        self.assertEqual(parse_aria2c_size("1.5TiB"), int(1.5 * 1024 ** 4))
        self.assertIsNone(parse_aria2c_size(""))
        self.assertIsNone(parse_aria2c_size("abc"))

    def test_progress_line(self):
        pct, speed, eta, dl, tot = parse_aria2c_progress_line(
            "[#b2bf9c 147MiB/154MiB(95%) CN:13 DL:7.2MiB ETA:1s]")
        self.assertEqual(pct, 95.0)
        self.assertEqual(speed, "7.2MiB/s")
        self.assertEqual(eta, "1s")
        self.assertEqual(dl, 147 * 1024 * 1024)
        self.assertEqual(tot, 154 * 1024 * 1024)
        self.assertIsNone(parse_aria2c_progress_line("[#b2bf9c 0B/154MiB CN:0]"))
        self.assertIsNone(parse_aria2c_progress_line("Download Results:"))
        self.assertIsNone(parse_aria2c_progress_line(""))


class TestBuildAria2cArgsMirror(unittest.TestCase):
    def test_args(self):
        args = build_aria2c_torrent_args(MAGNET_NO_DN, r"C:\Temp\pz_dl\abc123")
        self.assertIn("--seed-time=0", args)  # no seeding after download
        self.assertIn("--summary-interval=1", args)
        self.assertIn("--file-allocation=none", args)
        self.assertIn("--bt-max-peers=55", args)
        self.assertIn("--allow-overwrite=true", args)
        # 06/12/2026: PC has no IPv6 default route; without this flag
        # aria2c aborts with "unreachable network" instead of using IPv4.
        self.assertIn("--disable-ipv6", args)
        # 06/12/2026 - 1.0.8.11: DHT never bootstraps without an explicit
        # entry point on this PC (0 DHT messages in 120s E2E).
        self.assertIn("--dht-entry-point=router.bittorrent.com:6881", args)
        self.assertTrue(any(a.startswith("--dir=") for a in args))
        # Bare magnet: default trackers appended so it can find peers
        # without DHT alone.
        self.assertTrue(args[-1].startswith(MAGNET_NO_DN))
        self.assertIn("&tr=udp://tracker.opentrackr.org:1337/announce", args[-1])

    def test_magnet_trackers(self):
        # 06/12/2026 - 1.0.8.11: bare magnet gains default trackers;
        # a magnet that already has tr= is untouched, as are .torrent URLs.
        bare = "magnet:?xt=urn:btih:ABCDEF1234567890&dn=Test"
        with_tr = bare + "&tr=https://torrent.ubuntu.com/announce"
        self.assertEqual(magnet_with_default_trackers(with_tr), with_tr)
        self.assertEqual(
            magnet_with_default_trackers("https://example.com/x.torrent"),
            "https://example.com/x.torrent")
        out = magnet_with_default_trackers(bare)
        self.assertTrue(out.startswith(bare))
        for tr in DEFAULT_MAGNET_TRACKERS:
            self.assertIn("&tr=" + tr, out)
        # dn= value containing "tr=" must not count as a tracker param.
        tricky = "magnet:?xt=urn:btih:ABCDEF1234567890&dn=tr=x"
        self.assertIn("&tr=udp://", magnet_with_default_trackers(tricky))


class TestClassifyAria2cErrorMirror(unittest.TestCase):
    def test_categories(self):
        self.assertEqual(classify_aria2c_error("Exception: No such file or directory", 1)[0],
                         "TorrentNotFound")
        self.assertEqual(classify_aria2c_error(
            "Exception: Unrecognized URI or unsupported protocol", 1)[0], "InvalidTorrent")
        cat, msg = classify_aria2c_error("Exception: Connection timed out", 1)
        self.assertEqual(cat, "NetworkTimeout")
        self.assertIn("no seeders", msg)
        self.assertEqual(classify_aria2c_error("Exception: Name resolution failed", 1)[0],
                         "NetworkError")
        self.assertEqual(classify_aria2c_error("Exception: Permission denied", 1)[0],
                         "WriteError")
        cat, msg = classify_aria2c_error("", 7)
        self.assertEqual(cat, "DownloadFailed")
        self.assertIn("7", msg)


# ---------------------------------------------------------------------------
# Wiring checks - the real Rust/JS/HTML must contain the implementation.
# ---------------------------------------------------------------------------

def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class TestTorrentRustWiring(unittest.TestCase):
    def test_helpers_exist_in_rust(self):
        rs = _read(RUST_SRC)
        for name in ("pub fn classify_torrent_input", "pub fn torrent_display_name",
                     "pub fn parse_aria2c_size", "pub fn parse_aria2c_progress_line",
                     "pub fn build_aria2c_torrent_args", "pub fn classify_aria2c_error",
                     "pub fn collect_finished_files", "async fn spawn_torrent_download_task",
                     "pub fn diagnose_torrent_blocking"):
            self.assertIn(name, rs, name)

    def test_routing_before_url_cleaning(self):
        rs = _read(RUST_SRC)
        # Torrent branch runs on the raw input, before resolve_and_clean_video_url.
        route = rs.index("if let Some(kind) = classify_torrent_input(&raw_url)")
        # The first occurrence of the name is the fn definition; the call
        # that must come AFTER the torrent branch is the next one.
        clean = rs.index("resolve_and_clean_video_url", route)
        self.assertLess(route, clean)
        self.assertIn("spawn_torrent_download_task(app, request, existing_task_id, existing_stage_id, kind)",
                      rs)

    def test_platform_and_env_and_install(self):
        rs = _read(RUST_SRC)
        self.assertIn('"torrent"', rs)
        self.assertIn("aria2c_found", rs)
        self.assertIn("aria2c_version", rs)
        self.assertIn('"aria2c"', rs)
        # The installers build their command from parts, so the literal
        # "winget install --id aria2.aria2" never appears - check the parts.
        self.assertIn('"aria2.aria2"', rs)
        self.assertIn('pkgs.push("aria2")', rs)
        # yt-dlp stdout loop now reuses the shared aria2c progress parser.
        self.assertIn("parse_aria2c_progress_line(trimmed)", rs)

    def test_cli_flag_in_main(self):
        main = _read(MAIN_RS)
        self.assertIn("--pizza-diagnose-torrent", main)
        self.assertIn("diagnose_torrent_blocking", main)
        self.assertIn("pizza-diagnose-torrent.json", main)

    def test_cr_aware_segment_reader_wired(self):
        # 06/12/2026 - 1.0.8.8: aria2c live status is \r-terminated; both
        # torrent loops must use the segment reader, not the
        # \n-only read_lossy_line (0 lines captured in 120s of E2E).
        rs = _read(RUST_SRC)
        self.assertIn("fn read_aria2c_segment", rs)
        self.assertIn("read_aria2c_segment(&mut pipe", rs)
        # Diagnose also keeps an aria2c --log for tracker/peer diagnostics.
        self.assertIn('format!("--log={}"', rs)
        self.assertIn("aria2c_log", rs)
        self.assertIn("log_tail", rs)

    def test_torrent_progress_read_from_stdout(self):
        # 06/12/2026 - 1.0.8.9: aria2c 1.37.0 (mingw Windows) writes its
        # live [#...] progress to STDOUT, not stderr - FG probe on the
        # 24.04.4 torrent: 16,732 bytes on stdout, 0 on stderr in 40s.
        # 1.0.8.7/1.0.8.8 parsed stderr, so the UI sat at 0% forever.
        # Both the real task and diagnose must parse progress from the
        # stdout channel and drain stderr only for error diagnostics.
        rs = _read(RUST_SRC)
        # No stale claim that progress lives on stderr.
        self.assertNotIn("prints its console output (progress + errors) on STDERR", rs)
        # Real task: stdout lines feed parse_aria2c_progress_line.
        self.assertIn("let (tx_out, rx_out) = std::sync::mpsc::channel::<String>();", rs)
        self.assertIn("let (tx_err, rx_err) = std::sync::mpsc::channel::<String>();", rs)
        # Diagnose: stdout piped (not null) and reported separately.
        self.assertIn('"stdout_lines"', rs)
        self.assertIn('"stdout_tail"', rs)

    def test_magnet_default_trackers_wired(self):
        # 06/12/2026 - 1.0.8.11: bare magnets get default trackers and
        # every torrent run bootstraps DHT from an explicit entry point.
        rs = _read(RUST_SRC)
        self.assertIn("fn magnet_with_default_trackers", rs)
        self.assertIn("DEFAULT_MAGNET_TRACKERS", rs)
        self.assertIn("tracker.opentrackr.org", rs)
        self.assertIn("--dht-entry-point=router.bittorrent.com:6881", rs)
        # Diagnose names the stuck-at-metadata cause plainly.
        self.assertIn("[MEMORY][METADATA]", rs)
        self.assertIn("Could not fetch the torrent metadata", rs)


class TestTorrentFrontendWiring(unittest.TestCase):
    def test_quick_download(self):
        js = _read(QD_JS)
        self.assertIn("function isTorrentInput(raw)", js)
        self.assertIn("if (isTorrentInput(url)) return 'torrent';", js)
        self.assertIn("torrent: { label: 'Torrent', badgeClass: 'badge-generic' }", js)
        self.assertIn("magnet link / .torrent file", js)

    def test_settings_js(self):
        js = _read(SETTINGS_JS)
        self.assertIn("function isTorrentVideoDlInput(raw)", js)
        self.assertIn("platform: 'torrent', label: 'Torrent'", js)
        self.assertIn("videodl-aria2c-pill", js)
        self.assertIn("videodl-aria2c-path", js)
        self.assertIn("dot-aria2c", js)
        self.assertIn("btn-install-aria2c", js)
        self.assertIn("installVideoDlTool('aria2c'", js)
        self.assertIn("magnet link / .torrent file", js)

    def test_settings_html_env_row(self):
        html = _read(SETTINGS_HTML)
        self.assertIn('id="env-item-aria2c"', html)
        self.assertIn('id="dot-aria2c"', html)
        self.assertIn('id="videodl-aria2c-pill"', html)
        self.assertIn('id="videodl-aria2c-path"', html)
        self.assertIn('id="btn-install-aria2c"', html)


@unittest.skipUnless(shutil.which("node"), "node not on PATH")
class TestTorrentQuickDownloadNode(unittest.TestCase):
    def test_real_is_torrent_input_under_node(self):
        """Extract the REAL isTorrentInput() from quick-download.js and run
        it under Node - the JS the app ships must classify the same way
        as the Rust mirror above."""
        js = _read(QD_JS)
        start = js.index("function isTorrentInput(raw) {")
        depth, i = 0, start
        while i < len(js):
            if js[i] == "{":
                depth += 1
            elif js[i] == "}":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        fn_src = js[start:i + 1]
        cases = [
            (MAGNET_UBUNTU, True), (MAGNET_NO_DN, True),
            ("MAGNET:?XT=URN:BTIH:abcdef1234567890", True),
            ("magnet:?dn=NoHash", False), ("magnet:?", False),
            (UBUNTU_TORRENT_URL, True),
            ("https://example.com/x.torrent?token=abc&dl=1", True),
            (r"C:\Users\Ken Dao\Downloads\movie.torrent", True),
            ("something.torrent", False),
            ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", False),
            ("https://www.iq.com/play/1fkwu7785kk", False),
            ("hello world", False), ("", False),
        ]
        driver = fn_src + "\nconst cases = " + json.dumps(cases) + ";\n" + (
            "let bad = 0;\n"
            "for (const [input, want] of cases) {\n"
            "  const got = isTorrentInput(input);\n"
            "  if (got !== want) { bad++; console.log('MISMATCH', JSON.stringify(input), 'got', got, 'want', want); }\n"
            "}\n"
            "process.exit(bad ? 1 : 0);\n")
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
            f.write(driver)
            tmp = f.name
        try:
            res = subprocess.run(["node", tmp], capture_output=True, text=True, timeout=30)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        finally:
            os.unlink(tmp)


if __name__ == "__main__":
    unittest.main()
