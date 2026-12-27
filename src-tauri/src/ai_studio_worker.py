# -*- coding: utf-8 -*-
"""
Pizza Converter v1.0.2 — Local AI Video Highlight Studio Worker (Pro Edition)
Features:
- Frame-accurate PTS/audio sync (zero drift across multi-segment cuts)
- Reap-style Auto Re-Layouts for 16:9 -> 9:16:
  1) 1 Speaker Detected -> Active Speaker 9:16 Face-Track Crop
  2) 2 Speakers Detected (Left/Right Interview) -> Top/Bottom Split-Screen 9:16 Layout
  3) 0 Faces / Presentation Slide / Screen Share -> Smart Fit-Center with Ambient Blur Backdrop (never cuts off slide text!)
- Explicit Framing Modes: 9:16 (Auto Re-Layout), 9:16_fit (Fit Center), 9:16_crop (Speaker Crop), 16:9 (Original Widescreen)
- Dynamic Word-by-Word .ASS Captions with Contextual Auto-Emoji
"""

import sys
import os
import re
import math
import json
import shutil
import tempfile
import subprocess
import concurrent.futures
import numpy as np

try:
    import cv2
except ImportError:
    cv2 = None

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

try:
    from cloud_ai_bridge import (
        configure_utf8_stdio,
        install_pyav19_compat_shim,
        read_stdin_payload,
        is_cloud_ai_usable,
        select_viral_highlights_cloud,
        translate_timed_segments_cloud,
    )
    configure_utf8_stdio()
    install_pyav19_compat_shim()
except Exception:
    def read_stdin_payload():
        return {}
    def is_cloud_ai_usable(_cfg):
        return False
    def select_viral_highlights_cloud(*_a, **_kw):
        return None
    def translate_timed_segments_cloud(cues, *_a, **_kw):
        return cues, False

CREATE_NO_WINDOW = (0x08000000 | 0x00004000) if os.name == "nt" else 0

# Reserve 25% of CPU threads (at least 2 cores) so the OS, browser, and user apps never lag or freeze
TOTAL_CPU_THREADS = os.cpu_count() or 8
SAFE_CPU_THREADS = max(2, min(TOTAL_CPU_THREADS - 2, int(TOTAL_CPU_THREADS * 0.75)))

if os.name == "nt":
    try:
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)
    except Exception as _err:
        sys.stderr.write(f"[WARN] ai_studio_worker.py:L65: {_err}\n")

_BEST_ENCODER_CACHE = {}
_CUDA_OVERLAY_CACHE = None


