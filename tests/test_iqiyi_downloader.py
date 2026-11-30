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


if __name__ == "__main__":
    unittest.main(verbosity=2)
