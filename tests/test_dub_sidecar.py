#!/usr/bin/env python3
"""
Pizza Converter — Dub sidecar tests (01/12/2026, Ken order: "Luu ca SRT + JSON").

Covers the SRT + JSON sidecars saved next to every dubbed video:
- SRT format is standard (index, HH:MM:SS,mmm --> HH:MM:SS,mmm, text) and
  parses back to the same segments;
- JSON manifest round-trips (save -> load -> identical segments + metadata);
- loading falls back to SRT-only when the JSON is missing/corrupt, and to
  a fresh translation (None) when neither sidecar is usable;
- the embedded dub script + Rust command + frontend are wired to the
  reuse flow.

Hermetic: no network, no real TTS, no real ffmpeg. `soundfile` is stubbed
before importing tts_provider, same as test_dubbing_sync.py.
"""

import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
SRC_TAURI = os.path.join(PROJECT_ROOT, "src-tauri", "src")

if "soundfile" not in sys.modules:
    _fake_sf = mock.MagicMock()
    _fake_sf.info.return_value = SimpleNamespace(duration=1.0)
    sys.modules["soundfile"] = _fake_sf

if SRC_TAURI not in sys.path:
    sys.path.insert(0, SRC_TAURI)

import tts_provider  # noqa: E402

AI_STUDIO_RS = os.path.join(SRC_TAURI, "ai_studio.rs")
LIB_RS = os.path.join(SRC_TAURI, "lib.rs")
RADIAL_JS = os.path.join(PROJECT_ROOT, "src", "radial.js")


def _segs():
    # Mirrors the dub script: orig_text is snapshotted before translation.
    return [
        {"start": 1.5, "end": 4.2, "text": "Hello world",
         "orig_text": "Hello world",
         "trans_text": "Xin chao the gioi", "gender": "female",
         "word_start": 1.62},
        {"start": 5.0, "end": 9.75, "text": "This is a test",
         "orig_text": "This is a test",
         "trans_text": "Day la mot bai kiem tra", "gender": "male"},
        {"start": 12.0, "end": 13.004, "text": "Short one",
         "orig_text": "Short one",
         "trans_text": "Ngan gon", "gender": "female",
         "dub_start": 12.1, "dub_end": 13.0, "dub_trimmed": True},
    ]


META = {"source_lang": "zh-CN", "target_lang": "vi",
        "translation_engine": "google", "dub_voice": "female",
        "source_video": "clip.mp4", "app_version": "1.0.8"}


class TestBuildDubSrtText(unittest.TestCase):
    """build_dub_srt_text emits standard SRT from the final segments."""

    def test_01_standard_format(self):
        srt = tts_provider.build_dub_srt_text(_segs())
        self.assertTrue(srt.startswith("1\n00:00:01,500 --> 00:00:04,200\n"
                                       "Xin chao the gioi\n\n"))
        self.assertIn("2\n00:00:05,000 --> 00:00:09,750\n"
                      "Day la mot bai kiem tra\n\n", srt)
        # The third cue uses its fitted dub_start/dub_end, not start/end.
        self.assertIn("3\n00:00:12,100 --> 00:00:13,000\nNgan gon\n\n", srt)
        self.assertTrue(srt.endswith("\n\n"))

    def test_02_hour_timestamp_and_ms_clamp(self):
        srt = tts_provider.build_dub_srt_text(
            [{"start": 3661.234, "end": 3662.9999, "trans_text": "x"}])
        self.assertIn("01:01:01,234 --> 01:01:02,999", srt)

    def test_03_skips_segments_without_translation(self):
        srt = tts_provider.build_dub_srt_text([
            {"start": 0.0, "end": 1.0, "text": "no translation yet"},
            {"start": 2.0, "end": 3.0, "trans_text": "co ban dich"},
        ])
        self.assertNotIn("no translation yet", srt)
        self.assertTrue(srt.startswith("1\n00:00:02,000"))

    def test_04_empty_segments(self):
        self.assertEqual(tts_provider.build_dub_srt_text([]), "")


class TestParseSrtText(unittest.TestCase):
    """parse_srt_text reads SRT back — including sloppy real-world files."""

    def test_01_round_trip(self):
        srt = tts_provider.build_dub_srt_text(_segs())
        parsed = tts_provider.parse_srt_text(srt)
        self.assertEqual(len(parsed), 3)
        self.assertAlmostEqual(parsed[0]["start"], 1.5)
        self.assertAlmostEqual(parsed[0]["end"], 4.2)
        self.assertEqual(parsed[0]["trans_text"], "Xin chao the gioi")
        # The mix synthesizes "text", so SRT-only reuse must fill it too.
        self.assertEqual(parsed[0]["text"], "Xin chao the gioi")
        self.assertAlmostEqual(parsed[2]["start"], 12.1)
        self.assertAlmostEqual(parsed[2]["end"], 13.0)

    def test_02_crlf_input(self):
        srt = tts_provider.build_dub_srt_text(_segs()).replace("\n", "\r\n")
        parsed = tts_provider.parse_srt_text(srt)
        self.assertEqual(len(parsed), 3)
        self.assertEqual(parsed[1]["trans_text"], "Day la mot bai kiem tra")

    def test_03_missing_index_lines(self):
        srt = ("00:00:01,500 --> 00:00:04,200\nXin chao\n\n"
               "00:00:05,000 --> 00:00:09,750\nTam biet\n")
        parsed = tts_provider.parse_srt_text(srt)
        self.assertEqual([p["trans_text"] for p in parsed],
                         ["Xin chao", "Tam biet"])

    def test_04_garbage_returns_empty(self):
        self.assertEqual(tts_provider.parse_srt_text("hello world\nno times here"), [])
        self.assertEqual(tts_provider.parse_srt_text(""), [])
        self.assertEqual(tts_provider.parse_srt_text(None), [])


