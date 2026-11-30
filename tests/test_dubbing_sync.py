#!/usr/bin/env python3
"""
Pizza Converter — Dubbing sync tests (30/11/2026, Ken order).

Covers the dubbing lip-sync fix for `render_studio_dubbing_mix`:
- (a) each cue is anchored to the DETECTED original speech onset, not the
  subtitle start (subtitles lead the mouth by ~0.3s — measured median -0.34s
  on the Beats Studio Pro review, 30/11/2026);
- (b) time-fit is TWO-WAY: a too-short TTS cue is slowed down (floor 0.85x)
  to fill its slot instead of ending early, a too-long cue is still sped up
  (caps 1.28x / 1.36x as before);
- (c) the placement loop never double-fits a cue that was already fitted
  with the same tempo.

Hermetic by design: no network, no real TTS providers, no real ffmpeg run.
`soundfile` is NOT installed for the system python on the build machine, so it
is stubbed before importing tts_provider; the mix test replaces it with a fake
that returns synthetic numpy audio. `subprocess.run` (ffmpeg) is faked too.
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

if "soundfile" not in sys.modules:
    _fake_sf = mock.MagicMock()
    _fake_sf.info.return_value = SimpleNamespace(duration=1.0)
    sys.modules["soundfile"] = _fake_sf

if SRC_TAURI not in sys.path:
    sys.path.insert(0, SRC_TAURI)

import tts_provider  # noqa: E402

SR = 48000


def _burst(dur, start=0.0, freq=440.0, amp=0.5, total=None):
    """Mono 48kHz sine burst of `dur` seconds starting at `start` in a `total`-long buffer."""
    n = int((total if total is not None else dur) * SR)
    x = np.zeros(n, dtype=np.float32)
    s0 = int(start * SR)
    s1 = min(n, s0 + int(dur * SR))
    t = np.arange(s1 - s0, dtype=np.float32) / SR
    x[s0:s1] = (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    return x


class TestDetectOrigOnset(unittest.TestCase):
    """_detect_orig_onset_48k finds the true speech onset inside a cue window."""

    def test_01_onset_after_subtitle_start(self):
        """Speech starts 0.35s after the subtitle start -> onset is the speech start."""
        mono = _burst(1.2, start=1.35, total=3.0)
        onset = tts_provider._detect_orig_onset_48k(mono, 1.0, 2.55, sr=SR)
        self.assertAlmostEqual(onset, 1.35, delta=0.05)

    def test_02_onset_before_subtitle_start_clamped(self):
        """Speech already running before the subtitle start -> never earlier than start-0.05."""
        mono = _burst(2.0, start=0.8, total=3.0)
        onset = tts_provider._detect_orig_onset_48k(mono, 1.0, 2.8, sr=SR)
        self.assertGreaterEqual(onset, 0.95)
        self.assertLessEqual(onset, 1.0)

    def test_03_silence_falls_back_to_subtitle_start(self):
        """No speech in the window -> fallback is the subtitle start."""
        mono = np.zeros(int(3.0 * SR), dtype=np.float32)
        onset = tts_provider._detect_orig_onset_48k(mono, 1.0, 2.5, sr=SR)
        self.assertAlmostEqual(onset, 1.0, delta=0.001)

    def test_04_onset_at_subtitle_start(self):
        """Speech starts exactly at the subtitle start -> onset is the subtitle start."""
        mono = _burst(1.5, start=1.0, total=3.0)
        onset = tts_provider._detect_orig_onset_48k(mono, 1.0, 2.5, sr=SR)
        self.assertAlmostEqual(onset, 1.0, delta=0.05)


class TestFitTempoForSlot(unittest.TestCase):
    """_fit_tempo_for_slot decides the two-way time-fit tempo."""

    def test_01_short_cue_slowed_to_floor(self):
        """TTS much shorter than slot -> slow down, capped at 0.85x."""
        self.assertAlmostEqual(
            tts_provider._fit_tempo_for_slot(0.70, 1.34, 0.70), 0.85, delta=0.001
        )

    def test_02_short_cue_slowed_mildly(self):
        """TTS slightly shorter than slot -> mild slow-down."""
        self.assertAlmostEqual(
            tts_provider._fit_tempo_for_slot(0.95, 1.00, 0.50), 0.95, delta=0.001
        )

    def test_03_long_cue_sped_up(self):
        """TTS longer than slot -> speed up (pre-existing behaviour)."""
        self.assertAlmostEqual(
            tts_provider._fit_tempo_for_slot(1.20, 1.00, 0.50), 1.20, delta=0.001
        )

    def test_04_long_cue_capped(self):
        """TTS far longer than slot -> capped at 1.28x (1.36x when gap < 0.08s)."""
        self.assertAlmostEqual(
            tts_provider._fit_tempo_for_slot(1.60, 1.00, 0.50), 1.28, delta=0.001
        )
        self.assertAlmostEqual(
            tts_provider._fit_tempo_for_slot(1.60, 1.00, 0.02), 1.36, delta=0.001
        )

    def test_05_close_enough_needs_no_fit(self):
        """TTS within ~3% of the slot -> no fit (avoids pointless re-encoding)."""
        self.assertIsNone(tts_provider._fit_tempo_for_slot(0.99, 1.00, 0.50))
        self.assertIsNone(tts_provider._fit_tempo_for_slot(1.01, 1.00, 0.50))


class TestRenderStudioDubbingMixSync(unittest.TestCase):
    """End-to-end placement: onset anchoring + two-way fit + no double-fit.

    Synthetic 6s stereo source, two cues:
    - cue 0: subtitle 1.00-2.30, real speech 1.30-2.30, raw TTS 0.70s
      (short -> slowed to 0.85x, placed at the 1.30 onset, NOT at 1.00);
    - cue 1: subtitle 3.00-4.10, real speech 3.10-4.10, raw TTS 1.50s
      (long -> sped up ~1.12x, placed at the 3.10 onset).
    """

    RAW_DURS = {0: 0.70, 1: 1.50}

    def _make_orig_stereo(self):
        total = 6.0
        mono = np.zeros(int(total * SR), dtype=np.float32)
        mono += _burst(1.0, start=1.30, total=total)  # cue 0 speech 1.30-2.30
        mono += _burst(1.0, start=3.10, total=total)  # cue 1 speech 3.10-4.10
        return np.stack([mono, mono], axis=1)

    def _run_mix(self):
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
                # No trailing silence: trim_pcm_silence_48k must preserve `dur`.
                return _burst(dur, total=dur), SR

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

        segs = [
            {"start": 1.00, "end": 2.30, "text": "cau mot ngan"},
            {"start": 3.00, "end": 4.10, "text": "cau hai dai hon nhieu"},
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
                    ai_cfg={}, ffmpeg_bin="ffmpeg",
                )
        return result, fit_tempos

    def test_01_short_cue_anchored_to_onset_and_slowed(self):
        """Short cue: dub starts at the detected onset (1.30), slowed to 0.85x."""
        result, fit_tempos = self._run_mix()
        self.assertAlmostEqual(result[0]["dub_start"], 1.30, delta=0.05)
        self.assertEqual(fit_tempos.get("cue_fit48k_0000.wav"), 0.85)
        # 0.70s slowed at 0.85x -> ~0.82s long, ending well before the next cue
        self.assertAlmostEqual(
            result[0]["dub_end"], result[0]["dub_start"] + 0.70 / 0.85, delta=0.08
        )
        # No second (refit) pass for the same cue: already fitted with that tempo
        self.assertNotIn("cue_refit48k_0000.wav", fit_tempos)

    def test_02_long_cue_anchored_to_onset_and_sped_up(self):
        """Long cue: dub starts at the detected onset (3.10), sped up ~1.12x."""
        result, fit_tempos = self._run_mix()
        self.assertAlmostEqual(result[1]["dub_start"], 3.10, delta=0.05)
        tempo = fit_tempos.get("cue_fit48k_0001.wav")
        self.assertIsNotNone(tempo)
        self.assertAlmostEqual(tempo, 1.50 / 1.34, delta=0.05)
        self.assertNotIn("cue_refit48k_0001.wav", fit_tempos)


if __name__ == "__main__":
    unittest.main(verbosity=2)
