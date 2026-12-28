# -*- coding: utf-8 -*-
"""
Pizza Converter — Unified Studio TTS, Neural Voice Cloning & 48kHz Stereo Dubbing Engine
(`src-tauri/src/tts_provider.py`)

Provides:
1. Frozen Cross-Module API:
   - `synthesize_cue_or_text(text, voice_spec, lang_code, out_wav_48k, speed=1.0, pitch_st=0.0, ai_cfg=None, ffmpeg_bin="ffmpeg", ...)`
   - `render_studio_dubbing_mix(in_video_or_wav, segs, lang_code, dub_voice, out_wav_48k, tmp_dir, ai_cfg=None, ffmpeg_bin="ffmpeg", progress_cb=None)`
   - `synthesize_document_audiobook(text, voice_spec, lang_code, output_path, speed=1.0, ai_cfg=None, ffmpeg_bin="ffmpeg", progress_cb=None)`
2. Tiered Synthesis Routing:
   - Tier 1: Cloud TTS & Instant Multilingual Voice Cloning (ElevenLabs `eleven_multilingual_v2` + `/v1/voices/add`, OpenAI `gpt-4o-mini-tts` WAV, Gemini 2.5 Flash Native Audio)
   - Tier 2: Local 48kHz Zero-Shot Neural TTS (`VieNeu-TTS v3 Turbo` with pre-cached `.npz` speaker embeddings + reference codes, strictly guarded to Vietnamese phonemizer)
   - Tier 3: Resilient Multilingual Edge-TTS Neural Fallback with formant-safe pitch/timbre sculpting
3. Studio 48kHz Stereo Dubbing DSP:
   - Vocal / Accompaniment Stem Separation (UVR MDX-Net ONNX / Demucs when installed, plus zero-download Mid/Side Speech-Formant Vocal Suppressor preserving stereo BGM bass, air & Foley)
   - Elastic lip-sync gap borrowing + `rubberband` formant-preserving time-fit (`<= 1.28x`, automatic `atempo` fallback on LGPL FFmpeg sidecars, ZERO mid-word truncation)
   - Smooth 120ms/420ms raised-cosine stereo envelope ducking + EBU R128 (`-16 LUFS / -1.5 dBTP`) broadcast mastering
"""

from __future__ import annotations

import os
import re
import io
import sys
import json
import math
import time
import uuid
import wave
import shutil
import base64
import select
import tempfile
import threading
import functools
import subprocess
import asyncio
import urllib.request
import urllib.error
from typing import Any, Callable, Dict, List, Optional, Tuple

# Ensure UTF-8 stdio on Windows regardless of parent console codepage (cp1252 immunity)
for _stream_name in ("stdout", "stderr"):
    _stream = getattr(sys, _stream_name, None)
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception as _err:
            sys.stderr.write(f"[WARN] tts_provider.py:L50: {_err}\n")

CREATE_NO_WINDOW = (0x08000000 | 0x00004000) if os.name == "nt" else 0

import numpy as np
import soundfile as sf


# ---------------------------------------------------------------------------
# PyAV 19+ Compatibility Shim (Prevents faster-whisper `metadata_errors` crash)
# ---------------------------------------------------------------------------

def patch_pyav19_compat() -> None:
    """Monkey-patch `av.open` if PyAV >= 19 removed `metadata_errors` kwarg."""
    try:
        import inspect
        import av
        sig = inspect.signature(av.open)
        if "metadata_errors" not in sig.parameters:
            _orig_av_open = av.open

            @functools.wraps(_orig_av_open)
            def _compat_av_open(*args, **kwargs):
                kwargs.pop("metadata_errors", None)
                return _orig_av_open(*args, **kwargs)

            av.open = _compat_av_open
    except Exception as _err:
        sys.stderr.write(f"[WARN] tts_provider.py:L78: {_err}\n")


patch_pyav19_compat()


# ---------------------------------------------------------------------------
# Stdin Cloud AI Payload Reader (Zero CLI argv secret exposure)
# ---------------------------------------------------------------------------

_CACHED_STDIN_PAYLOAD: Optional[Dict[str, Any]] = None

# Last cloud TTS provider error, for Cloud-Only Dubbing diagnostics (29/11/2026).
# Diagnostic detail only — never used for control flow. Reset at the start of
# every synthesize_cue_or_text call (note: dubbing synthesizes cues on several
# threads, so a concurrent cue may overwrite it; the message stays truthful
# because all cues of one job share the same keys/providers).
_LAST_CLOUD_TTS_ERROR: Optional[str] = None


def read_stdin_ai_payload() -> Dict[str, Any]:
    """Non-blockingly read optional JSON payload piped from Rust via ChildStdin."""
    global _CACHED_STDIN_PAYLOAD
    if _CACHED_STDIN_PAYLOAD is not None:
        return _CACHED_STDIN_PAYLOAD

    _CACHED_STDIN_PAYLOAD = {}
    try:
        if sys.stdin is None or sys.stdin.closed or sys.stdin.isatty():
            return _CACHED_STDIN_PAYLOAD
        if os.name == "nt":
            import msvcrt
            try:
                fh = msvcrt.get_osfhandle(sys.stdin.fileno())
                import ctypes
                from ctypes import wintypes
                avail = wintypes.DWORD(0)
                ok = ctypes.windll.kernel32.PeekNamedPipe(
                    wintypes.HANDLE(fh), None, 0, None, ctypes.byref(avail), None
                )
                if not ok or avail.value == 0:
                    return _CACHED_STDIN_PAYLOAD
            except Exception:
                return _CACHED_STDIN_PAYLOAD
        else:
            rlist, _, _ = select.select([sys.stdin], [], [], 0.0)
            if not rlist:
                return _CACHED_STDIN_PAYLOAD

        raw = sys.stdin.read()
        if raw and raw.strip():
            parsed = json.loads(raw.strip())
            if isinstance(parsed, dict):
                _CACHED_STDIN_PAYLOAD = parsed
    except Exception as _err:
        sys.stderr.write(f"[WARN] tts_provider.py:L133: {_err}\n")
    return _CACHED_STDIN_PAYLOAD


# ---------------------------------------------------------------------------
# FFmpeg Discovery & Filter Capability Probing (GPL vs LGPL Safe)
# ---------------------------------------------------------------------------

def find_system_ffmpeg(custom_path: Optional[str] = None) -> str:
    """Locate FFmpeg binary across custom path, env var, sidecar, WinGet/Homebrew, or PATH."""
    if custom_path and os.path.isfile(custom_path):
        return custom_path
    env_ff = os.environ.get("PIE_FFMPEG", "")
    if env_ff and os.path.isfile(env_ff):
        return env_ff
    which_ff = shutil.which("ffmpeg")
    if which_ff:
        return which_ff
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            os.path.join(local_app, "Pizza Converter", "ffmpeg.exe"),
            os.path.join(local_app, "ffmpeg-shared", "ffmpeg-8.1-full_build-shared", "bin", "ffmpeg.exe"),
        ]
        for c in candidates:
            if os.path.isfile(c):
                return c
    else:
        for c in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
            if os.path.isfile(c):
                return c
    return "ffmpeg"