class TestDubSidecarPaths(unittest.TestCase):
    """dub_sidecar_paths names sidecars from the dubbed output filename.

    The output video itself carries the target language
    (`<stem>_dub_<lang>.mp4`), so the paths are just the same stem with
    .srt/.json — no language argument needed.
    """

    def test_01_vietnamese_mp4(self):
        srt, js = tts_provider.dub_sidecar_paths(
            os.path.join("C:\\", "Downloads", "clip_dub_vi.mp4"))
        self.assertTrue(srt.endswith("clip_dub_vi.srt"))
        self.assertTrue(js.endswith("clip_dub_vi.json"))

    def test_02_other_language_and_container(self):
        srt, js = tts_provider.dub_sidecar_paths("/tmp/film_dub_en.mkv")
        self.assertTrue(srt.endswith("film_dub_en.srt"))
        self.assertTrue(js.endswith("film_dub_en.json"))

    def test_03_same_directory_as_output(self):
        srt, js = tts_provider.dub_sidecar_paths(
            "/tmp/sub/dir/movie_dub_ja.mp4")
        self.assertEqual(os.path.dirname(srt), "/tmp/sub/dir")
        self.assertEqual(os.path.dirname(js), "/tmp/sub/dir")


class TestSaveLoadRoundTrip(unittest.TestCase):
    """save_dub_sidecars -> load_dub_sidecar returns identical data."""

    def test_01_round_trip_json(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "clip_dub_vi.mp4")
            open(out, "wb").close()
            srt_path, json_path = tts_provider.save_dub_sidecars(
                out, _segs(), META)
            self.assertTrue(os.path.isfile(srt_path))
            self.assertTrue(os.path.isfile(json_path))
            with open(json_path, encoding="utf-8") as f:
                manifest = json.load(f)
            self.assertEqual(manifest["schema_version"], 1)
            self.assertEqual(manifest["source_lang"], "zh-CN")
            self.assertEqual(manifest["target_lang"], "vi")
            self.assertEqual(manifest["translation_engine"], "google")
            self.assertEqual(manifest["dub_voice"], "female")
            self.assertEqual(manifest["app_version"], "1.0.8")
            self.assertIn("created_at", manifest)
            self.assertEqual(len(manifest["segments"]), 3)
            seg0 = manifest["segments"][0]
            self.assertEqual(seg0["text"], "Hello world")
            self.assertEqual(seg0["trans_text"], "Xin chao the gioi")
            self.assertEqual(seg0["gender"], "female")
            self.assertAlmostEqual(seg0["word_start"], 1.62)

            loaded = tts_provider.load_dub_sidecar(out, "vi")
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["source"], "json")
            self.assertEqual(loaded["source_lang"], "zh-CN")
            self.assertEqual(loaded["target_lang"], "vi")
            self.assertEqual(len(loaded["segments"]), 3)
            self.assertEqual(loaded["segments"][1]["trans_text"],
                             "Day la mot bai kiem tra")
            # The re-dub mix synthesizes "text": it must be the translation.
            self.assertEqual(loaded["segments"][1]["text"],
                             "Day la mot bai kiem tra")
            self.assertEqual(loaded["segments"][0]["orig_text"], "Hello world")
            # The manifest keeps the ORIGINAL span (start/end); the fitted
            # voice placement is stored separately in the raw manifest
            # (a re-dub recomputes placement from start/end).
            self.assertAlmostEqual(loaded["segments"][2]["start"], 12.0)
            self.assertAlmostEqual(loaded["segments"][2]["end"], 13.004)
            self.assertAlmostEqual(manifest["segments"][2]["dub_start"], 12.1)
            self.assertTrue(manifest["segments"][2]["dub_trimmed"])

    def test_02_saved_srt_matches_builder(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "clip_dub_vi.mp4")
            open(out, "wb").close()
            srt_path, _ = tts_provider.save_dub_sidecars(out, _segs(), META)
            with open(srt_path, encoding="utf-8") as f:
                saved = f.read()
            self.assertEqual(saved, tts_provider.build_dub_srt_text(_segs()))

    def test_03_load_wrong_language_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "clip_dub_vi.mp4")
            open(out, "wb").close()
            tts_provider.save_dub_sidecars(out, _segs(), META)
            # No _dub_en sidecars exist for this video.
            self.assertIsNone(tts_provider.load_dub_sidecar(out, "en"))


