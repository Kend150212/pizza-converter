#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
One-click Auto Build (1.0.8.13) - "Tu dung 1 cu bam" (Ken order 06/12/2026).

Video (+ optional separate audio) -> Whisper transcript -> best scenes
totalling the target length -> CUT TO CUT join -> auto-pace speed ->
word-by-word captions burned in. Offline; reuses the AI Shorts scorer
and render_clip_with_ffmpeg.

Hermetic: pure-function tests only (selection / pace / atempo chain /
timestamp re-timing / target parsing) + source-text wiring checks, no
ffmpeg / network / Whisper model needed. The ai_studio.rs wiring check
reads the Rust source as text (same pattern as test_torrent_downloader).
"""

import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
WORKER_DIR = os.path.join(PROJECT_ROOT, "src-tauri", "src")
for _p in (TESTS_DIR, PROJECT_ROOT, WORKER_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import ai_studio_worker


def _seg(start, end, score, words=None, text=""):
    return {
        "start": float(start),
        "end": float(end),
        "score": float(score),
        "words": words if words is not None else [],
        "text": text,
    }


def _words(start, end, n=4):
    step = (end - start) / max(1, n)
    return [
        {"word": f"w{i}", "start": start + i * step, "end": start + (i + 1) * step}
        for i in range(n)
    ]


class TestSelectSegmentsForTarget(unittest.TestCase):
    def test_exact_fit_no_trim(self):
        segs = [_seg(0, 20, 5.0), _seg(30, 40, 4.0)]
        picked, stats = ai_studio_worker.select_segments_for_target(segs, 30)
        self.assertEqual(len(picked), 2)
        self.assertAlmostEqual(stats["total_secs"], 30.0)
        self.assertAlmostEqual(stats["shortfall_secs"], 0.0)
        self.assertFalse(stats["trimmed"])

    def test_trims_last_segment_to_hit_target_exactly(self):
        segs = [_seg(0, 20, 5.0), _seg(30, 50, 4.0)]
        picked, stats = ai_studio_worker.select_segments_for_target(segs, 30)
        self.assertAlmostEqual(stats["total_secs"], 30.0)
        self.assertTrue(stats["trimmed"])
        # Chronological order kept; the last segment is trimmed, not dropped.
        self.assertEqual([p["start"] for p in picked], [0.0, 30.0])
        self.assertAlmostEqual(picked[-1]["end"], 40.0)

    def test_single_segment_longer_than_target_is_trimmed(self):
        segs = [_seg(10, 100, 9.0, words=_words(10, 100, 9), text="long speech here")]
        picked, stats = ai_studio_worker.select_segments_for_target(segs, 30)
        self.assertEqual(len(picked), 1)
        self.assertAlmostEqual(picked[0]["start"], 10.0)
        self.assertAlmostEqual(picked[0]["end"], 40.0)
        self.assertAlmostEqual(stats["total_secs"], 30.0)

    def test_high_density_beats_long_low_value(self):
        # Budget 25s: the short high-score segment (10s, 9.0) must win
        # over the long low-score one (40s, 1.0) - density, not order.
        segs = [_seg(0, 40, 1.0), _seg(50, 60, 9.0), _seg(70, 85, 5.0)]
        picked, stats = ai_studio_worker.select_segments_for_target(segs, 25)
        starts = [p["start"] for p in picked]
        self.assertIn(50.0, starts)
        self.assertNotIn(0.0, starts)
        self.assertAlmostEqual(stats["total_secs"], 25.0)

    def test_shortfall_returns_everything_and_flags_it(self):
        segs = [_seg(0, 10, 5.0), _seg(20, 28, 4.0)]
        picked, stats = ai_studio_worker.select_segments_for_target(segs, 60)
        self.assertEqual(len(picked), 2)
        self.assertAlmostEqual(stats["total_secs"], 18.0)
        self.assertAlmostEqual(stats["shortfall_secs"], 42.0)
        self.assertFalse(stats["trimmed"])

    def test_empty_and_tiny_segments(self):
        picked, stats = ai_studio_worker.select_segments_for_target([], 30)
        self.assertEqual(picked, [])
        self.assertAlmostEqual(stats["total_secs"], 0.0)
        segs = [_seg(0, 0.2, 9.0), _seg(5, 5.3, 9.0)]
        picked, stats = ai_studio_worker.select_segments_for_target(segs, 30)
        self.assertEqual(picked, [])

    def test_trim_drops_words_past_the_cut(self):
        segs = [_seg(0, 20, 5.0, words=_words(0, 20, 10), text="ten words here")]
        picked, stats = ai_studio_worker.select_segments_for_target(segs, 12)
        self.assertAlmostEqual(picked[0]["end"], 12.0)
        for w in picked[0]["words"]:
            self.assertLess(w["start"], 12.0)


class TestAutoPaceFactor(unittest.TestCase):
    def test_on_target_is_one(self):
        self.assertEqual(ai_studio_worker.compute_auto_pace_factor(60.0, 60.0), 1.0)
        self.assertEqual(ai_studio_worker.compute_auto_pace_factor(60.4, 60.0), 1.0)

    def test_slow_down_when_speech_is_short(self):
        # 45s of speech stretched onto a 60s target = 0.75x.
        self.assertAlmostEqual(ai_studio_worker.compute_auto_pace_factor(45.0, 60.0), 0.75)

    def test_speed_up_when_cut_is_long(self):
        self.assertAlmostEqual(ai_studio_worker.compute_auto_pace_factor(90.0, 60.0), 1.5)

    def test_too_slow_is_refused(self):
        # 20s of speech onto 60s would need 0.33x - unsafe, keep natural.
        self.assertIsNone(ai_studio_worker.compute_auto_pace_factor(20.0, 60.0))

    def test_too_fast_is_refused(self):
        self.assertIsNone(ai_studio_worker.compute_auto_pace_factor(150.0, 60.0))

    def test_boundaries_allowed(self):
        self.assertAlmostEqual(ai_studio_worker.compute_auto_pace_factor(30.0, 60.0), 0.5)
        self.assertAlmostEqual(ai_studio_worker.compute_auto_pace_factor(120.0, 60.0), 2.0)
        self.assertIsNone(ai_studio_worker.compute_auto_pace_factor(0.0, 60.0))
        self.assertIsNone(ai_studio_worker.compute_auto_pace_factor(60.0, 0.0))


class TestBuildAtempoChain(unittest.TestCase):
    def test_stages_stay_in_valid_range(self):
        for factor in (0.5, 0.75, 1.0, 1.33, 1.5, 2.0, 3.0, 4.0, 0.3):
            stages = ai_studio_worker.build_atempo_chain(factor)
            vals = [float(s.split("=")[1]) for s in stages]
            self.assertTrue(all(0.5 <= v <= 2.0 for v in vals), (factor, stages))
            prod = 1.0
            for v in vals:
                prod *= v
            self.assertAlmostEqual(prod, factor, places=3)

    def test_single_stage_for_normal_factors(self):
        self.assertEqual(ai_studio_worker.build_atempo_chain(1.5), ["atempo=1.5000"])
        self.assertEqual(ai_studio_worker.build_atempo_chain(1.0), ["atempo=1.0000"])

    def test_wide_factors_split(self):
        self.assertEqual(
            ai_studio_worker.build_atempo_chain(4.0), ["atempo=2.0", "atempo=2.0000"]
        )
        self.assertEqual(
            ai_studio_worker.build_atempo_chain(0.25), ["atempo=0.5", "atempo=0.5000"]
        )

    def test_invalid_factor_raises(self):
        with self.assertRaises(ValueError):
            ai_studio_worker.build_atempo_chain(0.0)
        with self.assertRaises(ValueError):
            ai_studio_worker.build_atempo_chain(-1.0)


class TestScaleWordTimestamps(unittest.TestCase):
    def test_speed_up_shrinks_timestamps(self):
        words = [{"word": "a", "start": 10.0, "end": 11.0}]
        out = ai_studio_worker.scale_word_timestamps(words, 2.0)
        self.assertAlmostEqual(out[0]["start"], 5.0)
        self.assertAlmostEqual(out[0]["end"], 5.5)

    def test_slow_down_stretches_timestamps(self):
        words = [{"word": "a", "start": 10.0, "end": 11.0}]
        out = ai_studio_worker.scale_word_timestamps(words, 0.5)
        self.assertAlmostEqual(out[0]["start"], 20.0)
        self.assertAlmostEqual(out[0]["end"], 22.0)

    def test_factor_one_and_empty_unchanged(self):
        words = [{"word": "a", "start": 3.0, "end": 4.0}]
        self.assertEqual(ai_studio_worker.scale_word_timestamps(words, 1.0), words)
        self.assertEqual(ai_studio_worker.scale_word_timestamps([], 1.5), [])

    def test_invalid_factor_raises(self):
        with self.assertRaises(ValueError):
            ai_studio_worker.scale_word_timestamps([{"word": "a", "start": 1.0, "end": 2.0}], 0.0)


class TestParseAutoBuildTargetSecs(unittest.TestCase):
    def test_presets(self):
        for raw, want in (("30", 30.0), ("60", 60.0), ("90", 90.0), (30, 30.0), (60.0, 60.0)):
            self.assertEqual(ai_studio_worker.parse_auto_build_target_secs(raw), want)

    def test_custom_values_pass_through(self):
        self.assertEqual(ai_studio_worker.parse_auto_build_target_secs("45"), 45.0)
        self.assertEqual(ai_studio_worker.parse_auto_build_target_secs("123.5"), 123.5)

    def test_clamps_to_10_600(self):
        self.assertEqual(ai_studio_worker.parse_auto_build_target_secs("5"), 10.0)
        self.assertEqual(ai_studio_worker.parse_auto_build_target_secs("900"), 600.0)

    def test_garbage_falls_back_to_60(self):
        for raw in ("", "abc", None, "nan", "inf"):
            self.assertEqual(ai_studio_worker.parse_auto_build_target_secs(raw), 60.0)


def _read(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


class TestAutoBuildWiring(unittest.TestCase):
    def test_worker_mode_and_pipeline_exist(self):
        src = _read(os.path.join(WORKER_DIR, "ai_studio_worker.py"))
        for name in (
            "def select_segments_for_target",
            "def compute_auto_pace_factor",
            "def build_atempo_chain",
            "def scale_word_timestamps",
            "def apply_speed_pace",
            "def remux_with_external_audio",
            "def run_auto_build",
            "def parse_auto_build_target_secs",
            'if mode == "ai_auto_build":',
            "setpts=PTS/",
            "No speech detected in this video",
            "never loops footage to fill time",
        ):
            self.assertIn(name, src, name)

    def test_rust_task_and_target_parser_exist(self):
        rs = _read(os.path.join(WORKER_DIR, "ai_studio.rs"))
        for name in (
            "pub fn run_ai_auto_build_task",
            "pub fn parse_auto_build_target",
            '"ai_auto_build"',
            "autobuild",
        ):
            self.assertIn(name, rs, name)

    def test_convert_dispatch_special_case(self):
        rs = _read(os.path.join(WORKER_DIR, "convert_cmd.rs"))
        self.assertIn('if target.starts_with("ai_auto_build")', rs)
        self.assertIn("parse_auto_build_target(&target)", rs)
        self.assertIn("run_ai_auto_build_task(", rs)
        # Audio is the optional 2nd input; video is inputs[0].
        self.assertIn("let video = &in_paths[0];", rs)

    def test_wheel_and_trigger_wiring(self):
        js = _read(os.path.join(PROJECT_ROOT, "src", "radial.js"))
        self.assertIn("{ id: 'ai_auto_build', pro: true, soon: false, hidden: false }", js)
        self.assertIn("t('fmt_ai_auto_build')", js)
        self.assertIn("ai_auto_build: 'ai_highlight'", js)
        self.assertIn("Target length in seconds", js)
        self.assertIn("ai_auto_build:${secs}", js)
        self.assertIn("pick_file", js)

    def test_i18n_keys_exist(self):
        for lang in ("en", "vi"):
            data = _read(os.path.join(PROJECT_ROOT, "src", "i18n", f"{lang}.json"))
            self.assertIn("fmt_ai_auto_build", data)
            self.assertIn("op_ai_auto_build_desc", data)


if __name__ == "__main__":
    unittest.main()