@functools.lru_cache(maxsize=8)
def probe_ffmpeg_filters(ffmpeg_bin: str) -> frozenset:
    """Probe `ffmpeg -filters` once per binary path and cache supported audio filter names."""
    resolved = find_system_ffmpeg(ffmpeg_bin)
    found = set()
    try:
        proc = subprocess.run(
            [resolved, "-hide_banner", "-filters"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=CREATE_NO_WINDOW,
            timeout=8,
            check=False,
        )
        out = (proc.stdout or b"").decode("utf-8", errors="ignore")
        for line in out.splitlines():
            parts = line.strip().split()
            # Filter table rows look like: " ... rubberband        A->A       ..."
            if len(parts) >= 3 and ("A->A" in parts[2] or "->A" in parts[2] or (len(parts) >= 2 and parts[1].isidentifier())):
                for token in parts[1:3]:
                    if re.match(r"^[a-z0-9_]+$", token):
                        found.add(token)
                        break
    except Exception as _err:
        sys.stderr.write(f"[WARN] tts_provider.py:L191: {_err}\n")
    return frozenset(found)


def has_ffmpeg_filter(ffmpeg_bin: str, filter_name: str) -> bool:
    return filter_name in probe_ffmpeg_filters(ffmpeg_bin)


def _build_atempo_chain(tempo: float) -> List[str]:
    """Decompose tempo ratio into valid FFmpeg `atempo` stages (0.5..=2.0 each)."""
    t = max(0.25, min(4.0, float(tempo)))
    stages: List[str] = []
    while t > 2.0:
        stages.append("atempo=2.0")
        t /= 2.0
    while t < 0.5:
        stages.append("atempo=0.5")
        t /= 0.5
    if abs(t - 1.0) > 0.005 or not stages:
        stages.append(f"atempo={t:.4f}")
    return stages


def build_tempo_pitch_filters(
    ffmpeg_bin: str,
    tempo: float = 1.0,
    pitch_st: float = 0.0,
    sample_rate: int = 48000,
) -> List[str]:
    """
    Build studio-quality tempo & pitch filter chain.
    Uses `rubberband` with formant preservation when available; falls back cleanly to
    `atempo` / `asetrate+aresample+atempo` on LGPL FFmpeg builds without `librubberband`.
    """
    need_tempo = abs(float(tempo) - 1.0) > 0.012
    need_pitch = abs(float(pitch_st)) >= 0.15
    if not need_tempo and not need_pitch:
        return []

    if has_ffmpeg_filter(ffmpeg_bin, "rubberband"):
        rb_args = []
        if need_tempo:
            rb_args.append(f"tempo={max(0.4, min(2.5, float(tempo))):.4f}")
        if need_pitch:
            pitch_ratio = 2.0 ** (float(pitch_st) / 12.0)
            rb_args.append(f"pitch={pitch_ratio:.4f}")
        rb_args.append("formant=preserved")
        rb_args.append("pitchq=quality")
        return ["rubberband=" + ":".join(rb_args)]

    # LGPL fallback without librubberband
    chain: List[str] = []
    eff_tempo = float(tempo)
    if need_pitch:
        pitch_ratio = 2.0 ** (float(pitch_st) / 12.0)
        chain.append(f"asetrate={int(round(sample_rate * pitch_ratio))}")
        chain.append(f"aresample={int(sample_rate)}")
        eff_tempo = eff_tempo / pitch_ratio
    if abs(eff_tempo - 1.0) > 0.012:
        chain.extend(_build_atempo_chain(eff_tempo))
    return chain


# ---------------------------------------------------------------------------
# Language Detection & Curated Voice Catalog
# ---------------------------------------------------------------------------

def detect_text_language(text: str) -> str:
    """Detect primary language ISO-639-1 code from text characters."""
    if not text:
        return "en"
    vi_chars = set(
        "àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ"
        "ÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴÈÉẸẺẼÊỀẾỆỂỄÌÍỊỈĨÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠÙÚỤỦŨƯỪỨỰỬỮỲÝỴỶỸĐ"
    )
    if any(c in vi_chars for c in text):
        return "vi"
    if any("\u3040" <= c <= "\u30ff" for c in text):
        return "ja"
    if any("\uac00" <= c <= "\ud7af" for c in text):
        return "ko"
    if any("\u4e00" <= c <= "\u9fff" for c in text):
        return "zh"
    if any("\u0400" <= c <= "\u04ff" for c in text):
        return "ru"
    if any("\u0e00" <= c <= "\u0e7f" for c in text):
        return "th"
    if any("\u0600" <= c <= "\u06ff" for c in text):
        return "ar"
    if any("\u0900" <= c <= "\u097f" for c in text):
        return "hi"
    return "en"


LANG_DEFAULT_EDGE_VOICES: Dict[str, Dict[str, str]] = {
    "vi": {"male": "vi-VN-NamMinhNeural", "female": "vi-VN-HoaiMyNeural"},
    "en": {"male": "en-US-AndrewMultilingualNeural", "female": "en-US-AvaMultilingualNeural"},
    "ja": {"male": "ja-JP-KeitaNeural", "female": "ja-JP-NanamiNeural"},
    "ko": {"male": "ko-KR-InJoonNeural", "female": "ko-KR-SunHiNeural"},
    "zh": {"male": "zh-CN-YunxiNeural", "female": "zh-CN-XiaoxiaoNeural"},
    "es": {"male": "es-ES-AlvaroNeural", "female": "es-ES-ElviraNeural"},
    "fr": {"male": "fr-FR-HenriNeural", "female": "fr-FR-DeniseNeural"},
    "de": {"male": "de-DE-ConradNeural", "female": "de-DE-KatjaNeural"},
    "it": {"male": "it-IT-DiegoNeural", "female": "it-IT-ElsaNeural"},
    "pt": {"male": "pt-BR-AntonioNeural", "female": "pt-BR-FranciscaNeural"},
    "ru": {"male": "ru-RU-DmitryNeural", "female": "ru-RU-SvetlanaNeural"},
    "th": {"male": "th-TH-NiwatNeural", "female": "th-TH-PremwadeeNeural"},
    "id": {"male": "id-ID-ArdiNeural", "female": "id-ID-GadisNeural"},
    "hi": {"male": "hi-IN-MadhurNeural", "female": "hi-IN-SwaraNeural"},
    "ar": {"male": "ar-SA-HamedNeural", "female": "ar-SA-ZariyahNeural"},
    "nl": {"male": "nl-NL-MaartenNeural", "female": "nl-NL-ColetteNeural"},
    "pl": {"male": "pl-PL-MarekNeural", "female": "pl-PL-ZofiaNeural"},
    "tr": {"male": "tr-TR-AhmetNeural", "female": "tr-TR-EmelNeural"},
}

# Mapping of all 25 Vietnamese Curated Persona IDs & Display Aliases -> VieNeu v3 Turbo (48kHz) preset names
VIENEU_PERSONA_MAP: Dict[str, Dict[str, Any]] = {
    "vi_hai_dang": {"vieneu": "Hải Đăng", "edge": "vi-VN-NamMinhNeural", "gender": "male"},
    "vi_thien_minh": {"vieneu": "Thiện Minh", "edge": "vi-VN-NamMinhNeural", "gender": "male"},
    "vi_adam_bua": {"vieneu": "Adam bựa", "edge": "vi-VN-NamMinhNeural", "gender": "male"},
    "vi_thien_tam_duc": {"vieneu": "Thiền Tâm Đức", "edge": "vi-VN-NamMinhNeural", "gender": "male"},
    "vi_thai_son": {"vieneu": "Thái Sơn", "edge": "vi-VN-NamMinhNeural", "gender": "male"},
    "vi_duc_tri": {"vieneu": "Đức Trí", "edge": "vi-VN-NamMinhNeural", "gender": "male"},
    "vi_adam": {"vieneu": "Adam", "edge": "vi-VN-NamMinhNeural", "gender": "male"},
    "vi_quoc_tuan": {"vieneu": "Quốc Tuấn", "edge": "vi-VN-NamMinhNeural", "gender": "male"},
    "vi_minh_duc": {"vieneu": "Minh Đức", "edge": "vi-VN-NamMinhNeural", "gender": "male"},
    "vi_xuan_vinh": {"vieneu": "Xuân Vĩnh", "edge": "vi-VN-NamMinhNeural", "gender": "male"},
    "vi_pham_tuyen": {"vieneu": "Phạm Tuyên", "edge": "vi-VN-NamMinhNeural", "gender": "male"},
    "vi_thanh_binh": {"vieneu": "Thanh Bình", "edge": "vi-VN-NamMinhNeural", "gender": "male"},
    "vi_minh_triet": {"vieneu": "Minh Triết", "edge": "vi-VN-NamMinhNeural", "gender": "male"},
    "vi_quang_son": {"vieneu": "Quang Sơn", "edge": "vi-VN-NamMinhNeural", "gender": "male"},
    "vi_truc_ly": {"vieneu": "Trúc Ly", "edge": "vi-VN-HoaiMyNeural", "gender": "female"},
    "vi_ngoc_huyen": {"vieneu": "Ngọc Huyền", "edge": "vi-VN-HoaiMyNeural", "gender": "female"},
    "vi_mai_anh": {"vieneu": "Mai Anh", "edge": "vi-VN-HoaiMyNeural", "gender": "female"},
    "vi_ngoc_linh": {"vieneu": "Ngọc Linh", "edge": "vi-VN-HoaiMyNeural", "gender": "female"},
    "vi_doan_trang": {"vieneu": "Đoan Trang", "edge": "vi-VN-HoaiMyNeural", "gender": "female"},
    "vi_quynh_anh": {"vieneu": "Quỳnh Anh", "edge": "vi-VN-HoaiMyNeural", "gender": "female"},
    "vi_thuc_doan": {"vieneu": "Thục Đoan", "edge": "vi-VN-HoaiMyNeural", "gender": "female"},
    "vi_my_duyen": {"vieneu": "Mỹ Duyên", "edge": "vi-VN-HoaiMyNeural", "gender": "female"},
    "vi_kim_thanh": {"vieneu": "Kim Thanh", "edge": "vi-VN-HoaiMyNeural", "gender": "female"},
    "vi_thuy_dung": {"vieneu": "Thùy Dung", "edge": "vi-VN-HoaiMyNeural", "gender": "female"},
    "vi_ngoc_tran": {"vieneu": "Ngọc Trân", "edge": "vi-VN-HoaiMyNeural", "gender": "female"},
}

VIENEU_NAME_LOOKUP: Dict[str, str] = {
    "hải đăng": "Hải Đăng", "hai dang": "Hải Đăng",
    "thiện minh": "Thiện Minh", "thien minh": "Thiện Minh",
    "adam bựa": "Adam bựa", "adam bua": "Adam bựa",
    "thiền tâm đức": "Thiền Tâm Đức", "thien tam duc": "Thiền Tâm Đức",
    "đức trí": "Đức Trí", "duc tri": "Đức Trí",
    "adam": "Adam",
    "quốc tuấn": "Quốc Tuấn", "quoc tuan": "Quốc Tuấn",
    "ngọc huyền": "Ngọc Huyền", "ngoc huyen": "Ngọc Huyền",
    "mai anh": "Mai Anh", "mai anh": "Mai Anh",
    "ngọc linh": "Ngọc Linh", "ngoc linh": "Ngọc Linh",
    "quỳnh anh": "Quỳnh Anh", "quynh anh": "Quỳnh Anh",
    "mỹ duyên": "Mỹ Duyên", "my duyen": "Mỹ Duyên",
    "kim thanh": "Kim Thanh", "kim thanh": "Kim Thanh",
    "thái sơn": "Thái Sơn", "thai son": "Thái Sơn", "sơn": "Quang Sơn",
    "minh đức": "Minh Đức", "minh duc": "Minh Đức", "đức": "Minh Đức",
    "trúc ly": "Trúc Ly", "truc ly": "Trúc Ly", "ly": "Trúc Ly",
    "xuân vĩnh": "Xuân Vĩnh", "xuan vinh": "Xuân Vĩnh", "vĩnh": "Xuân Vĩnh",
    "thục đoan": "Thục Đoan", "thuc doan": "Thục Đoan", "đoan": "Thục Đoan",
    "phạm tuyên": "Phạm Tuyên", "pham tuyen": "Phạm Tuyên", "tuyên": "Phạm Tuyên",
    "thanh bình": "Thanh Bình", "thanh binh": "Thanh Bình", "bình": "Thanh Bình",
    "đoan trang": "Đoan Trang", "doan trang": "Đoan Trang", "trang": "Đoan Trang",
    "minh triết": "Minh Triết", "minh triet": "Minh Triết", "triết": "Minh Triết",
    "thùy dung": "Thùy Dung", "thuy dung": "Thùy Dung", "dung": "Thùy Dung",
    "quang sơn": "Quang Sơn", "quang son": "Quang Sơn",
    "ngọc trân": "Ngọc Trân", "ngoc tran": "Ngọc Trân", "ngọc": "Ngọc Trân",
}

CURATED_ALIAS_EDGE_MAP: Dict[str, Tuple[str, str, float, float, float]] = {
    # alias -> (edge_voice, gender, pitch_st, bass_db, treble_db)
    "namminh": ("vi-VN-NamMinhNeural", "male", 0.0, 1.2, 0.8),
    "vi_nam_minh": ("vi-VN-NamMinhNeural", "male", 0.0, 1.2, 0.8),
    "vietnamese_narrator_male": ("vi-VN-NamMinhNeural", "male", 0.0, 1.2, 0.8),
    "hoaimy": ("vi-VN-HoaiMyNeural", "female", 0.0, 0.8, 0.8),
    "vi_hoai_my": ("vi-VN-HoaiMyNeural", "female", 0.0, 0.8, 0.8),
    "vietnamese_narrator_female": ("vi-VN-HoaiMyNeural", "female", 0.0, 0.8, 0.8),
    "andrew": ("en-US-AndrewMultilingualNeural", "male", 0.0, 1.5, 0.8),
    "en_andrew": ("en-US-AndrewMultilingualNeural", "male", 0.0, 1.5, 0.8),
    "ava": ("en-US-AvaMultilingualNeural", "female", 0.0, 0.5, 1.0),
    "en_ava": ("en-US-AvaMultilingualNeural", "female", 0.0, 0.5, 1.0),
    "podcast_host_female": ("en-US-AvaMultilingualNeural", "female", 0.0, 0.5, 1.0),
    "brian": ("en-US-BrianMultilingualNeural", "male", 0.0, 1.2, 1.2),
    "en_brian": ("en-US-BrianMultilingualNeural", "male", 0.0, 1.2, 1.2),
    "documentary_expert": ("en-US-BrianMultilingualNeural", "male", 0.0, 1.2, 1.2),
    "emma": ("en-US-EmmaMultilingualNeural", "female", 0.5, 0.0, 1.5),
    "en_emma": ("en-US-EmmaMultilingualNeural", "female", 0.5, 0.0, 1.5),
    "energetic_creator": ("en-US-EmmaMultilingualNeural", "female", 0.5, 0.0, 1.5),
    "cinematic_narrator_male": ("en-US-ChristopherNeural", "male", -1.0, 2.2, 0.5),
    "jenny": ("en-US-JennyNeural", "female", 0.0, 0.0, 0.8),
    "en_jenny": ("en-US-JennyNeural", "female", 0.0, 0.0, 0.8),
    "guy": ("en-US-GuyNeural", "male", 0.0, 1.0, 0.5),
    "en_guy": ("en-US-GuyNeural", "male", 0.0, 1.0, 0.5),
    "keita": ("ja-JP-KeitaNeural", "male", 0.0, 1.2, 0.5),
    "ja_keita": ("ja-JP-KeitaNeural", "male", 0.0, 1.2, 0.5),
    "nanami": ("ja-JP-NanamiNeural", "female", 0.0, 0.0, 1.0),
    "ja_nanami": ("ja-JP-NanamiNeural", "female", 0.0, 0.0, 1.0),
    "injoon": ("ko-KR-InJoonNeural", "male", 0.0, 1.0, 0.5),
    "ko_injoon": ("ko-KR-InJoonNeural", "male", 0.0, 1.0, 0.5),
    "sunhi": ("ko-KR-SunHiNeural", "female", 0.0, 0.5, 0.8),
    "ko_sunhi": ("ko-KR-SunHiNeural", "female", 0.0, 0.5, 0.8),
    "yunxi": ("zh-CN-YunxiNeural", "male", 0.0, 1.2, 0.5),
    "zh_yunxi": ("zh-CN-YunxiNeural", "male", 0.0, 1.2, 0.5),
    "xiaoxiao": ("zh-CN-XiaoxiaoNeural", "female", 0.0, 0.0, 0.8),
    "zh_xiaoxiao": ("zh-CN-XiaoxiaoNeural", "female", 0.0, 0.0, 0.8),
    "henri": ("fr-FR-HenriNeural", "male", 0.0, 1.2, 0.5),
    "fr_henri": ("fr-FR-HenriNeural", "male", 0.0, 1.2, 0.5),
    "denise": ("fr-FR-DeniseNeural", "female", 0.0, 0.5, 0.8),
    "fr_denise": ("fr-FR-DeniseNeural", "female", 0.0, 0.5, 0.8),
    "conrad": ("de-DE-ConradNeural", "male", 0.0, 1.0, 0.5),
    "de_conrad": ("de-DE-ConradNeural", "male", 0.0, 1.0, 0.5),
    "katja": ("de-DE-KatjaNeural", "female", 0.0, 0.5, 0.8),
    "de_katja": ("de-DE-KatjaNeural", "female", 0.0, 0.5, 0.8),
    "alvaro": ("es-ES-AlvaroNeural", "male", 0.0, 1.2, 0.5),
    "es_alvaro": ("es-ES-AlvaroNeural", "male", 0.0, 1.2, 0.5),
    "elvira": ("es-ES-ElviraNeural", "female", 0.0, 0.5, 0.8),
    "es_elvira": ("es-ES-ElviraNeural", "female", 0.0, 0.5, 0.8),
}


# ---------------------------------------------------------------------------
# VieNeu v3 Turbo Singleton & Cached Reference Latents (.npz)
# ---------------------------------------------------------------------------

_VIENEU_ENGINE: Any = None
_VIENEU_LOCK = threading.Lock()
_VIENEU_LATENT_CACHE: Dict[str, Dict[str, Any]] = {}


def get_vieneu_engine():
    """Thread-safely initialize VieNeu v3 Turbo (48kHz native neural TTS)."""
    global _VIENEU_ENGINE
    if _VIENEU_ENGINE is not None:
        return _VIENEU_ENGINE if _VIENEU_ENGINE is not False else None
    with _VIENEU_LOCK:
        if _VIENEU_ENGINE is not None:
            return _VIENEU_ENGINE if _VIENEU_ENGINE is not False else None
        try:
            import vieneu
            _VIENEU_ENGINE = vieneu.Vieneu(mode="v3turbo")
            sys.stderr.write("[INFO] VieNeu-TTS v3 Turbo (48kHz) ready.\n")
        except Exception as e:
            sys.stderr.write(f"[DEBUG] VieNeu-TTS unavailable: {e}\n")
            _VIENEU_ENGINE = False
    return _VIENEU_ENGINE if _VIENEU_ENGINE is not False else None


def get_voice_profile_dirs() -> List[str]:
    """Return candidate persistent directories containing custom cloned voice profiles."""
    home = os.path.expanduser("~")
    cands = [
        os.path.join(os.environ.get("APPDATA", ""), "NeelFlow.PizzaConverter", "voice_profiles"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "NeelFlow.PizzaConverter", "voice_profiles"),
        os.path.join(os.environ.get("APPDATA", ""), "Pizza Converter", "voice_profiles"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Pizza Converter", "voice_profiles"),
        os.path.join(home, "AppData", "Roaming", "NeelFlow.PizzaConverter", "voice_profiles"),
        os.path.join(home, "AppData", "Local", "NeelFlow.PizzaConverter", "voice_profiles"),
        os.path.join(home, "Library", "Application Support", "NeelFlow.PizzaConverter", "voice_profiles"),
        os.path.join(home, "Library", "Application Support", "Pizza Converter", "voice_profiles"),
    ]
    seen = set()
    out = []
    for d in cands:
        if d and os.path.isdir(d):
            norm = os.path.normcase(os.path.abspath(d))
            if norm not in seen:
                seen.add(norm)
                out.append(os.path.abspath(d))
    return out


def find_voice_profile_path(vid: str) -> Optional[str]:
    """Locate a custom cloned voice `.json` profile by file path, ID, `"cloned"`, or display name."""
    if not vid:
        return None
    v_clean = str(vid).strip()
    if os.path.isfile(v_clean) and v_clean.lower().endswith(".json"):
        return os.path.abspath(v_clean)

    dirs = get_voice_profile_dirs()
    if v_clean.lower() in ("cloned", "dub_vc_cloned", "spk_vc_cloned", "rev_vc_cloned"):
        # Return most recently modified clone profile
        newest_path = None
        newest_mtime = -1.0
        for d in dirs:
            try:
                for fn in os.listdir(d):
                    if fn.endswith(".json"):
                        fp = os.path.join(d, fn)
                        mt = os.path.getmtime(fp)
                        if mt > newest_mtime:
                            newest_mtime = mt
                            newest_path = fp
            except Exception as _err:
                sys.stderr.write(f"[WARN] tts_provider.py:L462: {_err}\n")
        return newest_path

    for d in dirs:
        direct = os.path.join(d, v_clean if v_clean.endswith(".json") else f"{v_clean}.json")
        if os.path.isfile(direct):
            return os.path.abspath(direct)
        try:
            for fn in os.listdir(d):
                if not fn.endswith(".json"):
                    continue
                fp = os.path.join(d, fn)
                try:
                    with open(fp, "r", encoding="utf-8") as f:
                        pdata = json.load(f)
                    if (
                        str(pdata.get("id", "")).strip().lower() == v_clean.lower()
                        or str(pdata.get("name", "")).strip().lower() == v_clean.lower()
                    ):
                        return os.path.abspath(fp)
                except Exception as _err:
                    sys.stderr.write(f"[WARN] tts_provider.py:L483: {_err}\n")
        except Exception as _err:
            sys.stderr.write(f"[WARN] tts_provider.py:L485: {_err}\n")
    return None


# ---------------------------------------------------------------------------
# Reference Audio Cleaning, Voiced Window Selection & Auto-Upgrade
# ---------------------------------------------------------------------------

def _is_valid_clean_48k_wav(wav_path: str, max_seconds: float = 13.5) -> Tuple[bool, float]:
    """Check whether `wav_path` is already a genuine RIFF PCM WAV <= max_seconds."""
    if not wav_path or not os.path.isfile(wav_path):
        return False, 0.0
    try:
        with open(wav_path, "rb") as f:
            hdr = f.read(12)
        if len(hdr) < 12 or hdr[:4] != b"RIFF" or hdr[8:12] != b"WAVE":
            return False, 0.0
        info = sf.info(wav_path)
        dur = float(info.duration)
        if dur < 0.8 or dur > max_seconds or info.channels != 1 or info.samplerate not in (24000, 44100, 48000):
            return False, dur
        return True, dur
    except Exception:
        return False, 0.0


def prepare_clean_reference_wav(
    input_audio_path: str,
    output_ref_wav: str,
    ffmpeg_bin: Optional[str] = None,
    target_window_sec: float = 9.5,
) -> Dict[str, Any]:
    """
    Decode ANY audio container (WAV, MP3, M4A, WebM/Opus from WebView2 MediaRecorder),
    apply gentle highpass + spectral denoise, run `librosa.pyin` voiced speech analysis
    to select the cleanest continuous 8-10s speech window, loudness-normalize to ~-16 LUFS,
    and write genuine 48kHz 16-bit mono RIFF PCM WAV to `output_ref_wav`.
    """
    ff = find_system_ffmpeg(ffmpeg_bin)
    af_parts = ["highpass=f=80", "lowpass=f=15500"]
    if has_ffmpeg_filter(ff, "afftdn"):
        af_parts.append("afftdn=nf=-24")
    cmd = [
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-i", input_audio_path,
        "-vn", "-ac", "1", "-ar", "48000",
        "-af", ",".join(af_parts),
        "-f", "f32le", "-",
    ]
    proc = subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=CREATE_NO_WINDOW, check=False
    )
    if proc.returncode != 0 or not proc.stdout:
        # Fallback direct soundfile decode if FFmpeg unavailable
        data, sr_in = sf.read(input_audio_path, dtype="float32", always_2d=False)
        if getattr(data, "ndim", 1) > 1:
            data = np.mean(data, axis=1)
        if sr_in != 48000:
            import scipy.signal
            data = scipy.signal.resample_poly(data, 48000, sr_in).astype(np.float32)
        y48 = np.asarray(data, dtype=np.float32)
    else:
        y48 = np.frombuffer(proc.stdout, dtype=np.float32).copy()

    if len(y48) < 4800:
        raise ValueError("Reference audio sample is too short (< 0.1s) or contains silence.")

    sr = 48000
    # Cap analysis to first 180 seconds so multi-minute uploads stay instant
    if len(y48) > sr * 180:
        y48 = y48[: sr * 180]

    # Downsample 2x to 24kHz for fast `librosa.pyin` voiced/pitch scoring
    y24 = y48[::2]
    sr24 = 24000
    f0_median = 135.0
    f0_mean = 135.0
    f0_std = 18.0
    voiced_mask_24 = None

    try:
        import librosa
        hop_len = 256
        f0, voiced_flag, voiced_prob = librosa.pyin(
            y24, fmin=60.0, fmax=460.0, sr=sr24, frame_length=1024, hop_length=hop_len
        )
        valid = (~np.isnan(f0)) & voiced_flag & (voiced_prob >= 0.45)
        voiced_mask_24 = valid
        if np.count_nonzero(valid) >= 8:
            vf0 = f0[valid]
            # Remove octave-jump outliers via IQR clamping
            q25, q75 = np.percentile(vf0, [20, 80])
            iqr = max(12.0, q75 - q25)
            inliers = vf0[(vf0 >= q25 - 1.5 * iqr) & (vf0 <= q75 + 1.5 * iqr)]
            if len(inliers) >= 5:
                vf0 = inliers
            f0_median = float(np.median(vf0))
            f0_mean = float(np.mean(vf0))
            f0_std = float(np.std(vf0))
    except Exception as _err:
        sys.stderr.write(f"[WARN] tts_provider.py:L586: {_err}\n")

    # Select cleanest ~9.5s voiced speech window if recording exceeds 11.5s
    win_samples = int(target_window_sec * sr)
    if len(y48) > int(11.5 * sr):
        step = int(0.5 * sr)
        best_score = -1.0
        best_st = 0
        hop_48 = 512  # corresponds to hop_len=256 at 24kHz
        for st in range(0, len(y48) - win_samples + 1, step):
            seg = y48[st : st + win_samples]
            rms = float(np.sqrt(np.mean(seg * seg)) + 1e-8)
            peak = float(np.max(np.abs(seg)) + 1e-8)
            if rms < 0.005:
                continue
            # Prefer healthy speech crest factor (not clipped, not pure impulsive noise)
            crest = peak / rms
            crest_score = 1.0 if 2.2 <= crest <= 9.5 else 0.55
            v_ratio = 0.6
            if voiced_mask_24 is not None and len(voiced_mask_24) > 0:
                f_st = st // hop_48
                f_en = min(len(voiced_mask_24), (st + win_samples) // hop_48)
                if f_en > f_st:
                    v_ratio = float(np.mean(voiced_mask_24[f_st:f_en]))
            # Prefer segments with 35%-85% active voiced speech and steady energy
            sub_rms = [
                float(np.sqrt(np.mean(seg[k : k + sr] ** 2)))
                for k in range(0, len(seg) - sr + 1, sr)
            ]
            continuity = float(np.mean([1.0 if r > rms * 0.28 else 0.2 for r in sub_rms])) if sub_rms else 1.0
            score = (max(0.05, v_ratio) ** 1.25) * continuity * crest_score * min(1.0, rms / 0.04)
            if score > best_score:
                best_score = score
                best_st = st
        y48 = y48[best_st : best_st + win_samples]

    # Trim leading/trailing dead air (-40 dB below peak) keeping 60ms natural breath cushion
    peak = float(np.max(np.abs(y48)))
    if peak > 1e-4:
        thr = peak * 0.01
        idx = np.flatnonzero(np.abs(y48) > thr)
        if idx.size > 0:
            s0 = max(0, int(idx[0]) - int(0.06 * sr))
            s1 = min(len(y48), int(idx[-1]) + int(0.08 * sr))
            if s1 - s0 >= int(0.8 * sr):
                y48 = y48[s0:s1]

    # Smooth 25ms raised-cosine fade-in/out to prevent boundary clicks in neural tokenizers
    fade_n = min(int(0.025 * sr), len(y48) // 8)
    if fade_n > 8:
        ramp = (0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fade_n, dtype=np.float32))))
        y48[:fade_n] *= ramp
        y48[-fade_n:] *= ramp[::-1]

    # Loudness-normalize around -16 LUFS (~0.145 RMS) with soft tanh ceiling at 0.88
    rms_now = float(np.sqrt(np.mean(y48 * y48)) + 1e-8)
    gain = min(12.0, 0.145 / rms_now)
    y48 = y48 * gain
    max_after = float(np.max(np.abs(y48)))
    if max_after > 0.88:
        y48 = np.tanh(y48 / max_after * 1.35) / math.tanh(1.35) * 0.88

    os.makedirs(os.path.dirname(os.path.abspath(output_ref_wav)), exist_ok=True)
    tmp_out = output_ref_wav + f".tmp_{os.getpid()}.wav"
    sf.write(tmp_out, y48, sr, subtype="PCM_16")
    os.replace(tmp_out, output_ref_wav)

    return {
        "ref_audio_path": os.path.abspath(output_ref_wav),
        "duration_sec": round(len(y48) / float(sr), 2),
        "sample_rate": sr,
        "f0_median": round(f0_median, 1),
        "f0_mean": round(f0_mean, 1),
        "f0_std": round(f0_std, 1),
        "y24": y24 if len(y48) >= sr else y48[::2],
    }


