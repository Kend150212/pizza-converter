#!/usr/bin/env python3
"""
Pizza Converter - aria2c auto-download on first torrent use tests
(06/12/2026, 1.0.8.12, Ken order "tu tai khi dung lan dau").

Ken picked "tu tai khi dung lan dau" over bundling aria2c: aria2c is
GPLv2 so it is never bundled in the MSIX - the app downloads the
OFFICIAL aria2 Windows 64-bit release zip from github.com/aria2/aria2
on the first torrent/magnet download where find_aria2c() finds nothing,
verifies it (zip size + layout + `aria2c.exe --version` reports exactly
1.37.0), extracts it into %LOCALAPPDATA%\\Pizza Converter\\bin\\ (the
same dir the PhantomJS runtime copy lives in) and prefers that managed
copy from then on. If the GitHub download fails, the fallback is the
existing winget install; if both fail the torrent fails plainly with
the manual winget command - the job never hangs.

The real implementation is Rust (video_downloader.rs). There is no
Python module to import, so this file does two things:
  (1) A faithful Python mirror of the pure Rust helpers, tested with the
      SAME cases as the Rust unit tests (release constants, version
      check, managed bin path, setup-method labels).
  (2) Wiring checks: the Rust source really contains the ensure /
      download / winget-fallback functions, the managed-dir preference
      inside find_aria2c(), the first-use stage update in the torrent
      task, and the same path in the diagnose flag; the old
      "aria2c was not found" hard error is gone.
"""

import os
import re
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
RUST_SRC = os.path.join(PROJECT_ROOT, "src-tauri", "src", "video_downloader.rs")

ARIA2C_VERSION = "1.37.0"
ARIA2C_WIN64_ZIP_URL = ("https://github.com/aria2/aria2/releases/download/"
                        "release-1.37.0/aria2-1.37.0-win-64bit-build1.zip")
ARIA2C_WIN64_ZIP_NAME = "aria2-1.37.0-win-64bit-build1.zip"
ARIA2C_WIN64_ZIP_INNER_DIR = "aria2-1.37.0-win-64bit-build1"
ARIA2C_WIN64_ZIP_BYTES = 2475379


# ---------------------------------------------------------------------------
# Python mirror of the pure Rust helpers (same rules, same cases).
# ---------------------------------------------------------------------------

def aria2c_expected_version_line():
    """Mirror of Rust aria2c_expected_version_line()."""
    return "aria2 version " + ARIA2C_VERSION


def aria2c_version_ok(first_line):
    """Mirror of Rust aria2c_version_ok()."""
    return (first_line or "").strip() == aria2c_expected_version_line()


def aria2c_zip_inner_exe_relpath():
    """Mirror of Rust aria2c_zip_inner_exe_relpath()."""
    return ARIA2C_WIN64_ZIP_INNER_DIR + "/aria2c.exe"


def aria2c_managed_bin_dir_in(localappdata):
    """Mirror of Rust aria2c_managed_bin_dir_in()."""
    return os.path.join(localappdata, "Pizza Converter", "bin")


def aria2c_setup_method_label(method):
    """Mirror of Rust Aria2cSetupMethod::as_str()."""
    return {
        "AlreadyInstalled": "already-installed",
        "DownloadedGithub": "downloaded-github",
        "InstalledWinget": "installed-winget",
    }[method]


class TestAria2cReleaseConstantsMirror(unittest.TestCase):
    def test_pinned_official_release(self):
        self.assertEqual(ARIA2C_VERSION, "1.37.0")
        self.assertTrue(ARIA2C_WIN64_ZIP_URL.startswith(
            "https://github.com/aria2/aria2/releases/download/release-1.37.0/"))
        self.assertTrue(ARIA2C_WIN64_ZIP_URL.endswith(ARIA2C_WIN64_ZIP_NAME))
        self.assertEqual(ARIA2C_WIN64_ZIP_NAME,
                         "aria2-1.37.0-win-64bit-build1.zip")
        self.assertEqual(ARIA2C_WIN64_ZIP_INNER_DIR,
                         "aria2-1.37.0-win-64bit-build1")
        # Verified live 06/12/2026 via the GitHub API.
        self.assertEqual(ARIA2C_WIN64_ZIP_BYTES, 2475379)

    def test_inner_exe_relpath(self):
        self.assertEqual(aria2c_zip_inner_exe_relpath(),
                         "aria2-1.37.0-win-64bit-build1/aria2c.exe")

    def test_expected_version_line(self):
        self.assertEqual(aria2c_expected_version_line(), "aria2 version 1.37.0")


class TestAria2cVersionOkMirror(unittest.TestCase):
    def test_exact_match(self):
        self.assertTrue(aria2c_version_ok("aria2 version 1.37.0"))
        self.assertTrue(aria2c_version_ok("aria2 version 1.37.0\n"))

    def test_rejects_other_versions(self):
        self.assertFalse(aria2c_version_ok("aria2 version 1.36.0"))
        self.assertFalse(aria2c_version_ok("aria2 version 1.37.0 (extra)"))
        self.assertFalse(aria2c_version_ok(""))
        self.assertFalse(aria2c_version_ok(None))


