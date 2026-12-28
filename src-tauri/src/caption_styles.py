# -*- coding: utf-8 -*-
r"""
Pizza Converter — Shared CapCut-Grade Dynamic Caption Engine (.ASS v4+)

Single source of truth for stylized word-by-word kinetic subtitles across:
  - AI Highlight / Summary / Full Parts / Auto Build (`ai_studio_worker.py`)
  - Burn Captions & AI Dubbing (`ai_studio.rs`)
  - Smart Cut & Video Montage Studio (`montage_worker.py`)

Features:
  - 14 CapCut-inspired creator styles (with legacy alias mapping)
  - True 2-layer ASS compositing for crisp neon halos & rounded pill boxes
  - Smooth spring-pop scale animations and true `\kf` karaoke fill sweeps
  - Automatic vertical (1080x1920) vs widescreen (1920x1080) typography
  - Support for cap_size (small / medium / large) and cap_pos (bottom / middle)
  - Smart contextual emoji overlays & punctuation-aware chunking

ASS color format reminder: &HAABBGGRR (AA=00 opaque, FF transparent).
"""

import re
import sys


# Canonical style IDs in display order
STYLE_IDS = [
    "beasty",
    "hormozi",
    "karaoke",
    "marker",
    "roleplay",
    "popline",
    "deep_diver",
    "one_punch",
    "glow",
    "neon_pink",
    "gold_luxury",
    "minimal_box",
    "electric_blue",
    "comic_fire",
]

STYLE_ALIASES = {
    "default": "beasty",
    "neon_yellow": "beasty",
    "pink_gradient": "popline",
    "classic": "minimal_box",
    "netflix": "minimal_box",
    "cinema": "minimal_box",
    "fire": "comic_fire",
    "gold": "gold_luxury",
    "electric": "electric_blue",
}


def resolve_style_id(style_id):
    sid = str(style_id or "beasty").strip().lower()
    sid = STYLE_ALIASES.get(sid, sid)
    return sid if sid in STYLE_SPECS else "beasty"