def cache_vieneu_latents_for_profile(
    ref_wav_path: str,
    npz_path: str,
) -> Optional[Dict[str, Any]]:
    """Pre-compute and persist VieNeu v3 Turbo 192-d `speaker_emb` + `ref_codes` once."""
    norm_npz = os.path.abspath(npz_path)
    if norm_npz in _VIENEU_LATENT_CACHE:
        return _VIENEU_LATENT_CACHE[norm_npz]

    if os.path.isfile(norm_npz) and os.path.isfile(ref_wav_path):
        try:
            if os.path.getmtime(norm_npz) >= os.path.getmtime(ref_wav_path) - 1.0:
                loaded = np.load(norm_npz, allow_pickle=False)
                preset = {
                    "speaker_emb": np.asarray(loaded["speaker_emb"], dtype=np.float32),
                    "codes": np.asarray(loaded["codes"], dtype=np.int64) if "codes" in loaded else None,
                    "style": "tu_nhien",
                }
                _VIENEU_LATENT_CACHE[norm_npz] = preset
                return preset
        except Exception as _err:
            sys.stderr.write(f"[WARN] tts_provider.py:L685: {_err}\n")

    engine = get_vieneu_engine()
    if not engine or not os.path.isfile(ref_wav_path):
        return None

    with _VIENEU_LOCK:
        try:
            speaker_emb, ref_codes = engine.encode_reference(ref_wav_path, denoise=True)
            emb_arr = np.asarray(speaker_emb, dtype=np.float32)
            codes_arr = None if ref_codes is None else np.asarray(ref_codes, dtype=np.int64)
            os.makedirs(os.path.dirname(norm_npz), exist_ok=True)
            if codes_arr is not None:
                np.savez_compressed(norm_npz, speaker_emb=emb_arr, codes=codes_arr)
            else:
                np.savez_compressed(norm_npz, speaker_emb=emb_arr)
            preset = {"speaker_emb": emb_arr, "codes": codes_arr, "style": "tu_nhien"}
            _VIENEU_LATENT_CACHE[norm_npz] = preset
            return preset
        except Exception as e:
            sys.stderr.write(f"[WARN] VieNeu reference latent caching failed for {ref_wav_path}: {e}\n")
            return None


def ensure_clean_clone_profile(
    profile_data: Dict[str, Any],
    profile_json_path: Optional[str] = None,
    ffmpeg_bin: Optional[str] = None,
    build_vieneu_cache: bool = True,
) -> Dict[str, Any]:
    """
    Auto-upgrade legacy bloated (>13.5s) or non-WAV (WebM/MP3) `_ref.wav` clone profiles
    in-place on first load, and ensure `.npz` VieNeu latents exist when needed.
    """
    prof = dict(profile_data)
    pid = str(prof.get("id") or "clone_custom").strip()
    base_dir = os.path.dirname(os.path.abspath(profile_json_path)) if profile_json_path else None
    if not base_dir:
        dirs = get_voice_profile_dirs()
        base_dir = dirs[0] if dirs else tempfile.gettempdir()

    ref_path = prof.get("ref_audio_path") or prof.get("source_audio")
    expected_ref = os.path.join(base_dir, f"{pid}_ref.wav")
    if not ref_path or not os.path.isfile(str(ref_path)):
        if os.path.isfile(expected_ref):
            ref_path = expected_ref

    if ref_path and os.path.isfile(str(ref_path)):
        ref_path = os.path.abspath(str(ref_path))
        is_clean, cur_dur = _is_valid_clean_48k_wav(ref_path, max_seconds=13.5)
        opt_ver = int(prof.get("opt_version") or 0)
        if not is_clean or opt_ver < 2:
            try:
                bak_path = os.path.join(base_dir, f"{pid}_raw_orig.bak")
                if not os.path.isfile(bak_path) and os.path.abspath(ref_path) == os.path.abspath(expected_ref):
                    shutil.copy2(ref_path, bak_path)
                src_for_clean = bak_path if os.path.isfile(bak_path) else ref_path
                cleaned = prepare_clean_reference_wav(src_for_clean, expected_ref, ffmpeg_bin=ffmpeg_bin)
                ref_path = cleaned["ref_audio_path"]
                prof["ref_audio_path"] = ref_path
                prof["source_audio"] = ref_path
                prof["ref_duration_sec"] = cleaned["duration_sec"]
                prof["f0_median"] = cleaned["f0_median"]
                prof["f0_mean"] = cleaned["f0_mean"]
                prof["f0_std"] = cleaned["f0_std"]
                prof["opt_version"] = 2
                if profile_json_path and os.path.isfile(profile_json_path):
                    try:
                        with open(profile_json_path, "w", encoding="utf-8") as f:
                            json.dump(prof, f, indent=2, ensure_ascii=False)
                    except Exception as _err:
                        sys.stderr.write(f"[WARN] tts_provider.py:L756: {_err}\n")
                sys.stderr.write(
                    f"[INFO] Auto-optimized clone '{prof.get('name', pid)}' ref audio ({cur_dur:.1f}s -> {cleaned['duration_sec']:.1f}s @ 48kHz).\n"
                )
            except Exception as e:
                sys.stderr.write(f"[WARN] Clone auto-upgrade skipped for {pid}: {e}\n")

        prof["ref_audio_path"] = ref_path
        npz_path = os.path.join(base_dir, f"{pid}_vieneu.npz")
        prof["vieneu_npz_path"] = npz_path
        if build_vieneu_cache:
            cache_vieneu_latents_for_profile(ref_path, npz_path)

    return prof


def upgrade_all_existing_clone_profiles(ffmpeg_bin: Optional[str] = None) -> List[str]:
    """Scan all `voice_profiles` directories and upgrade any bloated/legacy clone references."""
    upgraded: List[str] = []
    for d in get_voice_profile_dirs():
        try:
            for fn in os.listdir(d):
                if not fn.endswith(".json"):
                    continue
                fp = os.path.join(d, fn)
                try:
                    with open(fp, "r", encoding="utf-8") as f:
                        pdata = json.load(f)
                    if isinstance(pdata, dict) and pdata.get("type", "cloned") != "curated":
                        ensure_clean_clone_profile(pdata, profile_json_path=fp, ffmpeg_bin=ffmpeg_bin, build_vieneu_cache=True)
                        upgraded.append(fp)
                except Exception as _err:
                    sys.stderr.write(f"[WARN] tts_provider.py:L788: {_err}\n")
        except Exception as _err:
            sys.stderr.write(f"[WARN] tts_provider.py:L790: {_err}\n")
    return upgraded


# ---------------------------------------------------------------------------
# Unified Voice Resolution
# ---------------------------------------------------------------------------

