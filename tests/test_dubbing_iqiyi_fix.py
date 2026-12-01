#!/usr/bin/env python3
"""
Pizza Converter — iQIYI dubbing fix tests (01/12/2026, Ken order
"sua het ca 5 muc luon").

Covers the five fixes for the EP1 dub investigation
(REPORT-iqiyi-dub-sync-2026-11-30.md):
1. Translation routing: VinAI en2vi (ENGLISH->Vietnamese) must only ever
   see English source. Chinese dialogue fed to it came back as garbage
   ("ten khoi" in almost every line, "banh tau", "pickup", stray Han
   character) — ZH->VI now goes to Google Translate (sl=auto), and any
   VinAI result that still looks like garbage is re-translated.
2. Silence-split: Whisper segments are split at inter-word silences
   >0.8s and capped at ~8s per cue; 1-word "phantom" segments spanning
   music are dropped.
3. Slot-overflow guard: a cue starting >1.0s late, or still overflowing
   its window after the max time-fit, is trimmed to its window (or dropped
   when the window is <0.5s) instead of cascading the delay; ZH->VI gets
   a 1.6x time-fit ceiling because Vietnamese is much longer than the
   Chinese original.
4. Onset anchor: the first Whisper word timestamp is the anchor (the raw
   energy threshold misfires on music/Foley in film audio: jitter +/-1-3s
   per cue); Silero VAD only when a local model file exists, else the
   legacy energy detector.
5. Post-dub QC gate: the finished mix is sample-checked against the
   original dialogue (coverage + median |lag|); WARN when coverage < 0.70
   or median |lag| > 0.5s.

Hermetic by design: no network, no real TTS providers, no real ffmpeg run.
`soundfile` is NOT installed for the system python on the build machine, so
it is stubbed before importing tts_provider (tests never touch real audio).
The ai_studio.rs wiring checks read the embedded dub script as text.
"""

import os
import re
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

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

SR = 48000


def _words(text, start, step=0.5, gap_after=None):
    """Fake Whisper words for `text` (space- or char-separated)."""
    if any("\u4e00" <= ch <= "\u9fff" for ch in text):
        toks = list(text)
    else:
        toks = text.split()
    out = []
    t = start
    for i, tok in enumerate(toks):
        out.append({"word": tok, "start": t, "end": t + step * 0.8})
        t += step
        if gap_after is not None and i == gap_after:
            t += 1.5
    return out


class TestTranslationRouting(unittest.TestCase):
    """Item 1: VinAI only for English source; everything else -> Google."""

    def test_01_chinese_source_goes_to_google(self):
        self.assertEqual(
            tts_provider.choose_translation_engine("zh", "vi", ["大人别杀我"]),
            "google",
        )

    def test_02_english_source_keeps_vinai(self):
        self.assertEqual(
            tts_provider.choose_translation_engine("en", "vi", ["Hello world"]),
            "vinai",
        )

    def test_03_unknown_source_cjk_script_goes_to_google(self):
        self.assertEqual(
            tts_provider.choose_translation_engine(None, "vi", ["大人别杀我"]),
            "google",
        )

    def test_04_unknown_source_latin_script_keeps_vinai(self):
        self.assertEqual(
            tts_provider.choose_translation_engine(None, "vi", ["Hello world"]),
            "vinai",
        )

    def test_05_non_vietnamese_target_never_vinai(self):
        self.assertEqual(
            tts_provider.choose_translation_engine("en", "en", ["Hello"]),
            "google",
        )
        self.assertEqual(
            tts_provider.choose_translation_engine("zh", "en", ["大人"]),
            "google",
        )

    def test_06_other_cjk_source_goes_to_google(self):
        self.assertEqual(
            tts_provider.choose_translation_engine("ja", "vi", ["助けて"]),
            "google",
        )