# Each spec defines typography, uppercase rule, chunk size, colors (ASS BGR),
# animation behavior, and optional Layer-0 backing (neon bloom or box pill).
STYLE_SPECS = {
    "beasty": {
        "label": "Beasty",
        "font": "Impact" if sys.platform == "win32" else "Arial Black",
        "scale_fs": 1.06,
        "upper": True,
        "max_w_v": 3,
        "max_w_h": 5,
        "base_col": "&H00FFFFFF&",
        "act_col": "&H0000D6FF&",       # Electric Yellow (#FFD600)
        "outline_col": "&H00000000&",
        "shadow_col": "&H90000000&",
        "bord": 4.8,
        "shadow": 3.0,
        "spacing": 1.2,
        "pop": (114, 100, 95),
        "layer0": None,
    },
    "hormozi": {
        "label": "Hormozi",
        "font": "Arial Black",
        "scale_fs": 1.04,
        "upper": True,
        "max_w_v": 3,
        "max_w_h": 5,
        "base_col": "&H00FFFFFF&",
        "act_col": "&H0066FF22&",       # Viral Lime Green (#22FF66)
        "outline_col": "&H0005080D&",
        "shadow_col": "&HA0000000&",
        "bord": 5.2,
        "shadow": 3.2,
        "spacing": 0.6,
        "pop": (116, 100, 90),
        "layer0": None,
    },
    "karaoke": {
        "label": "Karaoke",
        "font": "Segoe UI Black" if sys.platform == "win32" else "Arial Black",
        "scale_fs": 1.00,
        "upper": True,
        "max_w_v": 4,
        "max_w_h": 6,
        "base_col": "&H00E8ECEF&",       # Unsung: crisp soft white
        "act_col": "&H0000C8FF&",       # Sung sweep: Golden Amber (#FFC800)
        "outline_col": "&H00121822&",
        "shadow_col": "&H85000000&",
        "bord": 4.2,
        "shadow": 2.4,
        "spacing": 0.6,
        "mode": "karaoke",
        "layer0": None,
    },
    "marker": {
        "label": "Marker",
        "font": "Segoe UI Black" if sys.platform == "win32" else "Arial Black",
        "scale_fs": 0.96,
        "upper": True,
        "max_w_v": 3,
        "max_w_h": 5,
        "base_col": "&H00FFFFFF&",
        "act_col": "&H00111418&",       # Crisp near-black text on bright yellow marker
        "outline_col": "&H000A0D12&",
        "shadow_col": "&H70000000&",
        "bord": 3.6,
        "shadow": 1.8,
        "spacing": 0.8,
        "pop": (106, 100, 85),
        "act_bord": 0.0,
        "act_shad": 0.0,
        "layer0": "active_box",
        "box_col": "&H0000E1FF&",       # Highlighter Yellow (#FFE100)
        "box_alpha": "&H00&",
        "box_pad": (11, 5),
    },
    "roleplay": {
        "label": "Roleplay",
        "font": "Impact" if sys.platform == "win32" else "Arial Black",
        "scale_fs": 1.05,
        "upper": True,
        "max_w_v": 3,
        "max_w_h": 5,
        "base_col": "&H00FFFFFF&",
        "act_col": "&H00FFFFFF&",       # Crisp white text on crimson pill
        "outline_col": "&H00000000&",
        "shadow_col": "&H85000000&",
        "bord": 3.8,
        "shadow": 2.0,
        "spacing": 1.0,
        "pop": (108, 100, 85),
        "act_bord": 1.2,
        "act_shad": 0.0,
        "layer0": "active_box",
        "box_col": "&H002828E6&",       # Vibrant Crimson (#E62828)
        "box_alpha": "&H00&",
        "box_pad": (12, 6),
    },
    "popline": {
        "label": "Popline",
        "font": "Segoe UI Black" if sys.platform == "win32" else "Arial Black",
        "scale_fs": 0.98,
        "upper": True,
        "max_w_v": 3,
        "max_w_h": 5,
        "base_col": "&H00FFFFFF&",
        "act_col": "&H00C89EFF&",       # Soft Candy Rose (#FF9EC8)
        "outline_col": "&H00882EFF&",   # Hot Magenta-Pink (#FF2E88)
        "shadow_col": "&H90480D2B&",
        "bord": 5.0,
        "shadow": 3.0,
        "spacing": 0.8,
        "pop": (113, 100, 95),
        "layer0": None,
    },
    "deep_diver": {
        "label": "Deep Diver",
        "font": "Segoe UI Bold" if sys.platform == "win32" else "Arial Black",
        "scale_fs": 0.92,
        "upper": False,
        "max_w_v": 4,
        "max_w_h": 7,
        "base_col": "&H00F8FAFC&",
        "act_col": "&H00F8BD38&",       # Sky Cyan (#38BDF8)
        "outline_col": "&H001E293B&",
        "shadow_col": "&H00000000&",
        "bord": 1.0,
        "shadow": 0.0,
        "spacing": 0.4,
        "pop": (104, 100, 80),
        "layer0": "phrase_box",
        "box_col": "&H002B1D0F&",       # Deep Navy Slate (#0F1D2B)
        "box_alpha": "&H48&",
        "box_pad": (18, 10),
    },
    "one_punch": {
        "label": "One Punch",
        "font": "Impact" if sys.platform == "win32" else "Arial Black",
        "scale_fs": 1.38,
        "upper": True,
        "max_w_v": 1,
        "max_w_h": 1,
        "base_col": "&H0000E6FF&",
        "act_col": "&H0000E6FF&",       # Punch Gold (#FFE600)
        "outline_col": "&H00000000&",
        "shadow_col": "&HB0000000&",
        "bord": 6.0,
        "shadow": 4.0,
        "spacing": 1.6,
        "pop": (128, 100, 110),
        "mode": "single",
        "layer0": None,
    },
    "glow": {
        "label": "Glow",
        "font": "Segoe UI Bold" if sys.platform == "win32" else "Arial Black",
        "scale_fs": 0.98,
        "upper": False,
        "max_w_v": 4,
        "max_w_h": 6,
        "base_col": "&H00FFFFFF&",
        "act_col": "&H00FFD85E&",       # Bright Neon Mint-Cyan (#5ED8FF / #2DD4BF feel)
        "outline_col": "&H005E4E10&",
        "shadow_col": "&H00000000&",
        "bord": 2.4,
        "shadow": 0.0,
        "spacing": 0.8,
        "pop": (108, 100, 90),
        "layer0": "neon_halo",
        "halo_col": "&H00BFD42D&",      # Cyan-Teal Halo (#2DD4BF)
        "halo_bord": 7.0,
        "halo_blur": 6.5,
    },
    "neon_pink": {
        "label": "Neon Pink",
        "font": "Segoe UI Black" if sys.platform == "win32" else "Arial Black",
        "scale_fs": 0.98,
        "upper": True,
        "max_w_v": 3,
        "max_w_h": 5,
        "base_col": "&H00FFFFFF&",
        "act_col": "&H00E89DFF&",       # Soft Pink Core (#FF9DE8)
        "outline_col": "&H00481038&",
        "shadow_col": "&H00000000&",
        "bord": 2.6,
        "shadow": 0.0,
        "spacing": 1.0,
        "pop": (110, 100, 90),
        "layer0": "neon_halo",
        "halo_col": "&H00D84FFF&",      # Synthwave Magenta Halo (#FF4FD8)
        "halo_bord": 7.2,
        "halo_blur": 6.5,
    },
    "gold_luxury": {
        "label": "Gold",
        "font": "Trebuchet MS" if sys.platform == "win32" else "Helvetica Neue",
        "scale_fs": 0.96,
        "upper": False,
        "max_w_v": 4,
        "max_w_h": 6,
        "base_col": "&H00EBF3F8&",       # Warm Ivory
        "act_col": "&H0042C5F5&",       # Champagne Gold (#F5C542)
        "outline_col": "&H000D0F14&",
        "shadow_col": "&H99000000&",
        "bord": 3.0,
        "shadow": 2.8,
        "spacing": 1.1,
        "pop": (106, 100, 100),
        "layer0": None,
    },
    "minimal_box": {
        "label": "Cinema",
        "font": "Segoe UI Semibold" if sys.platform == "win32" else "Helvetica Neue",
        "scale_fs": 0.88,
        "upper": False,
        "max_w_v": 5,
        "max_w_h": 8,
        "base_col": "&H00FFFFFF&",
        "act_col": "&H00E0F2FE&",       # Crisp soft highlight (calm cinema vibe)
        "outline_col": "&H00000000&",
        "shadow_col": "&H00000000&",
        "bord": 0.8,
        "shadow": 0.0,
        "spacing": 0.3,
        "pop": None,
        "layer0": "phrase_box",
        "box_col": "&H00000000&",       # Clean dark cinema bar
        "box_alpha": "&H5A&",
        "box_pad": (16, 8),
    },
    "electric_blue": {
        "label": "Electric",
        "font": "Impact" if sys.platform == "win32" else "Arial Black",
        "scale_fs": 1.06,
        "upper": True,
        "max_w_v": 3,
        "max_w_h": 5,
        "base_col": "&H00FFFFFF&",
        "act_col": "&H00FFC800&",       # Electric Cyan-Blue (#00C8FF)
        "outline_col": "&H00261206&",   # Deep Navy-Black stroke
        "shadow_col": "&HA0000000&",
        "bord": 5.0,
        "shadow": 3.0,
        "spacing": 1.1,
        "pop": (114, 100, 90),
        "layer0": None,
    },
    "comic_fire": {
        "label": "Fire",
        "font": "Impact" if sys.platform == "win32" else "Arial Black",
        "scale_fs": 1.08,
        "upper": True,
        "max_w_v": 3,
        "max_w_h": 5,
        "base_col": "&H00FFFFFF&",
        "act_col": "&H000055FF&",       # Fiery Orange-Red (#FF5500)
        "outline_col": "&H00000000&",
        "shadow_col": "&HB0000000&",
        "bord": 5.2,
        "shadow": 3.4,
        "spacing": 1.1,
        "pop": (118, 100, 95),
        "layer0": None,
    },
}


