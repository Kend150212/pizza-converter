#!/usr/bin/env python3
"""
Pizza Converter — iQIYI (iq.com) Downloader tests (30/11/2026, Ken order).

Covers the iQIYI integration in the Video Downloader:
- (i) PhantomJS resolves (bundled copy in tools/ or PATH) and reports 2.1.1 —
  without it every iq.com download fails with "PhantomJS not found" (the exact
  error Ken hit 30/11/2026: the PC had yt-dlp + aria2c but no PhantomJS);
- (ii) the real album fixture (Key to the Phoenix Heart, captured 30/11/2026
  via `yt-dlp --flat-playlist -J`) parses to 28 episodes in order, no login;
- (iii) a VIP / preview-only episode (mock yt-dlp stderr "No video formats
  found") is classified VIP-SKIPPED — labelled, skipped, never a failure.

Contract note: the production implementation is Rust (`video_downloader.rs`:
`find_phantomjs`, `parse_iqiyi_flat_playlist_json`, `is_iqiyi_vip_error`,
`iqiyi_vip_skipped_ids`) and is covered by `cargo test`. The small pure
functions below mirror those Rust rules exactly so this tier pins the same
contract from the Python side against the real fixture.

Hermetic by design: no network, no real yt-dlp run. The PhantomJS check only
runs the local binary with --version.
"""

import json
import os
import shutil
import subprocess
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
FIXTURE_PATH = os.path.join(TESTS_DIR, "fixtures", "iqiyi_album_flat.json")

ALBUM_URL = "https://www.iq.com/album/key-to-the-phoenix-heart-2026-25lwyc1zim1"
EP1_URL = "https://www.iq.com/play/key-to-the-phoenix-heart-episode-1-1fkwu7785kk"


def resolve_phantomjs():
    """Mirror of Rust `find_phantomjs` search order (env, bundled, PATH)."""
    env = os.environ.get("PIE_PHANTOMJS")
    if env and os.path.isfile(env):
        return env
    bundled = os.path.join(PROJECT_ROOT, "tools", "phantomjs.exe")
    if os.path.isfile(bundled):
        return bundled
    bundled_nix = os.path.join(PROJECT_ROOT, "tools", "phantomjs")
    if os.path.isfile(bundled_nix):
        return bundled_nix
    return shutil.which("phantomjs")


def parse_flat_playlist(text):
    """Mirror of Rust `parse_iqiyi_flat_playlist_json` (flat-playlist shape)."""
    data = json.loads(text)
    entries = data.get("entries") or []
    episodes = []
    for i, e in enumerate(entries):
        ep_id = e.get("id") or ""
        if not ep_id:
            continue
        url = e.get("url") or ""
        episodes.append({
            "index": i + 1,
            "id": ep_id,
            "title": e.get("title") or "",
            "url": url if url else "https://www.iq.com/play/" + ep_id,
            "vip": False,
        })
    return episodes


def is_iqiyi_vip_error(stderr_text):
    """Mirror of Rust `is_iqiyi_vip_error`."""
    low = stderr_text.lower()
    return "no video formats found" in low and "[iq.com]" in low


def iqiyi_vip_skipped_ids(stderr_text):
    """Mirror of Rust `iqiyi_vip_skipped_ids`."""
    ids = []
    for line in stderr_text.splitlines():
        if not is_iqiyi_vip_error(line):
            continue
        rest = line.split("[iq.com]", 1)[1].strip().lstrip(":").strip()
        ep_id = rest.replace(":", " ").split()[0] if rest else ""
        if ep_id and ep_id not in ids:
            ids.append(ep_id)
    return ids


def is_iqiyi_album_url(url):
    """Mirror of Rust `is_iqiyi_album_url` + playlist detection."""
    low = url.lower()
    return ("iq.com" in low or "iqiyi.com" in low) and "/album/" in low


def find_phantomjs_in_dir(directory):
    """Mirror of Rust `find_phantomjs_in_dir` (1.0.8.2: pure resolve helper)."""
    for name in ("phantomjs.exe", "phantomjs"):
        cand = os.path.join(directory, name)
        if os.path.isfile(cand):
            return cand
    return None


def select_free_episodes(episodes):
    """Mirror of the picker 'Download all free episodes' rule."""
    return [e for e in episodes if not e["vip"]]