class TestGarbageTranslation(unittest.TestCase):
    """Item 1: garbage detection — the EP1 signatures must trip it."""

    def test_01_repeated_junk_token(self):
        # "ten khoi" in almost every line of the EP1 dub.
        self.assertTrue(tts_provider.is_garbage_translation(
            "大人别杀我", "tên khởi tên khởi tên khởi tên khởi"))

    def test_02_stray_han_character_in_vietnamese(self):
        self.assertTrue(tts_provider.is_garbage_translation(
            "女郎叫没命了", "nữ lang gọi không còn mạng nữa 为"))

    def test_03_untranslated_passthrough(self):
        self.assertTrue(tts_provider.is_garbage_translation(
            "大人别杀我", "大人别杀我"))

    def test_04_runaway_length(self):
        self.assertTrue(tts_provider.is_garbage_translation(
            "大人", " ".join(["tên khởi"] * 12)))

    def test_05_healthy_chinese_to_vietnamese(self):
        self.assertFalse(tts_provider.is_garbage_translation(
            "大人别杀我", "Đại nhân, xin đừng giết tôi"))

    def test_06_healthy_english_to_vietnamese(self):
        self.assertFalse(tts_provider.is_garbage_translation(
            "Hello, how are you today?", "Xin chào, hôm nay bạn khỏe không?"))

    def test_07_empty_translation_is_garbage(self):
        self.assertTrue(tts_provider.is_garbage_translation("大人", ""))
        self.assertTrue(tts_provider.is_garbage_translation("大人", None))

    def test_08_batch_rule_repeated_junk_across_lines(self):
        srcs = ["大人别杀我", "女郎叫没命了", "快走", "不要", "停下", "快点"]
        trans = [
            "tên khởi đừng giết tôi",
            "tên khởi nữ lang gọi",
            "tên khởi mau đi đi",
            "tên khởi đừng mà",
            "tên khởi dừng lại",
            "tên khởi nhanh lên",
        ]
        bad = tts_provider.find_garbage_translation_indices(srcs, trans)
        self.assertEqual(bad, [0, 1, 2, 3, 4, 5])

    def test_09_batch_rule_legit_repeated_address_not_flagged(self):
        # Every source line contains the same word (大人) -> the repeated
        # "Đại nhân" is a real translation, not model garbage.
        srcs = ["大人别杀我", "大人快走", "大人饶命", "大人请看", "大人小心", "大人来了"]
        trans = [
            "Đại nhân đừng giết tôi",
            "Đại nhân mau đi đi",
            "Đại nhân tha mạng",
            "Đại nhân xin hãy xem",
            "Đại nhân cẩn thận",
            "Đại nhân đến rồi",
        ]
        bad = tts_provider.find_garbage_translation_indices(srcs, trans)
        self.assertEqual(bad, [])


class TestSplitLongDubSegments(unittest.TestCase):
    """Item 2: split on inter-word silence, cap cue length, drop phantoms."""

    def test_01_split_at_long_silence(self):
        words = _words("大人别杀我快走", 10.0, step=0.5, gap_after=4)
        seg = {"start": 10.0, "end": 14.9, "text": "大人别杀我快走",
               "gender": "female", "words": words}
        out = tts_provider.split_long_dub_segments([seg])
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["text"], "大人别杀我")
        self.assertEqual(out[1]["text"], "快走")
        self.assertAlmostEqual(out[0]["end"], 12.4, delta=0.01)
        self.assertAlmostEqual(out[1]["start"], 14.0, delta=0.01)

    def test_02_long_continuous_speech_capped_at_8s(self):
        words = _words(" ".join(["word"] * 24), 0.0, step=0.5)
        seg = {"start": 0.0, "end": 12.0, "text": " ".join(["word"] * 24),
               "gender": "male", "words": words}
        out = tts_provider.split_long_dub_segments([seg])
        self.assertGreater(len(out), 1)
        for piece in out:
            self.assertLessEqual(piece["end"] - piece["start"], 8.0 + 0.6)
        # No words lost.
        self.assertEqual(
            sum(len(p["words"]) for p in out), 24)

    def test_03_phantom_single_word_segment_dropped(self):
        words = [{"word": "销盛", "start": 100.0, "end": 100.4}]
        seg = {"start": 100.0, "end": 120.9, "text": "销盛",
               "gender": "female", "words": words}
        out = tts_provider.split_long_dub_segments([seg])
        self.assertEqual(out, [])

    def test_04_segment_without_words_passes_through(self):
        seg = {"start": 1.0, "end": 2.0, "text": "hello", "gender": "male"}
        out = tts_provider.split_long_dub_segments([seg])
        self.assertEqual(out, [seg])

    def test_05_short_segment_without_long_gap_unchanged(self):
        words = _words("大人别杀我", 5.0, step=0.4)
        seg = {"start": 5.0, "end": 7.0, "text": "大人别杀我",
               "gender": "female", "words": words}
        out = tts_provider.split_long_dub_segments([seg])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["text"], "大人别杀我")