EMOJI_MAP = [
    (["phone", "smart", "tech", "ai", "robot", "future", "app", "software", "code", "digital", "công nghệ", "phần mềm"], "🤖"),
    (["fire", "hot", "viral", "boom", "insane", "crazy", "amazing", "awesome", "đỉnh", "cháy", "bùng nổ"], "🔥"),
    (["idea", "think", "brain", "secret", "tip", "hack", "learn", "strategy", "bí quyết", "mẹo", "ý tưởng"], "💡"),
    (["grow", "launch", "scale", "rocket", "fast", "speed", "boost", "tăng tốc", "ra mắt", "bứt phá"], "🚀"),
    (["money", "cash", "profit", "price", "dollar", "rich", "revenue", "sales", "buy", "free", "tiền", "giá", "miễn phí"], "💰"),
    (["power", "energy", "action", "impact", "strong", "sức mạnh", "năng lượng"], "⚡"),
    (["goal", "win", "best", "top", "first", "100%", "chiến thắng", "mục tiêu"], "🎯"),
    (["love", "heart", "great", "good", "happy", "yêu", "hạnh phúc"], "❤️"),
]


def format_ass_ts(sec):
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = min(99, int(round((sec - int(sec)) * 100)))
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _clean_word(w):
    return str(w or "").replace("{", "").replace("}", "").replace("\n", " ").strip()