def select_checked_episodes(episodes, checked_ids):
    """Mirror of the picker 'Download selected' rule: VIP checkboxes are
    disabled in the UI, so a VIP id in the selection is dropped."""
    by_id = {e["id"]: e for e in episodes}
    out = []
    for eid in checked_ids:
        ep = by_id.get(eid)
        if ep is not None and not ep["vip"]:
            out.append(ep)
    return out


def copy_phantomjs_for_runtime(src, dest_dir):
    """Mirror of Rust `copy_phantomjs_for_runtime` (1.0.8.2 root-cause fix):
    copy when missing or size-mismatched, reuse when the size matches."""
    import shutil
    dest = os.path.join(dest_dir, "phantomjs.exe")
    need_copy = True
    if os.path.isfile(src) and os.path.isfile(dest):
        need_copy = os.path.getsize(src) != os.path.getsize(dest)
    elif not os.path.isfile(src):
        need_copy = False
    if need_copy:
        os.makedirs(dest_dir, exist_ok=True)
        shutil.copyfile(src, dest)
    return dest if os.path.isfile(dest) else None


class TestIqiyiDownloader(unittest.TestCase):
    """iQIYI downloader contract: PhantomJS, album parsing, VIP handling."""

    def test_01_phantomjs_resolves_and_reports_version(self):
        """Bundled (or PATH) PhantomJS exists and answers --version 2.1.1."""
        path = resolve_phantomjs()
        self.assertIsNotNone(path, "PhantomJS must resolve (bundled tools/phantomjs.exe or PATH)")
        self.assertTrue(os.path.isfile(path))
        out = subprocess.run(
            [path, "--version"], stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=30,
        )
        version = out.stdout.decode("utf-8", errors="ignore").strip().splitlines()[0]
        self.assertTrue(version.startswith("2.1.1"), f"expected PhantomJS 2.1.1, got {version!r}")

    def test_02_album_fixture_parses_to_28_episodes(self):
        """Real album fixture parses to 28 episodes in order, no login needed."""
        with open(FIXTURE_PATH, "r", encoding="utf-8") as f:
            text = f.read()
        eps = parse_flat_playlist(text)
        self.assertEqual(len(eps), 28, "album must list all 28 episodes")
        self.assertEqual(eps[0]["index"], 1)
        self.assertEqual(eps[0]["id"], "1fkwu7785kk")
        self.assertEqual(eps[0]["title"], "雀骨 第1集")
        self.assertIn("iq.com/play/", eps[0]["url"])
        self.assertEqual(eps[4]["id"], "1yr0roup8wo")  # EP5, last free episode
        self.assertEqual(eps[5]["id"], "1qvi110na9o")  # EP6, first VIP episode
        self.assertEqual(eps[27]["index"], 28)
        self.assertEqual(eps[27]["id"], "1fy3m396e9c")
        self.assertTrue(all(not e["vip"] for e in eps),
                        "flat-playlist carries no VIP flag; probing sets it")

    def test_03_vip_episode_is_skipped_not_failed(self):
        """Mock yt-dlp stderr for a VIP episode -> VIP-skipped, not a failure."""
        stderr = (
            "ERROR: [iq.com] 25z5h9gluqc: No video formats found!\n"
            "ERROR: [iq.com] 1qvi110na9o: No video formats found!"
        )
        self.assertTrue(is_iqiyi_vip_error(stderr))
        self.assertEqual(
            iqiyi_vip_skipped_ids(stderr), ["25z5h9gluqc", "1qvi110na9o"]
        )
        # Same text without the iq.com marker is NOT an iQIYI VIP case.
        self.assertFalse(is_iqiyi_vip_error("ERROR: No video formats found!"))
        # A free episode's format listing is not VIP.
        free_stderr = (
            "[iq.com] 1fkwu7785kk: Downloading webpage\n"
            "[info] Available formats for 1fkwu7785kk:\n"
            "500 mp4 1280x536 | m3u8 | unknown unknown 720P"
        )
        self.assertFalse(is_iqiyi_vip_error(free_stderr))
        self.assertEqual(iqiyi_vip_skipped_ids(free_stderr), [])

    def test_04_album_url_detection(self):
        """Album URLs are playlists; single-episode URLs are not."""
        self.assertTrue(is_iqiyi_album_url(ALBUM_URL))
        self.assertFalse(is_iqiyi_album_url(EP1_URL))
        self.assertFalse(is_iqiyi_album_url("https://www.youtube.com/playlist?list=PLx"))

    def test_05_batch_selection_rules(self):
        """Picker rules (1.0.8.2): all-free = EP1-EP5 only; a VIP id in the
        selection is dropped; an empty selection starts nothing."""
        with open(FIXTURE_PATH, "r", encoding="utf-8") as f:
            eps = parse_flat_playlist(f.read())
        # Verified boundary 30/11/2026: EP1-EP5 free, EP6-EP28 VIP.
        for e in eps:
            e["vip"] = e["index"] >= 6
        free = select_free_episodes(eps)
        self.assertEqual([e["id"] for e in free], [
            "1fkwu7785kk", "1ckgy2l6szo", "xaf3yfznb4", "2e19p7qjd74",
            "1yr0roup8wo",
        ])
        self.assertEqual(len(select_free_episodes(eps)), 5)
        # Checked set containing a VIP id (EP6) + a free id (EP2): VIP drops.
        picked = select_checked_episodes(eps, ["1qvi110na9o", "1ckgy2l6szo"])
        self.assertEqual([e["id"] for e in picked], ["1ckgy2l6szo"])
        # Empty selection -> nothing to start (backend rejects empty lists).
        self.assertEqual(select_checked_episodes(eps, []), [])
        self.assertEqual(select_checked_episodes(eps, ["1qvi110na9o"]), [])

    def test_06_no_bare_ytdlp_spawn(self):
        """Regression guard for the 1.0.8.1 bug: every yt-dlp spawn must go
        through `create_ytdlp_command` (the choke point that puts the
        PhantomJS dir on PATH). A hand-built `create_command(&ytdlp_bin)`
        spawn is the exact shape that missed PhantomJS at runtime."""
        rs_path = os.path.join(PROJECT_ROOT, "src-tauri", "src", "video_downloader.rs")
        with open(rs_path, "r", encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn(
            "create_command(&ytdlp_bin)", src,
            "bare yt-dlp spawn found — must use create_ytdlp_command",
        )
        self.assertIn("create_ytdlp_command_with_dirs(&ytdlp_bin", src)
        self.assertGreaterEqual(src.count("create_ytdlp_command("), 4)

    def test_07_phantomjs_in_dir_mirror(self):
        """Mirror of Rust `find_phantomjs_in_dir`: a phantomjs.exe next to
        the app exe resolves; an empty dir resolves to nothing."""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(find_phantomjs_in_dir(d))
            fake = os.path.join(d, "phantomjs.exe")
            with open(fake, "wb") as f:
                f.write(b"MZ fake")
            self.assertEqual(find_phantomjs_in_dir(d), fake)

    def test_08_phantomjs_runtime_copy_rule(self):
        """1.0.8.2 ROOT CAUSE (proven 30/11/2026): Windows denies EXECUTION
        of phantomjs.exe inside WindowsApps to unpackaged child processes
        (yt-dlp reported 'PhantomJS not found' even though the file ships
        with the app). The app must copy it to %LOCALAPPDATA%\\Pizza
        Converter\\bin and hand yt-dlp THAT dir. Mirror the rule: a copy
        whose size already matches is reused; the choke point resolves
        through `ensure_phantomjs_executable`, not the raw located path."""
        import tempfile
        import time
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "phantomjs.exe")
            with open(src, "wb") as f:
                f.write(b"MZ fake")
            dst_dir = os.path.join(d, "bin")
            copied = copy_phantomjs_for_runtime(src, dst_dir)
            self.assertEqual(copied, os.path.join(dst_dir, "phantomjs.exe"))
            self.assertTrue(os.path.isfile(copied))
            mtime = os.path.getmtime(copied)
            time.sleep(0.02)
            self.assertEqual(copy_phantomjs_for_runtime(src, dst_dir), copied)
            self.assertEqual(os.path.getmtime(copied), mtime)
            # Size mismatch forces a fresh copy.
            with open(src, "wb") as f:
                f.write(b"MZ fake phantomjs v2 much longer")
            self.assertEqual(copy_phantomjs_for_runtime(src, dst_dir), copied)
            self.assertEqual(os.path.getsize(copied), len(b"MZ fake phantomjs v2 much longer"))
        rs_path = os.path.join(PROJECT_ROOT, "src-tauri", "src", "video_downloader.rs")
        with open(rs_path, "r", encoding="utf-8") as f:
            src_text = f.read()
        self.assertIn("ensure_phantomjs_executable", src_text)
        fn_body = src_text.split("pub fn create_ytdlp_command_with_dirs")[1].split("pub fn create_ytdlp_command(")[0]
        self.assertIn("ensure_phantomjs_executable()", fn_body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