class TestLoadFallbacks(unittest.TestCase):
    """Corrupt/missing JSON falls back gracefully — never crashes."""

    def _write_srt_only(self, d, lang="vi"):
        out = os.path.join(d, "clip_dub_vi.mp4")
        open(out, "wb").close()
        srt_path, _ = tts_provider.dub_sidecar_paths(out)
        with open(srt_path, "w", encoding="utf-8") as f:
            f.write(tts_provider.build_dub_srt_text(_segs()))
        return out

    def test_01_srt_only_reuse(self):
        with tempfile.TemporaryDirectory() as d:
            out = self._write_srt_only(d)
            loaded = tts_provider.load_dub_sidecar(out, "vi")
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["source"], "srt")
            self.assertEqual(loaded["target_lang"], "vi")
            self.assertEqual(len(loaded["segments"]), 3)
            self.assertEqual(loaded["segments"][0]["text"],
                             "Xin chao the gioi")

    def test_02_corrupt_json_falls_back_to_srt(self):
        with tempfile.TemporaryDirectory() as d:
            out = self._write_srt_only(d)
            _, json_path = tts_provider.dub_sidecar_paths(out)
            with open(json_path, "w", encoding="utf-8") as f:
                f.write("{not valid json!!!")
            loaded = tts_provider.load_dub_sidecar(out, "vi")
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["source"], "srt")
            self.assertEqual(len(loaded["segments"]), 3)

    def test_03_corrupt_json_no_srt_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "clip_dub_vi.mp4")
            open(out, "wb").close()
            _, json_path = tts_provider.dub_sidecar_paths(out)
            with open(json_path, "w", encoding="utf-8") as f:
                f.write("{not valid json!!!")
            self.assertIsNone(tts_provider.load_dub_sidecar(out, "vi"))

    def test_04_future_schema_version_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "clip_dub_vi.mp4")
            open(out, "wb").close()
            _, json_path = tts_provider.dub_sidecar_paths(out)
            manifest = {"schema_version": 99, "source_lang": "zh-CN",
                        "target_lang": "vi", "segments": [
                            {"start": 0.0, "end": 1.0, "text": "x",
                             "trans_text": "y"}]}
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(manifest, f)
            self.assertIsNone(tts_provider.load_dub_sidecar(out, "vi"))

    def test_05_target_lang_mismatch_is_none(self):
        # The manifest says this translation is English; asking for
        # Vietnamese must NOT reuse it — and the SRT next to it is the
        # same English translation, so it must not be reused either.
        with tempfile.TemporaryDirectory() as d:
            out = self._write_srt_only(d)
            _, json_path = tts_provider.dub_sidecar_paths(out)
            manifest = {"schema_version": 1, "source_lang": "zh-CN",
                        "target_lang": "en", "segments": [
                            {"start": 0.0, "end": 1.0, "text": "x",
                             "trans_text": "y"}]}
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(manifest, f)
            self.assertIsNone(tts_provider.load_dub_sidecar(out, "vi"))

    def test_06_nothing_on_disk_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "clip_dub_vi.mp4")
            self.assertIsNone(tts_provider.load_dub_sidecar(out, "vi"))


class TestDubSidecarWiring(unittest.TestCase):
    """The dub script, Rust command and frontend must wire the reuse flow."""

    @classmethod
    def setUpClass(cls):
        with open(AI_STUDIO_RS, "r", encoding="utf-8") as f:
            cls.rs = f.read()
        with open(LIB_RS, "r", encoding="utf-8") as f:
            cls.lib = f.read()
        with open(RADIAL_JS, "r", encoding="utf-8") as f:
            cls.js = f.read()

    def test_01_script_reads_sidecar_when_reuse_flagged(self):
        self.assertIn('reuse_translation = (sys.argv[14] == "1")', self.rs)
        self.assertIn("tts_provider.load_dub_sidecar(out_path, lang_code)", self.rs)

    def test_02_script_saves_sidecars_after_mux(self):
        self.assertIn("tts_provider.save_dub_sidecars(out_path, segs, sidecar_meta)", self.rs)
        self.assertIn("[INFO] Dub sidecars saved:", self.rs)

    def test_03_script_burn_in_uses_shared_srt_builder(self):
        self.assertIn("tts_provider.build_dub_srt_text(segs)", self.rs)

    def test_04_rust_reuse_flag_reaches_script(self):
        self.assertIn('part == "reuse"', self.rs)
        self.assertIn("reuse_s,", self.rs)
        self.assertIn('env!("CARGO_PKG_VERSION")', self.rs)

    def test_05_check_command_registered(self):
        self.assertIn("pub fn check_dub_sidecar_cmd(", self.rs)
        self.assertIn("check_dub_sidecar_cmd", self.lib)

    def test_06_frontend_asks_before_reusing(self):
        self.assertIn("check_dub_sidecar_cmd", self.js)
        self.assertIn("reuse", self.js)


if __name__ == "__main__":
    unittest.main()