def _pick_emoji(chunk_words):
    for w in chunk_words:
        em_ai = str(w.get("ai_emoji") or "").strip()
        if em_ai:
            return em_ai
    low = " ".join(str(w.get("word") or "").lower() for w in chunk_words)
    for keys, em in EMOJI_MAP:
        if any(k in low for k in keys):
            return em
    return ""


def _split_chunks(words, max_w):
    if not words:
        return []
    chunks = []
    cur = [words[0]]
    for w in words[1:]:
        prev = cur[-1]
        gap = float(w.get("start", 0.0)) - float(prev.get("end", 0.0))
        prev_txt = str(prev.get("word") or "")
        ends_punct = prev_txt.endswith((".", "!", "?", ";", ":")) or (
            prev_txt.endswith(",") and len(cur) >= 2
        )
        if len(cur) >= max_w or gap > 0.38 or ends_punct:
            chunks.append(cur)
            cur = [w]
        else:
            cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


def normalize_words_from_segments(segments):
    """Extract normalized word dicts `[{'word', 'start', 'end'}]` from Whisper segments."""
    all_words = []
    for seg in segments or []:
        wlist = seg.get("words") or []
        if wlist:
            for w in wlist:
                txt = _clean_word(w.get("word") or w.get("text"))
                if not txt:
                    continue
                ws = max(0.0, float(w.get("start", seg.get("start", 0.0))))
                we = max(ws + 0.05, float(w.get("end", ws + 0.18)))
                item = {"word": txt, "start": ws, "end": we}
                if w.get("ai_emoji"):
                    item["ai_emoji"] = w["ai_emoji"]
                all_words.append(item)
        else:
            raw_t = str(seg.get("text") or "").strip()
            if not raw_t:
                continue
            toks = raw_t.split()
            if len(toks) <= 1 and len(raw_t) > 4:
                toks = [raw_t[i:i + 3] for i in range(0, len(raw_t), 3)]
            s_t = max(0.0, float(seg.get("start", 0.0)))
            e_t = max(s_t + 0.25, float(seg.get("end", s_t + 1.0)))
            step = (e_t - s_t) / max(1, len(toks))
            for i, tok in enumerate(toks):
                all_words.append({
                    "word": _clean_word(tok),
                    "start": s_t + i * step,
                    "end": s_t + (i + 1) * step,
                })
    return all_words


ANIM_IDS = [
    "auto",
    "pop",
    "slide_up",
    "slam",
    "wave",
    "fade",
    "typewriter",
    "karaoke",
    "shake",
]