def resolve_voice_spec(
    voice_spec: Any,
    lang_code: str = "en",
    text_hint: str = "",
    ffmpeg_bin: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Resolve `voice_spec` (curated ID, display name, Edge neural name, clone ID/name, JSON path, or dict)
    into a normalized synthesis specification.
    """
    lc = (lang_code or "").strip().lower()[:2]
    if not lc or lc == "au":  # "auto"
        lc = detect_text_language(text_hint)
    elif lc == "en" and text_hint and detect_text_language(text_hint) == "vi":
        lc = "vi"

    # 1. Explicit Clone Dict or Cloned JSON Profile
    prof_path: Optional[str] = None
    prof_dict: Optional[Dict[str, Any]] = None

    if isinstance(voice_spec, dict):
        prof_dict = voice_spec
    elif isinstance(voice_spec, str) and voice_spec.strip():
        vs = voice_spec.strip()
        if vs.startswith("clone_") or vs.lower().endswith(".json") or vs.lower() in ("cloned", "dub_vc_cloned", "spk_vc_cloned", "rev_vc_cloned"):
            prof_path = find_voice_profile_path(vs)
        elif vs not in VIENEU_PERSONA_MAP and vs.lower() not in CURATED_ALIAS_EDGE_MAP and "neural" not in vs.lower() and ":" not in vs:
            # Might be a custom clone display name (e.g. "Ton Dao", "Cuong Dao")
            prof_path = find_voice_profile_path(vs)

    if prof_path and os.path.isfile(prof_path):
        try:
            with open(prof_path, "r", encoding="utf-8") as f:
                prof_dict = json.load(f)
        except Exception:
            prof_dict = None

    if prof_dict is not None:
        cleaned_prof = ensure_clean_clone_profile(
            prof_dict,
            profile_json_path=prof_path,
            ffmpeg_bin=ffmpeg_bin,
            build_vieneu_cache=(lc == "vi"),
        )
        gender = str(cleaned_prof.get("gender", "male")).lower()
        if gender not in ("male", "female"):
            gender = "male"
        base_v = str(cleaned_prof.get("base_neural_voice") or "")
        lang_pair = LANG_DEFAULT_EDGE_VOICES.get(lc, LANG_DEFAULT_EDGE_VOICES["en"])
        if not base_v or (not base_v.lower().startswith(lc) and "multilingual" not in base_v.lower()):
            base_v = lang_pair.get(gender, lang_pair["male"])

        eq = cleaned_prof.get("eq_preset") or {}
        return {
            "is_clone": True,
            "profile": cleaned_prof,
            "profile_path": prof_path,
            "id": str(cleaned_prof.get("id", "clone")),
            "name": str(cleaned_prof.get("name", "Cloned Voice")),
            "gender": gender,
            "lang": lc,
            "edge_voice": base_v,
            "vieneu_voice": cleaned_prof.get("vieneu_voice"),
            "ref_audio_path": cleaned_prof.get("ref_audio_path"),
            "vieneu_npz_path": cleaned_prof.get("vieneu_npz_path"),
            "pitch_shift_st": float(cleaned_prof.get("pitch_shift_st") or 0.0),
            "bass_gain_db": float(eq.get("bass_gain_db") or 0.0),
            "treble_gain_db": float(eq.get("treble_gain_db") or 0.0),
            "cloud_override": None,
        }

    vs_str = str(voice_spec or "").strip()
    vs_low = vs_str.lower()

    # 2. Explicit Cloud Provider Prefix (`elevenlabs:<id>`, `openai:<voice>`, `gemini:<voice>`)
    cloud_override = None
    if ":" in vs_str and vs_low.split(":", 1)[0] in ("elevenlabs", "openai", "gemini"):
        prov, cvoice = vs_str.split(":", 1)
        cloud_override = (prov.lower().strip(), cvoice.strip())

    # 3. Vietnamese VieNeu Curated Personas (`vi_thai_son`, `"Thái Sơn"`, etc.)
    if vs_low in VIENEU_PERSONA_MAP:
        meta = VIENEU_PERSONA_MAP[vs_low]
        gender = meta["gender"]
        edge_v = meta["edge"] if lc == "vi" else LANG_DEFAULT_EDGE_VOICES.get(lc, LANG_DEFAULT_EDGE_VOICES["en"])[gender]
        return {
            "is_clone": False,
            "profile": None,
            "profile_path": None,
            "id": vs_low,
            "name": meta["vieneu"],
            "gender": gender,
            "lang": lc,
            "edge_voice": edge_v,
            "vieneu_voice": meta["vieneu"] if lc == "vi" else None,
            "ref_audio_path": None,
            "vieneu_npz_path": None,
            "pitch_shift_st": 0.0,
            "bass_gain_db": 0.0,
            "treble_gain_db": 0.0,
            "cloud_override": cloud_override,
        }

    if vs_low in VIENEU_NAME_LOOKUP:
        vn_name = VIENEU_NAME_LOOKUP[vs_low]
        is_fem = vn_name in ("Trúc Ly", "Thục Đoan", "Đoan Trang", "Thùy Dung", "Ngọc Trân", "Ngọc Huyền", "Mai Anh", "Ngọc Linh", "Quỳnh Anh", "Mỹ Duyên", "Kim Thanh")
        gender = "female" if is_fem else "male"
        edge_v = ("vi-VN-HoaiMyNeural" if is_fem else "vi-VN-NamMinhNeural") if lc == "vi" else LANG_DEFAULT_EDGE_VOICES.get(lc, LANG_DEFAULT_EDGE_VOICES["en"])[gender]
        return {
            "is_clone": False,
            "profile": None,
            "profile_path": None,
            "id": vs_str,
            "name": vn_name,
            "gender": gender,
            "lang": lc,
            "edge_voice": edge_v,
            "vieneu_voice": vn_name if lc == "vi" else None,
            "ref_audio_path": None,
            "vieneu_npz_path": None,
            "pitch_shift_st": 0.0,
            "bass_gain_db": 0.0,
            "treble_gain_db": 0.0,
            "cloud_override": cloud_override,
        }

    # 4. Curated Alias Map (`namminh`, `andrew`, `ava`, `ja_keita`, etc.)
    clean_alias = re.sub(r"^(dub_vc_|spk_vc_|rev_vc_)", "", vs_low)
    if clean_alias in CURATED_ALIAS_EDGE_MAP:
        edge_v, gender, p_st, b_db, t_db = CURATED_ALIAS_EDGE_MAP[clean_alias]
        # Adapt English-only voice if synthesizing Vietnamese
        if lc == "vi" and edge_v.startswith("en-") and "Multilingual" not in edge_v:
            edge_v = "vi-VN-HoaiMyNeural" if gender == "female" else "vi-VN-NamMinhNeural"
        # Auto-upgrade Vietnamese legacy aliases (`namminh`/`hoaimy`) to expressive 48kHz VieNeu v3 Turbo
        auto_vn_preset = None
        if lc == "vi":
            auto_vn_preset = "Trúc Ly" if gender == "female" else "Hải Đăng"
        return {
            "is_clone": False,
            "profile": None,
            "profile_path": None,
            "id": clean_alias,
            "name": auto_vn_preset or clean_alias,
            "gender": gender,
            "lang": lc,
            "edge_voice": edge_v,
            "vieneu_voice": auto_vn_preset,
            "ref_audio_path": None,
            "vieneu_npz_path": None,
            "pitch_shift_st": p_st,
            "bass_gain_db": b_db,
            "treble_gain_db": t_db,
            "cloud_override": cloud_override,
        }

    # 5. Raw Microsoft Edge Neural Voice ID (`en-US-AndrewMultilingualNeural`, `vi-VN-NamMinhNeural`, etc.)
    if "neural" in vs_low:
        is_fem = any(k in vs_low for k in ("ava", "emma", "jenny", "aria", "hoaimy", "nanami", "sunhi", "xiaoxiao", "denise", "katja", "elvira", "elsa", "francisca"))
        return {
            "is_clone": False,
            "profile": None,
            "profile_path": None,
            "id": vs_str,
            "name": vs_str,
            "gender": "female" if is_fem else "male",
            "lang": lc,
            "edge_voice": vs_str,
            "vieneu_voice": None,
            "ref_audio_path": None,
            "vieneu_npz_path": None,
            "pitch_shift_st": 0.0,
            "bass_gain_db": 0.0,
            "treble_gain_db": 0.0,
            "cloud_override": cloud_override,
        }

    # 6. Gender or Auto Fallback (auto-select expressive 48kHz VieNeu v3 Turbo for Vietnamese!)
    gender = "female" if clean_alias == "female" else "male"
    lang_pair = LANG_DEFAULT_EDGE_VOICES.get(lc, LANG_DEFAULT_EDGE_VOICES["en"])
    edge_v = lang_pair.get(gender, lang_pair["male"])
    auto_vn_preset = ("Trúc Ly" if gender == "female" else "Hải Đăng") if lc == "vi" else None
    return {
        "is_clone": False,
        "profile": None,
        "profile_path": None,
        "id": f"{lc}_{gender}",
        "name": auto_vn_preset or edge_v,
        "gender": gender,
        "lang": lc,
        "edge_voice": edge_v,
        "vieneu_voice": auto_vn_preset,
        "ref_audio_path": None,
        "vieneu_npz_path": None,
        "pitch_shift_st": 0.0,
        "bass_gain_db": 0.0,
        "treble_gain_db": 0.0,
        "cloud_override": cloud_override,
    }


# ---------------------------------------------------------------------------
# Tier 1: Cloud TTS & Instant Multilingual Voice Cloning (ElevenLabs / OpenAI / Gemini)
# ---------------------------------------------------------------------------

def _enroll_elevenlabs_clone_once(
    resolved_voice: Dict[str, Any],
    eleven_key: str,
) -> Optional[str]:
    """Enroll a cleaned 8-10s `_ref.wav` into ElevenLabs Instant Voice Cloning once and cache `elevenlabs_voice_id`."""
    prof = resolved_voice.get("profile") or {}
    cached_id = str(prof.get("elevenlabs_voice_id") or "").strip()
    if cached_id:
        return cached_id

    ref_wav = resolved_voice.get("ref_audio_path")
    if not ref_wav or not os.path.isfile(ref_wav):
        return None

    boundary = f"----PizzaElevenBoundary{uuid.uuid4().hex}"
    name_str = str(resolved_voice.get("name") or "Pizza Studio Clone")[:60]
    with open(ref_wav, "rb") as f:
        wav_bytes = f.read()

    body = io.BytesIO()
    # Field: name
    body.write(f"--{boundary}\r\n".encode("utf-8"))
    body.write(b'Content-Disposition: form-data; name="name"\r\n\r\n')
    body.write(name_str.encode("utf-8") + b"\r\n")
    # Field: remove_background_noise
    body.write(f"--{boundary}\r\n".encode("utf-8"))
    body.write(b'Content-Disposition: form-data; name="remove_background_noise"\r\n\r\ntrue\r\n')
    # File: files
    body.write(f"--{boundary}\r\n".encode("utf-8"))
    body.write(b'Content-Disposition: form-data; name="files"; filename="reference.wav"\r\n')
    body.write(b"Content-Type: audio/wav\r\n\r\n")
    body.write(wav_bytes + b"\r\n")
    body.write(f"--{boundary}--\r\n".encode("utf-8"))

    req = urllib.request.Request(
        "https://api.elevenlabs.io/v1/voices/add",
        data=body.getvalue(),
        method="POST",
        headers={
            "xi-api-key": eleven_key,
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            resp_json = json.loads(resp.read().decode("utf-8", errors="ignore"))
        vid = str(resp_json.get("voice_id") or "").strip()
        if vid:
            prof["elevenlabs_voice_id"] = vid
            prof_path = resolved_voice.get("profile_path")
            if prof_path and os.path.isfile(prof_path):
                try:
                    with open(prof_path, "w", encoding="utf-8") as f:
                        json.dump(prof, f, indent=2, ensure_ascii=False)
                except Exception as _err:
                    sys.stderr.write(f"[WARN] tts_provider.py:L1053: {_err}\n")
            return vid
    except Exception as e:
        sys.stderr.write(f"[DEBUG] ElevenLabs Instant Voice Clone enrollment skipped: {e}\n")
    return None


def _try_elevenlabs_tts(
    text: str,
    resolved_voice: Dict[str, Any],
    eleven_key: str,
    out_raw_path: str,
    stability: int = 80,
    prev_text: str = "",
    next_text: str = "",
    explicit_voice_id: Optional[str] = None,
) -> Optional[str]:
    if not eleven_key:
        return None

    voice_id = explicit_voice_id
    if not voice_id and resolved_voice.get("is_clone"):
        voice_id = _enroll_elevenlabs_clone_once(resolved_voice, eleven_key)
    if not voice_id:
        # High-expressiveness multilingual studio voices (Sarah / George)
        voice_id = "EXAVITQu4vr4xnSDxMaL" if resolved_voice.get("gender") == "female" else "JBFqnCBsd6RMkjVDRZzb"

    stab_f = max(0.25, min(0.95, float(stability) / 100.0))
    payload: Dict[str, Any] = {
        "text": text,
        "model_id": "eleven_multilingual_v2",
        "voice_settings": {
            "stability": round(stab_f, 2),
            "similarity_boost": 0.84,
            "style": 0.22,
            "use_speaker_boost": True,
        },
    }
    if prev_text:
        payload["previous_text"] = prev_text[:280]
    if next_text:
        payload["next_text"] = next_text[:280]

    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}?output_format=mp3_44100_192"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "xi-api-key": eleven_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=28) as resp:
            audio_bytes = resp.read()
        if len(audio_bytes) > 256:
            mp3_tmp = out_raw_path + ".11labs.mp3"
            with open(mp3_tmp, "wb") as f:
                f.write(audio_bytes)
            return mp3_tmp
    except Exception as e:
        global _LAST_CLOUD_TTS_ERROR
        _LAST_CLOUD_TTS_ERROR = f"elevenlabs: {e}"
        sys.stderr.write(f"[WARN] ElevenLabs TTS request failed: {e}\n")
    return None


def _try_openai_tts(
    text: str,
    resolved_voice: Dict[str, Any],
    openai_key: str,
    out_raw_path: str,
    speed: float = 1.0,
    explicit_voice: Optional[str] = None,
) -> Optional[str]:
    if not openai_key:
        return None
    oai_voice = explicit_voice or ("nova" if resolved_voice.get("gender") == "female" else "onyx")
    spd = max(0.5, min(2.0, float(speed)))
    for model_name in ("gpt-4o-mini-tts", "tts-1-hd"):
        payload: Dict[str, Any] = {
            "model": model_name,
            "input": text,
            "voice": oai_voice,
            "response_format": "wav",
            "speed": spd,
        }
        if model_name == "gpt-4o-mini-tts":
            payload["instructions"] = "Speak naturally with warm, expressive studio broadcast articulation and smooth pacing."
        req = urllib.request.Request(
            "https://api.openai.com/v1/audio/speech",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {openai_key}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=28) as resp:
                wav_bytes = resp.read()
            if len(wav_bytes) > 256:
                wav_tmp = out_raw_path + ".oai.wav"
                with open(wav_tmp, "wb") as f:
                    f.write(wav_bytes)
                return wav_tmp
        except Exception as e:
            global _LAST_CLOUD_TTS_ERROR
            _LAST_CLOUD_TTS_ERROR = f"openai ({model_name}): {e}"
            sys.stderr.write(f"[DEBUG] OpenAI TTS ({model_name}) fallback: {e}\n")
    return None


def _try_gemini_tts(
    text: str,
    resolved_voice: Dict[str, Any],
    gemini_key: str,
    out_raw_path: str,
    explicit_voice: Optional[str] = None,
) -> Optional[str]:
    if not gemini_key:
        return None
    gem_voice = explicit_voice or ("Kore" if resolved_voice.get("gender") == "female" else "Charon")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-preview-tts:generateContent?key={gemini_key}"
    payload = {
        "contents": [{"parts": [{"text": text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {"voiceName": gem_voice}
                }
            },
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        for p in parts:
            inline = p.get("inlineData") or {}
            b64 = inline.get("data")
            if b64:
                pcm_bytes = base64.b64decode(b64)
                if len(pcm_bytes) > 256:
                    wav_tmp = out_raw_path + ".gem.wav"
                    with wave.open(wav_tmp, "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(24000)
                        wf.writeframes(pcm_bytes)
                    return wav_tmp
    except Exception as e:
        global _LAST_CLOUD_TTS_ERROR
        _LAST_CLOUD_TTS_ERROR = f"gemini: {e}"
        sys.stderr.write(f"[DEBUG] Gemini Native TTS fallback: {e}\n")
    return None


# ---------------------------------------------------------------------------
# Tier 3: Resilient Edge-TTS Async Helper
# ---------------------------------------------------------------------------

async def _edge_tts_save_async(
    text: str,
    edge_voice: str,
    out_mp3: str,
    rate_str: str = "+0%",
    pitch_str: str = "+0Hz",
    timeout_sec: float = 24.0,
) -> None:
    import edge_tts

    candidates = [edge_voice]
    if "Multilingual" in edge_voice:
        candidates.append(edge_voice.replace("Multilingual", ""))
    if edge_voice.startswith("en-") and "en-US-AndrewNeural" not in candidates:
        candidates.append("en-US-AndrewNeural")

    last_err: Optional[Exception] = None
    for cand in candidates:
        for attempt in range(3):
            try:
                if os.path.isfile(out_mp3):
                    try:
                        os.remove(out_mp3)
                    except Exception as _err:
                        sys.stderr.write(f"[WARN] tts_provider.py:L1248: {_err}\n")
                comm = edge_tts.Communicate(text.strip(), cand, rate=rate_str, pitch=pitch_str)
                await asyncio.wait_for(comm.save(out_mp3), timeout=timeout_sec)
                if os.path.isfile(out_mp3) and os.path.getsize(out_mp3) > 128:
                    return
            except Exception as e:
                last_err = e
                await asyncio.sleep(0.25 * (attempt + 1))
    if last_err:
        raise last_err
    raise RuntimeError(f"Edge-TTS produced empty output for voice '{edge_voice}'.")


def _run_coro_sync(coro):
    """Safely run an async coroutine whether or not an event loop is already active."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop and loop.is_running():
        res_holder: List[Any] = []
        err_holder: List[BaseException] = []

        def _runner():
            try:
                res_holder.append(asyncio.run(coro))
            except BaseException as exc:
                err_holder.append(exc)

        t = threading.Thread(target=_runner, daemon=True)
        t.start()
        t.join()
        if err_holder:
            raise err_holder[0]
        return res_holder[0] if res_holder else None
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Core Frozen Contract #1: `synthesize_cue_or_text`
# ---------------------------------------------------------------------------

def synthesize_cue_or_text(
    text: str,
    voice_spec: Any,
    lang_code: str,
    out_wav_48k: str,
    speed: float = 1.0,
    pitch_st: float = 0.0,
    ai_cfg: Optional[Dict[str, Any]] = None,
    ffmpeg_bin: str = "ffmpeg",
    prev_text: str = "",
    next_text: str = "",
    stability: int = 85,
) -> Dict[str, Any]:
    """
    Synthesize `text` using Cloud TTS, Local 48kHz VieNeu v3 Turbo (with cached `.npz` clone latents),
    or Multilingual Edge-TTS, and write studio-processed 48kHz output to `out_wav_48k`
    (supports `.wav`, `.mp3`, `.flac`, `.aac`/`.m4a` based on file extension).
    """
    clean_text = str(text or "").strip()
    if not clean_text:
        raise ValueError("Cannot synthesize empty text.")

    ff = find_system_ffmpeg(ffmpeg_bin)
    cfg = ai_cfg if isinstance(ai_cfg, dict) else read_stdin_ai_payload()
    resolved = resolve_voice_spec(voice_spec, lang_code=lang_code, text_hint=clean_text, ffmpeg_bin=ff)
    lc = resolved["lang"]

    try:
        speed_f = max(0.5, min(2.2, float(speed)))
    except Exception:
        speed_f = 1.0
    try:
        user_pitch_st = max(-10.0, min(10.0, float(pitch_st or 0.0)))
    except Exception:
        user_pitch_st = 0.0

    tmp_prefix = os.path.join(
        tempfile.gettempdir(), f"pizza_synth_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    )
    raw_source: Optional[str] = None
    engine_used = "edge_tts"
    voice_used = resolved["edge_voice"]
    is_true_neural_timbre = False  # When True, NEVER apply fallback NamMinh EQ morphing!
    global _LAST_CLOUD_TTS_ERROR
    _LAST_CLOUD_TTS_ERROR = None  # fresh diagnostic for this cue (29/11/2026)

    # --- Tier 1: Cloud TTS & Multilingual Instant Voice Cloning ---
    cloud_ovr = resolved.get("cloud_override")
    eleven_key = str(cfg.get("elevenlabs_key") or (cfg.get("api_key") if cfg.get("provider") == "elevenlabs" else "") or "").strip()
    openai_key = str(cfg.get("openai_key") or (cfg.get("api_key") if cfg.get("provider") == "openai" else "") or "").strip()
    gemini_key = str(cfg.get("gemini_key") or (cfg.get("api_key") if cfg.get("provider") == "gemini" else "") or "").strip()

    # Priority 1A: Explicit cloud prefix (`elevenlabs:...`, `openai:...`, `gemini:...`)
    if cloud_ovr:
        c_prov, c_voice = cloud_ovr
        if c_prov == "elevenlabs" and eleven_key:
            raw_source = _try_elevenlabs_tts(clean_text, resolved, eleven_key, tmp_prefix, stability, prev_text, next_text, c_voice)
            if raw_source:
                engine_used, voice_used, is_true_neural_timbre = "elevenlabs", f"elevenlabs:{c_voice}", True
        elif c_prov == "openai" and openai_key:
            raw_source = _try_openai_tts(clean_text, resolved, openai_key, tmp_prefix, speed=speed_f, explicit_voice=c_voice)
            if raw_source:
                engine_used, voice_used, is_true_neural_timbre = "openai", f"openai:{c_voice}", True
                speed_f = 1.0  # OpenAI already applied speed
        elif c_prov == "gemini" and gemini_key:
            raw_source = _try_gemini_tts(clean_text, resolved, gemini_key, tmp_prefix, explicit_voice=c_voice)
            if raw_source:
                engine_used, voice_used, is_true_neural_timbre = "gemini", f"gemini:{c_voice}", True

    # Priority 1B: ElevenLabs Vault Key auto-activates for cross-lingual clones (and all speech when configured)
    if raw_source is None and eleven_key and (not resolved.get("is_clone") or lc != "vi" or get_vieneu_engine() is None):
        raw_source = _try_elevenlabs_tts(clean_text, resolved, eleven_key, tmp_prefix, stability, prev_text, next_text)
        if raw_source:
            engine_used = "elevenlabs"
            voice_used = f"ElevenLabs ({resolved['name']})"
            is_true_neural_timbre = True

    # --- Cloud-Only Dubbing gate (29/11/2026, Ken order) ---
    # When ON, translation + voice must come from cloud only. If Tier 1 cloud
    # produced no audio, STOP here: never fall through to local VieNeu,
    # the `tts_provider` cloud retry, or Tier 3 Edge-TTS.
    if bool(cfg.get("cloud_only_dubbing")) and raw_source is None:
        if not eleven_key and not openai_key and not gemini_key:
            raise RuntimeError(
                "Cloud-only dubbing is ON but no ElevenLabs/OpenAI/Gemini API key is configured. "
                "Add a key in Settings > Cloud AI, or turn off Cloud-Only Dubbing."
            )
        detail = _LAST_CLOUD_TTS_ERROR or "no cloud TTS audio was produced for this voice"
        raise RuntimeError(
            "Cloud-only dubbing is ON and cloud TTS failed "
            f"({detail}). No local voice was used; dubbing stopped. "
            "Check your cloud key / network and retry, or turn off Cloud-Only Dubbing."
        )

    # --- Tier 2: Local 48kHz Zero-Shot Neural TTS (`VieNeu-TTS v3 Turbo`, STRICTLY `lc == "vi"`) ---
    if raw_source is None and lc == "vi":
        vieneu_engine = get_vieneu_engine()
        if vieneu_engine is not None:
            ref_wav = resolved.get("ref_audio_path")
            npz_path = resolved.get("vieneu_npz_path")
            v_preset = resolved.get("vieneu_voice")
            if resolved.get("is_clone") and ref_wav and os.path.isfile(ref_wav):
                cached_preset = cache_vieneu_latents_for_profile(ref_wav, npz_path) if npz_path else None
                with _VIENEU_LOCK:
                    try:
                        if cached_preset is not None:
                            samples = vieneu_engine.infer(clean_text, voice=cached_preset, apply_watermark=False)
                        else:
                            samples = vieneu_engine.infer(clean_text, ref_audio=ref_wav, apply_watermark=False)
                        if samples is not None and len(samples) > 0:
                            raw_source = tmp_prefix + ".vieneu.wav"
                            sf.write(raw_source, samples, int(getattr(vieneu_engine, "sample_rate", 48000)), subtype="PCM_16")
                            engine_used = "vieneu_clone"
                            voice_used = f"VieNeu Clone ({resolved['name']})"
                            is_true_neural_timbre = True
                    except Exception as e:
                        sys.stderr.write(f"[WARN] VieNeu zero-shot clone synthesis failed: {e}\n")
            elif v_preset:
                with _VIENEU_LOCK:
                    try:
                        samples = vieneu_engine.infer(clean_text, voice=v_preset, temperature=0.88, repetition_penalty=1.2, apply_watermark=False)
                        if samples is not None and len(samples) > 0:
                            raw_source = tmp_prefix + ".vieneu.wav"
                            sf.write(raw_source, samples, int(getattr(vieneu_engine, "sample_rate", 48000)), subtype="PCM_16")
                            engine_used = "vieneu_preset"
                            voice_used = f"VieNeu ({v_preset})"
                            is_true_neural_timbre = True
                    except Exception as e:
                        sys.stderr.write(f"[WARN] VieNeu preset '{v_preset}' synthesis failed: {e}\n")

    # Optional Cloud TTS fallback if user explicitly enabled `tts_provider` in ai_cfg
    tts_pref = str(cfg.get("tts_provider") or "").lower().strip()
    if raw_source is None and tts_pref == "openai" and openai_key:
        raw_source = _try_openai_tts(clean_text, resolved, openai_key, tmp_prefix, speed=speed_f)
        if raw_source:
            engine_used, voice_used, is_true_neural_timbre = "openai", "OpenAI Neural TTS", True
            speed_f = 1.0
    elif raw_source is None and tts_pref == "gemini" and gemini_key:
        raw_source = _try_gemini_tts(clean_text, resolved, gemini_key, tmp_prefix)
        if raw_source:
            engine_used, voice_used, is_true_neural_timbre = "gemini", "Gemini 2.5 Native Audio", True

    # --- Tier 3: Multilingual Edge-TTS Neural Fallback ---
    edge_applied_speed = False
    edge_applied_pitch = False
    if raw_source is None:
        raw_source = tmp_prefix + ".edge.mp3"
        rate_pct = int(round((speed_f - 1.0) * 100))
        rate_str = f"{'+' if rate_pct >= 0 else ''}{rate_pct}%"
        eff_pitch_st = float(resolved.get("pitch_shift_st", 0.0)) + user_pitch_st
        ref_f0 = 200.0 if resolved.get("gender") == "female" else 130.0
        delta_hz = max(-45, min(45, int(round(ref_f0 * ((2.0 ** (eff_pitch_st / 12.0)) - 1.0)))))
        pitch_str = f"{'+' if delta_hz >= 0 else ''}{delta_hz}Hz"
        _run_coro_sync(_edge_tts_save_async(clean_text, resolved["edge_voice"], raw_source, rate_str=rate_str, pitch_str=pitch_str))
        edge_applied_speed = True
        edge_applied_pitch = True
        engine_used = "edge_tts"
        voice_used = resolved["edge_voice"]

    # --- Studio 48kHz Post-Processing & Format Export ---
    try:
        filters: List[str] = []
        rem_tempo = 1.0 if edge_applied_speed else speed_f
        rem_pitch = 0.0 if edge_applied_pitch else user_pitch_st
        filters.extend(build_tempo_pitch_filters(ff, tempo=rem_tempo, pitch_st=rem_pitch, sample_rate=48000))

        # Apply EQ sculpting ONLY for Edge-TTS fallback (NEVER corrupt true neural clones / VieNeu / Cloud TTS!)
        if not is_true_neural_timbre:
            b_db = float(resolved.get("bass_gain_db") or 0.0)
            t_db = float(resolved.get("treble_gain_db") or 0.0)
            if resolved.get("is_clone") and abs(b_db) < 0.4 and abs(t_db) < 0.4:
                b_db, t_db = -1.8, 2.4
            if abs(b_db) >= 0.3:
                filters.append(f"equalizer=f=160:width_type=o:w=1.2:g={b_db:.1f}")
            if abs(t_db) >= 0.3:
                filters.append(f"equalizer=f=3400:width_type=o:w=1.1:g={t_db:.1f}")

        stab = max(10, min(100, int(stability)))
        if stab >= 65 and not is_true_neural_timbre:
            thr = -19 - int((stab - 65) * 0.12)
            rat = 2.2 + ((stab - 65) / 35.0) * 1.2
            filters.append(f"acompressor=threshold={thr}dB:ratio={rat:.1f}:attack=12:release=110:makeup=1.5dB")
        filters.append("alimiter=limit=0.912:attack=5:release=50")

        ext = os.path.splitext(out_wav_48k)[1].lower()
        if ext == ".wav":
            codec_args = ["-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le"]
        elif ext == ".flac":
            codec_args = ["-ar", "48000", "-c:a", "flac"]
        elif ext in (".aac", ".m4a"):
            codec_args = ["-ar", "48000", "-c:a", "aac", "-b:a", "256k"]
        else:
            codec_args = ["-ar", "48000", "-c:a", "libmp3lame", "-b:a", "320k"]

        os.makedirs(os.path.dirname(os.path.abspath(out_wav_48k)), exist_ok=True)
        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", raw_source]
        if filters:
            cmd.extend(["-af", ",".join(filters)])
        cmd.extend(codec_args)
        cmd.append(out_wav_48k)

        proc = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=CREATE_NO_WINDOW, check=False
        )
        if proc.returncode != 0 or not os.path.isfile(out_wav_48k):
            err_msg = (proc.stderr or b"").decode("utf-8", errors="ignore").strip()
            raise RuntimeError(f"FFmpeg post-processing failed: {err_msg}")

        duration = 0.0
        try:
            duration = float(sf.info(out_wav_48k).duration)
        except Exception:
            if os.path.isfile(out_wav_48k):
                duration = round(os.path.getsize(out_wav_48k) / 40000.0, 2)

        return {
            "success": True,
            "audio_path": os.path.abspath(out_wav_48k),
            "duration": round(duration, 3),
            "sample_rate": 48000,
            "voice_used": voice_used,
            "engine": engine_used,
            "is_neural_clone": is_true_neural_timbre,
        }
    finally:
        if raw_source and os.path.isfile(raw_source):
            try:
                os.remove(raw_source)
            except Exception as _err:
                sys.stderr.write(f"[WARN] tts_provider.py:L1520: {_err}\n")


# ---------------------------------------------------------------------------
# Chunked Document Audiobook Engine (`SpeakMe MP3` / Long-Form Synthesis)
# ---------------------------------------------------------------------------

def _chunk_text_paragraphs(text: str, max_chars: int = 1350) -> List[str]:
    """Split long document text into natural paragraph/sentence chunks <= max_chars."""
    cleaned = re.sub(r"\r\n?", "\n", str(text or "")).strip()
    if not cleaned:
        return []
    paras = [p.strip() for p in re.split(r"\n{2,}", cleaned) if p.strip()]
    chunks: List[str] = []
    cur = ""
    for p in paras:
        if len(p) <= max_chars:
            if len(cur) + len(p) + 2 <= max_chars:
                cur = f"{cur}\n\n{p}".strip() if cur else p
            else:
                if cur:
                    chunks.append(cur)
                cur = p
        else:
            if cur:
                chunks.append(cur)
                cur = ""
            sentences = re.split(r"(?<=[.!?。！？])\s+", p)
            for s in sentences:
                s = s.strip()
                if not s:
                    continue
                if len(s) > max_chars:
                    for k in range(0, len(s), max_chars):
                        chunks.append(s[k : k + max_chars].strip())
                elif len(cur) + len(s) + 1 <= max_chars:
                    cur = f"{cur} {s}".strip() if cur else s
                else:
                    if cur:
                        chunks.append(cur)
                    cur = s
    if cur:
        chunks.append(cur)
    return chunks


def synthesize_document_audiobook(
    text: str,
    voice_spec: Any,
    lang_code: str,
    output_path: str,
    speed: float = 1.0,
    ai_cfg: Optional[Dict[str, Any]] = None,
    ffmpeg_bin: str = "ffmpeg",
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Dict[str, Any]:
    """Synthesize long-form documents into seamless 48kHz audiobooks supporting Clones, VieNeu & Cloud TTS."""
    # 29/11/2026: Cloud-Only Dubbing applies to dubbing only — audiobooks keep
    # the classic Cloud -> VieNeu -> Edge-TTS fallback chain unchanged.
    if isinstance(ai_cfg, dict) and ai_cfg.get("cloud_only_dubbing"):
        ai_cfg = {**ai_cfg, "cloud_only_dubbing": False}
    ff = find_system_ffmpeg(ffmpeg_bin)
    chunks = _chunk_text_paragraphs(text, max_chars=1350)
    if not chunks:
        raise ValueError("Document contains no readable text to synthesize.")

    work_dir = tempfile.mkdtemp(prefix="pizza_audiobook_")
    sr = 48000
    pause_samples = np.zeros(int(0.32 * sr), dtype=np.float32)
    segments_pcm: List[np.ndarray] = []
    voice_used = "Neural Voice"

    try:
        total = len(chunks)
        for idx, chunk in enumerate(chunks):
            if progress_cb:
                pct = 15 + int((idx / max(1, total)) * 75)
                progress_cb(pct, f"Synthesizing chapter segment {idx + 1}/{total}...")
            part_wav = os.path.join(work_dir, f"part_{idx:04d}.wav")
            prev_t = chunks[idx - 1][-200:] if idx > 0 else ""
            next_t = chunks[idx + 1][:200] if idx + 1 < total else ""
            meta = synthesize_cue_or_text(
                chunk,
                voice_spec=voice_spec,
                lang_code=lang_code,
                out_wav_48k=part_wav,
                speed=speed,
                ai_cfg=ai_cfg,
                ffmpeg_bin=ff,
                prev_text=prev_t,
                next_text=next_t,
            )
            voice_used = meta.get("voice_used", voice_used)
            pcm, p_sr = sf.read(part_wav, dtype="float32", always_2d=False)
            if getattr(pcm, "ndim", 1) > 1:
                pcm = np.mean(pcm, axis=1)
            if p_sr != sr:
                import scipy.signal
                pcm = scipy.signal.resample_poly(pcm, sr, p_sr).astype(np.float32)
            segments_pcm.append(np.asarray(pcm, dtype=np.float32))
            if idx + 1 < total:
                segments_pcm.append(pause_samples)

        full_pcm = np.concatenate(segments_pcm) if segments_pcm else np.zeros(sr, dtype=np.float32)
        master_wav = os.path.join(work_dir, "audiobook_master_48k.wav")
        sf.write(master_wav, full_pcm, sr, subtype="PCM_16")

        if progress_cb:
            progress_cb(94, "Mastering final audiobook...")

        ext = os.path.splitext(output_path)[1].lower()
        af = "loudnorm=I=-16:TP=-1.5:LRA=11" if has_ffmpeg_filter(ff, "loudnorm") else "alimiter=limit=0.891"
        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", master_wav, "-af", af]
        if ext == ".wav":
            cmd.extend(["-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", output_path])
        else:
            cmd.extend(["-ar", "48000", "-c:a", "libmp3lame", "-b:a", "256k", output_path])
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW, check=False)
        if proc.returncode != 0 or not os.path.isfile(output_path):
            shutil.copy2(master_wav, output_path)

        return {
            "success": True,
            "audio_path": os.path.abspath(output_path),
            "duration": round(len(full_pcm) / float(sr), 2),
            "voice_used": voice_used,
            "chunks": total,
        }
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Studio 48kHz Stereo Dubbing DSP Helpers (Stem Separation, Silence Trim, Ducking)
# ---------------------------------------------------------------------------

def trim_pcm_silence_48k(
    pcm: np.ndarray,
    sr: int = 48000,
    thresh_db: float = -42.0,
    head_pad_sec: float = 0.035,
    tail_pad_sec: float = 0.065,
) -> np.ndarray:
    """Trim dead digital silence while preserving natural breath attack & consonant release."""
    if len(pcm) == 0:
        return pcm
    peak = float(np.max(np.abs(pcm)))
    if peak < 1e-4:
        return pcm
    thr = peak * (10.0 ** (thresh_db / 20.0))
    win = max(1, int(0.010 * sr))
    abs_p = np.abs(pcm)
    if len(abs_p) < win * 2:
        return pcm
    env = np.convolve(abs_p, np.ones(win, dtype=np.float32) / win, mode="same")
    active = np.flatnonzero(env > thr)
    if active.size == 0:
        return pcm
    s0 = max(0, int(active[0]) - int(head_pad_sec * sr))
    s1 = min(len(pcm), int(active[-1]) + int(tail_pad_sec * sr))
    out = pcm[s0:s1].copy()
    fade = min(int(0.010 * sr), len(out) // 6)
    if fade > 4:
        ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fade, dtype=np.float32)))
        out[:fade] *= ramp
        out[-fade:] *= ramp[::-1]
    return out


