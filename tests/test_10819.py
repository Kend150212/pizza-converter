#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pizza Converter 1.0.8.19 regression tests (Ken order 08/12/2026).

AI Video Review and burn-captions must automatically reuse a usable SRT
subtitle file sitting next to the input video instead of always running
Whisper.  Dubbing already had a sidecar-reuse flow; review/burn did not.

Design locked by these tests:
- Review prefers the exact-stem SRT as the source transcript, then
  target-language patterns (`<stem>_<lang>.srt`, `<stem>.<lang>.srt`,
  `<stem>_dub_<lang>.srt`).
- Burn prefers a target-language SRT (already translated, so translation is
  skipped), then the exact-stem SRT (treated as source transcript).
- Missing/corrupt/empty/out-of-range subtitles return None so callers fall
  back to Whisper; loading never raises and never kills a job.
"""
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
SRC_TAURI = os.path.join(PROJECT_ROOT, "src-tauri", "src")
AI_STUDIO_RS = os.path.join(SRC_TAURI, "ai_studio.rs")

if "soundfile" not in sys.modules:
    _fake_sf = mock.MagicMock()
    _fake_sf.info.return_value = SimpleNamespace(duration=1.0)
    sys.modules["soundfile"] = _fake_sf
if SRC_TAURI not in sys.path:
    sys.path.insert(0, SRC_TAURI)

import tts_provider  # noqa: E402


VALID_SRT = """1
00:00:00,500 --> 00:00:02,000
<i>Hello</i> brave new world

2
00:00:02,500 --> 00:00:04,000
Second line &amp; more
"""

TARGET_SRT = """1
00:00:00,500 --> 00:00:02,000
Xin chao the gioi

2
00:00:02,500 --> 00:00:04,000
Dong thu hai
"""


def _write(path, text, encoding="utf-8"):
    with open(path, "w", encoding=encoding, newline="") as f:
        f.write(text)


def _read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def _fn_slice(rs, fn_name, next_fn=None):
    start = rs.index(f"pub fn {fn_name}(")
    if next_fn:
        end = rs.index(f"pub fn {next_fn}(", start)
        return rs[start:end]
    return rs[start:]


class TestExistingSubtitleCandidates(unittest.TestCase):
    def test_01_review_prefers_exact_stem_then_target_patterns(self):
        video = os.path.join("C:\\", "Videos", "movie.mp4")
        cands = tts_provider.existing_subtitle_candidates(video, "vi")
        names = [os.path.basename(c["path"]) for c in cands]
        self.assertEqual(
            names,
            ["movie.srt", "movie_vi.srt", "movie.vi.srt", "movie_dub_vi.srt"],
        )
        self.assertFalse(cands[0]["already_target"])
        self.assertTrue(all(c["already_target"] for c in cands[1:]))

    def test_02_burn_prefers_target_language_then_exact(self):
        video = os.path.join("C:\\", "Videos", "movie.mp4")
        cands = tts_provider.existing_subtitle_candidates(
            video, "vi", prefer_target_language=True)
        names = [os.path.basename(c["path"]) for c in cands]
        self.assertEqual(
            names,
            ["movie_vi.srt", "movie.vi.srt", "movie_dub_vi.srt", "movie.srt"],
        )

    def test_03_no_target_language_only_exact_stem(self):
        video = os.path.join("C:\\", "Videos", "movie.mp4")
        cands = tts_provider.existing_subtitle_candidates(video, "")
        self.assertEqual([os.path.basename(c["path"]) for c in cands],
                         ["movie.srt"])

    def test_04_dubbed_input_exact_sidecar_is_already_target(self):
        video = os.path.join("C:\\", "Videos", "movie_dub_vi.mp4")
        cands = tts_provider.existing_subtitle_candidates(video, "vi")
        exact = [c for c in cands
                 if os.path.basename(c["path"]) == "movie_dub_vi.srt"]
        self.assertEqual(len(exact), 1)
        self.assertTrue(exact[0]["already_target"])
        self.assertEqual(exact[0]["inferred_lang"], "vi")


class TestLoadExistingSubtitles(unittest.TestCase):
    def test_01_exact_srt_loads_segments_and_words(self):
        with tempfile.TemporaryDirectory() as d:
            video = os.path.join(d, "movie.mp4")
            open(video, "wb").close()
            _write(os.path.join(d, "movie.srt"), VALID_SRT)
            got = tts_provider.load_existing_subtitles(video, "vi")
            self.assertIsNotNone(got)
            self.assertEqual(os.path.basename(got["path"]), "movie.srt")
            self.assertFalse(got["already_target"])
            self.assertEqual(len(got["segments"]), 2)
            self.assertEqual(got["segments"][0]["text"],
                             "Hello brave new world")
            self.assertEqual(got["segments"][1]["text"], "Second line & more")
            words = got["segments"][0]["words"]
            self.assertEqual([w["word"] for w in words],
                             ["Hello", "brave", "new", "world"])
            self.assertAlmostEqual(words[0]["start"], 0.5)
            self.assertAlmostEqual(words[-1]["end"], 2.0)

    def test_02_target_srt_is_marked_already_target(self):
        with tempfile.TemporaryDirectory() as d:
            video = os.path.join(d, "movie.mp4")
            open(video, "wb").close()
            _write(os.path.join(d, "movie_vi.srt"), TARGET_SRT)
            got = tts_provider.load_existing_subtitles(
                video, "vi", prefer_target_language=True)
            self.assertIsNotNone(got)
            self.assertTrue(got["already_target"])
            self.assertEqual(got["inferred_lang"], "vi")
            self.assertEqual(got["segments"][0]["trans_text"],
                             "Xin chao the gioi")

    def test_03_corrupt_exact_falls_through_to_valid_target(self):
        with tempfile.TemporaryDirectory() as d:
            video = os.path.join(d, "movie.mp4")
            open(video, "wb").close()
            _write(os.path.join(d, "movie.srt"), "not a subtitle at all")
            _write(os.path.join(d, "movie_vi.srt"), TARGET_SRT)
            got = tts_provider.load_existing_subtitles(video, "vi")
            self.assertIsNotNone(got)
            self.assertEqual(os.path.basename(got["path"]), "movie_vi.srt")

    def test_04_missing_empty_and_corrupt_return_none(self):
        with tempfile.TemporaryDirectory() as d:
            video = os.path.join(d, "movie.mp4")
            open(video, "wb").close()
            self.assertIsNone(tts_provider.load_existing_subtitles(video, "vi"))
            _write(os.path.join(d, "movie.srt"), "")
            self.assertIsNone(tts_provider.load_existing_subtitles(video, "vi"))
            _write(os.path.join(d, "movie.srt"), "garbage\nno timestamps")
            self.assertIsNone(tts_provider.load_existing_subtitles(video, "vi"))

    def test_05_duration_filters_and_clamps_cues(self):
        srt = """1
