#!/usr/bin/env python3
"""
Pizza Converter — Cloud-Only Dubbing tests (29/11/2026, Ken order).

Covers the Cloud-Only Dubbing toggle: when ON, translation + voice must come
from cloud AI only. If cloud fails or no key is configured, the job aborts
with a clear error — never silently falls back to local VieNeu / Edge-TTS /
offline translation. When OFF, the classic fallback chain is unchanged.

Hermetic by design: no network, no real TTS providers, no real ffmpeg run.
`soundfile` is NOT installed for the system python on the build machine, so it
is stubbed before importing tts_provider (tests never touch real audio).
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

if "soundfile" not in sys.modules:
    _fake_sf = mock.MagicMock()
    _fake_sf.info.return_value = SimpleNamespace(duration=1.0)
    sys.modules["soundfile"] = _fake_sf

if SRC_TAURI not in sys.path:
    sys.path.insert(0, SRC_TAURI)

import tts_provider  # noqa: E402


class TestCloudOnlyDubbing(unittest.TestCase):
    """Cloud-Only Dubbing gate in tts_provider.synthesize_cue_or_text."""

    def _cfg(self, **over):
        cfg = {
            "cloud_only_dubbing": True,
            "provider": "",
            "api_key": "",
            "elevenlabs_key": "",
            "openai_key": "",
            "gemini_key": "",
        }
        cfg.update(over)
        return cfg

    def _fake_ffmpeg_run(self, cmd, **kw):
        """Pretend ffmpeg post-processing succeeded and wrote the output file."""
        out = cmd[-1]
        with open(out, "wb") as f:
            f.write(b"\x00" * 48000)
        return SimpleNamespace(returncode=0, stderr=b"")

    def test_01_no_key_aborts_without_audio(self):
        """Cloud-only + no cloud keys -> RuntimeError naming the missing key, no output file."""
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "out.wav")
            with self.assertRaises(RuntimeError) as cm:
                tts_provider.synthesize_cue_or_text(
                    "Hello world", "male", "en", out, ai_cfg=self._cfg()
                )
            msg = str(cm.exception).lower()
            self.assertIn("cloud-only", msg)
            self.assertIn("key", msg)
            self.assertFalse(os.path.isfile(out), "aborted job must not produce audio")

    def test_02_cloud_failure_aborts_without_local_fallback(self):
        """Mocked ElevenLabs failure -> abort; VieNeu and Edge-TTS must never be called."""
        cfg = self._cfg(elevenlabs_key="fake-key-for-test")
        with mock.patch.object(
            tts_provider, "_try_elevenlabs_tts", return_value=None
        ) as m_el, mock.patch.object(
            tts_provider,
            "get_vieneu_engine",
            side_effect=AssertionError("VieNeu must not be called in cloud-only mode"),
        ), mock.patch.object(
            tts_provider,
            "_run_coro_sync",
            side_effect=AssertionError("Edge-TTS must not be called in cloud-only mode"),
        ):
            with tempfile.TemporaryDirectory() as d:
                out = os.path.join(d, "out.wav")
                with self.assertRaises(RuntimeError) as cm:
                    tts_provider.synthesize_cue_or_text(
                        "Hello world", "elevenlabs:voice123", "en", out, ai_cfg=cfg
                    )
                self.assertIn("cloud", str(cm.exception).lower())
                m_el.assert_called()
                self.assertFalse(os.path.isfile(out))

    def test_03_mocked_cloud_success_uses_cloud(self):
        """Mocked ElevenLabs success -> job completes with the cloud engine."""
        cfg = self._cfg(elevenlabs_key="fake-key-for-test")

        def fake_eleven(text, resolved, key, tmp_prefix, stability=80,
                        prev_text="", next_text="", explicit_voice_id=None):
            p = tmp_prefix + ".11labs.mp3"
            with open(p, "wb") as f:
                f.write(b"\x00" * 1024)
            return p

        with mock.patch.object(
            tts_provider, "_try_elevenlabs_tts", side_effect=fake_eleven
        ), mock.patch("subprocess.run", side_effect=self._fake_ffmpeg_run):
            with tempfile.TemporaryDirectory() as d:
                out = os.path.join(d, "out.wav")
                res = tts_provider.synthesize_cue_or_text(
                    "Hello world", "elevenlabs:voice123", "en", out, ai_cfg=cfg
                )
                self.assertTrue(res["success"])
                self.assertEqual(res["engine"], "elevenlabs")
                self.assertTrue(os.path.isfile(out))

    def test_04_flag_off_keeps_local_fallback(self):
        """Flag OFF + no keys -> classic fallback chain still runs (Edge-TTS path)."""
        cfg = {
            "provider": "",
            "api_key": "",
            "elevenlabs_key": "",
            "openai_key": "",
            "gemini_key": "",
        }
        calls = {}

        def fake_coro(coro, *a, **k):
            calls["edge_tts"] = True
            try:
                coro.close()
            except Exception:
                pass

        with mock.patch.object(
            tts_provider, "_run_coro_sync", side_effect=fake_coro
        ), mock.patch("subprocess.run", side_effect=self._fake_ffmpeg_run):
            with tempfile.TemporaryDirectory() as d:
                out = os.path.join(d, "out.wav")
                res = tts_provider.synthesize_cue_or_text(
                    "Hello world", "male", "en", out, ai_cfg=cfg
                )
                self.assertTrue(res["success"])
                self.assertTrue(
                    calls.get("edge_tts"),
                    "Edge-TTS fallback must still run when cloud-only is OFF",
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