def _detect_speaker_gender_f0(mono_16k: np.ndarray, start_s: float, end_s: float, sr: int = 16000) -> str:
    """Estimate speaker gender ('male' | 'female') over segment window via autocorrelation F0."""
    i0 = max(0, int(start_s * sr))
    i1 = min(len(mono_16k), int(end_s * sr))
    seg = mono_16k[i0:i1]
    if len(seg) < int(0.18 * sr):
        return "male"
    step = int(0.03 * sr)
    win = int(0.04 * sr)
    min_lag = int(sr / 340)
    max_lag = int(sr / 75)
    pitches: List[float] = []
    for pos in range(0, min(len(seg) - win, sr * 5), step):
        fr = seg[pos : pos + win]
        rms = float(np.sqrt(np.mean(fr * fr)))
        if rms < 0.015:
            continue
        fr = fr - np.mean(fr)
        corr = np.correlate(fr, fr, mode="full")[win - 1 :]
        if corr[0] <= 1e-7 or max_lag >= len(corr):
            continue
        sub = corr[min_lag:max_lag]
        if len(sub) == 0:
            continue
        pk = int(np.argmax(sub)) + min_lag
        if corr[pk] / corr[0] > 0.34:
            pitches.append(sr / float(pk))
    if len(pitches) < 3:
        return "male"
    pitches.sort()
    med = pitches[len(pitches) // 2]
    return "female" if med >= 168.0 else "male"


def _separate_accompaniment_stem_48k(
    orig_stereo_48k: np.ndarray,
    orig_wav_path: str,
    tmp_dir: str,
    ffmpeg_bin: str,
) -> Tuple[np.ndarray, bool]:
    """
    Attempt neural stem separation (UVR MDX-Net via `audio_separator` or `demucs` if installed);
    otherwise construct a clean stereo accompaniment stem via Mid/Side Speech-Band Vocal Suppression
    that preserves 100% of stereo Side ambience, sub-190Hz bass, and >5.2kHz air while attenuating
    center-panned original vocals during speech cues.
    Returns `(accompaniment_stereo_48k, is_neural_stem)`.
    """
    # 1. Try `audio_separator` (ONNX MDX-Net) if installed + cached model available
    try:
        from audio_separator.separator import Separator  # type: ignore
        sep_dir = os.path.join(tmp_dir, "mdx_stems")
        os.makedirs(sep_dir, exist_ok=True)
        sep = Separator(output_dir=sep_dir, output_format="WAV", sample_rate=48000)
        sep.load_model(model_filename="UVR-MDX-NET-Inst_HQ_3.onnx")
        out_files = sep.separate(orig_wav_path)
        for f in out_files:
            fp = f if os.path.isabs(f) else os.path.join(sep_dir, f)
            if os.path.isfile(fp) and ("inst" in os.path.basename(fp).lower() or "no_vocal" in os.path.basename(fp).lower()):
                inst, sr_i = sf.read(fp, dtype="float32", always_2d=True)
                if sr_i == 48000 and inst.shape[1] >= 2:
                    return inst[:, :2], True
    except Exception as _err:
        sys.stderr.write(f"[WARN] tts_provider.py:L1751: {_err}\n")

    # 2. Try `demucs` CLI if installed in Python environment
    if shutil.which("demucs"):
        try:
            dem_dir = os.path.join(tmp_dir, "demucs_out")
            proc = subprocess.run(
                ["demucs", "--two-stems=vocals", "-n", "htdemucs", "-o", dem_dir, orig_wav_path],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=CREATE_NO_WINDOW, timeout=240, check=False,
            )
            if proc.returncode == 0:
                stem_name = os.path.splitext(os.path.basename(orig_wav_path))[0]
                no_voc = os.path.join(dem_dir, "htdemucs", stem_name, "no_vocals.wav")
                if os.path.isfile(no_voc):
                    inst, sr_i = sf.read(no_voc, dtype="float32", always_2d=True)
                    if sr_i != 48000:
                        import scipy.signal
                        inst = scipy.signal.resample_poly(inst, 48000, sr_i, axis=0).astype(np.float32)
                    if inst.shape[1] == 1:
                        inst = np.repeat(inst, 2, axis=1)
                    return inst[:, :2], True
        except Exception as _err:
            sys.stderr.write(f"[WARN] tts_provider.py:L1774: {_err}\n")

    # 3. Built-in Zero-Download Mid/Side Speech-Formant Vocal Suppressor (48kHz Stereo)
    # Decomposes L/R into Mid = 0.5*(L+R) and Side = 0.5*(L-R).
    # Keeps 100% of Side stereo music/Foley + sub-185Hz bass + >5400Hz treble in Mid,
    # while attenuating 185Hz-5400Hz center vocal formants by -17 dB during active dubbing cues!
    import scipy.signal

    left = orig_stereo_48k[:, 0]
    right = orig_stereo_48k[:, 1]
    mid = 0.5 * (left + right)
    side = 0.5 * (left - right)

    sos_bp = scipy.signal.butter(4, [185.0 / 24000.0, 5400.0 / 24000.0], btype="bandpass", output="sos")
    mid_vocal_band = scipy.signal.sosfiltfilt(sos_bp, mid).astype(np.float32)
    mid_clean = mid - (0.86 * mid_vocal_band)

    # Check if source was dual-mono (almost zero Side energy); if so, also gently attenuate vocal presence
    side_rms = float(np.sqrt(np.mean(side * side)) + 1e-9)
    mid_rms = float(np.sqrt(np.mean(mid * mid)) + 1e-9)
    if side_rms < mid_rms * 0.04:
        # Pure mono source: keep warm low-end & light ambience, suppress vocal band strongly
        mid_clean = mid - (0.93 * mid_vocal_band)

    inst_l = (mid_clean + side).astype(np.float32)
    inst_r = (mid_clean - side).astype(np.float32)
    return np.stack([inst_l, inst_r], axis=1), False


def _build_smooth_raised_cosine_envelope(
    total_samples: int,
    speech_spans: List[Tuple[int, int]],
    sr: int = 48000,
    duck_floor: float = 0.45,
    attack_sec: float = 0.12,
    release_sec: float = 0.42,
    bridge_gap_sec: float = 0.88,
) -> np.ndarray:
    """
    Build a click-free, zero-pumping gain envelope in [duck_floor, 1.0]:
    - Bridges inter-sentence pauses shorter than `bridge_gap_sec` so BGM never pumps in short breaths.
    - Smoothly ramps down with a 120ms raised-cosine curve before speech and ramps up over 420ms after speech.
    """
    env = np.ones(total_samples, dtype=np.float32)
    if not speech_spans or total_samples == 0:
        return env

    # Sort and merge spans separated by < bridge_gap_sec
    bridge_n = int(bridge_gap_sec * sr)
    sorted_spans = sorted((max(0, s), min(total_samples, e)) for s, e in speech_spans if e > s)
    if not sorted_spans:
        return env

    merged: List[List[int]] = [[sorted_spans[0][0], sorted_spans[0][1]]]
    for s, e in sorted_spans[1:]:
        if s - merged[-1][1] <= bridge_n:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])

    att_n = max(16, int(attack_sec * sr))
    rel_n = max(16, int(release_sec * sr))
    att_curve = duck_floor + (1.0 - duck_floor) * 0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, att_n, dtype=np.float32)))
    rel_curve = duck_floor + (1.0 - duck_floor) * 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, rel_n, dtype=np.float32)))

    for s, e in merged:
        env[s:e] = np.minimum(env[s:e], duck_floor)
        a0 = max(0, s - att_n)
        a_len = s - a0
        if a_len > 0:
            env[a0:s] = np.minimum(env[a0:s], att_curve[att_n - a_len :])
        r1 = min(total_samples, e + rel_n)
        r_len = r1 - e
        if r_len > 0:
            env[e:r1] = np.minimum(env[e:r1], rel_curve[:r_len])

    return env


# ---------------------------------------------------------------------------
# Core Frozen Contract #2: `render_studio_dubbing_mix`
# ---------------------------------------------------------------------------

def _detect_orig_onset_48k(mono: np.ndarray, start: float, end: float, sr: int = 48000) -> float:
    """Detect the true speech onset of the original audio inside [start, end].

    30/11/2026 sync fix (Ken order): subtitle starts usually lead the mouth by
    ~0.3s (measured median -0.34s on the Beats Studio Pro review, 30/11/2026).
    Anchoring the dub to the subtitle start makes the Vietnamese voice start
    early; anchor to the first real speech energy instead. Searches from
    start-0.30s so an onset slightly before the subtitle start is still found,
    but never returns earlier than start-0.05s. Falls back to `start` when the
    window is silent.
    """
    start = float(start)
    end = float(end)
    if mono is None or len(mono) == 0 or end <= start:
        return start
    search_from = max(0.0, start - 0.30)
    s0 = int(search_from * sr)
    s1 = min(len(mono), int(end * sr))
    if s1 - s0 < int(0.02 * sr):
        return start
    seg = np.asarray(mono[s0:s1], dtype=np.float32)
    peak = float(np.max(np.abs(seg))) if len(seg) else 0.0
    if peak <= 1e-4:
        return start
    frame = max(1, int(0.010 * sr))
    thr = max(0.015, 0.08 * peak)
    n_frames = len(seg) // frame
    if n_frames < 2:
        return start
    for f in range(n_frames - 1):
        w0 = seg[f * frame:(f + 1) * frame]
        w1 = seg[(f + 1) * frame:(f + 2) * frame]
        rms0 = float(np.sqrt(np.mean(w0 * w0))) if len(w0) else 0.0
        rms1 = float(np.sqrt(np.mean(w1 * w1))) if len(w1) else 0.0
        if rms0 > thr and rms1 > thr:
            onset = search_from + f * frame / float(sr)
            return max(start - 0.05, onset)
    return start


def _fit_tempo_for_slot(tts_dur: float, slot_dur: float, trailing_gap: float, max_tempo: Optional[float] = None) -> Optional[float]:
    """Two-way time-fit tempo for one cue. 30/11/2026 sync fix (Ken order).

    Old behaviour only ever sped cues up (and only when already late) — a TTS
    cue shorter than its slot ended early and left the mouth moving in silence
    (TTS is ~16% faster than the original speech). Now slow short cues down to
    fill the slot (floor 0.85x so the voice never sounds drugged) and speed
    long cues up (caps 1.28x / 1.36x as before). Returns None when the cue is
    already within ~3% of the slot (no pointless re-encode).

    01/12/2026 (Ken order): `max_tempo` raises the speed-up ceiling for
    language pairs where the dubbed voice is normally much longer than the
    original — Vietnamese dubbing Chinese dialogue (ZH_VI_MAX_TEMPO = 1.6x),
    because one Han character usually becomes several Vietnamese syllables.
    """
    if tts_dur <= 0 or slot_dur <= 0:
        return None
    ratio = tts_dur / slot_dur
    if 0.97 <= ratio <= 1.03:
        return None
    if max_tempo is not None:
        max_stretch = float(max_tempo)
    else:
        max_stretch = 1.36 if trailing_gap < 0.08 else 1.28
    return min(max(ratio, 0.85), max_stretch)