00:00:01,000 --> 00:00:03,000
Inside

2
00:00:09,000 --> 00:00:12,000
Clamped

3
00:00:30,000 --> 00:00:31,000
Outside
"""
        with tempfile.TemporaryDirectory() as d:
            video = os.path.join(d, "movie.mp4")
            open(video, "wb").close()
            _write(os.path.join(d, "movie.srt"), srt)
            got = tts_provider.load_existing_subtitles(
                video, "vi", duration=10.0)
            self.assertIsNotNone(got)
            self.assertEqual([s["text"] for s in got["segments"]],
                             ["Inside", "Clamped"])
            self.assertAlmostEqual(got["segments"][1]["end"], 10.0)

    def test_06_all_cues_beyond_duration_return_none(self):
        with tempfile.TemporaryDirectory() as d:
            video = os.path.join(d, "movie.mp4")
            open(video, "wb").close()
            _write(os.path.join(d, "movie.srt"), VALID_SRT)
            self.assertIsNone(tts_provider.load_existing_subtitles(
                video, "vi", duration=0.25))


class TestExistingSubtitleWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rs = _read(AI_STUDIO_RS)
        cls.burn = _fn_slice(cls.rs, "run_ai_burn_captions",
                             "resolve_voice_alias_or_clone")
        cls.review = _fn_slice(cls.rs, "run_ai_review_task")

    def test_01_burn_checks_existing_subtitles_before_whisper(self):
        self.assertIn("import tts_provider", self.burn)
        self.assertIn("load_existing_subtitles", self.burn)
        self.assertLess(self.burn.index("load_existing_subtitles"),
                        self.burn.index("from faster_whisper import WhisperModel"))
        self.assertIn("prefer_target_language=True", self.burn)
        self.assertIn("existing subtitles", self.burn)
        self.assertIn("skipping Whisper", self.burn)

    def test_02_burn_skips_translation_when_already_target(self):
        self.assertIn("existing_sub_already_target", self.burn)
        self.assertIn(
            "if target_lang and segs and not existing_sub_already_target:",
            self.burn,
        )

    def test_03_review_checks_existing_subtitles_before_whisper(self):
        self.assertIn("load_existing_subtitles", self.review)
        self.assertLess(self.review.index("load_existing_subtitles"),
                        self.review.index("from faster_whisper import WhisperModel"))
        self.assertIn("duration=video_dur", self.review)
        self.assertIn("existing subtitles", self.review)
        self.assertIn("skipping Whisper", self.review)


if __name__ == "__main__":
    unittest.main()