def detect_best_h264_encoder(ffmpeg_bin, render_speed="balanced"):
    """
    Auto-probe GPU hardware H.264 encoders (NVIDIA NVENC -> AMD AMF -> Intel QSV -> CPU libx264).
    Offloads video encoding to the GPU while keeping CPU cool and responsive.
    07/12/2026 (1.0.8.15, Ken order - fast render): render_speed="fast"
    picks the quickest presets (NVENC p1 1-pass no B-frames, AMF speed) with
    the SAME CQ/CRF as balanced, so quality targets do not move - only speed.
    """
    global _BEST_ENCODER_CACHE
    render_speed = str(render_speed or "balanced").strip().lower()
    if render_speed not in ("balanced", "fast"):
        render_speed = "balanced"
    cache_key = (ffmpeg_bin, render_speed)
    if cache_key in _BEST_ENCODER_CACHE:
        return _BEST_ENCODER_CACHE[cache_key]
    fast = (render_speed == "fast")
    candidates = [
        ("h264_nvenc", ["-c:v", "h264_nvenc", "-preset", "p1", "-bf", "0", "-cq", "20", "-pix_fmt", "yuv420p"] if fast else ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20", "-pix_fmt", "yuv420p"]),
        ("h264_amf", ["-c:v", "h264_amf", "-quality", "speed", "-rc", "cqp", "-qp_i", "20", "-qp_p", "20", "-pix_fmt", "yuv420p"] if fast else ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", "20", "-qp_p", "20", "-pix_fmt", "yuv420p"]),
        ("h264_qsv", ["-c:v", "h264_qsv", "-global_quality", "20", "-pix_fmt", "yuv420p"]),
        ("h264_videotoolbox", ["-c:v", "h264_videotoolbox", "-b:v", "6M", "-pix_fmt", "yuv420p"]),
    ]
    for name, flags in candidates:
        try:
            r = subprocess.run(
                [ffmpeg_bin, "-hide_banner", "-loglevel", "error",
                 "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.1",
                 "-frames:v", "1"] + flags + ["-f", "null", "-"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=CREATE_NO_WINDOW, timeout=4, check=False
            )
            if r.returncode == 0:
                _BEST_ENCODER_CACHE[cache_key] = (name, flags)
                return _BEST_ENCODER_CACHE[cache_key]
        except Exception as _err:
            sys.stderr.write(f"[WARN] ai_studio_worker.py:L106: {_err}\n")
    _BEST_ENCODER_CACHE[cache_key] = ("libx264", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"])
    return _BEST_ENCODER_CACHE[cache_key]


def detect_cuda_overlay(ffmpeg_bin):
    """
    07/12/2026 (1.0.8.15, Ken order - fast render): probe whether this
    ffmpeg can keep frames on the GPU for captions - hwupload_cuda +
    overlay_cuda + h264_nvenc. The lavfi sources decode on CPU and are
    uploaded, so the probe tests exactly the filter graph the burn
    path uses. Cached; False on machines without CUDA (e.g. Ken RX 580)
    so the caller falls back to libass / CPU overlay untouched.
    """
    global _CUDA_OVERLAY_CACHE
    if _CUDA_OVERLAY_CACHE is not None:
        return _CUDA_OVERLAY_CACHE
    try:
        r = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.1",
             "-f", "lavfi", "-i", "color=c=white:s=256x256:d=0.1",
             "-filter_complex", "[0:v]hwupload_cuda[v0];[1:v]format=rgba,hwupload_cuda[v1];[v0][v1]overlay_cuda=0:0[v]",
             "-map", "[v]", "-c:v", "h264_nvenc", "-preset", "p1",
             "-frames:v", "1", "-f", "null", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=CREATE_NO_WINDOW, timeout=10, check=False
        )
        _CUDA_OVERLAY_CACHE = (r.returncode == 0)
    except Exception:
        _CUDA_OVERLAY_CACHE = False
    return _CUDA_OVERLAY_CACHE


def build_cuda_burn_cmd(ffmpeg_bin, in_path, concat_file, band_y, threads):
    """
    07/12/2026 (1.0.8.15): GPU-resident caption burn - decode on CUDA,
    overlay the pre-rendered PIL caption texture on the GPU
    (overlay_cuda), encode NVENC. No libass, no GPU<->CPU roundtrip.
    Audio is copied; -shortest ends the output at the video length
    (the concat texture runs ~0.5s longer by construction).
    """
    return [
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
        "-progress", "pipe:1", "-nostats",
        "-threads", str(threads),
        "-hwaccel", "cuda", "-hwaccel_output_format", "cuda",
        "-i", in_path,
        "-f", "concat", "-safe", "0", "-i", concat_file,
        "-filter_complex", f"[0:v]hwupload_cuda[v0];[1:v]format=rgba,hwupload_cuda[v1];[v0][v1]overlay_cuda=0:{band_y}[v]",
        "-map", "[v]", "-map", "0:a?", "-shortest",
    ]


def create_smart_whisper_model(model_name):
    """
    Use NVIDIA CUDA GPU (float16 / int8_float16) if available, otherwise use 75% safe CPU threads (INT8).
    """
    from faster_whisper import WhisperModel
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() > 0:
            for ctype in ("int8_float16", "float16", "int8"):
                try:
                    return WhisperModel(model_name, device="cuda", compute_type=ctype)
                except Exception as _err:
                    sys.stderr.write(f"[WARN] ai_studio_worker.py:L172: {_err}\n")
    except Exception as _err:
        sys.stderr.write(f"[WARN] ai_studio_worker.py:L174: {_err}\n")
    workers = max(1, min(3, SAFE_CPU_THREADS // 4))
    return WhisperModel(
        model_name,
        device="cpu",
        compute_type="int8",
        cpu_threads=SAFE_CPU_THREADS,
        num_workers=workers,
    )


def emit_prog(pct, msg):
    pct = max(1, min(99, int(round(pct))))
    print(f"PROGRESS:{pct}:{msg}", flush=True)

FILLER_WORDS = {
    "um", "uh", "erm", "er", "ah", "hmm", "uhm", "umm",
    "ừm", "à", "ờ", "ờm", "ừ", "ơ", "ớ"
}

HOOK_KEYWORDS = {
    "quan trọng", "bí quyết", "sai lầm", "sự thật", "kết luận", "tóm lại",
    "đầu tiên", "thứ hai", "thứ ba", "cuối cùng", "đặc biệt", "lưu ý",
    "tại sao", "như thế nào", "cách làm", "hiệu quả", "thành công", "tuyệt vời",
    "nhớ rằng", "chìa khóa", "nguyên tắc", "bài học", "ví dụ", "thực tế",
    "important", "secret", "mistake", "truth", "conclusion", "summary",
    "first", "second", "third", "finally", "key", "remember", "lesson",
    "why", "how to", "strategy", "result", "example", "critical", "best",
    "never", "always", "tip", "hack", "problem", "solution", "ai", "automation"
}

EMOJI_MAP = {
    "ai": "🤖", "artificial": "🤖", "robot": "🤖", "automation": "⚡", "auto": "⚡",
    "smart": "😎", "phone": "📱", "phones": "😎", "smartphone": "😎", "tech": "💻", "code": "💻",
    "money": "💰", "profit": "💰", "revenue": "💰", "price": "💰", "sales": "💰", "tiền": "💰", "doanh thu": "💰",
    "fire": "🔥", "hot": "🔥", "viral": "🔥", "best": "🔥", "amazing": "🔥", "tuyệt vời": "🔥", "đỉnh": "🔥",
    "idea": "💡", "secret": "💡", "tip": "💡", "hack": "💡", "bí quyết": "💡", "ý tưởng": "💡",
    "grow": "🚀", "growth": "🚀", "launch": "🚀", "scale": "🚀", "future": "🚀", "success": "🚀", "thành công": "🚀",
    "fast": "⚡", "speed": "⚡", "power": "⚡", "nhanh": "⚡", "hiệu quả": "⚡",
    "goal": "🎯", "target": "🎯", "focus": "🎯", "key": "🎯", "quan trọng": "🎯", "mục tiêu": "🎯",
    "love": "❤️", "great": "✨", "awesome": "✨", "new": "✨",
    "warning": "⚠️", "mistake": "⚠️", "wrong": "⚠️", "stop": "🛑", "sai lầm": "⚠️",
    "video": "🎬", "audio": "🎙️", "podcast": "🎙️", "music": "🎵"
}


def run_cmd(cmd):
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=CREATE_NO_WINDOW,
        check=False,
    )


def get_video_info(in_path, ffmpeg_bin=None):
    w, h, fps, dur = 1920, 1080, 30.0, 0.0
    if cv2 is not None:
        cap = cv2.VideoCapture(in_path)
        if cap.isOpened():
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1920)
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1080)
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
            if fps <= 1.0 or fps > 240.0:
                fps = 30.0
            frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if fps > 0 and frames > 0:
                dur = frames / fps
            cap.release()
    if dur <= 0.5 and ffmpeg_bin:
        try:
            r = subprocess.run(
                [ffmpeg_bin, "-hide_banner", "-i", in_path],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                encoding="utf-8", errors="replace",
                creationflags=CREATE_NO_WINDOW, timeout=12, check=False,
            )
            info_txt = r.stderr or ""
            m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info_txt)
            if m_dur:
                dur = int(m_dur.group(1)) * 3600.0 + int(m_dur.group(2)) * 60.0 + float(m_dur.group(3))
            m_dim = re.search(r"Stream #.*Video:.*?,\s*(\d{2,5})x(\d{2,5})\b", info_txt)
            if m_dim:
                w, h = int(m_dim.group(1)), int(m_dim.group(2))
        except Exception as _err:
            sys.stderr.write(f"[WARN] ai_studio_worker.py:L260: {_err}\n")
    return w, h, fps, (dur if dur > 0.5 else 300.0)


def get_exact_media_duration(path, fallback_dur):
    """Read exact encoded duration of a segment MP4 so subtitle offsets never drift."""
    if cv2 is None:
        return fallback_dur
    try:
        cap = cv2.VideoCapture(path)
        if cap.isOpened():
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
            frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            cap.release()
            if fps > 0 and frames > 0:
                d = frames / fps
                if d > 0.1:
                    return d
    except Exception as _err:
        sys.stderr.write(f"[WARN] ai_studio_worker.py:L279: {_err}\n")
    return fallback_dur


def extract_audio_wav(ffmpeg_bin, in_path, wav_path):
    cmd = [
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
        "-i", in_path,
        "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", wav_path
    ]
    run_cmd(cmd)
    return os.path.isfile(wav_path)


def compute_audio_rms_profile(wav_path, total_dur):
    try:
        import wave
        with wave.open(wav_path, "rb") as wf:
            sr = wf.getframerate()
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        sec_len = max(1, int(math.ceil(len(samples) / sr)))
        rms = np.zeros(sec_len, dtype=np.float32)
        for i in range(sec_len):
            chunk = samples[i * sr:(i + 1) * sr]
            if len(chunk) > 0:
                rms[i] = float(np.sqrt(np.mean(chunk * chunk)))
        max_r = float(np.max(rms)) if len(rms) > 0 else 1.0
        if max_r > 1e-6:
            rms = rms / max_r
        return rms
    except Exception:
        return np.ones(max(1, int(total_dur) + 1), dtype=np.float32) * 0.5


def transcribe_with_whisper(wav_path, tier, total_dur=0.0, prog_range=(12, 50)):
    hf_cache = os.path.expanduser("~/.cache/huggingface/hub")
    has_medium = os.path.isdir(os.path.join(hf_cache, "models--Systran--faster-whisper-medium"))
    has_base = os.path.isdir(os.path.join(hf_cache, "models--Systran--faster-whisper-base"))

    if tier == "speed" and has_base:
        model_name = "base"
    elif has_base:
        model_name = "medium" if (tier == "ultra" and has_medium) else "base"
    elif has_medium:
        model_name = "medium"
    else:
        model_name = "base"

    model = create_smart_whisper_model(model_name)
    segments_gen, info = model.transcribe(
        wav_path,
        beam_size=2,
        word_timestamps=True,
        vad_filter=False,
        condition_on_previous_text=False,
        no_speech_threshold=0.6,
    )
    dur_est = max(1.0, float(total_dur or getattr(info, "duration", 60.0) or 60.0))
    p_start, p_end = prog_range
    last_emitted_pct = -1

    segments = []
    for seg in segments_gen:
        if getattr(seg, "no_speech_prob", 0.0) > 0.85:
            continue
        if p_end > p_start:
            frac = min(1.0, max(0.0, float(seg.end) / dur_est))
            cur_pct = int(p_start + frac * (p_end - p_start))
            if cur_pct >= last_emitted_pct + 2:
                last_emitted_pct = cur_pct
                emit_prog(cur_pct, f"Transcribing speech ({int(seg.end)}s / {int(dur_est)}s)...")
        words = []
        if seg.words:
            for w in seg.words:
                w_text = (w.word or "").strip()
                if not w_text:
                    continue
                ws = float(w.start)
                we = float(w.end)
                # Prevent leading music/silence from stretching the start time of a word early
                if we - ws > 0.72:
                    ws = max(ws, we - 0.50)
                clean_tok = re.sub(r"[^\wàáảãạăắằẳẵặâấầẩẫậèéẻẽẹêếềểễệìíỉĩịòóỏõọôốồổỗộơớờởỡợùúủũụưứừửữựỳýỷỹỵđ]", "", w_text.lower())
                is_filler = clean_tok in FILLER_WORDS and (we - ws) < 0.9
                words.append({
                    "word": w_text,
                    "start": ws,
                    "end": we,
                    "is_filler": is_filler,
                })
        txt = (seg.text or "").strip()
        if txt:
            segments.append({
                "start": float(seg.start),
                "end": float(seg.end),
                "text": txt,
                "words": words,
            })
    return segments


def clean_segment_fillers(seg, clean_fillers=True):
    """
    Remove standalone filler words and only split on genuinely long dead-air silences (>1.6s)
    so natural speech sentences are never micro-chopped or desynchronized.
    """
    words = seg.get("words") or []
    if not words:
        if seg["end"] - seg["start"] > 0.35:
            return [{"start": seg["start"], "end": seg["end"], "words": [], "text": seg.get("text", "")}]
        return []

    kept_words = [w for w in words if not (clean_fillers and w.get("is_filler"))]
    if not kept_words:
        return []

    sub_atomics = []
    cur = [kept_words[0]]
    for w in kept_words[1:]:
        gap = w["start"] - cur[-1]["end"]
        if clean_fillers and gap > 1.65:
            sub_atomics.append(cur)
            cur = [w]
        else:
            cur.append(w)
    sub_atomics.append(cur)

    out = []
    for grp in sub_atomics:
        s = max(0.0, grp[0]["start"] - 0.10)
        e = grp[-1]["end"] + 0.14
        if e - s >= 0.45:
            out.append({
                "start": s,
                "end": e,
                "words": grp,
                "text": " ".join(x["word"] for x in grp),
            })
    return out


STOP_WORDS = {
    "the", "and", "for", "that", "this", "with", "you", "not", "are", "from", "your", "all",
    "have", "new", "more", "an", "was", "we", "will", "home", "can", "us", "about", "if",
    "page", "my", "has", "no", "other", "do", "they", "their", "what", "so", "up", "out",
    "but", "who", "get", "which", "go", "me", "when", "make", "like", "time", "just", "him",
    "know", "take", "people", "into", "year", "good", "some", "could", "them", "see", "then",
    "now", "look", "only", "come", "its", "over", "think", "also", "back", "after", "use",
    "two", "how", "our", "work", "first", "well", "way", "even", "want", "because", "any",
    "these", "give", "day", "most", "there", "been", "were", "said", "had", "she", "her",
    "his", "would", "체", "của", "và", "các", "có", "được", "trong", "là", "cho", "những",
    "một", "không", "với", "này", "đến", "khi", "đã", "về", "người", "từ", "như", "ra",
    "cũng", "theo", "trên", "tại", "sau", "sẽ", "để", "còn", "nhiều", "việc", "nếu", "hay",
    "thì", "mà", "ở", "do", "vào", "lại", "đó", "nhưng", "vì", "tôi", "bạn", "anh", "em",
}

DRAMATIC_PATTERNS = {
    "secret", "truth", "never", "always", "actually", "suddenly", "realize", "realized",
    "discover", "discovered", "impossible", "important", "critical", "warning", "danger",
    "dangerous", "mistake", "promise", "swear", "listen", "wait", "stop", "help", "kill",
    "dead", "alive", "love", "hate", "afraid", "scared", "shock", "shocking", "amazing",
    "incredible", "unbelievable", "finally", "everything", "nothing", "change", "forever",
    "remember", "forget", "believe", "understand", "explain", "problem", "solution", "reason",
    "why", "how", "what if", "turns out", "in fact", "the best", "the worst", "number one",
    "bí mật", "sự thật", "không thể", "quan trọng", "nguy hiểm", "sai lầm", "hứa", "dừng lại",
    "cứu", "tại sao", "làm sao", "hóa ra", "cuối cùng", "bất ngờ", "kinh ngạc", "tuyệt vời",
    "đặc biệt", "ấn tượng", "đỉnh cao", "lưu ý", "cảnh báo", "quyết định", "thay đổi",
}


def compute_transcript_salience(segments):
    """
    Analyze full transcribed voice script to compute TF-IDF word salience weights.
    Words that represent key recurring plot/topic concepts (excluding stopwords) receive
    high weights so segments discussing core content score much higher than filler chatter.
    """
    import collections
    doc_freq = collections.Counter()
    total_docs = max(1, len(segments))
    for seg in segments:
        txt = (seg.get("text") or "").lower()
        tokens = set(re.findall(r"[\wàáảãạăắằẳẵặâấầẩẫậèéẻẽẹêếềểễệìíỉĩịòóỏõọôốồổỗộơớờởỡợùúủũụưứừửữựỳýỷỹỵđ]{3,}", txt))
        for tok in tokens:
            if tok not in STOP_WORDS and not tok.isdigit():
                doc_freq[tok] += 1

    salience_map = {}
    for tok, df in doc_freq.items():
        if df >= 2:
            # Words appearing in 2..25% of segments carry the strongest narrative topic signal
            idf = math.log(1.0 + (total_docs / float(df)))
            topic_boost = 1.35 if (2 <= df <= max(3, int(total_docs * 0.20))) else 0.85
            salience_map[tok] = idf * topic_boost
        else:
            salience_map[tok] = 0.65
    return salience_map


def score_segment(seg, rms_profile, total_dur, salience_map=None):
    """
    Multi-factor AI Voice & Content Highlight Scorer:
    1. Semantic Content Salience (TF-IDF topic richness from transcribed speech)
    2. Dramatic / Emotional / Hook Expressions & Questions/Exclamations
    3. Local Acoustic Climax (vocal energy + dynamic contrast vs 90s neighborhood baseline)
    4. Conversational Pace & Completeness (favors substantive spoken sentences over noise/credits)
    """
    s_idx = max(0, min(len(rms_profile) - 1, int(seg["start"])))
    e_idx = max(s_idx + 1, min(len(rms_profile), int(math.ceil(seg["end"]))))
    seg_rms = rms_profile[s_idx:e_idx] if e_idx > s_idx else np.array([0.4], dtype=np.float32)
    energy = float(np.mean(seg_rms))
    peak_energy = float(np.max(seg_rms)) if len(seg_rms) > 0 else energy

    # Compare against local 90s neighborhood so loud intro/outro music doesn't dominate
    nb_s = max(0, s_idx - 45)
    nb_e = min(len(rms_profile), e_idx + 45)
    local_base = float(np.mean(rms_profile[nb_s:nb_e])) if nb_e > nb_s else energy
    local_climax = max(0.0, (energy - local_base * 0.85)) + max(0.0, (peak_energy - local_base) * 0.5)
    acoustic_score = (energy * 0.22) + min(0.32, local_climax * 0.55)

    txt = (seg.get("text") or "").strip()
    txt_lower = txt.lower()
    words = seg.get("words") or []
    word_count = max(len(words), len(txt.split()))
    dur = max(0.5, seg["end"] - seg["start"])
    wps = word_count / dur

    # 1. Transcript TF-IDF topic salience
    tokens = [
        t for t in re.findall(r"[\wàáảãạăắằẳẵặâấầẩẫậèéẻẽẹêếềểễệìíỉĩịòóỏõọôốồổỗộơớờởỡợùúủũụưứừửữựỳýỷỹỵđ]{3,}", txt_lower)
        if t not in STOP_WORDS
    ]
    if tokens and salience_map:
        top_weights = sorted((salience_map.get(t, 0.5) for t in set(tokens)), reverse=True)[:6]
        tfidf_score = min(0.42, (sum(top_weights) / max(1, len(top_weights))) * 0.14)
    else:
        tfidf_score = min(0.20, len(set(tokens)) * 0.03)

    # 2. Dramatic / Hook / Emotional expressions
    sem_bonus = 0.0
    for kw in HOOK_KEYWORDS:
        if kw in txt_lower:
            sem_bonus += 0.16
    for dp in DRAMATIC_PATTERNS:
        if re.search(r"\b" + re.escape(dp) + r"\b", txt_lower):
            sem_bonus += 0.18
    if "?" in txt:
        sem_bonus += 0.16
    if "!" in txt:
        sem_bonus += 0.14
    if any(ch.isdigit() for ch in txt_lower):
        sem_bonus += 0.08
    sem_score = min(0.55, sem_bonus)

    # 3. Substantive speech pace (penalize very short 1-3 word fragments)
    if word_count < 4:
        pace_score = 0.04
    else:
        # Ideal engaging speech pace: ~2.0 to 3.8 words/sec
        pace_score = min(0.26, (min(wps, 4.2) / 3.2) * 0.22 + min(0.06, word_count * 0.004))

    # 4. Avoid opening/closing credits on long videos (>8 mins)
    pos = seg["start"] / max(1.0, total_dur)
    credit_penalty = 0.0
    if total_dur >= 480.0:
        if pos < 0.025 or pos > 0.965:
            credit_penalty = 0.25
        elif pos < 0.045:
            credit_penalty = 0.10

    return max(0.01, acoustic_score + tfidf_score + sem_score + pace_score - credit_penalty)


def merge_close_intervals(intervals, max_gap=1.8):
    """
    Merge nearby speech intervals into smooth, continuous scenes.
    Keeping max_gap around 1.5s-2.5s prevents jarring jump cuts and preserves 100% audio/video sync.
    """
    if not intervals:
        return []
    intervals = sorted(intervals, key=lambda x: x["start"])
    merged = [dict(intervals[0], words=list(intervals[0].get("words", [])))]
    for nxt in intervals[1:]:
        prev = merged[-1]
        if nxt["start"] - prev["end"] <= max_gap:
            prev["end"] = max(prev["end"], nxt["end"])
            prev["words"].extend(nxt.get("words", []))
            prev["text"] = (prev.get("text", "") + " " + nxt.get("text", "")).strip()
        else:
            merged.append(dict(nxt, words=list(nxt.get("words", []))))
    return merged


def _resolve_summary_target_dur(total_dur, cfg_str):
    """Resolve target duration (seconds) for ai_summary from 'auto', '<N>m', 'custom_<N>m', or '<N>%'."""
    s = str(cfg_str or "auto").strip().lower()
    if s.startswith("custom_"):
        s = s[7:].strip()
    if s.endswith("%"):
        try:
            pct = max(5.0, min(85.0, float(s[:-1])))
            return max(30.0, min(total_dur * 0.85, total_dur * (pct / 100.0)))
        except Exception:
            pass
    elif s.endswith("m") or s.endswith("min"):
        num_s = s.replace("min", "").replace("m", "").strip()
        try:
            mins = max(1.0, min(180.0, float(num_s)))
            return max(30.0, min(total_dur * 0.85, mins * 60.0))
        except Exception:
            pass
    elif s.isdigit():
        mins = max(1.0, min(180.0, float(s)))
        return max(30.0, min(total_dur * 0.85, mins * 60.0))
    # Smart auto scaling (no tiny 2m/6m cap on 60m+ videos!)
    if total_dur < 600.0:
        auto_d = max(60.0, min(240.0, total_dur * 0.32))
    elif total_dur < 1800.0:
        auto_d = max(180.0, total_dur * 0.22)
    else:
        auto_d = min(1800.0, max(360.0, total_dur * 0.20))
    return max(30.0, min(total_dur * 0.85, auto_d))


def select_clips_by_mode(segments, rms_profile, total_dur, mode, clean_fillers, clip_count_cfg="auto", clip_dur_cfg="mix", ai_cfg=None):
    salience_map = compute_transcript_salience(segments)
    cleaned = []
    for seg in segments:
        for sub in clean_segment_fillers(seg, clean_fillers):
            sub["score"] = score_segment(sub, rms_profile, total_dur, salience_map)
            cleaned.append(sub)

    if not cleaned:
        step = max(10.0, total_dur / 6.0)
        for i in range(6):
            s = i * step
            e = min(total_dur, s + min(30.0, step * 0.6))
            if e - s > 2.0:
                cleaned.append({
                    "start": s,
                    "end": e,
                    "words": [],
                    "text": "",
                    "score": float(np.mean(rms_profile[int(s):max(int(s)+1, int(e))]))
                })

    if mode == "ai_clean_um":
        return [("Clean", merge_close_intervals(cleaned, max_gap=0.85))]

    if mode == "ai_full_parts":
        # Full 100% sequential episode split (Part_01 .. Part_N) with zero missed seconds,
        # snapping split boundaries to the nearest sentence end when possible.
        if clip_dur_cfg == "long_3m":
            part_dur = 180.0
        elif clip_dur_cfg == "med_90":
            part_dur = 90.0
        elif clip_dur_cfg == "short_60":
            part_dur = 60.0
        else:
            part_dur = 120.0

        # Clamp if total video is shorter than a single part
        if total_dur <= part_dur * 1.15:
            return [("Part", [{"start": 0.0, "end": float(total_dur), "words": [w for s in cleaned for w in s.get("words", [])], "text": ""}])]

        tol = max(10.0, part_dur * 0.20)
        cuts = [0.0]
        cur = 0.0
        while cur + part_dur * 1.15 < total_dur:
            target_t = cur + part_dur
            best_t = None
            best_score = -1.0
            for s in cleaned:
                se = float(s["end"])
                dist = abs(se - target_t)
                if dist <= tol and se > cur + part_dur * 0.55 and se < total_dur - 12.0:
                    ends_sent = s.get("text", "").strip().endswith((".", "?", "!"))
                    sc = (1.5 if ends_sent else 1.0) * (1.0 - dist / (tol + 1.0))
                    if sc > best_score:
                        best_score = sc
                        best_t = se
            nxt = best_t if best_t is not None else min(total_dur, target_t)
            cuts.append(round(nxt, 3))
            cur = nxt
        cuts.append(float(total_dur))

        parts = []
        for idx in range(len(cuts) - 1):
            ps, pe = cuts[idx], cuts[idx + 1]
            if pe - ps < 2.0:
                continue
            words_in_part = [
                w for s in cleaned for w in s.get("words", [])
                if float(w.get("end", 0.0)) > ps and float(w.get("start", 0.0)) < pe
            ]
            parts.append((f"Part", [{"start": ps, "end": pe, "words": words_in_part, "text": ""}]))
        return parts or [("Part", [{"start": 0.0, "end": float(total_dur), "words": [], "text": ""}])]

    # Resolve target clip count upfront so Cloud AI and local fallback share the exact same target
    def _auto_clip_count(dur_sec):
        if dur_sec >= 600:
            return max(6, min(30, int(round(dur_sec / 210.0))))
        if dur_sec >= 240:
            return 5
        return 3

    try:
        if str(clip_count_cfg).strip().isdigit():
            resolved_max_clips = max(1, min(40, int(str(clip_count_cfg).strip())))
        else:
            raise ValueError()
    except Exception:
        resolved_max_clips = _auto_clip_count(total_dur)

    # Cloud AI Viral Story Arc & Hook Ranking (falls back / tops up seamlessly with local scorer)
    ai_seed_clips = []
    if mode in ("ai_shorts", "ai_summary", "ai_compilation") and is_cloud_ai_usable(ai_cfg) and len(cleaned) >= 3:
        try:
            prov_name = (ai_cfg.get("provider") or "Cloud AI").upper()
            emit_prog(53, f"Cloud AI ({prov_name}): ranking viral story arcs & hooks...")
            ai_groups = select_viral_highlights_cloud(
                cleaned, total_dur, mode, resolved_max_clips, clip_dur_cfg, ai_cfg
            )
            if ai_groups:
                merged_ai = [
                    (tag_lbl, merge_close_intervals(grp_segs, max_gap=2.2))
                    for tag_lbl, grp_segs in ai_groups
                    if grp_segs
                ]
                merged_ai = [(t, g) for t, g in merged_ai if g]
                if merged_ai:
                    if mode in ("ai_summary", "ai_compilation"):
                        # Combine ALL Cloud AI selected sections across the full video into 1 cohesive output!
                        combined = []
                        seen_spans = set()
                        for _tl, grp_segs in merged_ai:
                            for seg in grp_segs:
                                key = (round(float(seg["start"]), 2), round(float(seg["end"]), 2))
                                if key not in seen_spans:
                                    seen_spans.add(key)
                                    combined.append(seg)
                        combined.sort(key=lambda x: x["start"])
                        target_dur = (
                            _resolve_summary_target_dur(total_dur, clip_dur_cfg)
                            if mode == "ai_summary"
                            else min(900.0, max(60.0, total_dur * (0.35 if total_dur < 300 else 0.16)))
                        )
                        cur_dur = sum(max(0.0, float(x["end"]) - float(x["start"])) for x in combined)
                        if cur_dur < target_dur * 0.78:
                            # Top up across chapter zones with local scorer so requested summary length is respected
                            n_zones = min(24, max(5, int(total_dur // 180) + 1))
                            zone_len = total_dur / n_zones
                            per_zone = max(8.0, (target_dur - cur_dur) / n_zones)
                            for z in range(n_zones):
                                zs, ze = z * zone_len, (z + 1) * zone_len
                                z_cands = [
                                    x for x in cleaned
                                    if zs <= x["start"] < ze
                                    and (round(float(x["start"]), 2), round(float(x["end"]), 2)) not in seen_spans
                                ]
                                z_cands.sort(key=lambda x: x["score"], reverse=True)
                                z_acc = 0.0
                                for item in z_cands:
                                    key = (round(float(item["start"]), 2), round(float(item["end"]), 2))
                                    seen_spans.add(key)
                                    combined.append(item)
                                    d = max(0.0, float(item["end"]) - float(item["start"]))
                                    z_acc += d
                                    cur_dur += d
                                    if z_acc >= per_zone or cur_dur >= target_dur:
                                        break
                                if cur_dur >= target_dur:
                                    break
                            combined.sort(key=lambda x: x["start"])
                        lbl = "Summary" if mode == "ai_summary" else "Compilation"
                        return [(lbl, merge_close_intervals(combined, max_gap=2.2))]
                    if mode != "ai_shorts" or len(merged_ai) >= resolved_max_clips:
                        return merged_ai[:resolved_max_clips] if mode == "ai_shorts" else merged_ai
                    # Cloud AI returned fewer clips than requested -> keep them and top up the rest locally!
                    emit_prog(55, f"Cloud AI returned {len(merged_ai)}/{resolved_max_clips} clips — filling remaining slots...")
                    for tag_lbl, grp_segs in merged_ai:
                        ai_seed_clips.append({
                            "tag": tag_lbl,
                            "start": grp_segs[0]["start"],
                            "end": grp_segs[-1]["end"],
                            "mid": 0.5 * (grp_segs[0]["start"] + grp_segs[-1]["end"]),
                            "score": 9.9,
                            "segs": grp_segs,
                        })
        except Exception as e:
            print(f"Cloud AI highlight selection fallback: {e}", file=sys.stderr)

    if mode == "ai_summary":
        target_dur = _resolve_summary_target_dur(total_dur, clip_dur_cfg)
        n_chapters = min(24, max(5, int(total_dur // 180) + 1))
        chapter_len = total_dur / n_chapters
        selected = []
        for c in range(n_chapters):
            c_start = c * chapter_len
            c_end = (c + 1) * chapter_len
            c_segs = [x for x in cleaned if c_start <= x["start"] < c_end]
            c_segs.sort(key=lambda x: x["score"], reverse=True)
            acc = 0.0
            chapter_budget = target_dur / n_chapters
            for item in c_segs:
                selected.append(item)
                acc += (item["end"] - item["start"])
                if acc >= chapter_budget:
                    break
        selected.sort(key=lambda x: x["start"])
        return [("Summary", merge_close_intervals(selected, max_gap=2.2))]

    if mode == "ai_compilation":
        ratio = 0.35 if total_dur < 300 else (0.18 if total_dur < 1200 else 0.12)
        target_dur = min(240.0, max(45.0, total_dur * ratio))
        if clip_dur_cfg == "long_2m":
            target_dur = max(125.0, min(total_dur * 0.6, 150.0))
        elif clip_dur_cfg == "long_3m":
            target_dur = max(180.0, min(total_dur * 0.7, 210.0))
        n_zones = min(6, max(3, int(total_dur // 300) + 2))
        zone_len = total_dur / n_zones
        selected = []
        zone_budget = target_dur / n_zones
        for z in range(n_zones):
            z_start = z * zone_len
            z_end = (z + 1) * zone_len
            z_segs = [x for x in cleaned if z_start <= x["start"] < z_end]
            z_segs.sort(key=lambda x: x["score"], reverse=True)
            acc = 0.0
            for item in z_segs:
                selected.append(item)
                acc += (item["end"] - item["start"])
                if acc >= zone_budget:
                    break
        selected.sort(key=lambda x: x["start"])
        return [("Compilation", merge_close_intervals(selected, max_gap=2.2))]

    if mode == "ai_shorts":
        # 1. Resolve desired number of clips (`clip_count_cfg`: "auto" | "3" .. "40")
        max_clips = resolved_max_clips

        n = len(cleaned)

        def build_windows(clip_target, min_clip_dur, max_clip_span, max_silence_break, merge_gap, tag_label):
            wins = []
            for i in range(n):
                grp = []
                spoken_acc = 0.0
                for j in range(i, n):
                    if grp and (cleaned[j]["start"] - grp[-1]["end"]) > max_silence_break:
                        break
                    span = cleaned[j]["end"] - cleaned[i]["start"]
                    if span > max_clip_span and spoken_acc >= min_clip_dur:
                        break
                    grp.append(cleaned[j])
                    spoken_acc += (cleaned[j]["end"] - cleaned[j]["start"])
                    if spoken_acc >= clip_target or (span >= clip_target * 1.12 and spoken_acc >= min_clip_dur):
                        break
                if not grp:
                    continue
                wall_span = grp[-1]["end"] - grp[0]["start"]
                if spoken_acc >= min(16.0, min_clip_dur * 0.72) and wall_span >= min(18.0, min_clip_dur * 0.78):
                    weighted_sum = sum(x["score"] * (x["end"] - x["start"]) for x in grp)
                    avg_score = weighted_sum / max(1.0, spoken_acc)
                    peak_seg_score = max(x["score"] for x in grp)
                    density_ratio = min(1.0, spoken_acc / max(1.0, wall_span))
                    scene_score = (avg_score * 0.68) + (peak_seg_score * 0.22) + (density_ratio * 0.10)
                    wins.append({
                        "tag": tag_label,
                        "start": grp[0]["start"],
                        "end": grp[-1]["end"],
                        "mid": 0.5 * (grp[0]["start"] + grp[-1]["end"]),
                        "score": scene_score,
                        "segs": merge_close_intervals(grp, max_gap=merge_gap),
                    })
            return wins

        def pick_spread_clips(windows_pool, count_needed, existing_chosen, min_gap_sec):
            if not windows_pool or count_needed <= 0:
                return []
            act_len = total_dur / float(max(1, count_needed))

            def is_far_enough(cand, chosen_list, gap_req):
                for c in chosen_list:
                    if not (cand["end"] + gap_req <= c["start"] or cand["start"] >= c["end"] + gap_req):
                        return False
                return True

            picked = []
            all_active = list(existing_chosen)
            # Pass 1: One top highlight per narrative zone
            for act_idx in range(count_needed):
                a_start = act_idx * act_len
                a_end = (act_idx + 1) * act_len
                act_cands = [w for w in windows_pool if a_start <= w["mid"] < a_end]
                act_cands.sort(key=lambda w: w["score"], reverse=True)
                for cand in act_cands:
                    if is_far_enough(cand, all_active, min_gap_sec):
                        picked.append(cand)
                        all_active.append(cand)
                        break

            # Pass 2: Fill any remaining slots with progressively relaxed spacing so user always gets requested count
            for relax in (0.65, 0.35, 0.12, 0.0):
                if len(picked) >= count_needed:
                    break
                sorted_pool = sorted(windows_pool, key=lambda w: w["score"], reverse=True)
                for w in sorted_pool:
                    if w in picked or w in all_active:
                        continue
                    if is_far_enough(w, all_active, min_gap_sec * relax):
                        picked.append(w)
                        all_active.append(w)
                        if len(picked) >= count_needed:
                            break
            return picked

        chosen_clips = list(ai_seed_clips)
        needed_more = max(0, max_clips - len(chosen_clips))

        if needed_more > 0:
            if clip_dur_cfg == "mix" and total_dur >= 270.0 and max_clips >= 3 and not ai_seed_clips:
                # Smart Mix: Generate BOTH viral Shorts (45-65s) AND Long Story Highlights (2-3 minutes / 120-180s)!
                n_long = max(1, int(round(max_clips * 0.38)))
                n_short = max(1, max_clips - n_long)
                long_target = 155.0 if total_dur >= 720.0 else 120.0
                long_min = 105.0 if total_dur >= 720.0 else 85.0
                long_max = 205.0 if total_dur >= 720.0 else 155.0
                long_wins = build_windows(long_target, long_min, long_max, 28.0, 2.8, "Long_2-3m")
                short_wins = build_windows(54.0, 32.0, 78.0, 15.0, 2.3, "Short")

                picked_long = pick_spread_clips(long_wins, n_long, chosen_clips, max(15.0, (total_dur / max(1, n_long)) * 0.30))
                chosen_clips.extend(picked_long)
                picked_short = pick_spread_clips(short_wins, n_short, chosen_clips, max(12.0, (total_dur / max(1, max_clips)) * 0.28))
                chosen_clips.extend(picked_short)
                if len(chosen_clips) < max_clips and short_wins:
                    extra = pick_spread_clips(short_wins, max_clips - len(chosen_clips), chosen_clips, 6.0)
                    chosen_clips.extend(extra)
            else:
                if clip_dur_cfg == "long_3m":
                    clip_target, min_clip_dur, max_clip_span, pause_brk, m_gap, tag_lbl = 175.0, 125.0, 220.0, 30.0, 3.0, "Long_3m"
                elif clip_dur_cfg == "long_2m":
                    clip_target, min_clip_dur, max_clip_span, pause_brk, m_gap, tag_lbl = 125.0, 88.0, 160.0, 25.0, 2.8, "Long_2m"
                elif clip_dur_cfg == "med_90":
                    clip_target, min_clip_dur, max_clip_span, pause_brk, m_gap, tag_lbl = 80.0, 54.0, 110.0, 18.0, 2.5, "Med_90s"
                else:
                    # "short_60", "mix" top-up, or fallback on very short videos
                    clip_target = 54.0 if total_dur >= 240 else max(22.0, min(48.0, total_dur * 0.28))
                    min_clip_dur = max(16.0, clip_target * 0.62)
                    max_clip_span = clip_target * 1.45
                    pause_brk, m_gap, tag_lbl = 15.0, 2.3, "Short"

                windows = build_windows(clip_target, min_clip_dur, max_clip_span, pause_brk, m_gap, tag_lbl)
                min_gap = max(8.0, (total_dur / float(max_clips)) * 0.26)
                if windows:
                    picked = pick_spread_clips(windows, needed_more, chosen_clips, min_gap)
                    chosen_clips.extend(picked)

        # Tier 2: Relaxed window builder for sparse-speech / music-heavy / long-pause videos
        if len(chosen_clips) < max_clips and total_dur >= 30.0:
            relaxed_target = max(18.0, min(45.0, (total_dur / float(max_clips)) * 0.72))
            relaxed_min = max(10.0, relaxed_target * 0.45)
            relaxed_wins = build_windows(relaxed_target, relaxed_min, relaxed_target * 1.6, 45.0, 3.0, "Highlight")
            if relaxed_wins:
                extra = pick_spread_clips(relaxed_wins, max_clips - len(chosen_clips), chosen_clips, 3.0)
                chosen_clips.extend(extra)

        # Tier 3: Guaranteed energy-guided time-slice fill so requested count is honored whenever video duration allows
        if len(chosen_clips) < max_clips and total_dur >= 15.0:
            slice_len = max(12.0, min(50.0, (total_dur / float(max_clips)) * 0.85))
            # Build candidate non-overlapping intervals filling open gaps
            busy = sorted([(c["start"], c["end"]) for c in chosen_clips])
            gaps = []
            cursor = 0.0
            for bs, be in busy:
                if bs - cursor >= 10.0:
                    gaps.append((cursor, bs))
                cursor = max(cursor, be)
            if total_dur - cursor >= 10.0:
                gaps.append((cursor, total_dur))

            cand_slices = []
            for gs, ge in gaps:
                g_dur = ge - gs
                n_fit = max(1, int(g_dur // max(10.0, slice_len)))
                step_g = g_dur / float(n_fit)
                for k in range(n_fit):
                    s0 = gs + k * step_g
                    s1 = min(ge, s0 + min(slice_len, step_g - 0.5 if step_g > 11.0 else step_g))
                    if s1 - s0 >= 8.0:
                        matched_g = [dict(x) for x in cleaned if x["end"] > s0 and x["start"] < s1]
                        if not matched_g:
                            matched_g = [{"start": s0, "end": s1, "words": [], "text": ""}]
                        avg_e = float(np.mean(rms_profile[int(s0):max(int(s0) + 1, int(s1))])) if len(rms_profile) > 0 else 0.0
                        cand_slices.append({
                            "tag": "Highlight",
                            "start": matched_g[0]["start"],
                            "end": matched_g[-1]["end"],
                            "mid": 0.5 * (s0 + s1),
                            "score": avg_e,
                            "segs": merge_close_intervals(matched_g, max_gap=2.5),
                        })
            cand_slices.sort(key=lambda c: c["score"], reverse=True)
            for cs_item in cand_slices:
                if len(chosen_clips) >= max_clips:
                    break
                if all(cs_item["end"] + 1.0 <= c["start"] or cs_item["start"] >= c["end"] + 1.0 for c in chosen_clips):
                    chosen_clips.append(cs_item)

        if not chosen_clips:
            return [("Highlight", merge_close_intervals(cleaned[:12], max_gap=2.2))]

        chosen_clips.sort(key=lambda c: c["start"])
        return [(c.get("tag", "Highlight"), c["segs"]) for c in chosen_clips[:max_clips]]

    return [("Highlight", merge_close_intervals(cleaned, max_gap=2.0))]


def build_segment_re_layout_filter(in_path, seg, orig_w, orig_h, aspect_mode):
    """
    Reap Video Smart Auto Re-Layout Engine:
    - aspect_mode == '16:9': Keep original 16:9 widescreen (1920x1080)
    - aspect_mode == '9:16_fit': Scale 16:9 video centered inside 9:16 (1080x1920) over an ambient blurred backdrop (0% cropped!)
    - aspect_mode == '9:16_crop': Force 9:16 vertical speaker crop
    - aspect_mode in ('9:16', '9:16_auto'):
        * Inspects frames in `seg` using OpenCV Face Detection:
        * 2 Speakers (Left & Right) -> Top/Bottom Split-Screen 9:16 Layout (1080x960 top + 1080x960 bottom)
        * 1 Speaker -> Active Speaker 9:16 Face-Track Crop
        * 0 Faces (Slide / Screen Share / Presentation Text) -> Smart Fit-Center with Ambient Blur Backdrop so slide text is NEVER cut off!
    """
    if aspect_mode == "16:9":
        return "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1"

    fit_center_filter = (
        "split[bg][fg];"
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=28:4,eq=brightness=-0.14[bg2];"
        "[fg]scale=1080:-2:force_original_aspect_ratio=decrease[fg2];"
        "[bg2][fg2]overlay=(W-w)/2:(H-h)/2,setsar=1"
    )

    if aspect_mode == "9:16_fit" or orig_w <= orig_h:
        if orig_w <= orig_h:
            return "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1"
        return fit_center_filter

    crop_w = int(orig_h * 9 / 16)
    crop_w = min(orig_w, max(64, crop_w - (crop_w % 2)))
    default_x = (orig_w - crop_w) // 2
    default_x = default_x - (default_x % 2)

    if cv2 is None:
        return fit_center_filter if aspect_mode != "9:16_crop" else f"crop={crop_w}:{orig_h}:{default_x}:0,scale=1080:1920,setsar=1"

    try:
        cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        face_cascade = cv2.CascadeClassifier(cascade_path)
        cap = cv2.VideoCapture(in_path)
        if not cap.isOpened():
            return fit_center_filter if aspect_mode != "9:16_crop" else f"crop={crop_w}:{orig_h}:{default_x}:0,scale=1080:1920,setsar=1"

        dur = max(0.3, seg["end"] - seg["start"])
        n_samples = min(9, max(3, int(dur / 1.5) + 1))
        sample_times = [seg["start"] + (i + 0.5) * (dur / n_samples) for i in range(n_samples)]

        single_centers = []
        dual_pairs = []

        for t in sample_times:
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            small_h = 360
            scale = small_h / float(orig_h)
            small_w = int(orig_w * scale)
            gray = cv2.cvtColor(cv2.resize(frame, (small_w, small_h)), cv2.COLOR_BGR2GRAY)
            faces = face_cascade.detectMultiScale(gray, scaleFactor=1.13, minNeighbors=4, minSize=(26, 26))
            if len(faces) >= 2:
                # Sort by area descending, take top 2
                top2 = sorted(faces, key=lambda r: r[2] * r[3], reverse=True)[:2]
                cx_a = int((top2[0][0] + top2[0][2] * 0.5) / scale)
                cx_b = int((top2[1][0] + top2[1][2] * 0.5) / scale)
                left_cx, right_cx = min(cx_a, cx_b), max(cx_a, cx_b)
                if (right_cx - left_cx) >= int(orig_w * 0.22):
                    dual_pairs.append((left_cx, right_cx))
                    continue
            if len(faces) >= 1:
                fx, fy, fw, fh = max(faces, key=lambda r: r[2] * r[3])
                cx = int((fx + fw * 0.5) / scale)
                single_centers.append(cx)
        cap.release()

        # Case 1: 2 Speakers Sitting Left & Right -> Reap-style Top/Bottom Split Screen!
        if aspect_mode != "9:16_crop" and len(dual_pairs) >= max(2, len(sample_times) // 3):
            med_left = int(np.median([p[0] for p in dual_pairs]))
            med_right = int(np.median([p[1] for p in dual_pairs]))
            box_w = min(orig_w // 2, int(orig_h * (1080.0 / 960.0)))
            box_w = max(64, box_w - (box_w % 2))
            box_h = min(orig_h, int(box_w * (960.0 / 1080.0)))
            box_h = max(64, box_h - (box_h % 2))
            y_off = max(0, (orig_h - box_h) // 4)
            y_off = y_off - (y_off % 2)
            x1 = max(0, min(orig_w - box_w, med_left - box_w // 2))
            x2 = max(0, min(orig_w - box_w, med_right - box_w // 2))
            x1, x2 = x1 - (x1 % 2), x2 - (x2 % 2)
            return (
                f"split[top][bot];"
                f"[top]crop={box_w}:{box_h}:{x1}:{y_off},scale=1080:960[t2];"
                f"[bot]crop={box_w}:{box_h}:{x2}:{y_off},scale=1080:960[b2];"
                f"[t2][b2]vstack=inputs=2,setsar=1"
            )

        # Case 2: 1 Active Speaker -> Smooth 9:16 Face-Track Crop
        if len(single_centers) >= 1:
            median_cx = int(np.median(single_centers))
            crop_x = max(0, min(orig_w - crop_w, median_cx - crop_w // 2))
            crop_x = crop_x - (crop_x % 2)
            return f"crop={crop_w}:{orig_h}:{crop_x}:0,scale=1080:1920,setsar=1"

        # Case 3: 0 Faces Detected (Presentation Slide / Screen Share / Title Card)
        if aspect_mode == "9:16_crop":
            return f"crop={crop_w}:{orig_h}:{default_x}:0,scale=1080:1920,setsar=1"
        return fit_center_filter
    except Exception:
        return fit_center_filter


def pick_contextual_emoji(words_chunk):
    for w in words_chunk:
        clean = re.sub(r"[^\wàáảãạăắằẳẵặâấầẩẫậèéẻẽẹêếềểễệìíỉĩịòóỏõọôốồổỗộơớờởỡợùúủũụưứừửữựỳýỷỹỵđ]", "", w["word"].lower())
        if clean in EMOJI_MAP:
            return EMOJI_MAP[clean]
    joined = " ".join(w["word"].lower() for w in words_chunk)
    for k, em in EMOJI_MAP.items():
        if len(k) > 3 and k in joined:
            return em
    return None


def format_ass_time(sec):
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    if cs >= 100:
        cs = 99
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def split_words_into_timed_chunks(words, max_words):
    """
    Group words into natural timed phrase chunks.
    Immediately splits into a new chunk whenever there is a pause > 0.38s between words
    or when a word ends with punctuation, so future words NEVER appear early across a pause.
    """
    if not words:
        return []
    chunks = []
    cur = [words[0]]
    for w in words[1:]:
        prev = cur[-1]
        gap = w["start"] - prev["end"]
        ends_punct = prev["word"].endswith((".", "!", "?", ";", ":")) or (
            prev["word"].endswith(",") and len(cur) >= 2
        )
        if len(cur) >= max_words or gap > 0.38 or ends_punct:
            chunks.append(cur)
            cur = [w]
        else:
            cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


def build_direct_ass_subtitles(direct_segs, ass_path, is_vertical, style_id="beasty", auto_emoji=True, cap_anim="auto", cap_font="auto"):
    """
    Generate CapCut-grade word-by-word 2-layer .ASS subtitles directly from the true audio
    timeframe of the final cut video (`joined.mp4`) using shared `caption_styles.py`.
    """
    try:
        import caption_styles
        caption_styles.build_capcut_ass(
            direct_segs,
            ass_path,
            is_vertical=is_vertical,
            style_id=style_id,
            cap_size="medium",
            cap_pos="bottom",
            auto_emoji=auto_emoji,
            cap_anim=cap_anim,
            cap_font=cap_font,
        )
        return
    except Exception as _cs_err:
        sys.stderr.write(f"[WARN] caption_styles fallback: {_cs_err}\n")
    play_x, play_y = (1080, 1920) if is_vertical else (1920, 1080)
    font_size = 54 if is_vertical else 42
    margin_v = 250 if is_vertical else 85

    if style_id == "popline":
        style_line = f"Style: PizzaSub,Segoe UI Black,{font_size},&H00FFFFFF,&H00FFFFFF,&H00281018,&H90ED3A7C,-1,0,0,0,100,100,0.5,0,1,3.2,1.5,2,65,65,{margin_v},1"
    elif style_id == "deep_diver":
        style_line = f"Style: PizzaSub,Segoe UI Semibold,{font_size},&H00F8FAFC,&H00FFFFFF,&H301E293B,&H451E293B,-1,0,0,0,100,100,0.5,0,3,14.0,0.0,2,70,70,{margin_v},1"
    elif style_id == "one_punch":
        punch_fs = int(font_size * 1.30)
        style_line = f"Style: PizzaSub,Impact,{punch_fs},&H0000EAFF,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,105,105,1.2,0,1,5.0,2.5,2,50,50,{margin_v},1"
    elif style_id == "glow":
        style_line = f"Style: PizzaSub,Segoe UI Bold,{font_size},&H00FFFFFF,&H00D4EA5E,&H00D4B814,&H60000000,-1,0,0,0,100,100,0.8,0,1,3.5,0.0,2,65,65,{margin_v},1"
    else:
        style_line = f"Style: PizzaSub,Arial Black,{font_size},&H0000D6FF,&H00FFFFFF,&H00080C14,&H90000000,-1,0,0,0,100,100,0.5,0,1,3.6,1.5,2,65,65,{margin_v},1"

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {play_x}
PlayResY: {play_y}
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{style_line}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    max_words = 1 if style_id == "one_punch" else (4 if is_vertical else 6)

    all_words = []
    for seg in direct_segs:
        wlist = seg.get("words") or []
        if wlist:
            all_words.extend(wlist)
        elif seg.get("text"):
            s_t = max(0.0, float(seg["start"]))
            e_t = max(s_t + 0.3, float(seg["end"]))
            safe_txt = seg["text"].replace("{", "").replace("}", "").upper()
            events.append(f"Dialogue: 0,{format_ass_time(s_t)},{format_ass_time(e_t)},PizzaSub,,0,0,0,,{safe_txt}")

    for chunk in split_words_into_timed_chunks(all_words, max_words):
        emoji_str = ""
        if auto_emoji:
            em = pick_contextual_emoji(chunk)
            if em:
                emoji_str = f"\\N{{\\fs{int(font_size * 1.15)}}}{em}"

        if style_id == "one_punch":
            w = chunk[0]
            w_s = max(0.0, w["start"])
            w_e = min(w["end"] + 0.14, w_s + 0.70)
            if w_e <= w_s + 0.04:
                w_e = w_s + 0.16
            tok = w["word"].replace("{", "").replace("}", "").upper()
            line_txt = f"{{\\fscx118\\fscy118\\t(0,120,\\fscx100\\fscy100)\\c&H0000E5FF&}}{tok}{emoji_str}"
            events.append(f"Dialogue: 0,{format_ass_time(w_s)},{format_ass_time(w_e)},PizzaSub,,0,0,0,,{line_txt}")
        else:
            for idx_w, active_w in enumerate(chunk):
                w_s = max(0.0, active_w["start"])
                if idx_w + 1 < len(chunk):
                    w_e = chunk[idx_w + 1]["start"]
                else:
                    w_e = min(active_w["end"] + 0.14, active_w["start"] + 0.80)
                if w_e <= w_s + 0.04:
                    w_e = w_s + 0.14

                parts = []
                for j, w_obj in enumerate(chunk):
                    tok = w_obj["word"].replace("{", "").replace("}", "")
                    if style_id in ("beasty", "popline", "default"):
                        tok = tok.upper()
                    if j == idx_w:
                        if style_id == "popline":
                            parts.append(f"{{\\c&H00FF95B8&\\3c&H00ED3A7C&\\bord5}}{tok}{{\\c&H00FFFFFF&\\3c&H00281018&\\bord3.2}}")
                        elif style_id == "deep_diver":
                            parts.append(f"{{\\c&H0024BFFB&}}{tok}{{\\c&H00F8FAFC&}}")
                        elif style_id == "glow":
                            parts.append(f"{{\\blur3\\c&H00D4EA5E&}}{tok}{{\\blur1\\c&H00FFFFFF&}}")
                        else:
                            parts.append(f"{{\\c&H0000D6FF&\\fscx108\\fscy108}}{tok}{{\\fscx100\\fscy100}}")
                    else:
                        parts.append(f"{{\\c&H00FFFFFF&}}{tok}")
                line_txt = " ".join(parts) + emoji_str
                events.append(f"Dialogue: 0,{format_ass_time(w_s)},{format_ass_time(w_e)},PizzaSub,,0,0,0,,{line_txt}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(events) + "\n")


def render_clip_with_ffmpeg(
    ffmpeg_bin, in_path, out_path, segs, aspect, captions_on, orig_w, orig_h,
    tier="auto", cap_style="beasty", clip_idx=1, total_clips=1, ai_cfg=None, target_lang=""
):
    """
    Frame-accurate multi-core segment extraction with GPU Hardware Encoder auto-offload (NVENC/AMF/QSV -> libx264),
    75% CPU budget cap (never overloads the PC), and direct post-cut Whisper transcription of `joined.mp4`.
    """
    abs_out_path = os.path.abspath(out_path)
    tmp_dir = tempfile.mkdtemp(prefix="pizza_ai_clip_")
    try:
        is_vertical = (aspect != "16:9")
        n_segs = max(1, len(segs))
        # 07/12/2026 (1.0.8.15): render speed from the stdin payload (default balanced = current presets).
        render_speed = str(((ai_cfg or {}).get("render_speed") or "balanced")).strip().lower()
        if render_speed not in ("balanced", "fast"):
            render_speed = "balanced"
        enc_name, enc_flags = detect_best_h264_encoder(ffmpeg_bin, render_speed)
        cpu_fallback_flags = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]

        max_workers = max(2, min(3, SAFE_CPU_THREADS // 4))
        per_worker_threads = str(max(2, SAFE_CPU_THREADS // max_workers))

        def extract_one_segment(item):
            idx, s = item
            p_file = os.path.join(tmp_dir, f"part_{idx:04d}.mp4")
            dur = max(0.45, s["end"] - s["start"])
            coarse_ss = max(0.0, s["start"] - 2.0)
            fine_ss = max(0.0, s["start"] - coarse_ss)
            scene_vf = build_segment_re_layout_filter(in_path, s, orig_w, orig_h, aspect)
            full_vf = f"{scene_vf},fps=30,format=yuv420p"

            base_cmd = [
                ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                "-threads", per_worker_threads,
                "-ss", f"{coarse_ss:.3f}",
                "-i", in_path,
                "-ss", f"{fine_ss:.3f}",
                "-t", f"{dur:.3f}",
                "-vf", full_vf,
                "-r", "30",
            ]
            tail_cmd = [
                "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000",
                "-shortest",
                "-movflags", "+faststart",
                p_file
            ]
            run_cmd(base_cmd + enc_flags + tail_cmd)
            if (not os.path.isfile(p_file) or os.path.getsize(p_file) <= 1024) and enc_name != "libx264":
                run_cmd(base_cmd + cpu_fallback_flags + tail_cmd)
            if os.path.isfile(p_file) and os.path.getsize(p_file) > 1024:
                return (idx, p_file)
            return (idx, None)

        results = []
        done_cnt = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
            futures = [ex.submit(extract_one_segment, (idx, s)) for idx, s in enumerate(segs)]
            for fut in concurrent.futures.as_completed(futures):
                res = fut.result()
                results.append(res)
                done_cnt += 1
                pct = 54 + int((done_cnt / n_segs) * 24)
                emit_prog(pct, f"Rendering scene {done_cnt}/{n_segs} ({enc_name.upper()} · Clip {clip_idx}/{total_clips})...")

        results.sort(key=lambda x: x[0])
        part_files = [p for _, p in results if p]

        if not part_files:
            raise RuntimeError("No video segments could be extracted")

        emit_prog(80, "Joining highlight scenes...")
        joined_mp4 = os.path.join(tmp_dir, "joined.mp4")
        if len(part_files) == 1:
            shutil.copyfile(part_files[0], joined_mp4)
        else:
            concat_list = os.path.join(tmp_dir, "concat.txt")
            with open(concat_list, "w", encoding="utf-8") as f:
                for pf in part_files:
                    safe_p = pf.replace("\\", "/")
                    f.write(f"file '{safe_p}'\n")
            run_cmd([
                ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                "-threads", str(SAFE_CPU_THREADS),
                "-f", "concat", "-safe", "0", "-i", concat_list,
                "-fflags", "+genpts",
                "-c:v", "copy",
                "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000",
                "-movflags", "+faststart",
                joined_mp4
            ])

        if captions_on:
            # Measure & transcribe the FINAL CUT video (`joined.mp4`) directly so captions
            # match the exact millisecond timeframe of the rendered highlight video!
            emit_prog(84, "Aligning exact post-cut word timestamps...")
            joined_wav = os.path.join(tmp_dir, "joined_audio.wav")
            extract_audio_wav(ffmpeg_bin, joined_mp4, joined_wav)
            jw, jh, _, joined_dur = get_video_info(joined_mp4, ffmpeg_bin=ffmpeg_bin)
            direct_segs = transcribe_with_whisper(joined_wav, tier, total_dur=joined_dur, prog_range=(85, 91))
            t_lang = (target_lang or "").strip().lower()
            if direct_segs and t_lang and t_lang != "orig" and is_cloud_ai_usable(ai_cfg):
                loc_segs, ok_loc = translate_timed_segments_cloud(
                    direct_segs, t_lang, mode="burn_captions", ai_cfg=ai_cfg
                )
                if ok_loc and loc_segs:
                    # Redistribute translated words evenly across each segment's timeframe
                    rebuilt = []
                    for ls in loc_segs:
                        s0 = float(ls.get("start", 0.0))
                        e0 = max(s0 + 0.2, float(ls.get("end", s0 + 1.0)))
                        toks = [t for t in str(ls.get("text") or "").split() if t]
                        new_words = []
                        if toks:
                            step_d = (e0 - s0) / float(len(toks))
                            for wi, tok in enumerate(toks):
                                new_words.append({
                                    "word": tok,
                                    "start": s0 + wi * step_d,
                                    "end": s0 + (wi + 1) * step_d,
                                    "is_filler": False,
                                })
                        rebuilt.append({
                            "start": s0,
                            "end": e0,
                            "text": ls.get("text", ""),
                            "words": new_words,
                        })
                    direct_segs = rebuilt
            ass_path = os.path.join(tmp_dir, "captions.ass")
            build_direct_ass_subtitles(
                direct_segs,
                ass_path,
                is_vertical,
                style_id=cap_style,
                auto_emoji=True,
                cap_anim=str((ai_cfg or {}).get("cap_anim") or "auto"),
                cap_font=str((ai_cfg or {}).get("cap_font") or "auto"),
            )
            emit_prog(94, f"Burning {cap_style.upper()} captions ({enc_name.upper()})...")
            flt_chk = subprocess.run([ffmpeg_bin, "-hide_banner", "-filters"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW, check=False)
            has_sub_flt = (" subtitles " in (flt_chk.stdout or ""))
            # Prefer libass when available so true CapCut motion animations, karaoke sweeps & neon halos render faithfully!
            use_cuda_overlay = (not has_sub_flt) and (render_speed == "fast" and enc_name == "h264_nvenc" and detect_cuda_overlay(ffmpeg_bin))
            sub_tail = [
                "-c:a", "copy",
                "-movflags", "+faststart",
                abs_out_path
            ]
            if has_sub_flt and not use_cuda_overlay:
                sub_base = [
                    ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                    "-threads", str(SAFE_CPU_THREADS),
                    "-i", joined_mp4,
                    "-vf", "subtitles=captions.ass",
                ]
                subprocess.run(
                    sub_base + enc_flags + sub_tail,
                    cwd=tmp_dir,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    creationflags=CREATE_NO_WINDOW,
                    check=False,
                )
                if (not os.path.isfile(abs_out_path) or os.path.getsize(abs_out_path) < 1024) and enc_name != "libx264":
                    subprocess.run(
                        sub_base + cpu_fallback_flags + sub_tail,
                        cwd=tmp_dir,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        creationflags=CREATE_NO_WINDOW,
                        check=False,
                    )
            if use_cuda_overlay or not os.path.isfile(abs_out_path) or os.path.getsize(abs_out_path) < 1024:
                # Universal Pillow PNG concat-overlay fallback for macOS FFmpeg builds without libass
                # (07/12/2026 1.0.8.15: also the texture source for the CUDA overlay path)
                try:
                    from PIL import Image, ImageDraw, ImageFont
                    band_h = max(140, int(jh * 0.24))
                    if band_h % 2 == 1:
                        band_h += 1
                    band_y = max(0, jh - band_h - (180 if is_vertical else 50))
                    fs_px = 52 if is_vertical else 40
                    fnt = ImageFont.load_default()
                    for fp in [
                        "C:/Windows/Fonts/arialbd.ttf",
                        "C:/Windows/Fonts/segoeuib.ttf",
                        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
                        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
                        "/System/Library/Fonts/Helvetica.ttc",
                    ]:
                        if os.path.isfile(fp):
                            try:
                                fnt = ImageFont.truetype(fp, fs_px)
                                break
                            except Exception as _err:
                                sys.stderr.write(f"[WARN] ai_studio_worker.py:L1271: {_err}\n")
                    blank_p = os.path.join(tmp_dir, "hl_blank.png")
                    Image.new("RGBA", (jw, band_h), (0, 0, 0, 0)).save(blank_p, "PNG")
                    with open(ass_path, "r", encoding="utf-8") as af:
                        ass_lines = af.read().splitlines()
                    def parse_ts(s):
                        p = s.strip().split(":")
                        return int(p[0]) * 3600.0 + int(p[1]) * 60.0 + float(p[2])
                    c_lines = []
                    t_cur = 0.0
                    stroke_w = max(2, fs_px // 11)
                    ev_idx = 0
                    for line in ass_lines:
                        if not line.startswith("Dialogue:"):
                            continue
                        parts = line[9:].strip().split(",", 9)
                        if len(parts) < 10:
                            continue
                        s_t = max(t_cur, parse_ts(parts[1]))
                        e_t = max(s_t, parse_ts(parts[2]))
                        if e_t - s_t < 0.03:
                            continue
                        if s_t - t_cur > 0.02:
                            c_lines.append(f"file 'hl_blank.png'\nduration {s_t - t_cur:.4f}")
                        im = Image.new("RGBA", (jw, band_h), (0, 0, 0, 0))
                        dr = ImageDraw.Draw(im)
                        raw_clean = parts[9].split("\\N")[0]
                        tokens = [t for t in raw_clean.split(" ") if t]
                        w_objs = []
                        for tok in tokens:
                            cw = re.sub(r"\{[^}]*\}", "", tok)
                            if not cw:
                                continue
                            is_act = ("\\fscx" in tok) or ("\\bord5" in tok) or ("\\c&H0024BFFB" in tok) or ("\\blur3" in tok) or (cap_style == "one_punch")
                            col = (255, 214, 0, 255) if is_act else (255, 255, 255, 255)
                            wb = dr.textbbox((0, 0), cw, font=fnt, stroke_width=stroke_w)
                            w_objs.append((cw, col, wb[2] - wb[0], wb[3] - wb[1]))
                        if w_objs:
                            sp_w = max(8, int(fs_px * 0.28))
                            tot_w = sum(x[2] for x in w_objs) + sp_w * (len(w_objs) - 1)
                            max_h = max(x[3] for x in w_objs)
                            cx = max(20, (jw - tot_w) // 2)
                            cy = (band_h - max_h) // 2
                            for cw_txt, col, ww, wh in w_objs:
                                dr.text((cx, cy), cw_txt, font=fnt, fill=col, stroke_width=stroke_w, stroke_fill=(10, 14, 24, 245))
                                cx += ww + sp_w
                        p_nm = f"hl_sub_{ev_idx:04d}.png"
                        ev_idx += 1
                        im.save(os.path.join(tmp_dir, p_nm), "PNG")
                        c_lines.append(f"file '{p_nm}'\nduration {e_t - s_t:.4f}")
                        t_cur = e_t
                    if t_cur < joined_dur + 0.5:
                        c_lines.append(f"file 'hl_blank.png'\nduration {joined_dur + 0.5 - t_cur:.4f}")
                    c_lines.append("file 'hl_blank.png'")
                    c_file = os.path.join(tmp_dir, "hl_subs_concat.txt")
                    with open(c_file, "w", encoding="utf-8") as cf:
                        cf.write("\n".join(c_lines) + "\n")
                    pil_base = [
                        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                        "-threads", str(SAFE_CPU_THREADS),
                        "-i", joined_mp4,
                        "-f", "concat", "-safe", "0", "-i", c_file,
                        "-filter_complex", f"[0:v][1:v]overlay=0:{band_y}:format=auto:shortest=1[v]",
                        "-map", "[v]", "-map", "0:a?",
                    ]
                    if use_cuda_overlay:
                        cuda_base = build_cuda_burn_cmd(ffmpeg_bin, joined_mp4, c_file, band_y, str(SAFE_CPU_THREADS))
                        subprocess.run(cuda_base + enc_flags + sub_tail, cwd=tmp_dir, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW, check=False)
                    if not os.path.isfile(abs_out_path) or os.path.getsize(abs_out_path) < 1024:
                        subprocess.run(pil_base + enc_flags + sub_tail, cwd=tmp_dir, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW, check=False)
                    if (not os.path.isfile(abs_out_path) or os.path.getsize(abs_out_path) < 1024) and enc_name != "libx264":
                        subprocess.run(pil_base + cpu_fallback_flags + sub_tail, cwd=tmp_dir, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW, check=False)
                except Exception as _err:
                    sys.stderr.write(f"[WARN] ai_studio_worker.py:L1344: {_err}\n")
            if not os.path.isfile(abs_out_path) or os.path.getsize(abs_out_path) < 1024:
                shutil.copyfile(joined_mp4, abs_out_path)
        else:
            shutil.copyfile(joined_mp4, abs_out_path)
        emit_prog(99, "Finalizing highlight video...")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


# 2026-12-04 (1.0.8.6) - Windows MAX_PATH guard for AI SHORTS output names.
# Ken bug report 04/12/2026: AI SHORTS on the Nvidia Jensen Huang video failed
# twice with "FileNotFoundError: [Errno 2] No such file or directory" for a
# highlight clip whose full path was 284 chars. Windows caps paths at 260
# chars and this PC has long paths off (LongPathsEnabled=0), so ffmpeg
# (long-path aware) could WRITE the 284-char file but Python could never
# open/stat it again (os.path.isfile -> False, shutil.copyfile -> the
# FileNotFoundError above). The clip name repeats the (long) video stem
# twice - once in the "<stem>_AI_Highlights" folder, once in the file
# "<stem>_Highlight_NN_<tag>.mp4" - so long YouTube-style titles blow the
# limit. Fix: keep every generated path <= 240 chars. Short names are
# returned unchanged; long ones drop the repeated stem and keep the AI
# summary title (tag_label) as the main identifier. The user's original
# video file is NEVER renamed - only app-generated output names.
MAX_SAFE_PATH_LEN = 240
MAX_HIGHLIGHT_TAG_LEN = 40


def _clean_highlight_tag(tag_label):
    """Sanitize an AI highlight title for use in a file name."""
    tag = re.sub(r"[^\w]+", "_", str(tag_label or "").strip()).strip("_")
    return tag or "Highlight"


def _truncate_text(text, max_len):
    text = (text or "").strip()
    if len(text) <= max_len:
        return text
    return text[:max_len].rstrip("_- ")


def shorten_highlights_folder(out_dir, stem):
    """Folder for AI SHORTS clips, kept short enough that clip paths fit.

    Returns the folder path. Logs [PATH-SHORTEN] when the stem had to be cut.
    """
    folder = os.path.join(out_dir, f"{stem}_AI_Highlights")
    # Reserve room for the longest clip file name we may put inside.
    reserve = len("Highlight_99_") + MAX_HIGHLIGHT_TAG_LEN + len(".mp4") + 1
    if len(folder) + reserve <= MAX_SAFE_PATH_LEN:
        return folder
    keep = max(8, MAX_SAFE_PATH_LEN - reserve - len(out_dir) - 1 - len("_AI_Highlights"))
    short_stem = _truncate_text(stem, keep) or "video"
    short_folder = os.path.join(out_dir, f"{short_stem}_AI_Highlights")
    print(f"[PATH-SHORTEN] highlights folder too long ({len(folder)} chars) "
          f"for Windows MAX_PATH: '{folder}' -> '{short_folder}'", flush=True)
    return short_folder


def highlight_clip_path(shorts_dir, stem, tag_label, idx):
    """Full path of one highlight clip, guaranteed <= MAX_SAFE_PATH_LEN.

    Short names are returned exactly as before. When the path would be too
    long, the repeated video stem is dropped from the file name and the AI
    summary title (tag_label) becomes the identifier:
    "<stem>_Highlight_01_<tag>.mp4" -> "Highlight_01_<tag>.mp4". A tag that
    is still too long is truncated to fit. The clip index is always kept,
    so clips in one run can never collide.
    """
    tag = _truncate_text(_clean_highlight_tag(tag_label), MAX_HIGHLIGHT_TAG_LEN)
    fname = f"{stem}_Highlight_{idx:02d}_{tag}.mp4"
    clip = os.path.join(shorts_dir, fname)
    if len(clip) <= MAX_SAFE_PATH_LEN:
        return clip
    short_fname = f"Highlight_{idx:02d}_{tag}.mp4"
    short_clip = os.path.join(shorts_dir, short_fname)
    print(f"[PATH-SHORTEN] highlight clip too long ({len(clip)} chars) "
          f"for Windows MAX_PATH: '{fname}' -> '{short_fname}'", flush=True)
    if len(short_clip) <= MAX_SAFE_PATH_LEN:
        return short_clip
    room = MAX_SAFE_PATH_LEN - len(shorts_dir) - 1 - len(f"Highlight_{idx:02d}_.mp4")
    tag2 = _truncate_text(tag, max(4, room)) or "Clip"
    fname2 = f"Highlight_{idx:02d}_{tag2}.mp4"
    print(f"[PATH-SHORTEN] highlight tag truncated to fit Windows MAX_PATH: "
          f"'{tag}' -> '{tag2}'", flush=True)
    return os.path.join(shorts_dir, fname2)


# 2026-12-06 (1.0.8.13) - "Tu dung 1 cu bam" (Ken order 06/12/2026):
# one-click Auto Build: video (+ optional separate audio) -> Whisper
# transcript -> best scenes totalling the target length -> CUT TO CUT
# join -> auto-pace speed to hit the target exactly -> word-by-word
# captions burned in. Offline; reuses the AI Shorts scorer and
# render_clip_with_ffmpeg (which re-transcribes the final cut, so the
# captions match the rendered video by construction). The speed pass
# runs on the already-captioned video, so picture, audio and burned
# captions scale together and stay in sync - no caption re-timing math
# can drift (the failure mode rivals hit, see research 06/12/2026).
AUTO_BUILD_MIN_SECS = 10.0
AUTO_BUILD_MAX_SECS = 600.0
AUTO_BUILD_DEFAULT_SECS = 60.0
AUTO_BUILD_PACE_MIN = 0.5
AUTO_BUILD_PACE_MAX = 2.0
AUTO_BUILD_PACE_TOLERANCE_SECS = 0.5


def parse_auto_build_target_secs(raw):
    """Parse the target length (seconds) from the wheel prompt. Accepts
    the 30 / 60 / 90 presets or any custom value; clamps to 10-600s and
    falls back to 60s on garbage input."""
    try:
        v = float(str(raw).strip())
    except Exception:
        return AUTO_BUILD_DEFAULT_SECS
    if not math.isfinite(v):
        return AUTO_BUILD_DEFAULT_SECS
    return min(AUTO_BUILD_MAX_SECS, max(AUTO_BUILD_MIN_SECS, v))


def select_segments_for_target(scored_segments, target_secs):
    """Pick the highest-value speech segments totalling ~target_secs.

    Segments are dicts with start/end/score (+ words/text kept).
    Ranks by score-per-second, takes greedily until the budget is met,
    re-sorts chronologically, then trims the chronologically-last
    segment so the total hits the target exactly. When there is less
    speech than the target, returns everything and flags the shortfall
    for the auto-pace step. Returns (selected, stats).
    """
    usable = []
    for s in scored_segments or []:
        try:
            st, en = float(s["start"]), float(s["end"])
        except Exception:
            continue
        if en - st < 0.45:
            continue
        seg = dict(s)
        seg["start"], seg["end"] = st, en
        seg["score"] = float(s.get("score") or 0.0)
        seg["dur"] = en - st
        usable.append(seg)
    if not usable or target_secs <= 0:
        return [], {
            "total_secs": 0.0,
            "target_secs": float(target_secs),
            "shortfall_secs": float(target_secs),
            "trimmed": False,
        }
    ranked = sorted(usable, key=lambda s: (s["score"] / max(0.5, s["dur"])), reverse=True)
    picked, total = [], 0.0
    for s in ranked:
        picked.append(s)
        total += s["dur"]
        if total >= target_secs:
            break
    picked.sort(key=lambda s: s["start"])
    trimmed = False
    if total > target_secs:
        # Trim the chronologically-last segment so the total is exact.
        excess = total - target_secs
        last = picked[-1]
        new_end = last["end"] - excess
        if new_end - last["start"] >= 0.45:
            last["end"] = new_end
            last["dur"] = new_end - last["start"]
            last["words"] = [w for w in (last.get("words") or []) if float(w.get("start", 0.0)) < new_end]
            if last["words"]:
                last["words"][-1]["end"] = min(float(last["words"][-1].get("end", new_end)), new_end)
            last["text"] = " ".join(x["word"] for x in last["words"])
            total = target_secs
            trimmed = True
        # else: last segment too short to trim - keep the small overshoot.
    return picked, {
        "total_secs": round(total, 3),
        "target_secs": float(target_secs),
        "shortfall_secs": round(max(0.0, target_secs - total), 3),
        "trimmed": trimmed,
    }


def compute_auto_pace_factor(assembled_secs, target_secs):
    """Speed factor that stretches/shrinks the assembled cut onto the
    target length. Returns 1.0 when already on target (within
    tolerance), the factor when it is inside the safe atempo range
    [0.5, 2.0], else None (keep the natural duration and report it).
    factor > 1 = speed up (assembled longer than target);
    factor < 1 = slow down (assembled shorter than target)."""
    if target_secs <= 0 or assembled_secs <= 0:
        return None
    if abs(assembled_secs - target_secs) <= AUTO_BUILD_PACE_TOLERANCE_SECS:
        return 1.0
    factor = assembled_secs / target_secs
    if AUTO_BUILD_PACE_MIN <= factor <= AUTO_BUILD_PACE_MAX:
        return round(factor, 4)
    return None


def build_atempo_chain(factor):
    """Decompose a tempo ratio into valid ffmpeg atempo stages
    (0.5..=2.0 each), mirroring tts_provider._build_atempo_chain.
    Returns a list like ["atempo=1.5000"]."""
    f = float(factor)
    if f <= 0:
        raise ValueError("tempo factor must be > 0")
    stages = []
    while f > 2.0:
        stages.append("atempo=2.0")
        f /= 2.0
    while f < 0.5:
        stages.append("atempo=0.5")
        f *= 2.0
    stages.append(f"atempo={f:.4f}")
    return stages


def scale_word_timestamps(words, factor):
    """Re-time word timestamps after a speed change: a word at time t
    in the assembled cut plays at t / factor in the paced output.
    Used for the AUTO-BUILD result summary (final segment boundaries
    on the output timeline); the burned captions themselves stay in
    sync by construction because the speed pass runs on the video
    after captions are burned in."""
    if not words:
        return []
    f = float(factor)
    if f <= 0:
        raise ValueError("tempo factor must be > 0")
    out = []
    for w in words:
        nw = dict(w)
        nw["start"] = round(float(w.get("start", 0.0)) / f, 3)
        nw["end"] = round(float(w.get("end", 0.0)) / f, 3)
        out.append(nw)
    return out


def apply_speed_pace(ffmpeg_bin, in_path, out_path, factor, render_speed="balanced"):
    """Speed up / slow down a finished video by `factor` (video via
    setpts, audio via an atempo chain, pitch preserved). Raises on
    failure; the caller verifies the output duration."""
    enc_name, enc_flags = detect_best_h264_encoder(ffmpeg_bin, render_speed)
    cpu_fallback_flags = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
    af = ",".join(build_atempo_chain(factor))
    base_cmd = [
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
        "-threads", str(SAFE_CPU_THREADS),
        "-i", in_path,
        "-vf", f"setpts=PTS/{factor:.4f}",
        "-af", af,
        "-r", "30",
    ]
    tail_cmd = [
        "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000",
        "-shortest",
        "-movflags", "+faststart",
        os.path.abspath(out_path),
    ]
    run_cmd(base_cmd + enc_flags + tail_cmd)
    if (not os.path.isfile(out_path) or os.path.getsize(out_path) <= 1024) and enc_name != "libx264":
        run_cmd(base_cmd + cpu_fallback_flags + tail_cmd)
    if not os.path.isfile(out_path) or os.path.getsize(out_path) <= 1024:
        raise RuntimeError(f"Speed pass failed (factor {factor})")
    return out_path


def remux_with_external_audio(ffmpeg_bin, video_path, audio_path, out_path, video_dur):
    """Build a working copy of the video whose audio track is the
    separate audio file (trimmed to the video length). The rest of the
    pipeline then runs unchanged: transcription, scene picking and
    caption burn-in all use the external audio, and the cuts apply to
    picture + audio together."""
    run_cmd([
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
        "-threads", str(SAFE_CPU_THREADS),
        "-i", video_path,
        "-i", audio_path,
        "-map", "0:v:0", "-map", "1:a:0",
        "-t", f"{video_dur:.3f}",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000",
        "-movflags", "+faststart",
        os.path.abspath(out_path),
    ])
    if not os.path.isfile(out_path) or os.path.getsize(out_path) <= 1024:
        raise RuntimeError("Could not attach the separate audio file to the video")
    return out_path


def run_auto_build(in_path, out_path, out_dir, aspect, captions_on, clean_fillers,
                   tier, ffmpeg_bin, cap_style, target_secs, audio_path,
                   ai_cfg=None, target_lang=""):
    """One-click Auto Build pipeline (offline): transcribe -> score ->
    pick scenes totalling the target -> CUT TO CUT join -> auto-pace
    speed -> word-by-word captions burned in by render_clip_with_ffmpeg
    (which re-transcribes the final cut, so captions match by
    construction). Raises RuntimeError with a plain message on every
    expected failure; never emits a silent or wrong-length video."""
    target_secs = parse_auto_build_target_secs(target_secs)
    # 07/12/2026 (1.0.8.15): render speed from the stdin payload.
    render_speed = str(((ai_cfg or {}).get("render_speed") or "balanced")).strip().lower()
    if render_speed not in ("balanced", "fast"):
        render_speed = "balanced"
    emit_prog(3, "Probing video & target length...")
    orig_w, orig_h, _fps, total_dur = get_video_info(in_path, ffmpeg_bin=ffmpeg_bin)
    if target_secs > total_dur:
        raise RuntimeError(
            f"Target length {target_secs:g}s is longer than the video ({total_dur:.1f}s). "
            "Pick a shorter target or use a longer video - Auto Build never loops footage to fill time."
        )
    work_dir = tempfile.mkdtemp(prefix="pizza_auto_build_")
    try:
        working_video = in_path
        if audio_path:
            if not os.path.isfile(audio_path):
                raise RuntimeError(f"Separate audio file not found: {audio_path}")
            _aw, _ah, _afps, audio_dur = get_video_info(audio_path, ffmpeg_bin=ffmpeg_bin)
            if audio_dur < total_dur - 0.5:
                raise RuntimeError(
                    f"Separate audio ({audio_dur:.1f}s) is shorter than the video ({total_dur:.1f}s). "
                    "Use an audio file at least as long as the video."
                )
            emit_prog(6, "Attaching separate audio track...")
            working_video = os.path.join(work_dir, "working.mp4")
            remux_with_external_audio(ffmpeg_bin, in_path, audio_path, working_video, total_dur)
        tmp_wav = tempfile.mktemp(suffix=".wav", prefix="pizza_auto_build_aud_")
        try:
            emit_prog(8, "Extracting 16kHz audio stream...")
            extract_audio_wav(ffmpeg_bin, working_video, tmp_wav)
            emit_prog(11, "Analyzing acoustic energy profile...")
            rms_profile = compute_audio_rms_profile(tmp_wav, total_dur)
            segments = transcribe_with_whisper(tmp_wav, tier, total_dur=total_dur, prog_range=(12, 50))
        finally:
            if os.path.isfile(tmp_wav):
                try:
                    os.remove(tmp_wav)
                except Exception as _err:
                    sys.stderr.write(f"[WARN] ai_studio_worker.py:L1681: {_err}\n")
        if not segments or not any((s.get("words") or s.get("text")) for s in segments):
            raise RuntimeError(
                "No speech detected in this video - Auto Build needs spoken audio to write captions and pick scenes. "
                "Check the video has a voice track, or attach a separate audio file with speech."
            )
        emit_prog(52, "Scoring & picking best scenes for target length...")
        salience_map = compute_transcript_salience(segments)
        scored = []
        for seg in segments:
            for sub in clean_segment_fillers(seg, clean_fillers):
                sub["score"] = score_segment(sub, rms_profile, total_dur, salience_map)
                scored.append(sub)
        if not scored:
            raise RuntimeError(
                "No speech detected in this video - Auto Build needs spoken audio to write captions and pick scenes."
            )
        selected, sel_stats = select_segments_for_target(scored, target_secs)
        if not selected:
            raise RuntimeError(
                "No speech detected in this video - Auto Build needs spoken audio to write captions and pick scenes."
            )
        emit_prog(56, f"Cutting {len(selected)} scenes to ~{target_secs:g}s (CUT TO CUT)...")
        render_clip_with_ffmpeg(
            ffmpeg_bin, working_video, out_path, selected, aspect, captions_on, orig_w, orig_h, tier,
            cap_style=cap_style, clip_idx=1, total_clips=1, ai_cfg=ai_cfg, target_lang=target_lang,
        )
        # 2026-12-06 (1.0.8.13): auto-pace - the cut above lands within a
        # frame of the target when speech fills the budget; when speech is
        # short, stretch gently (slow down) instead of looping footage.
        # Captions were already burned in by render_clip_with_ffmpeg, so
        # the speed pass runs on the finished video: picture, audio and
        # burned captions scale together and stay in sync by construction.
        final_dur = get_exact_media_duration(out_path, sel_stats["total_secs"])
        pace = compute_auto_pace_factor(final_dur, target_secs)
        pace_applied = 1.0
        if pace is None:
            print(
                f"[AUTO-BUILD] keeping natural duration {final_dur:.2f}s "
                f"(target {target_secs:g}s would need an unsafe speed change)",
                flush=True,
            )
        elif pace != 1.0:
            emit_prog(96, f"Auto-pacing speed to hit {target_secs:g}s ({pace:.2f}x)...")
            paced_path = os.path.join(work_dir, "paced.mp4")
            apply_speed_pace(ffmpeg_bin, out_path, paced_path, pace, render_speed)
            paced_dur = get_exact_media_duration(paced_path, final_dur / pace)
            if abs(paced_dur - target_secs) <= 1.0:
                shutil.copyfile(paced_path, out_path)
                final_dur = paced_dur
                pace_applied = pace
            else:
                print(
                    f"[AUTO-BUILD] pace {pace}x missed target (got {paced_dur:.2f}s "
                    f"vs {target_secs:g}s), keeping natural cut",
                    flush=True,
                )
        # Final timeline summary (output-timeline segment boundaries,
        # re-timed by the applied pace) for the log + E2E verification.
        final_segs = []
        t_cursor = 0.0
        for s in selected:
            d = (s["end"] - s["start"]) / pace_applied
            final_segs.append({"start": round(t_cursor, 3), "end": round(t_cursor + d, 3)})
            t_cursor += d
        print(
            f"[AUTO-BUILD] target={target_secs:g}s actual={final_dur:.2f}s "
            f"pace={pace_applied:.2f}x segments={len(selected)} "
            f"shortfall={sel_stats['shortfall_secs']:.2f}s",
            flush=True,
        )
        print("RESULT_PATH:" + out_path, flush=True)
        return out_path
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def main():
    ai_cfg = read_stdin_payload()
    in_path = sys.argv[1]
    out_path = sys.argv[2]
    out_dir = sys.argv[3]
    mode = sys.argv[4]          # ai_shorts | ai_summary | ai_compilation | ai_clean_um
    aspect = sys.argv[5]        # 9:16 | 9:16_fit | 9:16_crop | 16:9
    captions_on = sys.argv[6] == "1"
    clean_fillers = sys.argv[7] == "1"
    tier = sys.argv[8]
    ffmpeg_bin = sys.argv[9]
    cap_style = sys.argv[10] if len(sys.argv) > 10 else "beasty"
    clip_count_cfg = sys.argv[11] if len(sys.argv) > 11 else "auto"
    clip_dur_cfg = sys.argv[12] if len(sys.argv) > 12 else "mix"
    target_lang = sys.argv[13] if len(sys.argv) > 13 else str(ai_cfg.get("target_lang") or "")

    # 2026-12-06 (1.0.8.13): one-click Auto Build runs its own pipeline.
    if mode == "ai_auto_build":
        target_secs = sys.argv[14] if len(sys.argv) > 14 else "60"
        audio_path = sys.argv[15] if len(sys.argv) > 15 else ""
        run_auto_build(
            in_path, out_path, out_dir, aspect, captions_on, clean_fillers,
            tier, ffmpeg_bin, cap_style, target_secs, audio_path,
            ai_cfg=ai_cfg, target_lang=target_lang,
        )
        return

    emit_prog(4, "Probing video timeframe & hardware encoders...")
    orig_w, orig_h, _fps, total_dur = get_video_info(in_path, ffmpeg_bin=ffmpeg_bin)

    tmp_wav = tempfile.mktemp(suffix=".wav", prefix="pizza_ai_aud_")
    try:
        emit_prog(8, "Extracting 16kHz audio stream...")
        extract_audio_wav(ffmpeg_bin, in_path, tmp_wav)
        emit_prog(11, "Analyzing acoustic energy profile...")
        rms_profile = compute_audio_rms_profile(tmp_wav, total_dur)
        segments = transcribe_with_whisper(tmp_wav, tier, total_dur=total_dur, prog_range=(12, 50))
    finally:
        if os.path.isfile(tmp_wav):
            try:
                os.remove(tmp_wav)
            except Exception as _err:
                sys.stderr.write(f"[WARN] ai_studio_worker.py:L1800: {_err}\n")

    emit_prog(52, "Scoring & selecting best highlight scenes...")
    clip_groups = select_clips_by_mode(
        segments, rms_profile, total_dur, mode, clean_fillers, clip_count_cfg, clip_dur_cfg, ai_cfg=ai_cfg
    )

    if mode in ("ai_shorts", "ai_full_parts") and len(clip_groups) > 1:
        stem = os.path.splitext(os.path.basename(in_path))[0]
        # 2026-12-04 (1.0.8.6): shorten generated highlight paths (see
        # shorten_highlights_folder / highlight_clip_path). Over-long files
        # left in this folder by older versions are never opened here, so a
        # re-run cannot crash on them; the new clips use short names.
        shorts_dir = shorten_highlights_folder(out_dir, stem)
        os.makedirs(shorts_dir, exist_ok=True)
        produced = []
        for idx, (tag_label, seg_grp) in enumerate(clip_groups, start=1):
            clip_out = highlight_clip_path(shorts_dir, stem, tag_label, idx)
            render_clip_with_ffmpeg(
                ffmpeg_bin, in_path, clip_out, seg_grp, aspect, captions_on, orig_w, orig_h, tier,
                cap_style=cap_style, clip_idx=idx, total_clips=len(clip_groups), ai_cfg=ai_cfg, target_lang=target_lang
            )
            if os.path.isfile(clip_out):
                produced.append(clip_out)
        if produced:
            shutil.copyfile(produced[0], out_path)
            print("RESULT_PATH:" + produced[0], flush=True)
            return

    first_segs = clip_groups[0][1] if isinstance(clip_groups[0], tuple) else clip_groups[0]
    render_clip_with_ffmpeg(
        ffmpeg_bin, in_path, out_path, first_segs, aspect, captions_on, orig_w, orig_h, tier,
        cap_style=cap_style, clip_idx=1, total_clips=1, ai_cfg=ai_cfg, target_lang=target_lang
    )
    print("RESULT_PATH:" + out_path, flush=True)


if __name__ == "__main__":
    main()