class TestAria2cManagedBinMirror(unittest.TestCase):
    def test_managed_dir_is_pizza_converter_bin(self):
        # Same dir as the PhantomJS runtime copy.
        self.assertEqual(
            aria2c_managed_bin_dir_in(r"C:\Users\Ken Dao\AppData\Local"),
            r"C:\Users\Ken Dao\AppData\Local\Pizza Converter\bin")

    def test_setup_method_labels(self):
        self.assertEqual(aria2c_setup_method_label("AlreadyInstalled"),
                         "already-installed")
        self.assertEqual(aria2c_setup_method_label("DownloadedGithub"),
                         "downloaded-github")
        self.assertEqual(aria2c_setup_method_label("InstalledWinget"),
                         "installed-winget")


# ---------------------------------------------------------------------------
# Wiring checks - the real Rust source must contain the implementation.
# ---------------------------------------------------------------------------

def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class TestAria2cAutodownloadRustWiring(unittest.TestCase):
    def test_constants_and_helpers_exist(self):
        rs = _read(RUST_SRC)
        for name in ("pub const ARIA2C_VERSION",
                     "pub const ARIA2C_WIN64_ZIP_URL",
                     "pub const ARIA2C_WIN64_ZIP_NAME",
                     "pub const ARIA2C_WIN64_ZIP_INNER_DIR",
                     "pub fn aria2c_expected_version_line",
                     "pub fn aria2c_version_ok",
                     "pub fn aria2c_zip_inner_exe_relpath",
                     "pub fn aria2c_managed_bin_dir_in",
                     "pub fn aria2c_managed_bin_dir",
                     "pub fn aria2c_managed_bin_path",
                     "pub enum Aria2cSetupMethod",
                     "pub fn ensure_aria2c_available",
                     "pub fn install_aria2c_via_winget",
                     "fn download_aria2c_from_github"):
            self.assertIn(name, rs, name)

    def test_official_github_source_only(self):
        rs = _read(RUST_SRC)
        self.assertIn(
            "https://github.com/aria2/aria2/releases/download/release-1.37.0/"
            "aria2-1.37.0-win-64bit-build1.zip", rs)
        # Pinned version, never "latest".
        self.assertNotIn("releases/latest", rs)

    def test_managed_copy_preferred_by_find_aria2c(self):
        rs = _read(RUST_SRC)
        # The managed-dir check sits inside find_aria2c(), BEFORE the
        # WinGet block - the verified copy wins over system installs.
        find = rs.index("pub fn find_aria2c()")
        managed = rs.index("aria2c_managed_bin_path()", find)
        winget = rs.index("Microsoft\\WinGet\\Links\\aria2c.exe", find)
        self.assertLess(managed, winget)

    def test_download_verifies_before_installing(self):
        rs = _read(RUST_SRC)
        # curl with --fail, size sanity, tar.exe (+ Expand-Archive
        # fallback), zip layout check, --version check.
        self.assertIn('"--fail"', rs)
        self.assertIn("zip_len < 1_000_000", rs)
        self.assertIn('"tar.exe"', rs)
        self.assertIn("Expand-Archive", rs)
        self.assertIn("aria2c_zip_inner_exe_relpath()", rs)
        self.assertIn("aria2c_version_ok(&first)", rs)
        # GPLv2 license text from the zip is kept next to the binary.
        self.assertIn('join("COPYING")', rs)

    def test_winget_fallback_and_plain_failure(self):
        rs = _read(RUST_SRC)
        self.assertIn("install_aria2c_via_winget()", rs)
        self.assertIn('"aria2.aria2"', rs)
        # The failure message names the manual install command.
        self.assertIn("winget install --id aria2.aria2 -e", rs)

    def test_torrent_task_uses_ensure_with_stage(self):
        rs = _read(RUST_SRC)
        self.assertIn("ensure_aria2c_available(Some(&app))", rs)
        # First use shows a stage on the task row while downloading.
        self.assertIn("Đang tải aria2c (lần đầu dùng)…", rs)
        # A failed setup marks the task failed + emits the error.
        self.assertIn('set_task_status(&app, &task_id, "failed")', rs)
        # The old hard error is gone: a missing aria2c no longer fails
        # the torrent before the task row even exists.
        self.assertNotIn(
            "aria2c was not found. Torrent & magnet downloads need aria2c",
            rs)
        self.assertNotIn(
            'report["error"] = serde_json::json!("aria2c not found (winget install --id aria2.aria2 -e)");',
            rs)

    def test_diagnose_flag_uses_ensure(self):
        rs = _read(RUST_SRC)
        self.assertIn("ensure_aria2c_available(None)", rs)
        self.assertIn('"aria2c_setup"', rs)
        self.assertIn('"aria2c_setup_log"', rs)


if __name__ == "__main__":
    unittest.main()
