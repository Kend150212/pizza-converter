#!/usr/bin/env python3
"""Pizza Converter 1.0.9.2 tests (Ken order 14/12/2026).

Login cookies for Video Downloader, both ways:
- cookies.txt file import (Netscape format, path only stored), and
- cookies-from-browser (Chrome/Edge/Firefox/Brave),
with an Off/Browser/File mode, host-scoped application, and clear
login/cookie-extraction error hints. The IG reel that triggered this
(c.p.villalta Dg0lKaARvw_) is audience-gated and fails anonymously.
"""
import json
import os
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
SRC = os.path.join(PROJECT_ROOT, "src")
RUST = os.path.join(PROJECT_ROOT, "src-tauri", "src")

NEW_KEYS = [
    "videodl_cookies_title", "videodl_cookies_sub",
    "videodl_cookies_mode_off", "videodl_cookies_mode_browser",
    "videodl_cookies_mode_file", "videodl_cookies_browser_label",
    "videodl_cookies_browser_hint", "videodl_cookies_file_label",
    "videodl_cookies_file_none", "videodl_cookies_file_browse",
    "videodl_cookies_file_clear", "videodl_cookies_warning",
]
LOCALES = ["en", "vi", "es", "fr", "de", "pt-BR", "zh-CN", "ja", "ko"]


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class TestLoginCookies1092(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = read(os.path.join(SRC, "settings.html"))
        cls.js = read(os.path.join(SRC, "settings.js"))
        cls.config = read(os.path.join(RUST, "config.rs"))
        cls.dl = read(os.path.join(RUST, "video_downloader.rs"))
        cls.lib = read(os.path.join(RUST, "lib.rs"))
        cls.main = read(os.path.join(RUST, "main.rs"))

    def test_config_fields_default_off(self):
        for field in ("video_dl_cookies_mode", "video_dl_cookies_browser",
                      "video_dl_cookies_file"):
            self.assertIn(field, self.config)
        self.assertIn('fn default_cookies_mode()', self.config)
        self.assertIn('"off".to_string()', self.config)
        self.assertIn("pub fn set_video_dl_cookies_config", self.config)
        # Allow-listed values only; path stored, never cookie contents.
        self.assertIn('"chrome" | "edge" | "firefox" | "brave"', self.config)
        self.assertIn("config::set_video_dl_cookies_config", self.lib)

    def test_cookies_args_both_ways_host_scoped(self):
        self.assertIn('"--cookies-from-browser".to_string()', self.dl)
        self.assertIn('"--cookies".to_string()', self.dl)
        self.assertIn("pub fn cookies_args_for_url", self.dl)
        self.assertIn("pub fn url_needs_login_cookies", self.dl)
        for host in ("instagram.com", "facebook.com", "youtube.com",
                     "tiktok.com", "x.com"):
            self.assertIn(host, self.dl)
        # iq.com deliberately excluded (free episodes only).
        scope = self.dl.split("pub fn url_needs_login_cookies")[1].split("}")[0]
        self.assertNotIn("iq.com", scope)

    def test_all_ytdlp_paths_apply_cookies(self):
        # Main download args builder receives cookie args before "--".
        self.assertIn("cookies_args: &[String]", self.dl)
        self.assertIn("args.extend(cookies_args.iter().cloned())", self.dl)
        # Spawn path computes from config; transcript probe/audio reuse it.
        self.assertIn("cookies_args_for_url(&cookies_mode, &cookies_browser, &cookies_file, &url)",
                      self.dl)
        self.assertGreaterEqual(
            self.dl.count("cookies_args_for_url(\n                &cookies_mode_thread"), 2)
        # Failure branch classifies with the cookies hint.
        self.assertIn("classify_yt_dlp_error_with_cookies(", self.dl)
        self.assertIn("&cookies_mode_thread", self.dl)

    def test_error_hints_clear_and_original_kept(self):
        self.assertIn("isn't available to everyone", self.dl)
        self.assertIn("pub fn is_login_required_error", self.dl)
        self.assertIn("pub fn is_cookie_extraction_error", self.dl)
        self.assertIn("Turn on login cookies in Settings > Video Downloader", self.dl)
        self.assertIn("locks its cookie database while it is running", self.dl)
        self.assertIn("Close {name} completely", self.dl)

    def test_settings_ui_card_and_wiring(self):
        for marker in ('id="videodl-cookies-card"',
                       'id="sel-videodl-cookies-mode"',
                       'id="sel-videodl-cookies-browser"',
                       'id="videodl-cookies-file-display"',
                       'id="btn-browse-videodl-cookies"',
                       'id="btn-clear-videodl-cookies"',
                       'value="chrome"', 'value="edge"',
                       'value="firefox"', 'value="brave"'):
            self.assertIn(marker, self.html)
        self.assertIn("set_video_dl_cookies_config", self.js)
        self.assertIn("applyVideoDlCookiesConfig", self.js)
        self.assertIn("extensions: ['txt']", self.js)

    def test_diagnose_flag_present(self):
        self.assertIn("--pizza-diagnose-cookies", self.main)
        self.assertIn("pub fn diagnose_cookies_blocking", self.dl)

    def test_all_new_i18n_keys_in_all_locales(self):
        for code in LOCALES:
            with open(os.path.join(SRC, "i18n", code + ".json"),
                      encoding="utf-8") as f:
                data = json.load(f)
            for key in NEW_KEYS:
                self.assertIn(key, data, f"{code} missing {key}")
                self.assertTrue(str(data[key]).strip(),
                                f"{code} has empty {key}")

    def test_english_and_vietnamese_values(self):
        with open(os.path.join(SRC, "i18n", "en.json"), encoding="utf-8") as f:
            en = json.load(f)
        with open(os.path.join(SRC, "i18n", "vi.json"), encoding="utf-8") as f:
            vi = json.load(f)
        self.assertEqual(en["videodl_cookies_title"], "Login Cookies")
        self.assertEqual(en["videodl_cookies_mode_off"], "Off (anonymous)")
        self.assertIn("do not send your cookies.txt to anyone",
                      en["videodl_cookies_warning"])
        self.assertEqual(vi["videodl_cookies_title"], "Cookies đăng nhập")
        self.assertIn("đừng gửi cookies.txt", vi["videodl_cookies_warning"])


if __name__ == "__main__":
    unittest.main()