# ---------------------------------------------------------------------------
# iQIYI dubbing fix (01/12/2026, Ken order "sua het ca 5 muc luon").
# Root cause, proven by the 30/11/2026 investigation of the EP1 dub
# (REPORT-iqiyi-dub-sync-2026-11-30.md): the 1.0.8.1 sync fix did NOT cover
# this case because the fault was upstream of timing — the app translated
# Chinese dialogue with VinAI en2vi (an ENGLISH->Vietnamese model), so the
# Vietnamese voice read garbage ("ten khoi" in almost every line, "banh tau",
# "pickup", a stray Han character) far longer than its slot; the overflow
# then pushed every later cue late through the cursor. Mid/end of the film
# was actually in sync (median lag ~0s, no cumulative drift).
# ---------------------------------------------------------------------------

# Vietnamese dubbing a Chinese original needs a higher speed-up ceiling:
# one Han character usually becomes several Vietnamese syllables.
ZH_VI_MAX_TEMPO = 1.6

_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002a6df]")


def detect_source_script(texts) -> str:
    """'cjk' if any text contains CJK characters, 'latin' if any Latin
    letters, else 'unknown'. Used to route translation when Whisper did not
    report a source language."""
    has_cjk = False
    has_latin = False
    for t in texts or []:
        if not t:
            continue
        if _CJK_RE.search(t):
            has_cjk = True
        if re.search(r"[A-Za-z]", t):
            has_latin = True
    if has_cjk:
        return "cjk"
    if has_latin:
        return "latin"
    return "unknown"


def choose_translation_engine(source_lang, target_lang, texts=None) -> str:
    """Pick the offline translation engine for one batch. Returns "vinai"
    or "google".

    VinAI en2vi is an ENGLISH->Vietnamese model: it must only ever see
    English source. Anything else (Chinese/Japanese/Korean, or text whose
    script is CJK) goes to Google Translate (sl=auto), which detects the
    source language itself. When the source language is unknown we fall
    back to the script heuristic so an English batch still gets the
    offline model and a Chinese batch never does.
    """
    tl = (target_lang or "").lower()
    if not tl.startswith("vi"):
        return "google"
    src = (source_lang or "").strip().lower()
    if src.startswith("en"):
        return "vinai"
    if src:
        return "google"
    return "google" if detect_source_script(texts) == "cjk" else "vinai"


def is_garbage_translation(src, trans, target_lang="vi") -> bool:
    """True when a Vietnamese translation looks like model garbage.

    Signals (from the 30/11/2026 EP1 dub): stray source-script characters
    leaked into the translation, an untranslated passthrough, one token (or
    one two-word phrase) repeated over and over, or a runaway decode many
    times longer than its source. A healthy translation trips none of these.
    """
    if trans is None:
        return True
    tr = str(trans).strip()
    if not tr:
        return True
    s = str(src or "").strip()
    if (target_lang or "").lower().startswith("vi"):
        # Stray source-script characters leaked into a Vietnamese translation.
        if _CJK_RE.search(tr):
            return True
        # Untranslated passthrough: the "translation" is the source itself.
        if s and tr == s:
            return True
    words = [w for w in re.split(r"\s+", tr) if w]
    if not words:
        return True
    from collections import Counter

    def _clean(w):
        return w.lower().strip(".,!?;:\"'()[]")

    counts = Counter(_clean(w) for w in words)
    top_word, top_n = counts.most_common(1)[0]
    # One junk token in >=35% of the words (>=4 occurrences) — the "ten khoi"
    # signature of the EP1 dub. A healthy line never repeats one word like that.
    if top_word and top_n >= 4 and top_n / max(1, len(words)) >= 0.35:
        return True
    if len(words) > 1:
        bigrams = Counter(zip((_clean(w) for w in words), (_clean(w) for w in words[1:])))
        if bigrams:
            _, top_bi_n = bigrams.most_common(1)[0]
            if top_bi_n >= 4 and top_bi_n / max(1, len(words) - 1) >= 0.35:
                return True
    # Runaway length: VinAI caps at max_decoding_length tokens, so a garbage
    # decode can be many times longer than its source. For CJK source the
    # source is counted in characters (one Han character ~= one word);
    # Vietnamese is longer than Chinese but never 4x the character count.
    if _CJK_RE.search(s):
        src_len = len(re.sub(r"\s+", "", s))
        if src_len > 0 and len(words) > 4 * src_len:
            return True
    else:
        src_words = [w for w in re.split(r"\s+", s) if w]
        if src_words and len(words) > 3 * len(src_words):
            return True
    return False


def find_garbage_translation_indices(srcs, trans_list, target_lang="vi"):
    """Indices of translations that look like garbage (per-item check plus a
    batch rule). The batch rule catches the EP1 signature: one junk bigram
    showing up in >=50% of the batch (and >=5 lines) while the source lines
    share NO common word — i.e. the model is stuck repeating itself, not
    translating a repeated address (a legit repeated "Dai nhan" always maps
    from the same source word, so its sources share a token)."""
    bad = set()
    for i, (s, t) in enumerate(zip(srcs or [], trans_list or [])):
        if is_garbage_translation(s, t, target_lang):
            bad.add(i)
    n = len(trans_list or [])
    if n >= 5:
        from collections import defaultdict

        bigram_items = defaultdict(set)
        for i, t in enumerate(trans_list):
            ws = [w.lower().strip(".,!?;:\"'()[]") for w in str(t or "").split() if w]
            for bg in set(zip(ws, ws[1:])):
                bigram_items[bg].add(i)
        for _bg, items in bigram_items.items():
            if len(items) >= 5 and len(items) * 2 >= n:
                src_token_sets = []
                for i in items:
                    src_txt = str(srcs[i] or "")
                    if _CJK_RE.search(src_txt):
                        src_token_sets.append(set(src_txt))
                    else:
                        src_token_sets.append(set(src_txt.lower().split()))
                shared = set.intersection(*src_token_sets) if src_token_sets else set()
                if not shared:
                    bad.update(items)
    return sorted(bad)


def _split_seg_on_gaps(seg, words, max_gap):
    """Split one Whisper segment at inter-word silences wider than max_gap.
    Text is rebuilt from the word strings (no separator for CJK text, one
    space otherwise) so the translation input stays intact."""
    pieces = []
    cur = [words[0]]
    for w in words[1:]:
        if float(w.get("start", 0.0)) - float(cur[-1].get("end", 0.0)) > max_gap:
            pieces.append(cur)
            cur = [w]
        else:
            cur.append(w)
    pieces.append(cur)
    joiner = "" if _CJK_RE.search(seg.get("text", "")) else " "
    out = []
    for p in pieces:
        piece = dict(seg)
        piece["start"] = float(p[0].get("start", seg["start"]))
        piece["end"] = float(p[-1].get("end", seg["end"]))
        piece["text"] = joiner.join(str(w.get("word", "")) for w in p).strip()
        piece["words"] = p
        piece["word_start"] = float(p[0].get("start", piece["start"]))
        piece["has_word_ts"] = True
        out.append(piece)
    return out


def _cap_seg_duration(seg, max_dur):
    """Cap one cue at ~max_dur seconds by cutting at the largest internal
    word gap (or, when the speech is continuous, at the word nearest the
    cap). Recurses until every piece fits."""
    words = seg.get("words") or []
    dur = float(seg.get("end", 0.0)) - float(seg.get("start", 0.0))
    if dur <= max_dur or len(words) < 2:
        return [seg]
    best_gap = -1.0
    best_idx = -1
    for i in range(1, len(words)):
        gap = float(words[i].get("start", 0.0)) - float(words[i - 1].get("end", 0.0))
        if gap > best_gap:
            best_gap = gap
            best_idx = i
    if best_gap > 0.30:
        cut = best_idx
    else:
        # Continuous speech: cut at the word whose end is nearest max_dur.
        start = float(seg.get("start", 0.0))
        cut = min(
            range(1, len(words)),
            key=lambda i: abs(float(words[i].get("end", 0.0)) - (start + max_dur)),
        )
    left = _split_seg_on_gaps(seg, words[:cut], 1e9)
    right = _split_seg_on_gaps(seg, words[cut:], 1e9)
    out = []
    for p in left + right:
        out.extend(_cap_seg_duration(p, max_dur))
    return out


def split_long_dub_segments(segs, max_gap=0.8, max_dur=8.0):
    """Split Whisper segments at long inter-word silences and cap one cue at
    ~8s. 01/12/2026 (Ken order): on long multi-speaker film audio
    Whisper+VAD merges several turns into one 18-20s segment (and invents
    1-word 'phantom' segments spanning music) — the dub then speaks one
    long block straight across the silences. Split on word gaps > max_gap,
    drop single-word segments longer than 6s, and never let one cue exceed
    ~max_dur. Segments without word timestamps pass through unchanged.
    Two speakers are never merged back together afterwards: the merge step
    only joins segments with the same detected gender and a gap <= 0.35s,
    and a split gap is always > 0.8s."""
    out = []
    for s in segs or []:
        words = s.get("words") or []
        if not words:
            out.append(s)
            continue
        dur = float(s.get("end", 0.0)) - float(s.get("start", 0.0))
        if len(words) <= 1 and dur > 6.0:
            sys.stderr.write(
                "[WARN] Dubbing: dropping phantom segment "
                f"({dur:.1f}s, 1 word: {words[0].get('word', '')!r})\n"
            )
            continue
        for piece in _split_seg_on_gaps(s, words, max_gap):
            out.extend(_cap_seg_duration(piece, max_dur))
    return out


def evaluate_dub_sync(orig_segs, dub_segs, windows=None):
    """Score a finished dub against the original dialogue. Matches each
    original segment inside the sampled windows to the nearest dubbed
    segment and returns coverage + median |lag|. Thresholds come from the
    30/11/2026 EP1 investigation: WARN when coverage < 0.70 or median
    |lag| > 0.5s. Pure function — the caller transcribes the dub audio
    and passes both segment lists."""
    if not orig_segs:
        return {"checked": 0, "matched": 0, "coverage": 0.0,
                "median_abs_lag": None, "status": "SKIP",
                "reason": "no original segments"}
    checked = []
    for s in orig_segs:
        st = float(s.get("start", 0.0))
        if windows and not any(w0 <= st < w1 for (w0, w1) in windows):
            continue
        checked.append(s)
    if not checked:
        return {"checked": 0, "matched": 0, "coverage": 0.0,
                "median_abs_lag": None, "status": "SKIP",
                "reason": "no original segments in sampled windows"}
    lags = []
    matched = 0
    for s in checked:
        st = float(s.get("start", 0.0))
        best = None
        for d in dub_segs or []:
            dt = float(d.get("start", 0.0))
            if best is None or abs(dt - st) < abs(best - st):
                best = dt
        if best is not None and abs(best - st) <= 3.0:
            matched += 1
            lags.append(abs(best - st))
    coverage = matched / max(1, len(checked))
    med = float(np.median(lags)) if lags else None
    status = "OK" if (coverage >= 0.70 and (med is None or med <= 0.5)) else "WARN"
    return {"checked": len(checked), "matched": matched,
            "coverage": round(coverage, 3),
            "median_abs_lag": (round(med, 3) if med is not None else None),
            "status": status}


# ---------------------------------------------------------------------------
# Dub sidecars: SRT + JSON manifest (01/12/2026, Ken order)
# ---------------------------------------------------------------------------
# After every successful dub the app saves two files next to the dubbed
# video (`<stem>_dub_<lang>.srt` + `<stem>_dub_<lang>.json`) so a later
# re-dub of the same video with a different voice can reuse the saved
# translation instead of transcribing + translating from scratch. The SRT
# is the human-readable / editable subtitle file; the JSON manifest is
# what the app reuses (timings, original + translated text, gender,
# source language, engine, voice). Loading never raises: a missing or
# corrupt sidecar falls back to the full pipeline, never crashes a job.

DUB_SIDECAR_SCHEMA_VERSION = 1


def _norm_lang_code(code):
    """Normalize a language code for comparison ('zh-CN' == 'zh')."""
    return (code or "").strip().lower().replace("_", "-").split("-")[0]


def format_srt_timestamp(sec):
    """SRT timestamp `HH:MM:SS,mmm` (same math as the burn-in writer)."""
    sec = max(0.0, float(sec))
    return (f"{int(sec // 3600):02d}:{int((sec % 3600) // 60):02d}:"
            f"{int(sec % 60):02d},{min(999, int(round((sec - int(sec)) * 1000))):03d}")


def _seg_srt_span(s):
    """(start, end) used for captions: the dubbed voice timeline when the
    mix already placed the cue, else the original segment span."""
    st = float(s.get("dub_start", s.get("start", 0.0)))
    en = float(s.get("dub_end", s.get("end", 0.0)))
    st = max(0.0, st)
    en = max(st, en)
    return st, en


def build_dub_srt_text(segs):
    """Standard SRT text for the dubbed dialogue. One entry per segment
    that has translated text, numbered from 1. Only `trans_text` is used
    — a segment without a translation is skipped, never subtitled in
    the source language. Shared by the burn-in captions and the saved
    sidecar so both always agree (byte-identical to the old burn-in
    writer: each entry ends with a blank line)."""
    lines = []
    idx = 0
    for s in segs or []:
        txt = (s.get("trans_text") or "").strip()
        if not txt:
            continue
        idx += 1
        st, en = _seg_srt_span(s)
        lines.append(
            f"{idx}\n{format_srt_timestamp(st)} --> {format_srt_timestamp(en)}\n{txt}\n"
        )
    return "".join(line + "\n" for line in lines)


_SRT_TS_RE = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)")


def _parse_srt_timestamp(tok):
    m = _SRT_TS_RE.match((tok or "").strip())
    if not m:
        return None
    h, mi, s, ms = (int(x) for x in m.groups())
    return h * 3600 + mi * 60 + s + ms / 1000.0


def parse_srt_text(text):
    """Parse SRT text into segments [{start, end, text, trans_text}].
    Tolerates CRLF, a missing index line, missing trailing blank line,
    and multi-line cue text (kept joined with newlines). The SRT carries
    the translated (target-language) text, so both ``text`` and
    ``trans_text`` are set to it — the dub mix synthesizes ``text``."""
    if not text:
        return []
    norm = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    segs = []
    for block in norm.split("\n\n"):
        if not block.strip():
            continue
        lines = block.split("\n")
        ts_idx = None
        for i, ln in enumerate(lines):
            if "-->" in ln:
                ts_idx = i
                break
        if ts_idx is None:
            continue
        parts = lines[ts_idx].split("-->")
        st = _parse_srt_timestamp(parts[0])
        en = _parse_srt_timestamp(parts[1]) if len(parts) > 1 else None
        if st is None or en is None or en <= st:
            continue
        txt = "\n".join(lines[ts_idx + 1:]).strip()
        if not txt:
            continue
        segs.append({"start": st, "end": en, "text": txt, "trans_text": txt,
                     "orig_text": "", "gender": None})
    return segs


def dub_sidecar_paths(out_path):
    """(srt_path, json_path) next to a dubbed video: same stem, .srt/.json."""
    base, _ext = os.path.splitext(out_path)
    return base + ".srt", base + ".json"


def _manifest_segment(s):
    """One manifest segment. `text` is the ORIGINAL source dialogue (the
    script snapshots it into `orig_text` before translating); `trans_text`
    is the dubbed language. `dub_start`/`dub_end` record where the voice
    actually landed in the last mix (reference only — a re-dub recomputes
    them from `start`/`end`)."""
    st = max(0.0, float(s.get("start", 0.0)))
    en = max(st, float(s.get("end", st)))
    seg = {
        "start": round(st, 3),
        "end": round(en, 3),
        "text": (s.get("orig_text") or "").strip(),
        "trans_text": (s.get("trans_text") or s.get("text") or "").strip(),
        "gender": (s.get("gender") or "auto"),
    }
    if s.get("word_start") is not None:
        try:
            seg["word_start"] = round(float(s["word_start"]), 3)
        except (TypeError, ValueError) as _err:
            sys.stderr.write(f"[WARN] tts_provider.py:L2334: {_err}\n")
    if s.get("dub_start") is not None:
        seg["dub_start"] = round(float(s["dub_start"]), 3)
    if s.get("dub_end") is not None:
        seg["dub_end"] = round(float(s["dub_end"]), 3)
    if s.get("dub_trimmed"):
        seg["dub_trimmed"] = True
    if s.get("dub_dropped"):
        seg["dub_dropped"] = True
    return seg


def save_dub_sidecars(out_path, segs, meta):
    """Save the SRT + JSON manifest next to a finished dubbed video.
    Returns (srt_path, json_path). Raises on I/O or JSON errors — the
    caller logs a warning and never fails the dub job over a sidecar."""
    from datetime import datetime, timezone

    srt_path, json_path = dub_sidecar_paths(out_path)
    kept = [s for s in (segs or [])
            if (s.get("trans_text") or "").strip()]
    if not kept:
        raise ValueError("no translated segments to save as sidecars")
    meta = meta or {}
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write(build_dub_srt_text(kept))
    manifest = {
        "schema_version": DUB_SIDECAR_SCHEMA_VERSION,
        "app": "Pizza Converter",
        "app_version": meta.get("app_version") or "",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_video": meta.get("source_video") or "",
        "source_lang": meta.get("source_lang") or "",
        "target_lang": meta.get("target_lang") or "",
        "translation_engine": meta.get("translation_engine") or "",
        "dub_voice": meta.get("dub_voice") or "",
        "segments": [_manifest_segment(s) for s in kept],
    }
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    return srt_path, json_path


def _normalize_manifest_segments(raw_segs):
    """Validate + normalize manifest segments into dub-ready dicts
    (`text` = the translated text, which is what the mixer synthesizes).
    Returns None when the list is unusable."""
    out = []
    for raw in raw_segs or []:
        if not isinstance(raw, dict):
            return None
        try:
            st = float(raw.get("start"))
            en = float(raw.get("end"))
        except (TypeError, ValueError):
            return None
        tr = (raw.get("trans_text") or raw.get("text") or "").strip()
        if not tr or en <= st:
            return None
        seg = {
            "start": st,
            "end": en,
            "text": tr,
            "trans_text": tr,
            "orig_text": (raw.get("text") or "").strip(),
            "gender": (raw.get("gender") or "auto"),
        }
        if raw.get("word_start") is not None:
            try:
                seg["word_start"] = float(raw["word_start"])
            except (TypeError, ValueError) as _err:
                sys.stderr.write(f"[WARN] tts_provider.py:L2405: {_err}\n")
        out.append(seg)
    return out or None