class TestDetectDubOnset(unittest.TestCase):
    """Item 4: Whisper word timestamp is the anchor; energy is the fallback."""

    def _burst(self, dur, start=0.0, freq=440.0, amp=0.5, total=None):
        n = int((total if total is not None else dur) * SR)
        x = np.zeros(n, dtype=np.float32)
        s0 = int(start * SR)
        s1 = min(n, s0 + int(dur * SR))
        t = np.arange(s1 - s0, dtype=np.float32) / SR
        x[s0:s1] = (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
        return x

    def test_01_word_timestamp_beats_energy_burst(self):
        # Loud music/Foley burst at 1.0-1.2s, the spoken word starts 1.5s.
        mono = self._burst(0.2, start=1.0, total=3.0)
        mono += self._burst(0.8, start=1.5, total=3.0)
        onset = tts_provider.detect_dub_onset(
            mono, 1.0, 2.5, sr=SR, word_start=1.5)
        self.assertAlmostEqual(onset, 1.5, delta=0.01)

    def test_02_no_word_timestamp_falls_back_to_energy(self):
        mono = self._burst(1.2, start=1.35, total=3.0)
        onset = tts_provider.detect_dub_onset(mono, 1.0, 2.55, sr=SR)
        self.assertAlmostEqual(onset, 1.35, delta=0.05)

    def test_03_word_timestamp_never_before_start_minus_005(self):
        mono = np.zeros(int(3.0 * SR), dtype=np.float32)
        onset = tts_provider.detect_dub_onset(
            mono, 1.0, 2.5, sr=SR, word_start=0.5)
        self.assertAlmostEqual(onset, 0.95, delta=0.001)


class TestFitTempoZhVi(unittest.TestCase):
    """Item 3: ZH->VI time-fit ceiling is 1.6x; other pairs unchanged."""

    def test_01_zh_vi_ceiling_16(self):
        self.assertAlmostEqual(
            tts_provider._fit_tempo_for_slot(2.40, 1.00, 0.50, max_tempo=1.6),
            1.6, delta=0.001)

    def test_02_default_ceiling_unchanged(self):
        self.assertAlmostEqual(
            tts_provider._fit_tempo_for_slot(2.40, 1.00, 0.50), 1.28,
            delta=0.001)
        self.assertAlmostEqual(
            tts_provider._fit_tempo_for_slot(2.40, 1.00, 0.02), 1.36,
            delta=0.001)


class TestEvaluateDubSync(unittest.TestCase):
    """Item 5: QC scoring — coverage + median |lag|."""

    def _orig(self, starts):
        return [{"start": s, "end": s + 1.0, "text": f"line {i}"}
                for i, s in enumerate(starts)]

    def test_01_in_sync_is_ok(self):
        orig = self._orig([0.0, 10.0, 20.0, 30.0])
        dub = self._orig([0.1, 10.1, 20.1, 30.1])
        res = tts_provider.evaluate_dub_sync(orig, dub)
        self.assertEqual(res["status"], "OK")
        self.assertAlmostEqual(res["coverage"], 1.0)
        self.assertAlmostEqual(res["median_abs_lag"], 0.1, delta=0.01)

    def test_02_half_missing_is_warn(self):
        orig = self._orig([0.0, 10.0, 20.0, 30.0])
        dub = self._orig([0.1, 20.1])
        res = tts_provider.evaluate_dub_sync(orig, dub)
        self.assertEqual(res["status"], "WARN")
        self.assertAlmostEqual(res["coverage"], 0.5)

    def test_03_large_lag_is_warn(self):
        orig = self._orig([0.0, 10.0, 20.0, 30.0])
        dub = self._orig([1.0, 11.0, 21.0, 31.0])
        res = tts_provider.evaluate_dub_sync(orig, dub)
        self.assertEqual(res["status"], "WARN")
        self.assertAlmostEqual(res["median_abs_lag"], 1.0, delta=0.01)

    def test_04_no_original_segments_is_skip(self):
        res = tts_provider.evaluate_dub_sync([], [])
        self.assertEqual(res["status"], "SKIP")

    def test_05_windows_filter_checked_segments(self):
        orig = self._orig([5.0, 50.0, 500.0])
        dub = self._orig([5.1, 50.1, 501.0])
        res = tts_provider.evaluate_dub_sync(orig, dub, windows=[(0.0, 100.0)])
        self.assertEqual(res["checked"], 2)
        self.assertEqual(res["status"], "OK")


class TestSlotOverflowGuard(unittest.TestCase):
    """Item 3: end-to-end placement — overflow is trimmed, the cascade stops,
    and a cue with <0.5s window left is dropped (never silently)."""

    RAW_DURS = {0: 3.00, 1: 1.00, 2: 2.00}

    def _make_orig_stereo(self):
        total = 12.0
        mono = np.zeros(int(total * SR), dtype=np.float32)
        for s in (1.0, 2.5, 3.0):
            n0 = int(s * SR)
            n1 = min(len(mono), n0 + int(0.4 * SR))
            t = np.arange(n1 - n0, dtype=np.float32) / SR
            mono[n0:n1] += (0.5 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
        return np.stack([mono, mono], axis=1)

    def _run_mix(self, source_lang="zh"):
        orig_stereo = self._make_orig_stereo()
        fit_tempos = {}

        class FakeSF:
            def read(self, path, dtype="float32", always_2d=False):
                name = os.path.basename(path)
                if name == "orig_source_48k_stereo.wav":
                    return orig_stereo, SR
                m = re.match(r"cue_(?:raw|fit|refit)48k_(\d+)\.wav", name)
                if not m:
                    raise FileNotFoundError(path)
                idx = int(m.group(1))
                raw = self.RAW_DURS[idx]
                if "raw" in name:
                    dur = raw
                else:
                    tempo = fit_tempos.get(name, 1.0)
                    dur = raw / tempo
                n = int(dur * SR)
                x = np.zeros(n, dtype=np.float32)
                t = np.arange(n, dtype=np.float32) / SR
                x[:] = (0.5 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
                return x, SR

            def write(self, path, data, sr, subtype=None):
                return None

        FakeSF.RAW_DURS = self.RAW_DURS
        fake_sf = FakeSF()

        def fake_run(cmd, **kw):
            out = cmd[-1]
            if "-af" in cmd:
                filt = cmd[cmd.index("-af") + 1]
                mm = re.search(r"tempo=([0-9.]+)", filt)
                if mm:
                    fit_tempos[os.path.basename(out)] = float(mm.group(1))
            with open(out, "wb") as f:
                f.write(b"\x00" * 2048)
            return SimpleNamespace(returncode=0, stderr=b"")

        def fake_synth(text, voice_spec, lang_code, out_wav_48k, **kw):
            with open(out_wav_48k, "wb") as f:
                f.write(b"\x00" * 1024)
            return {"success": True, "engine": "fake"}

        # cue 0: 1.0-2.0, TTS 3.0s (garbage-long) -> trimmed to its window.
        # cue 1: 2.5-2.9, next cue at 3.0 -> window 0.44s -> dropped.
        # cue 2: 3.0-4.0, TTS 1.0s -> placed normally at 3.0.
        segs = [
            {"start": 1.00, "end": 2.00, "text": "cau dai tran slot"},
            {"start": 2.50, "end": 2.90, "text": "cau khong con cho"},
            {"start": 3.00, "end": 4.00, "text": "cau binh thuong"},
        ]
        with tempfile.TemporaryDirectory() as d:
            out_wav = os.path.join(d, "dub_out.wav")
            with mock.patch.object(tts_provider, "sf", fake_sf), mock.patch(
                "subprocess.run", side_effect=fake_run
            ), mock.patch.object(
                tts_provider, "find_system_ffmpeg", return_value="ffmpeg"
            ), mock.patch.object(
                tts_provider, "has_ffmpeg_filter", return_value=True
            ), mock.patch.object(
                tts_provider,
                "_separate_accompaniment_stem_48k",
                return_value=(np.zeros_like(orig_stereo), False),
            ), mock.patch.object(
                tts_provider, "synthesize_cue_or_text", side_effect=fake_synth
            ):
                result = tts_provider.render_studio_dubbing_mix(
                    "fake_input.mp4", segs, "vi", "male", out_wav, d,
                    ai_cfg={}, ffmpeg_bin="ffmpeg", source_lang=source_lang,
                )
        return result, fit_tempos

    def test_01_overflowing_cue_is_trimmed_and_flagged(self):
        result, fit_tempos = self._run_mix()
        self.assertTrue(result[0].get("dub_trimmed"))
        # Fitted at the ZH->VI 1.6x ceiling, then trimmed to the window
        # (orig_end 2.0 + 0.34 borrow - onset 1.0 = 1.34s).
        self.assertEqual(fit_tempos.get("cue_fit48k_0000.wav"), 1.6)
        self.assertAlmostEqual(
            result[0]["dub_end"] - result[0]["dub_start"], 1.34, delta=0.08)

    def test_02_cue_with_tiny_window_is_dropped(self):
        result, _ = self._run_mix()
        self.assertTrue(result[1].get("dub_dropped"))

    def test_03_next_cue_still_placed_on_time(self):
        # The cascade stops: cue 2 starts at its own onset, not pushed late.
        result, _ = self._run_mix()
        self.assertAlmostEqual(result[2]["dub_start"], 3.00, delta=0.05)
        self.assertFalse(result[2].get("dub_dropped"))
        self.assertFalse(result[2].get("dub_trimmed"))


class TestDubScriptWiring(unittest.TestCase):
    """The embedded dub script in ai_studio.rs must actually wire the fixes."""

    @classmethod
    def setUpClass(cls):
        with open(AI_STUDIO_RS, "r", encoding="utf-8") as f:
            cls.src = f.read()

    def test_01_dub_flow_splits_segments_before_merging(self):
        self.assertIn("tts_provider.split_long_dub_segments(segs)", self.src)

    def test_02_translation_routed_by_detected_language(self):
        self.assertIn(
            "translate_batch_offline([s[\"text\"] for s in segs], lang_code, source_lang=detected_lang)",
            self.src)

    def test_03_render_receives_source_language(self):
        self.assertIn("source_lang=detected_lang", self.src)

    def test_04_qc_gate_runs_after_the_mix(self):
        self.assertIn(
            "check_dub_sync_qc(model, mixed_wav, segs, audio_dur, ffmpeg_bin)",
            self.src)

    def test_05_vinai_routed_through_engine_choice(self):
        # The dub translate_batch_offline must ask choose_translation_engine
        # — no unconditional VinAI-first for a Vietnamese target.
        self.assertIn(
            "tts_provider.choose_translation_engine(source_lang, tl, texts)",
            self.src)
        self.assertIn(
            "tts_provider.find_garbage_translation_indices(texts, vinai_out, tl)",
            self.src)

    def test_06_cjk_guard_in_subtitle_and_caption_copies(self):
        # The two non-dub translate_batch_offline copies must skip VinAI
        # when the batch contains CJK text.
        self.assertGreaterEqual(
            self.src.count("CJK batches go straight to the Google path below"),
            2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