FONT_CHOICES = [
    "auto",
    "Impact",
    "Arial Black",
    "Segoe UI Black",
    "Segoe UI Bold",
    "Bahnschrift",
    "Trebuchet MS",
    "Verdana",
    "Tahoma",
    "Franklin Gothic Medium",
    "Georgia",
    "Comic Sans MS",
    "Consolas",
]


def _default_anim_for_style(sid, spec):
    if spec.get("mode") == "karaoke":
        return "karaoke"
    if sid == "one_punch":
        return "slam"
    if sid in ("glow", "neon_pink"):
        return "shake"
    if sid in ("minimal_box", "gold_luxury"):
        return "fade"
    if sid == "deep_diver":
        return "slide_up"
    if sid in ("popline", "comic_fire"):
        return "wave"
    if sid == "marker":
        return "typewriter"
    return "pop"


def _anim_tag(anim, spec, is_first_word_in_chunk):
    """Return ASS inline override tags for the active word's kinetic motion."""
    if anim == "pop":
        return r"\fscx70\fscy70\t(0,85,\fscx118\fscy118)\t(85,155,\fscx97\fscy97)\t(155,210,\fscx100\fscy100)"
    if anim == "slam":
        return r"\fscx175\fscy175\blur4\t(0,95,\fscx96\fscy96\blur0)\t(95,150,\fscx100\fscy100)"
    if anim == "wave":
        return r"\frz-5\fscx114\fscy114\t(0,80,\frz4\fscx104\fscy104)\t(80,155,\frz0\fscx100\fscy100)"
    if anim == "shake":
        return r"\fscx116\fscy116\blur5\t(0,110,\fscx104\fscy104\blur0)\t(110,180,\fscx100\fscy100)"
    if anim == "fade":
        return r"\fscx104\fscy104\t(0,140,\fscx100\fscy100)"
    if anim == "typewriter":
        return r"\fscx108\fscy108\t(0,85,\fscx100\fscy100)"
    if anim == "slide_up":
        return r"\fscx106\fscy106\t(0,100,\fscx100\fscy100)"
    pop = spec.get("pop")
    if pop:
        s0, s1, ms = pop
        return f"\\fscx{s0}\\fscy{s0}\\t(0,{ms},\\fscx{s1}\\fscy{s1})"
    return ""