def load_dub_sidecar(out_path, target_lang):
    """Load a saved dub translation for `out_path` so a re-dub can skip
    STT + translation and only re-synthesize the voice.

    Tries the JSON manifest first, then the SRT alone (SRT segments carry
    no original text / gender / source language). Returns a dict with
    `source` ("json" or "srt"), `segments` and the manifest metadata, or
    None when nothing usable exists. Never raises — a corrupt sidecar
    falls back to translating from scratch, never crashes the job.
    """
    try:
        srt_path, json_path = dub_sidecar_paths(out_path)
        if os.path.isfile(json_path):
            try:
                with open(json_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    ver = data.get("schema_version")
                    if ver is not None and int(ver) > DUB_SIDECAR_SCHEMA_VERSION:
                        sys.stderr.write(
                            "[WARN] Dub sidecar schema_version "
                            f"{ver} is newer than supported "
                            f"{DUB_SIDECAR_SCHEMA_VERSION}; ignoring manifest.\n"
                        )
                    else:
                        want = _norm_lang_code(target_lang)
                        got = _norm_lang_code(data.get("target_lang"))
                        if got and want and got != want:
                            # The manifest says this translation is for a
                            # different target language — and the SRT next
                            # to it is the same translation, so it must
                            # NOT be reused either. Translate from scratch.
                            sys.stderr.write(
                                "[WARN] Dub sidecar target language mismatch "
                                f"({data.get('target_lang')} != {target_lang}); "
                                "ignoring manifest and SRT.\n"
                            )
                            return None
                        else:
                            segs = _normalize_manifest_segments(data.get("segments"))
                            if segs:
                                return {
                                    "source": "json",
                                    "segments": segs,
                                    "source_lang": (data.get("source_lang") or ""),
                                    "target_lang": (data.get("target_lang") or target_lang),
                                    "translation_engine": (data.get("translation_engine") or ""),
                                    "dub_voice": (data.get("dub_voice") or ""),
                                    "created_at": (data.get("created_at") or ""),
                                    "json_path": json_path,
                                    "srt_path": srt_path,
                                }
                            sys.stderr.write(
                                "[WARN] Dub sidecar manifest has no usable "
                                "segments; ignoring.\n"
                            )
            except Exception as e:
                sys.stderr.write(
                    f"[WARN] Dub sidecar manifest unreadable ({e}); trying SRT.\n"
                )
        if os.path.isfile(srt_path):
            try:
                with open(srt_path, "r", encoding="utf-8") as f:
                    parsed = parse_srt_text(f.read())
                if parsed:
                    segs = []
                    for p in parsed:
                        segs.append({
                            "start": p["start"],
                            "end": p["end"],
                            "text": p["trans_text"],
                            "trans_text": p["trans_text"],
                            "orig_text": "",
                            "gender": "auto",
                        })
                    return {
                        "source": "srt",
                        "segments": segs,
                        "source_lang": "",
                        "target_lang": target_lang,
                        "translation_engine": "",
                        "dub_voice": "",
                        "created_at": "",
                        "json_path": json_path,
                        "srt_path": srt_path,
                    }
            except Exception as e:
                sys.stderr.write(
                    f"[WARN] Dub sidecar SRT unreadable ({e}); "
                    "translating from scratch.\n"
                )
    except Exception as e:
        sys.stderr.write(
            f"[WARN] Dub sidecar lookup failed ({e}); translating from scratch.\n"
        )
    return None


# ---------------------------------------------------------------------------
# Existing subtitle auto-read for review + burn captions (08/12/2026)
# ---------------------------------------------------------------------------
# Ken order 08/12/2026: if a usable SRT already sits next to the input
# video, AI Video Review and burn-captions use it automatically (no dialog)
# instead of always running Whisper.  Candidate names follow the app's own
# subtitle/dub output naming (`<stem>.srt`, `<stem>_<lang>.srt`,
# `<stem>_dub_<lang>.srt`) plus the common external `<stem>.<lang>.srt`.
# A generic exact-stem SRT is treated as the source transcript; a
# target-language-tagged SRT is already translated.  Loading never raises:
# missing/corrupt/empty/out-of-range files fall back to Whisper, exactly
# like the dub-sidecar philosophy above.


def _subtitle_lang_variants(target_lang):
    raw = str(target_lang or "").strip().lower().replace("_", "-")
    variants = []
    for value in (raw, _norm_lang_code(raw)):
        if value and value not in variants:
            variants.append(value)
    return variants


def existing_subtitle_candidates(in_path, target_lang=None,
                                 prefer_target_language=False):
    """Ordered SRT candidates next to `in_path`.

    Each candidate is {path, inferred_lang, already_target, kind}.
    Review prefers the exact-stem source transcript first; burn prefers a
    target-language file first so an already-translated subtitle is not
    translated again.  With no target language only the exact stem is
    considered, so an unrelated language file is never picked silently.
    """
    try:
        base, _ext = os.path.splitext(str(in_path or ""))
        if not base:
            return []
        stem = os.path.basename(base)
        target = _norm_lang_code(target_lang)
        variants = _subtitle_lang_variants(target_lang)

        exact_inferred = ""
        exact_already = False
        if target:
            low_stem = stem.lower()
            for variant in variants:
                if low_stem.endswith(("_dub_" + variant, "_" + variant,
                                      "." + variant)):
                    exact_inferred = target
                    exact_already = True
                    break
        exact = {
            "path": base + ".srt",
            "inferred_lang": exact_inferred,
            "already_target": exact_already,
            "kind": "exact",
        }
        if exact_already:
            return [exact]

        target_candidates = []
        for variant in variants:
            target_candidates.extend([
                {
                    "path": f"{base}_{variant}.srt",
                    "inferred_lang": target,
                    "already_target": True,
                    "kind": "target_underscore",
                },
                {
                    "path": f"{base}.{variant}.srt",
                    "inferred_lang": target,
                    "already_target": True,
                    "kind": "target_dot",
                },
                {
                    "path": f"{base}_dub_{variant}.srt",
                    "inferred_lang": target,
                    "already_target": True,
                    "kind": "dub_sidecar",
                },
            ])

        ordered = (target_candidates + [exact]
                   if prefer_target_language else [exact] + target_candidates)
        deduped = []
        seen = set()
        for cand in ordered:
            key = os.path.normcase(os.path.abspath(cand["path"]))
            if key in seen:
                continue
            seen.add(key)
            deduped.append(cand)
        return deduped
    except Exception:
        return []


def _clean_existing_subtitle_text(text):
    import html

    txt = html.unescape(str(text or ""))
    txt = re.sub(r"\{[^}]*\}", " ", txt)
    txt = re.sub(r"<[^>]+>", " ", txt)
    return re.sub(r"\s+", " ", txt).strip()


def _existing_subtitle_words(text, start, end):
    """Even word timings for an SRT cue (SRT has no word timestamps)."""
    tokens = [t for t in str(text or "").split() if t]
    if len(tokens) <= 1 and len(text or "") > 4:
        tokens = [text[i:i + 3] for i in range(0, len(text), 3)]
    if not tokens:
        return []
    step = max(0.01, float(end) - float(start)) / float(len(tokens))
    return [
        {
            "word": token,
            "start": float(start) + idx * step,
            "end": float(start) + (idx + 1) * step,
        }
        for idx, token in enumerate(tokens)
    ]


def _read_existing_subtitle_text(path):
    with open(path, "rb") as f:
        data = f.read()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    for encoding in ("utf-8-sig", "cp1258", "cp1252"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def load_existing_subtitles(in_path, target_lang=None, duration=None,
                            prefer_target_language=False):
    """Load the first usable SRT next to `in_path`, or None.

    Returns {path, inferred_lang, already_target, kind, segments}; each
    segment is {start, end, text, orig_text, trans_text, words}.  A
    generic exact-stem file is the source transcript (`trans_text` empty);
    a target-tagged file is already translated (`trans_text` filled).
    Never raises: unusable candidates are logged and skipped, and None
    tells the caller to fall back to Whisper.
    """
    try:
        dur = None
        try:
            if duration is not None and float(duration) > 0:
                dur = float(duration)
        except (TypeError, ValueError):
            dur = None

        for cand in existing_subtitle_candidates(
                in_path, target_lang,
                prefer_target_language=prefer_target_language):
            path = cand["path"]
            if not os.path.isfile(path):
                continue
            try:
                parsed = parse_srt_text(_read_existing_subtitle_text(path))
                segments = []
                for raw in parsed or []:
                    text = _clean_existing_subtitle_text(raw.get("text"))
                    try:
                        start = max(0.0, float(raw.get("start")))
                        end = float(raw.get("end"))
                    except (TypeError, ValueError):
                        continue
                    if not text or end <= start or start > 86400.0:
                        continue
                    if dur is not None:
                        if start >= dur:
                            continue
                        end = min(end, dur)
                        if end <= start:
                            continue
                    segments.append({
                        "start": start,
                        "end": end,
                        "text": text,
                        "orig_text": text,
                        "trans_text": text if cand["already_target"] else "",
                        "words": _existing_subtitle_words(text, start, end),
                    })
                segments.sort(key=lambda s: (s["start"], s["end"]))
                if segments:
                    return {
                        "path": path,
                        "inferred_lang": cand["inferred_lang"],
                        "already_target": bool(cand["already_target"]),
                        "kind": cand["kind"],
                        "segments": segments,
                    }
                sys.stderr.write(
                    "[WARN] Existing subtitle file has no usable cues: "
                    f"{path}; trying next candidate / Whisper fallback.\n"
                )
            except Exception as e:
                sys.stderr.write(
                    "[WARN] Existing subtitle file unreadable "
                    f"({path}: {e}); trying next candidate / Whisper fallback.\n"
                )
    except Exception as e:
        sys.stderr.write(
            f"[WARN] Existing subtitle lookup failed ({e}); "
            "falling back to Whisper.\n"
        )
    return None


def _trim_pcm_to_seconds(pcm, seconds, sr):
    """Trim PCM to `seconds` with a 40ms fade-out so a cut cue never clicks."""
    n = int(max(0.0, float(seconds)) * sr)
    if n <= 0:
        return np.asarray(pcm[:0], dtype=np.float32)
    out = np.asarray(pcm[:n], dtype=np.float32).copy()
    fade = min(len(out), int(0.04 * sr))
    if fade > 1:
        ramp = np.linspace(1.0, 0.0, fade, dtype=np.float32)
        out[-fade:] *= ramp
    return out


_VAD_STATE = {"checked": False, "available": False}


def _silero_vad_available():
    """True only when a LOCAL Silero VAD model file is present.

    01/12/2026: Silero VAD would need torch (~2 GB) which the app does not
    bundle, and downloading a model at dub time is not acceptable — so the
    VAD path is only used when the user has dropped a `silero_vad.jit`
    model into the app models folder. Otherwise the Whisper first-word
    timestamp is the anchor (see detect_dub_onset).
    """
    if _VAD_STATE["checked"]:
        return _VAD_STATE["available"]
    _VAD_STATE["checked"] = True
    try:
        import torch  # noqa: F401  (only probed, never required)
        for base in (os.environ.get("APPDATA", ""), os.path.expanduser("~")):
            if base and os.path.isfile(os.path.join(
                base, "NeelFlow.PizzaConverter", "models", "silero_vad.jit"
            )):
                _VAD_STATE["available"] = True
                break
    except Exception:
        _VAD_STATE["available"] = False
    return _VAD_STATE["available"]


def _detect_onset_silero(orig_mono, start, end, sr=48000):
    """First speech onset in [start, end] via a local Silero VAD JIT model.
    Returns None on any failure so the caller falls back silently."""
    try:
        import torch

        model_path = None
        for base in (os.environ.get("APPDATA", ""), os.path.expanduser("~")):
            cand = os.path.join(base, "NeelFlow.PizzaConverter", "models", "silero_vad.jit") if base else ""
            if cand and os.path.isfile(cand):
                model_path = cand
                break
        if not model_path:
            return None
        model = torch.jit.load(model_path)
        model.eval()
        s0 = max(0, int(float(start) * sr))
        s1 = min(len(orig_mono), int(float(end) * sr))
        if s1 - s0 < int(0.5 * sr):
            return None
        audio = torch.from_numpy(np.asarray(orig_mono[s0:s1], dtype=np.float32))
        with torch.no_grad():
            stamps = model(audio, sr)  # type: ignore[operator]
        if not stamps:
            return None
        first = stamps[0]
        onset = float(start) + float(first.get("start", 0)) / float(sr)
        return max(float(start) - 0.05, onset)
    except Exception:
        return None


def detect_dub_onset(orig_mono, start, end, sr=48000, word_start=None):
    """Anchor for one dub cue (01/12/2026, Ken order).

    Priority: (1) the first Whisper word timestamp of the segment — the
    most accurate anchor available, because it is the ASR alignment of the
    actual spoken word, not raw energy; the 30/11/2026 EP1 investigation
    showed the energy threshold misfires on music/Foley in film audio
    (jitter +/-1-3s per cue). (2) Silero VAD when a local model file
    exists (see _silero_vad_available). (3) The legacy energy-threshold
    detector, kept for segments without word timestamps.
    """
    if word_start is not None:
        try:
            ws = float(word_start)
        except (TypeError, ValueError):
            ws = None
        if ws is not None and ws >= 0.0:
            return max(float(start) - 0.05, ws)
    if _silero_vad_available():
        onset = _detect_onset_silero(orig_mono, start, end, sr)
        if onset is not None:
            return onset
    return _detect_orig_onset_48k(orig_mono, start, end, sr=sr)



def render_studio_dubbing_mix(
    in_video_or_wav: str,
    segs: List[Dict[str, Any]],
    lang_code: str,
    dub_voice: str,
    out_wav_48k: str,
    tmp_dir: str,
    ai_cfg: Optional[Dict[str, Any]] = None,
    ffmpeg_bin: str = "ffmpeg",
    progress_cb: Optional[Callable[[int, str], None]] = None,
    source_lang: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    End-to-end 48kHz Stereo Studio Video Dubbing Audio Renderer:
    1. Extracts lossless 48kHz Stereo PCM from source media (verifying audio stream presence).
    2. Separates/suppresses original vocals while preserving stereo music, bass, air & Foley.
    3. Detects per-speaker gender when `dub_voice == "auto"`, and synthesizes each cue at natural
       1.0x prosody into lossless 48kHz PCM WAV (Cloud TTS -> Cached-Latent VieNeu -> Edge-TTS).
    4. Aligns cues with Elastic Slot Borrowing + formant-preserving `rubberband` time-fit (`<= 1.28x`,
       NEVER double-compressing and NEVER chopping sentences mid-word!). Cues are
       anchored to the DETECTED original speech onset (30/11/2026 sync fix) and
       time-fit TWO-WAY: short cues are slowed down to 0.85x min to fill their
       slot, long cues are sped up as before.
    5. Mixes centered stereo dialogue over smoothly ducked stereo accompaniment (120ms/420ms raised-cosine
       ramps with 880ms pause bridging) and masters to EBU R128 (`-16 LUFS / -1.5 dBTP`).
    6. Returns updated `segs` with exact `dub_start` & `dub_end` timestamps for frame-accurate captions.
    """
    if not segs:
        raise RuntimeError("No speech dialogue segments found to dub.")

    ff = find_system_ffmpeg(ffmpeg_bin)
    cfg = ai_cfg if isinstance(ai_cfg, dict) else read_stdin_ai_payload()
    os.makedirs(tmp_dir, exist_ok=True)
    sr = 48000

    if progress_cb:
        progress_cb(42, "Extracting 48kHz stereo source audio & separating vocal stem...")

    orig_48k_path = os.path.join(tmp_dir, "orig_source_48k_stereo.wav")
    r_ext = subprocess.run(
        [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-i", in_video_or_wav,
            "-vn", "-ar", str(sr), "-ac", "2", "-c:a", "pcm_s16le",
            orig_48k_path,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=CREATE_NO_WINDOW,
        check=False,
    )
    if r_ext.returncode != 0 or not os.path.isfile(orig_48k_path) or os.path.getsize(orig_48k_path) < 1024:
        err_txt = (r_ext.stderr or b"").decode("utf-8", errors="ignore").strip()
        raise RuntimeError(f"Source media has no readable audio track to dub ({err_txt or 'empty audio'}).")

    orig_stereo, _ = sf.read(orig_48k_path, dtype="float32", always_2d=True)
    if orig_stereo.shape[1] == 1:
        orig_stereo = np.repeat(orig_stereo, 2, axis=1)
    else:
        orig_stereo = orig_stereo[:, :2]
    total_samples = orig_stereo.shape[0]

    # Accompaniment stem separation / Mid-Side vocal suppression
    bgm_stem_stereo, has_neural_stem = _separate_accompaniment_stem_48k(
        orig_stereo, orig_48k_path, tmp_dir, ff
    )

    # Auto gender detection if dub_voice is "auto" or empty
    dv_clean = str(dub_voice or "auto").strip()
    if dv_clean.lower() in ("", "auto"):
        mono_16k = np.mean(orig_stereo[::3, :], axis=1).astype(np.float32)
        spk_votes: Dict[str, List[str]] = {}
        for idx, s in enumerate(segs):
            g = s.get("gender") or _detect_speaker_gender_f0(mono_16k, float(s.get("start", 0.0)), float(s.get("end", 1.0)))
            s["gender"] = g
            spk = str(s.get("speaker") or "")
            if spk:
                spk_votes.setdefault(spk, []).append(g)
        for spk, votes in spk_votes.items():
            f_cnt = sum(1 for v in votes if v == "female")
            maj = "female" if f_cnt > len(votes) / 2.0 else "male"
            for s in segs:
                if str(s.get("speaker") or "") == spk:
                    s["gender"] = maj

    # Synthesize all cues at natural 1.0x rate (parallel batches of 4 for network TTS, serialized inside VieNeu lock)
    total_cues = len(segs)
    synth_sem = threading.Semaphore(4)

    def _synth_worker(idx_and_seg: Tuple[int, Dict[str, Any]]) -> None:
        idx, s = idx_and_seg
        txt = str(s.get("text") or "").strip()
        if not txt:
            return
        cue_voice = dv_clean if dv_clean.lower() not in ("", "auto") else str(s.get("gender") or "male")
        prev_t = str(segs[idx - 1].get("text") or "") if idx > 0 else ""
        next_t = str(segs[idx + 1].get("text") or "") if idx + 1 < total_cues else ""
        cue_wav = os.path.join(tmp_dir, f"cue_raw48k_{idx:04d}.wav")
        with synth_sem:
            try:
                synthesize_cue_or_text(
                    txt,
                    voice_spec=cue_voice,
                    lang_code=lang_code,
                    out_wav_48k=cue_wav,
                    speed=1.0,  # Natural 1.0x prosody first — NEVER double-compress!
                    pitch_st=0.0,
                    ai_cfg=cfg,
                    ffmpeg_bin=ff,
                    prev_text=prev_t,
                    next_text=next_t,
                    stability=82,
                )
                if os.path.isfile(cue_wav) and os.path.getsize(cue_wav) > 256:
                    s["cue_wav_48k"] = cue_wav
            except Exception as e:
                sys.stderr.write(f"[WARN] Dubbing cue {idx} synthesis error: {e}\n")

    from concurrent.futures import ThreadPoolExecutor, as_completed
    done_cnt = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(_synth_worker, (i, seg)) for i, seg in enumerate(segs)]
        for fut in as_completed(futs):
            _ = fut.result()
            done_cnt += 1
            if progress_cb and (done_cnt % 3 == 0 or done_cnt == total_cues):
                pct = 46 + int((done_cnt / max(1, total_cues)) * 32)
                progress_cb(pct, f"Synthesized studio voice cue {done_cnt}/{total_cues}...")

    # Cloud-Only Dubbing (29/11/2026): per-cue synthesis errors are swallowed
    # in _synth_worker above, so enforce the abort here — never ship a dubbed
    # video with silent cues when the user asked for cloud only.
    if bool(cfg.get("cloud_only_dubbing")):
        failed_cues = [
            idx for idx, s in enumerate(segs)
            if not s.get("cue_wav_48k") or not os.path.isfile(s["cue_wav_48k"])
        ]
        if failed_cues:
            raise RuntimeError(
                "Cloud-only dubbing is ON and cloud TTS failed for "
                f"{len(failed_cues)} of {total_cues} cue(s) (first failed cue #{failed_cues[0] + 1}). "
                "No local voice was used; dubbing stopped. "
                "Check your cloud key / network and retry, or turn off Cloud-Only Dubbing."
            )

    # Elastic Slot Borrowing + Formant-Preserving Time-Fit (`rubberband` <= 1.28x, ZERO mid-word truncation)
    if progress_cb:
        progress_cb(80, "Aligning lip-sync timing & mixing 48kHz stereo soundtrack...")

    dub_mono = np.zeros(total_samples + sr * 4, dtype=np.float32)
    speech_spans: List[Tuple[int, int]] = []
    cursor_sample = 0

    # 01/12/2026 (Ken order): Vietnamese dubbing Chinese dialogue gets a
    # higher time-fit ceiling (ZH_VI_MAX_TEMPO) — one Han character usually
    # becomes several Vietnamese syllables, so the 1.28x/1.36x caps cannot
    # fit the cue into its slot and the overflow cascades.
    pair_max_tempo = (
        ZH_VI_MAX_TEMPO
        if (source_lang or "").lower().startswith("zh")
        and (lang_code or "").lower().startswith("vi")
        else None
    )

    # Pre-load & parallel formant-preserving Time-Fit (`rubberband`) using 6 workers (6x faster on long videos)
    preloaded_pcm: dict = {}
    # 30/11/2026 sync fix: mono original for onset detection (shared read-only).
    orig_mono = np.mean(orig_stereo, axis=1).astype(np.float32)

    def _prepare_cue(idx_s):
        idx, s = idx_s
        cue_wav = s.get("cue_wav_48k")
        orig_start = max(0.0, float(s.get("start", 0.0)))
        orig_end = max(orig_start + 0.15, float(s.get("end", orig_start + 1.0)))
        if not cue_wav or not os.path.isfile(cue_wav):
            return idx, None
        pcm, c_sr = sf.read(cue_wav, dtype="float32", always_2d=False)
        if getattr(pcm, "ndim", 1) > 1:
            pcm = np.mean(pcm, axis=1)
        if c_sr != sr:
            import scipy.signal
            pcm = scipy.signal.resample_poly(pcm, sr, c_sr).astype(np.float32)
        pcm = trim_pcm_silence_48k(np.asarray(pcm, dtype=np.float32), sr=sr)
        if len(pcm) < 480:
            return idx, None

        # 30/11/2026 sync fix: anchor the slot to the DETECTED speech onset,
        # not the subtitle start (subtitles lead the mouth by ~0.3s). The onset
        # is stored on the seg so the placement loop uses the same anchor.
        # 01/12/2026: prefer the Whisper first-word timestamp (see
        # detect_dub_onset) — the energy threshold misfires on music/Foley
        # in film audio (EP1 investigation: jitter +/-1-3s per cue).
        onset = detect_dub_onset(
            orig_mono, orig_start, orig_end, sr=sr,
            word_start=s.get("word_start"),
        )
        s["_onset_sec"] = onset
        next_orig_start = float(segs[idx + 1].get("start", total_samples / float(sr))) if idx + 1 < total_cues else (total_samples / float(sr) + 1.5)
        trailing_gap = max(0.0, next_orig_start - orig_end)
        borrow_trail = min(0.34, max(0.0, trailing_gap - 0.05) * 0.85)
        est_slot = max(0.22, (orig_end + borrow_trail) - onset)
        tts_dur = len(pcm) / float(sr)
        fit_tempo = _fit_tempo_for_slot(tts_dur, est_slot, trailing_gap, max_tempo=pair_max_tempo)
        if fit_tempo is not None:
            stretched_wav = os.path.join(tmp_dir, f"cue_fit48k_{idx:04d}.wav")
            tf_filters = build_tempo_pitch_filters(ff, tempo=fit_tempo, pitch_st=0.0, sample_rate=sr)
            cmd_fit = [
                ff, "-y", "-hide_banner", "-loglevel", "error",
                "-i", cue_wav,
                "-af", ",".join(tf_filters),
                "-ar", str(sr), "-ac", "1", "-c:a", "pcm_s16le",
                stretched_wav,
            ]
            r_fit = subprocess.run(cmd_fit, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW, check=False)
            if r_fit.returncode == 0 and os.path.isfile(stretched_wav) and os.path.getsize(stretched_wav) > 256:
                pcm_fit, _ = sf.read(stretched_wav, dtype="float32", always_2d=False)
                if getattr(pcm_fit, "ndim", 1) > 1:
                    pcm_fit = np.mean(pcm_fit, axis=1)
                pcm = trim_pcm_silence_48k(np.asarray(pcm_fit, dtype=np.float32), sr=sr)
                s["_fit_tempo"] = fit_tempo
        return idx, pcm

    fit_done = 0
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(_prepare_cue, (i, seg)) for i, seg in enumerate(segs)]
        for fut in as_completed(futs):
            c_idx, c_pcm = fut.result()
            preloaded_pcm[c_idx] = c_pcm
            fit_done += 1
            if progress_cb and (fit_done % 10 == 0 or fit_done == total_cues):
                pct = 80 + int((fit_done / max(1, total_cues)) * 8)
                progress_cb(pct, f"Time-fitting lip-sync cue {fit_done}/{total_cues}...")

    for idx, s in enumerate(segs):
        orig_start = max(0.0, float(s.get("start", 0.0)))
        orig_end = max(orig_start + 0.15, float(s.get("end", orig_start + 1.0)))
        pcm = preloaded_pcm.get(idx)
        if pcm is None or len(pcm) < 480:
            s["dub_start"] = orig_start
            s["dub_end"] = orig_end
            continue

        # 30/11/2026 sync fix: anchor to the detected speech onset (stored by
        # _prepare_cue); fall back to the subtitle start if onset is unknown.
        # Never place before orig_start - 0.05s (onset detector already clamps).
        onset_sec = float(s.get("_onset_sec", orig_start))
        ideal_start_sec = max(cursor_sample / float(sr), onset_sec)
        start_pos = int(round(ideal_start_sec * sr))

        next_orig_start = float(segs[idx + 1].get("start", total_samples / float(sr))) if idx + 1 < total_cues else (total_samples / float(sr) + 1.5)
        trailing_gap = max(0.0, next_orig_start - orig_end)
        borrow_trail = min(0.34, max(0.0, trailing_gap - 0.05) * 0.85)
        elastic_end_sec = max(ideal_start_sec + 0.22, orig_end + borrow_trail)
        slot_dur = elastic_end_sec - (start_pos / float(sr))
        tts_dur = len(pcm) / float(sr)

        # Re-fit sequentially ONLY if the slot shrank after _prepare_cue (e.g.
        # the cursor pushed the start past the onset) AND the needed tempo
        # differs from the tempo already applied — never double-fit a cue.
        # 30/11/2026 sync fix.
        cue_wav = s.get("cue_wav_48k")
        refit_tempo = _fit_tempo_for_slot(tts_dur, slot_dur, trailing_gap, max_tempo=pair_max_tempo)
        prev_tempo = s.get("_fit_tempo")
        if (
            refit_tempo is not None
            and cue_wav
            and (prev_tempo is None or abs(refit_tempo - float(prev_tempo)) > 0.02)
        ):
            stretched_wav = os.path.join(tmp_dir, f"cue_refit48k_{idx:04d}.wav")
            tf_filters = build_tempo_pitch_filters(ff, tempo=refit_tempo, pitch_st=0.0, sample_rate=sr)
            cmd_fit = [
                ff, "-y", "-hide_banner", "-loglevel", "error",
                "-i", cue_wav,
                "-af", ",".join(tf_filters),
                "-ar", str(sr), "-ac", "1", "-c:a", "pcm_s16le",
                stretched_wav,
            ]
            r_fit = subprocess.run(cmd_fit, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW, check=False)
            if r_fit.returncode == 0 and os.path.isfile(stretched_wav) and os.path.getsize(stretched_wav) > 256:
                pcm_fit, _ = sf.read(stretched_wav, dtype="float32", always_2d=False)
                if getattr(pcm_fit, "ndim", 1) > 1:
                    pcm_fit = np.mean(pcm_fit, axis=1)
                pcm = trim_pcm_silence_48k(np.asarray(pcm_fit, dtype=np.float32), sr=sr)
                s["_fit_tempo"] = refit_tempo

        # 01/12/2026 slot-overflow guard (Ken order): a cue that starts
        # >1.0s late (cursor pushed by an overflowing earlier cue) or still
        # overflows its window after the max time-fit is trimmed to its
        # window (or dropped when the window is <0.5s) instead of cascading
        # the delay into every later cue. The old "never chop" rule is what
        # turned one garbage translation into a 23s monologue over the whole
        # opening scene of the EP1 dub. Every trim/drop is logged and
        # flagged on the seg for the post-dub QC report.
        late_sec = (start_pos / float(sr)) - onset_sec
        window_sec = elastic_end_sec - (start_pos / float(sr))
        tts_dur_now = len(pcm) / float(sr)
        if late_sec > 1.0 or tts_dur_now > window_sec * 1.15:
            if window_sec >= 0.5:
                pcm = _trim_pcm_to_seconds(pcm, window_sec, sr)
                s["dub_trimmed"] = True
                sys.stderr.write(
                    "[WARN] Dubbing cue "
                    f"{idx}: starts {late_sec:.2f}s late / {tts_dur_now:.2f}s "
                    f"vs {window_sec:.2f}s window; trimmed to fit "
                    "(overflow guard 01/12/2026).\n"
                )
            else:
                s["dub_start"] = orig_start
                s["dub_end"] = orig_end
                s["dub_dropped"] = True
                sys.stderr.write(
                    "[WARN] Dubbing cue "
                    f"{idx}: dropped — starts {late_sec:.2f}s late with only "
                    f"{window_sec:.2f}s window left (overflow guard 01/12/2026).\n"
                )
                continue

        # Place full un-chopped sentence cleanly into timeline (NEVER slice mid-word!)
        end_pos = start_pos + len(pcm)
        if end_pos > len(dub_mono):
            dub_mono = np.pad(dub_mono, (0, end_pos - len(dub_mono) + sr))

        dub_mono[start_pos:end_pos] += pcm
        speech_spans.append((start_pos, min(total_samples, end_pos)))
        cursor_sample = end_pos + int(0.035 * sr)  # 35ms clean breath separation

        s["dub_start"] = round(start_pos / float(sr), 3)
        s["dub_end"] = round(end_pos / float(sr), 3)

    # Match length to source video timeline (allow up to +0.5s tail if final word finishes right at end)
    final_len = max(total_samples, min(total_samples + int(0.5 * sr), cursor_sample))
    dub_mono = dub_mono[:final_len]
    if bgm_stem_stereo.shape[0] < final_len:
        pad_n = final_len - bgm_stem_stereo.shape[0]
        bgm_stem_stereo = np.pad(bgm_stem_stereo, ((0, pad_n), (0, 0)))
    else:
        bgm_stem_stereo = bgm_stem_stereo[:final_len, :]

    if orig_stereo.shape[0] < final_len:
        pad_n = final_len - orig_stereo.shape[0]
        orig_stereo = np.pad(orig_stereo, ((0, pad_n), (0, 0)))
    else:
        orig_stereo = orig_stereo[:final_len, :]

    # Build smooth raised-cosine ducking curves:
    # - Between dialogue scenes (`env == 1.0`), play 100% full-fidelity original stereo audio!
    # - During dialogue (`env -> duck_floor`), crossfade smoothly into vocal-suppressed stereo accompaniment!
    duck_floor = 0.50 if has_neural_stem else 0.30
    bgm_env = _build_smooth_raised_cosine_envelope(
        final_len,
        speech_spans,
        sr=sr,
        duck_floor=duck_floor,
        attack_sec=0.12,
        release_sec=0.42,
        bridge_gap_sec=0.88,
    )
    # Crossfade weight `alpha` in [0..1]: 0 = between speech (full orig stereo), 1 = active dubbing (clean stem)
    alpha = ((1.0 - bgm_env) / max(1e-5, 1.0 - duck_floor)).clip(0.0, 1.0)[:, None]
    bed_stereo = ((1.0 - alpha) * orig_stereo + alpha * bgm_stem_stereo) * bgm_env[:, None]

    # Center dubbed voice in stereo (-1.5dB pan law -> 0.84 per channel, boosted cleanly above bed)
    voice_gain = 1.08
    mix_stereo = bed_stereo + (dub_mono[:, None] * voice_gain)

    # Prevent float overflow prior to EBU R128 mastering via smooth soft-knee ceiling (NEVER hard `np.clip`!)
    peak_mix = float(np.max(np.abs(mix_stereo)))
    if peak_mix > 0.96:
        mix_stereo = np.tanh(mix_stereo / peak_mix * 1.45) / math.tanh(1.45) * 0.94

    pre_master_wav = os.path.join(tmp_dir, "dub_pre_master_48k_stereo.wav")
    sf.write(pre_master_wav, mix_stereo, sr, subtype="FLOAT")

    if progress_cb:
        progress_cb(86, "Mastering broadcast loudness (-16 LUFS, 48kHz Stereo)...")

    master_filters = ["highpass=f=38"]
    if has_ffmpeg_filter(ff, "loudnorm"):
        master_filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")
    else:
        master_filters.append("alimiter=limit=0.891:attack=5:release=60")

    os.makedirs(os.path.dirname(os.path.abspath(out_wav_48k)), exist_ok=True)
    r_mast = subprocess.run(
        [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-i", pre_master_wav,
            "-af", ",".join(master_filters),
            "-ar", str(sr), "-ac", "2", "-c:a", "pcm_s16le",
            out_wav_48k,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=CREATE_NO_WINDOW,
        check=False,
    )
    if r_mast.returncode != 0 or not os.path.isfile(out_wav_48k):
        sf.write(out_wav_48k, mix_stereo.clip(-0.98, 0.98), sr, subtype="PCM_16")

    return segs


# ---------------------------------------------------------------------------
# Optional Standalone CLI Entrypoint (`synthesize`, `audiobook`, `upgrade_profiles`)
# ---------------------------------------------------------------------------

def _cli_main() -> None:
    import argparse

    p = argparse.ArgumentParser(description="Pizza Converter Unified Studio TTS Provider")
    sub = p.add_subparsers(dest="cmd")

    p_syn = sub.add_parser("synthesize")
    p_syn.add_argument("--text", required=True)
    p_syn.add_argument("--voice", default="auto")
    p_syn.add_argument("--lang", default="auto")
    p_syn.add_argument("--output", required=True)
    p_syn.add_argument("--speed", type=float, default=1.0)
    p_syn.add_argument("--pitch", type=float, default=0.0)
    p_syn.add_argument("--ffmpeg", default="ffmpeg")

    p_ab = sub.add_parser("audiobook")
    p_ab.add_argument("--text-file", required=True)
    p_ab.add_argument("--voice", default="auto")
    p_ab.add_argument("--lang", default="auto")
    p_ab.add_argument("--output", required=True)
    p_ab.add_argument("--speed", type=float, default=1.0)
    p_ab.add_argument("--ffmpeg", default="ffmpeg")

    p_up = sub.add_parser("upgrade_profiles")
    p_up.add_argument("--ffmpeg", default="ffmpeg")

    args = p.parse_args()
    ai_cfg = read_stdin_ai_payload()

    def _prog(pct: int, msg: str) -> None:
        sys.stdout.write(f"PROGRESS:{int(pct)}:{msg}\n")
        sys.stdout.flush()

    if args.cmd == "synthesize":
        txt = args.text
        if txt.startswith("@") and os.path.isfile(txt[1:]):
            with open(txt[1:], "r", encoding="utf-8", errors="replace") as f:
                txt = f.read()
        res = synthesize_cue_or_text(
            txt, args.voice, args.lang, args.output,
            speed=args.speed, pitch_st=args.pitch, ai_cfg=ai_cfg, ffmpeg_bin=args.ffmpeg
        )
        sys.stdout.write(f"\nRESULT_JSON:{json.dumps(res)}\n")
    elif args.cmd == "audiobook":
        with open(args.text_file, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read()
        res = synthesize_document_audiobook(
            txt, args.voice, args.lang, args.output,
            speed=args.speed, ai_cfg=ai_cfg, ffmpeg_bin=args.ffmpeg, progress_cb=_prog
        )
        sys.stdout.write(f"\nRESULT_JSON:{json.dumps(res)}\n")
    elif args.cmd == "upgrade_profiles":
        upgraded = upgrade_all_existing_clone_profiles(ffmpeg_bin=args.ffmpeg)
        sys.stdout.write(f"\nRESULT_JSON:{json.dumps({'upgraded': upgraded})}\n")
    else:
        p.print_help()
        sys.exit(1)


if __name__ == "__main__":
    _cli_main()