def build_capcut_ass(
    words_or_segments,
    ass_path,
    is_vertical=True,
    style_id="beasty",
    cap_size="medium",
    cap_pos="bottom",
    auto_emoji=True,
    play_x=None,
    play_y=None,
    cap_anim="auto",
    cap_font="auto",
    margin_v_override=None,
):
    """
    Generate a CapCut-grade 2-layer .ASS subtitle file at `ass_path`.
    Supports 14 styles, 9 real kinetic motion animations, and custom font overrides.
    """
    sid = resolve_style_id(style_id)
    spec = STYLE_SPECS[sid]

    anim = str(cap_anim or "auto").strip().lower()
    if anim not in ANIM_IDS or anim == "auto":
        anim = _default_anim_for_style(sid, spec)

    if play_x is None or play_y is None:
        play_x, play_y = (1080, 1920) if is_vertical else (1920, 1080)

    size_mult = 0.85 if cap_size == "small" else (1.18 if cap_size == "large" else 1.0)
    base_unit = 68.0 if is_vertical else 56.0
    font_size = max(24, int(round(base_unit * spec["scale_fs"] * size_mult)))

    if cap_pos == "middle":
        alignment = 5
        margin_v = 0
        pos_y = play_y // 2
    else:
        alignment = 2
        if margin_v_override is not None:
            margin_v = max(20, int(margin_v_override))
        else:
            margin_v = 260 if is_vertical else 88
        pos_y = play_y - margin_v
    pos_x = play_x // 2

    margin_h = 56 if is_vertical else 90
    raw_font = str(cap_font or "auto").strip()
    if raw_font and raw_font.lower() != "auto":
        font_name = raw_font.replace(",", " ")
    else:
        font_name = spec["font"]
    spacing = spec.get("spacing", 0.6)
    bord = spec["bord"]
    shadow = spec["shadow"]
    base_col = spec["base_col"]
    act_col = spec["act_col"]
    outline_col = spec["outline_col"]
    shadow_col = spec["shadow_col"]

    # Foreground style (Layer 1)
    styles = [
        f"Style: CapFG,{font_name},{font_size},{base_col},{act_col},{outline_col},{shadow_col},"
        f"-1,0,0,0,100,100,{spacing},0,1,{bord},{shadow},{alignment},{margin_h},{margin_h},{margin_v},1"
    ]

    # Optional Layer-0 backing style (Box pill or Neon blur halo)
    layer0_kind = spec.get("layer0")
    if layer0_kind in ("phrase_box", "active_box"):
        b_col = spec["box_col"]
        b_alpha = spec.get("box_alpha", "&H00&")
        pad_x, pad_y = spec.get("box_pad", (12, 6))
        # BorderStyle=3 creates a solid background box colored by OutlineColour
        styles.append(
            f"Style: CapBG,{font_name},{font_size},&HFF000000,&HFF000000,{b_col},&HFF000000,"
            f"-1,0,0,0,100,100,{spacing},0,3,{max(pad_x, pad_y)},0,{alignment},{margin_h},{margin_h},{margin_v},1"
        )
    elif layer0_kind == "neon_halo":
        h_col = spec["halo_col"]
        h_bord = spec.get("halo_bord", 7.0)
        styles.append(
            f"Style: CapBG,{font_name},{font_size},{h_col},{h_col},{h_col},&HFF000000,"
            f"-1,0,0,0,100,100,{spacing},0,1,{h_bord},0,{alignment},{margin_h},{margin_h},{margin_v},1"
        )

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {play_x}\n"
        f"PlayResY: {play_y}\n"
        "ScaledBorderAndShadow: yes\n"
        "WrapStyle: 0\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        + "\n".join(styles)
        + "\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    # Normalize input (accept words OR segments)
    if words_or_segments and isinstance(words_or_segments[0], dict) and "word" in words_or_segments[0]:
        all_words = []
        for w in words_or_segments:
            txt = _clean_word(w.get("word"))
            if not txt:
                continue
            ws = max(0.0, float(w.get("start", 0.0)))
            we = max(ws + 0.05, float(w.get("end", ws + 0.18)))
            item = {"word": txt, "start": ws, "end": we}
            if w.get("ai_emoji"):
                item["ai_emoji"] = w["ai_emoji"]
            all_words.append(item)
    else:
        all_words = normalize_words_from_segments(words_or_segments)

    # Strictly sort & de-overlap consecutive words so two chunks NEVER render at the same time
    all_words.sort(key=lambda w: (w["start"], w["end"]))
    for _i in range(len(all_words) - 1):
        if all_words[_i]["end"] > all_words[_i + 1]["start"]:
            all_words[_i]["end"] = max(all_words[_i]["start"] + 0.04, all_words[_i + 1]["start"])

    max_w = spec["max_w_v"] if is_vertical else spec["max_w_h"]
    to_upper = spec["upper"]
    mode = spec.get("mode", "highlight")
    pop = spec.get("pop")
    events = []
    chunks = list(_split_chunks(all_words, max_w))

    for c_idx, chunk in enumerate(chunks):
        em_tail = ""
        em_tail_invis = ""
        if auto_emoji and sid not in ("minimal_box", "gold_luxury", "deep_diver"):
            em = _pick_emoji(chunk)
            if em:
                em_fs = int(font_size * 0.95)
                em_tail = f" {{\\fs{em_fs}}}{em}{{\\fs{font_size}}}"
                # Transparent spacer with identical metrics so Layer-0 (CapBG) aligns pixel-exact with Layer-1 (CapFG)
                em_tail_invis = f" {{\\fs{em_fs}\\1a&HFF&\\3a&HFF&\\4a&HFF&}}{em}{{\\fs{font_size}}}"

        def _fmt(txt):
            c = _clean_word(txt)
            return c.upper() if to_upper else c

        # Strictly clamp chunk end time to next chunk start so chunks NEVER overlap in time
        chunk_s = max(0.0, chunk[0]["start"])
        next_chunk_s = max(0.0, chunks[c_idx + 1][0]["start"]) if c_idx + 1 < len(chunks) else None
        chunk_e = max(chunk_s + 0.12, min(chunk[-1]["end"] + 0.12, chunk[-1]["start"] + 0.85))
        if next_chunk_s is not None:
            chunk_e = min(chunk_e, max(chunk_s + 0.04, next_chunk_s))
        if chunk_e <= chunk_s:
            continue

        # ALWAYS include explicit \pos(x,y) (or \move) so libass NEVER auto-stacks CapBG above CapFG!
        pos_tag = f"\\pos({pos_x},{pos_y})"
        if anim == "slide_up":
            chunk_prefix = f"{{\\q2\\move({pos_x},{pos_y + 42},{pos_x},{pos_y},0,185)\\fad(110,70)}}"
            chunk_cont_prefix = f"{{\\q2{pos_tag}}}"
        elif anim == "fade":
            chunk_prefix = f"{{\\q2{pos_tag}\\fad(180,140)}}"
            chunk_cont_prefix = f"{{\\q2{pos_tag}}}"
        else:
            chunk_prefix = f"{{\\q2{pos_tag}}}"
            chunk_cont_prefix = f"{{\\q2{pos_tag}}}"

        if mode == "single":
            w = chunk[0]
            ws = max(0.0, w["start"])
            we = min(w["end"] + 0.12, ws + 0.72)
            if next_chunk_s is not None:
                we = min(we, next_chunk_s)
            if we <= ws + 0.02:
                continue
            tok = _fmt(w["word"])
            a_tag = _anim_tag(anim, spec, True)
            p_pfx = chunk_prefix
            txt = f"{p_pfx}{{{a_tag}\\c{act_col}}}{tok}{em_tail}"
            events.append(f"Dialogue: 1,{format_ass_ts(ws)},{format_ass_ts(we)},CapFG,,0,0,0,,{txt}")
            continue

        if mode == "karaoke" or anim == "karaoke":
            ws = chunk_s
            we = chunk_e
            k_parts = []
            for idx_w, w in enumerate(chunk):
                next_s = chunk[idx_w + 1]["start"] if idx_w + 1 < len(chunk) else we
                dur_cs = max(8, int(round((max(w["end"], next_s) - w["start"]) * 100)))
                k_parts.append(f"{{\\kf{dur_cs}}}{_fmt(w['word'])}")
            k_fill = act_col if act_col != base_col else "&H0000D6FF&"
            line_txt = f"{chunk_prefix}{{\\1c{k_fill}\\2c{base_col}}}" + " ".join(k_parts) + em_tail
            events.append(f"Dialogue: 1,{format_ass_ts(ws)},{format_ass_ts(we)},CapFG,,0,0,0,,{line_txt}")
            continue

        # Phrase-level backing for Deep Diver / Cinema Box
        if layer0_kind == "phrase_box":
            pad_x, pad_y = spec.get("box_pad", (16, 8))
            b_alpha = spec.get("box_alpha", "&H48&")
            b_col = spec["box_col"]
            plain = " ".join(_fmt(w["word"]) for w in chunk)
            events.append(
                f"Dialogue: 0,{format_ass_ts(chunk_s)},{format_ass_ts(chunk_e)},CapBG,,0,0,0,,"
                f"{chunk_prefix}{{\\1a&HFF&\\3a{b_alpha}\\3c{b_col}\\xbord{pad_x}\\ybord{pad_y}}}{plain}{em_tail_invis}"
            )

        for idx_w, aw in enumerate(chunk):
            ws = max(0.0, aw["start"])
            if idx_w + 1 < len(chunk):
                we = max(ws + 0.04, chunk[idx_w + 1]["start"])
            else:
                we = min(aw["end"] + 0.12, ws + 0.85, chunk_e)
            if next_chunk_s is not None:
                we = min(we, next_chunk_s)
            if we <= ws + 0.02:
                continue

            line_pfx = chunk_prefix if idx_w == 0 else chunk_cont_prefix
            fg_parts = []
            bg_parts = []
            a_tag = _anim_tag(anim, spec, idx_w == 0)
            for j, w_obj in enumerate(chunk):
                tok = _fmt(w_obj["word"])
                # Typewriter: hide future words using transparent alpha while preserving layout positions!
                if anim == "typewriter" and j > idx_w:
                    fg_parts.append(f"{{\\1a&HFF&\\3a&HFF&\\4a&HFF&}}{tok}{{\\1a&H00&\\3a&H00&\\4a&H00&}}")
                    if layer0_kind == "active_box":
                        bg_parts.append(f"{{\\1a&HFF&\\3a&HFF&}}{tok}")
                    elif layer0_kind == "neon_halo":
                        bg_parts.append(f"{{\\1a&HFF&\\3a&HFF&}}{tok}")
                    continue
                if j == idx_w:
                    act_extra = ""
                    if "act_bord" in spec:
                        act_extra += f"\\bord{spec['act_bord']}\\shad{spec.get('act_shad', 0.0)}"
                    reset_extra = f"\\bord{bord}\\shad{shadow}" if "act_bord" in spec else ""
                    if a_tag:
                        fg_parts.append(
                            f"{{\\c{act_col}{act_extra}{a_tag}}}{tok}"
                            f"{{\\c{base_col}{reset_extra}\\fscx100\\fscy100\\frz0\\blur0}}"
                        )
                    else:
                        fg_parts.append(f"{{\\c{act_col}{act_extra}}}{tok}{{\\c{base_col}{reset_extra}}}")
                    if layer0_kind == "active_box":
                        pad_x, pad_y = spec.get("box_pad", (12, 6))
                        b_col = spec["box_col"]
                        b_alpha = spec.get("box_alpha", "&H00&")
                        bg_parts.append(
                            f"{{\\1a&HFF&\\3a{b_alpha}\\3c{b_col}\\xbord{pad_x}\\ybord{pad_y}}}{tok}{{\\3a&HFF&}}"
                        )
                    elif layer0_kind == "neon_halo":
                        h_col = spec["halo_col"]
                        h_blur = spec.get("halo_blur", 6.5)
                        h_bord = spec.get("halo_bord", 7.0)
                        bg_parts.append(
                            f"{{\\1c{h_col}\\3c{h_col}\\bord{h_bord}\\blur{h_blur}\\3a&H35&\\1a&H20&}}{tok}{{\\1a&HFF&\\3a&HFF&}}"
                        )
                else:
                    fg_parts.append(f"{{\\c{base_col}}}{tok}")
                    if layer0_kind == "active_box":
                        bg_parts.append(f"{{\\1a&HFF&\\3a&HFF&}}{tok}")
                    elif layer0_kind == "neon_halo":
                        bg_parts.append(
                            f"{{\\1c{spec['halo_col']}\\3c{spec['halo_col']}\\bord{max(4.0, spec.get('halo_bord', 7.0)*0.65):.1f}\\blur5\\3a&H85&\\1a&H60&}}{tok}"
                        )

            em_here = em_tail if (anim != "typewriter" or idx_w == len(chunk) - 1) else ""
            em_bg_here = em_tail_invis if (anim != "typewriter" or idx_w == len(chunk) - 1) else ""
            if layer0_kind in ("active_box", "neon_halo") and bg_parts:
                events.append(
                    f"Dialogue: 0,{format_ass_ts(ws)},{format_ass_ts(we)},CapBG,,0,0,0,,{line_pfx}{' '.join(bg_parts)}{em_bg_here}"
                )
            events.append(
                f"Dialogue: 1,{format_ass_ts(ws)},{format_ass_ts(we)},CapFG,,0,0,0,,{line_pfx}{' '.join(fg_parts)}{em_here}"
            )

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(events) + "\n")
    return ass_path
