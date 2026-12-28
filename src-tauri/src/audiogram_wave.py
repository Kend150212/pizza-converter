# -*- coding: utf-8 -*-
"""
Pizza Converter — Modern Multi-Style Audiogram Waveform Renderer

Renders crisp, anti-aliased, 24fps podcast / music audiogram videos inspired by
Headliner, Wavve, Descript, and Spotify Canvas directly via NumPy + Pillow + FFmpeg pipe.

8 distinct animated waveform styles:
  - `bars`          : Sleek rounded equalizer bars (smooth attack/decay physics)
  - `radial`        : 360-degree Spotify/Trap-Nation radial ring around album/logo disc
  - `mirror_bars`   : Chunky bold symmetric Wavve-style capsule bars with glow core
  - `wave_line`     : Smooth multi-layer fluid sine oscilloscope ribbon
  - `dots`          : Descript-style pulsing rhythmic dot matrix
  - `spectrum`      : FFT frequency-band twin horizon equalizer
  - `progress_wave` : SoundCloud-style full-width bar waveform with live playback color sweep
  - `vinyl_spin`    : Rotating vinyl record centerpiece with pulsing outer audio halo
"""

import math
import os
import subprocess
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont


WAVE_STYLES = [
    "bars",
    "radial",
    "mirror_bars",
    "wave_line",
    "dots",
    "spectrum",
    "progress_wave",
    "vinyl_spin",
]

# Curated accent color palettes (primary RGB, secondary RGB, glow RGB, text RGB)
TEMPLATE_PALETTES = {
    "daily_cafe":     ((245, 198, 130), (217, 138, 70),  (255, 224, 178), (255, 250, 242)),
    "vinyl_vibes":    ((255, 107, 74),  (255, 196, 86),  (255, 128, 86),  (255, 247, 240)),
    "after_dark":     ((251, 207, 110), (147, 197, 253), (251, 211, 141), (248, 250, 252)),
    "studio_pulse":   ((45, 212, 191),  (56, 189, 248),  (94, 234, 212),  (240, 253, 250)),
    "sunset_drive":   ((255, 126, 95),  (254, 180, 123), (255, 140, 120), (255, 248, 245)),
    "neon_city":      ((255, 79, 216),  (56, 189, 248),  (255, 110, 230), (255, 245, 255)),
    "forest_calm":    ((74, 222, 128),  (167, 243, 208), (110, 231, 183), (240, 253, 244)),
    "ocean_wave":     ((56, 189, 248),  (125, 211, 252), (96, 215, 255),  (240, 249, 255)),
    "golden_hour":    ((245, 197, 66),  (253, 230, 138), (255, 215, 100), (255, 251, 235)),
    "retro_radio":    ((245, 166, 72),  (217, 119, 6),   (252, 196, 112), (255, 247, 237)),
    "stage_live":     ((251, 191, 36),  (244, 63, 94),   (255, 180, 90),  (255, 251, 235)),
    "news_desk":      ((56, 189, 248),  (239, 68, 68),   (96, 198, 255),  (248, 250, 252)),
    "storybook_kids": ((244, 114, 182), (250, 204, 21),  (251, 182, 206), (255, 250, 252)),
    "chefs_table":    ((251, 146, 60),  (253, 224, 71),  (253, 186, 116), (255, 247, 237)),
}


def _lerp_rgb(c1, c2, t):
    t = max(0.0, min(1.0, float(t)))
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def _load_font(size, bold=True):
    cands = (
        [
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    )
    for fp in cands:
        if os.path.isfile(fp):
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _extract_audio_features(ffmpeg_bin, audio_path, fps=24, n_bands=48, sr=16000):
    """Extract smooth per-frame RMS energy + FFT frequency band magnitudes via FFmpeg raw PCM."""
    cmd = [
        ffmpeg_bin, "-v", "error", "-i", audio_path,
        "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-",
    ]
    raw = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False).stdout
    if not raw or len(raw) < 4:
        return np.zeros((1, n_bands), dtype=np.float32), np.zeros((1,), dtype=np.float32), 1.0
    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    dur = max(0.2, len(pcm) / float(sr))
    n_frames = max(1, int(math.ceil(dur * fps)))
    hop = max(1, sr // fps)
    win_len = max(512, hop * 2)
    window = np.hanning(win_len).astype(np.float32)

    # Logarithmic frequency bins mapped across speech + music presence (70Hz - 7.2kHz)
    freqs = np.fft.rfftfreq(win_len, 1.0 / sr)
    edges = np.geomspace(75.0, min(7200.0, sr * 0.48), n_bands + 1)
    bin_slices = []
    for b in range(n_bands):
        idx = np.where((freqs >= edges[b]) & (freqs < edges[b + 1]))[0]
        if len(idx) == 0:
            nearest = int(np.argmin(np.abs(freqs - 0.5 * (edges[b] + edges[b + 1]))))
            idx = np.array([nearest])
        bin_slices.append(idx)

    bands = np.zeros((n_frames, n_bands), dtype=np.float32)
    rms = np.zeros((n_frames,), dtype=np.float32)

    for fi in range(n_frames):
        center = int(fi * hop)
        s0 = max(0, center - win_len // 2)
        s1 = min(len(pcm), s0 + win_len)
        seg = pcm[s0:s1]
        if len(seg) < win_len:
            pad = np.zeros((win_len,), dtype=np.float32)
            pad[:len(seg)] = seg
            seg = pad
        rms[fi] = float(np.sqrt(np.mean(seg * seg) + 1e-9))
        spec = np.abs(np.fft.rfft(seg * window))
        for b, idx in enumerate(bin_slices):
            bands[fi, b] = float(np.mean(spec[idx]))

    # Dynamic compression (cbrt-like lift so speech feels alive & bouncy)
    p_rms = float(np.percentile(rms, 96)) if len(rms) else 1.0
    rms = np.clip(rms / max(1e-4, p_rms), 0.0, 1.25) ** 0.72
    rms = np.clip(rms, 0.0, 1.0)

    p_b = float(np.percentile(bands, 97)) if bands.size else 1.0
    bands = np.clip(bands / max(1e-4, p_b), 0.0, 1.35) ** 0.62
    bands = np.clip(bands, 0.0, 1.0)

    # Smooth attack (fast) / decay (silky) envelope across frames
    sm_bands = np.zeros_like(bands)
    sm_rms = np.zeros_like(rms)
    for fi in range(n_frames):
        if fi == 0:
            sm_bands[fi] = bands[fi]
            sm_rms[fi] = rms[fi]
        else:
            up = bands[fi] > sm_bands[fi - 1]
            sm_bands[fi] = np.where(up, 0.62 * bands[fi] + 0.38 * sm_bands[fi - 1], 0.28 * bands[fi] + 0.72 * sm_bands[fi - 1])
            a_r = 0.65 if rms[fi] > sm_rms[fi - 1] else 0.30
            sm_rms[fi] = a_r * rms[fi] + (1.0 - a_r) * sm_rms[fi - 1]

    return sm_bands, sm_rms, dur


def _prepare_backdrop(bg_path, w, h, tpl_id):
    """Cover-crop background photo + apply soft dark vignette so waveforms pop cleanly."""
    c1, c2, _glow, _txt = TEMPLATE_PALETTES.get(tpl_id, TEMPLATE_PALETTES["studio_pulse"])
    if bg_path and os.path.isfile(bg_path):
        im = Image.open(bg_path).convert("RGB")
        iw, ih = im.size
        scale = max(w / float(iw), h / float(ih))
        nw, nh = int(round(iw * scale)), int(round(ih * scale))
        im = im.resize((nw, nh), Image.LANCZOS)
        left = (nw - w) // 2
        top = (nh - h) // 2
        im = im.crop((left, top, left + w, top + h))
    else:
        # Elegant atmospheric gradient fallback
        yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
        xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
        mix = np.clip(0.55 * yy + 0.45 * xx, 0.0, 1.0)
        arr = np.zeros((h, w, 3), dtype=np.uint8)
        dark1 = (int(c1[0] * 0.16), int(c1[1] * 0.16), int(c1[2] * 0.20))
        dark2 = (int(c2[0] * 0.12), int(c2[1] * 0.12), int(c2[2] * 0.18))
        for ch in range(3):
            arr[:, :, ch] = np.clip(dark1[ch] + (dark2[ch] - dark1[ch]) * mix, 0, 255).astype(np.uint8)
        im = Image.fromarray(arr, mode="RGB")

    # Apply subtle cinematic darkening scrim + radial vignette for effortless readability
    vignette = Image.new("RGBA", (w, h), (6, 10, 18, 88))
    arr_v = np.array(vignette, dtype=np.uint8)
    yy, xx = np.ogrid[:h, :w]
    cy, cx = h * 0.46, w * 0.5
    dist = np.sqrt(((xx - cx) / (w * 0.62)) ** 2 + ((yy - cy) / (h * 0.62)) ** 2)
    alpha = np.clip(62.0 + (dist ** 1.7) * 118.0, 56.0, 205.0).astype(np.uint8)
    arr_v[:, :, 3] = alpha
    im = Image.alpha_composite(im.convert("RGBA"), Image.fromarray(arr_v, mode="RGBA"))
    return im


def _make_base_card(bg_im, title, tpl_id, logo_path=""):
    """Compose sleek translucent glass header (optional brand logo + crisp title)."""
    w, h = bg_im.size
    out = bg_im.copy()
    dr = ImageDraw.Draw(out, "RGBA")
    c1, c2, _glow, txt_col = TEMPLATE_PALETTES.get(tpl_id, TEMPLATE_PALETTES["studio_pulse"])

    pad = int(min(w, h) * 0.055)
    # Subtle outer inner frame hairline
    dr.rounded_rectangle([pad // 2, pad // 2, w - pad // 2, h - pad // 2], radius=int(min(w, h) * 0.03), outline=(255, 255, 255, 34), width=2)

    # Top title pill badge
    clean_title = (title or "PODCAST").strip()
    if len(clean_title) > 40:
        clean_title = clean_title[:39].rstrip() + "…"
    t_fs = max(24, int(min(w, h) * 0.042))
    fnt = _load_font(t_fs, bold=True)
    tb = dr.textbbox((0, 0), clean_title, font=fnt)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]

    # Small glowing accent dot + title centered at top
    top_y = int(h * 0.085)
    pill_pad_x = int(t_fs * 0.65)
    pill_pad_y = int(t_fs * 0.30)
    dot_r = max(5, t_fs // 6)
    total_w = tw + dot_r * 2 + 16 + pill_pad_x * 2
    px0 = (w - total_w) // 2
    py0 = top_y
    dr.rounded_rectangle(
        [px0, py0, px0 + total_w, py0 + th + pill_pad_y * 2],
        radius=(th + pill_pad_y * 2) // 2,
        fill=(10, 14, 24, 155),
        outline=(c1[0], c1[1], c1[2], 125),
        width=2,
    )
    dot_cx = px0 + pill_pad_x + dot_r
    dot_cy = py0 + pill_pad_y + th // 2
    dr.ellipse([dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r], fill=c1 + (255,))
    dr.text((dot_cx + dot_r + 12, py0 + pill_pad_y - tb[1]), clean_title, font=fnt, fill=txt_col + (255,))

    # Optional user brand logo in top-right corner
    if logo_path and os.path.isfile(logo_path):
        try:
            lg = Image.open(logo_path).convert("RGBA")
            lsz = max(56, int(min(w, h) * 0.095))
            lg.thumbnail((lsz, lsz), Image.LANCZOS)
            lx = w - pad - lg.width
            ly = int(h * 0.08)
            out.alpha_composite(lg, (lx, ly))
        except Exception:
            pass

    return out


def _draw_wave_frame(frame_im, wave_style, bands_f, rms_f, t_sec, dur, tpl_id, logo_disc=None, static_prog_bars=None):
    """Draw the live animated waveform directly onto an RGBA frame."""
    w, h = frame_im.size
    c1, c2, glow_c, _txt = TEMPLATE_PALETTES.get(tpl_id, TEMPLATE_PALETTES["studio_pulse"])
    dr = ImageDraw.Draw(frame_im, "RGBA")
    cx, cy = w // 2, int(h * 0.50)
    span_w = int(w * 0.78)
    x0 = (w - span_w) // 2
    max_amp = int(min(w, h) * 0.165)

    # Bottom sleek playback progress bar kept above TikTok/Reels/Shorts bottom UI danger zone on 9:16
    prog = max(0.0, min(1.0, t_sec / max(0.1, dur)))
    pb_y = int(h * 0.795) if h > w else int(h * 0.90)
    pb_h = max(4, int(min(w, h) * 0.006))
    dr.rounded_rectangle([x0, pb_y, x0 + span_w, pb_y + pb_h], radius=pb_h // 2, fill=(255, 255, 255, 48))
    if prog > 0.002:
        dr.rounded_rectangle([x0, pb_y, x0 + int(span_w * prog), pb_y + pb_h], radius=pb_h // 2, fill=c1 + (245,))

    if wave_style == "radial" or wave_style == "vinyl_spin":
        base_r = int(min(w, h) * 0.18)
        pulse_r = base_r + int(rms_f * min(w, h) * 0.025)
        # Soft outer energy halo
        dr.ellipse(
            [cx - pulse_r - 18, cy - pulse_r - 18, cx + pulse_r + 18, cy + pulse_r + 18],
            outline=glow_c + (int(45 + rms_f * 85),),
            width=max(4, int(min(w, h) * 0.008)),
        )
        n_rays = 60
        # Smooth circular interpolation for a silky Spotify / Trap Nation ring
        raw_r = np.array([float(bands_f[min(len(bands_f) - 1, min(int((i / float(n_rays)) * len(bands_f)), len(bands_f) - 1 - int((i / float(n_rays)) * len(bands_f))) * 2)]) for i in range(n_rays)], dtype=np.float32)
        smooth_r = 0.25 * np.roll(raw_r, 1) + 0.50 * raw_r + 0.25 * np.roll(raw_r, -1)
        for i in range(n_rays):
            ang = (2.0 * math.pi * i) / n_rays - math.pi / 2.0
            val = float(smooth_r[i])
            ray_len = int(10 + val * min(w, h) * 0.115)
            ix = cx + math.cos(ang) * (pulse_r + 8)
            iy = cy + math.sin(ang) * (pulse_r + 8)
            ox = cx + math.cos(ang) * (pulse_r + 8 + ray_len)
            oy = cy + math.sin(ang) * (pulse_r + 8 + ray_len)
            col = _lerp_rgb(c1, c2, (math.sin(ang + t_sec * 1.4) + 1.0) * 0.5)
            dr.line([(ix, iy), (ox, oy)], fill=col + (240,), width=max(4, int(min(w, h) * 0.0085)))

        # Center disc (Vinyl grooves or glowing cover disc)
        if wave_style == "vinyl_spin":
            disc_r = base_r - 2
            dr.ellipse([cx - disc_r, cy - disc_r, cx + disc_r, cy + disc_r], fill=(14, 16, 22, 255), outline=(255, 255, 255, 95), width=3)
            for gr in (0.86, 0.74, 0.62, 0.50):
                rr = int(disc_r * gr)
                dr.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=(255, 255, 255, 28), width=2)
            # Spinning sheen notch
            a_spin = t_sec * 1.8
            sx = cx + math.cos(a_spin) * disc_r * 0.72
            sy = cy + math.sin(a_spin) * disc_r * 0.72
            dr.arc([cx - disc_r + 14, cy - disc_r + 14, cx + disc_r - 14, cy + disc_r - 14], start=math.degrees(a_spin) - 18, end=math.degrees(a_spin) + 18, fill=glow_c + (165,), width=4)
            lbl_r = int(disc_r * 0.36)
            dr.ellipse([cx - lbl_r, cy - lbl_r, cx + lbl_r, cy + lbl_r], fill=c1 + (255,), outline=c2 + (255,), width=3)
            hole_r = max(6, int(disc_r * 0.06))
            dr.ellipse([cx - hole_r, cy - hole_r, cx + hole_r, cy + hole_r], fill=(12, 14, 20, 255))
        else:
            dr.ellipse([cx - base_r, cy - base_r, cx + base_r, cy + base_r], fill=(10, 14, 24, 210), outline=c1 + (220,), width=4)
            if logo_disc is not None:
                dsz = base_r * 2 - 12
                ld = logo_disc.resize((dsz, dsz), Image.LANCZOS)
                frame_im.alpha_composite(ld, (cx - dsz // 2, cy - dsz // 2))
            else:
                inner_r = int(base_r * 0.42 + rms_f * 14)
                dr.ellipse([cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r], fill=c1 + (85,), outline=c2 + (235,), width=4)
        return

    if wave_style == "wave_line":
        pts_a, pts_b = [], []
        steps = 96
        for i in range(steps + 1):
            frac = i / float(steps)
            env = math.sin(frac * math.pi) ** 1.15
            b_idx = min(len(bands_f) - 1, int(frac * (len(bands_f) - 1)))
            amp = (0.12 + float(bands_f[b_idx]) * 0.88) * max_amp * 0.92 * env
            px = x0 + frac * span_w
            w1 = math.sin(frac * 14.0 - t_sec * 6.5) * amp
            w2 = math.sin(frac * 10.0 + t_sec * 4.8 + 1.2) * amp * 0.68
            pts_a.append((px, cy + w1))
            pts_b.append((px, cy + w2))
        glow_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow_layer, "RGBA")
        gd.line(pts_b, fill=c2 + (175,), width=max(10, int(min(w, h) * 0.015)))
        gd.line(pts_a, fill=glow_c + (210,), width=max(12, int(min(w, h) * 0.018)))
        glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=9))
        frame_im.alpha_composite(glow_layer)
        dr = ImageDraw.Draw(frame_im, "RGBA")
        dr.line(pts_b, fill=c2 + (225,), width=max(4, int(min(w, h) * 0.006)))
        dr.line(pts_a, fill=(255, 255, 255, 250), width=max(5, int(min(w, h) * 0.007)))
        return

    if wave_style == "dots":
        n_dots = 28
        step_x = span_w / float(n_dots - 1)
        dot_r = max(6, int(step_x * 0.24))
        for i in range(n_dots):
            frac = i / float(n_dots - 1)
            val = float(bands_f[min(len(bands_f) - 1, int(abs(frac - 0.5) * 1.9 * (len(bands_f) - 1)))])
            px = int(x0 + i * step_x)
            col = _lerp_rgb(c1, c2, frac)
            off = int(val * max_amp * 0.78)
            dr.ellipse([px - dot_r, cy - off - dot_r, px + dot_r, cy - off + dot_r], fill=col + (245,))
            dr.ellipse([px - dot_r, cy + off - dot_r, px + dot_r, cy + off + dot_r], fill=col + (150,))
            dr.ellipse([px - max(3, dot_r // 2), cy - max(3, dot_r // 2), px + max(3, dot_r // 2), cy + max(3, dot_r // 2)], fill=(255, 255, 255, 190))
        return

    if wave_style == "progress_wave":
        bars = static_prog_bars
        n_bars = len(bars) if bars is not None else 56
        gap = max(3, int(span_w / (n_bars * 2.8)))
        bw = max(4, (span_w - gap * (n_bars - 1)) // n_bars)
        start_x = (w - (bw * n_bars + gap * (n_bars - 1))) // 2
        for i in range(n_bars):
            frac = i / float(max(1, n_bars - 1))
            base_v = float(bars[i]) if bars is not None else 0.5
            live_boost = 0.08 + rms_f * 0.14 if abs(frac - prog) < 0.06 else 0.0
            bh = max(10, int((base_v + live_boost) * max_amp * 1.45))
            bx = start_x + i * (bw + gap)
            played = frac <= prog
            col = _lerp_rgb(c1, c2, frac) if played else (255, 255, 255)
            alpha = 250 if played else 85
            dr.rounded_rectangle([bx, cy - bh // 2, bx + bw, cy + bh // 2], radius=bw // 2, fill=col + (alpha,))
        return

    if wave_style == "spectrum":
        n_bars = 36
        gap = max(3, int(span_w / (n_bars * 3.0)))
        bw = max(5, (span_w - gap * (n_bars - 1)) // n_bars)
        start_x = (w - (bw * n_bars + gap * (n_bars - 1))) // 2
        dr.line([(start_x - 10, cy), (w - start_x + 10, cy)], fill=(255, 255, 255, 90), width=2)
        for i in range(n_bars):
            frac = i / float(max(1, n_bars - 1))
            val = float(bands_f[min(len(bands_f) - 1, int(frac * (len(bands_f) - 1)))])
            bh_up = max(6, int(val * max_amp * 0.98))
            bh_dn = max(4, int(val * max_amp * 0.48))
            bx = start_x + i * (bw + gap)
            col = _lerp_rgb(c1, c2, frac)
            dr.rounded_rectangle([bx, cy - bh_up, bx + bw, cy - 2], radius=max(2, bw // 3), fill=col + (245,))
            dr.rounded_rectangle([bx, cy + 2, bx + bw, cy + bh_dn], radius=max(2, bw // 3), fill=col + (115,))
        return

    if wave_style == "mirror_bars":
        n_bars = 19
        gap = max(6, int(span_w / (n_bars * 3.0)))
        bw = max(10, (span_w - gap * (n_bars - 1)) // n_bars)
        start_x = (w - (bw * n_bars + gap * (n_bars - 1))) // 2
        for i in range(n_bars):
            dist_c = abs(i - (n_bars - 1) / 2.0) / ((n_bars - 1) / 2.0)
            b_idx = min(len(bands_f) - 1, int(dist_c * (len(bands_f) * 0.72)))
            env = 1.0 - 0.35 * (dist_c ** 1.4)
            val = float(bands_f[b_idx]) * env
            bh = max(int(bw * 1.4), int(val * max_amp * 1.85))
            bx = start_x + i * (bw + gap)
            col = _lerp_rgb(c1, c2, dist_c)
            dr.rounded_rectangle([bx, cy - bh // 2, bx + bw, cy + bh // 2], radius=bw // 2, fill=col + (245,))
            # Inner highlight sheen
            dr.rounded_rectangle([bx + 2, cy - bh // 2 + 4, bx + max(4, bw // 3), cy + bh // 2 - 4], radius=2, fill=(255, 255, 255, 85))
        return

    # Default: `bars` (sleek modern rounded equalizer pills)
    n_bars = 29
    gap = max(5, int(span_w / (n_bars * 2.8)))
    bw = max(6, (span_w - gap * (n_bars - 1)) // n_bars)
    start_x = (w - (bw * n_bars + gap * (n_bars - 1))) // 2
    for i in range(n_bars):
        dist_c = abs(i - (n_bars - 1) / 2.0) / ((n_bars - 1) / 2.0)
        b_idx = min(len(bands_f) - 1, int(dist_c * (len(bands_f) * 0.78)))
        val = float(bands_f[b_idx]) * (1.0 - 0.25 * dist_c)
        bh = max(12, int(val * max_amp * 1.65))
        bx = start_x + i * (bw + gap)
        col = _lerp_rgb(c1, c2, dist_c)
        dr.rounded_rectangle([bx, cy - bh // 2, bx + bw, cy + bh // 2], radius=bw // 2, fill=col + (245,))


def render_modern_audiogram(
    ffmpeg_bin,
    audio_path,
    out_mp4_path,
    w,
    h,
    tpl_id="studio_pulse",
    wave_style="bars",
    bg_path="",
    title="",
    logo_path="",
    ass_path="",
    enc_flags=None,
    fps=24,
    progress_cb=None,
):
    """Render full animated audiogram MP4 via raw RGBA Pillow frames piped directly into FFmpeg."""
    ws = str(wave_style or "bars").strip().lower()
    if ws not in WAVE_STYLES:
        ws = "bars"
    if enc_flags is None:
        enc_flags = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]

    bands, rms, dur = _extract_audio_features(ffmpeg_bin, audio_path, fps=fps, n_bands=48)
    n_frames = len(rms)

    bg_im = _prepare_backdrop(bg_path, w, h, tpl_id)
    base_card = _make_base_card(bg_im, title, tpl_id, logo_path=logo_path)

    # Pre-render circular user logo mask for `radial` style
    logo_disc = None
    if ws == "radial" and logo_path and os.path.isfile(logo_path):
        try:
            lg = Image.open(logo_path).convert("RGBA")
            sz = max(96, int(min(w, h) * 0.34))
            lg = lg.resize((sz, sz), Image.LANCZOS)
            mask = Image.new("L", (sz, sz), 0)
            ImageDraw.Draw(mask).ellipse([0, 0, sz, sz], fill=255)
            logo_disc = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
            logo_disc.paste(lg, (0, 0), mask)
        except Exception:
            logo_disc = None

    # Pre-compute full-track waveform silhouette for `progress_wave`
    static_prog_bars = None
    if ws == "progress_wave":
        n_pb = 58
        idxs = np.linspace(0, max(0, len(rms) - 1), n_pb).astype(int)
        seg_size = max(1, len(rms) // n_pb)
        vals = []
        for i in range(n_pb):
            s0 = min(len(rms) - 1, idxs[i])
            s1 = min(len(rms), s0 + seg_size)
            vals.append(float(np.mean(rms[s0:s1])))
        arr_pb = np.array(vals, dtype=np.float32)
        mx = float(np.max(arr_pb)) if len(arr_pb) else 1.0
        static_prog_bars = np.clip((arr_pb / max(1e-4, mx)) * 0.85 + 0.15, 0.15, 1.0)

    vf_parts = []
    if ass_path and os.path.isfile(ass_path):
        esc_ass = os.path.basename(ass_path)
        vf_parts.append(f"subtitles={esc_ass}")
    work_dir = os.path.dirname(ass_path) if (ass_path and os.path.isfile(ass_path)) else None

    cmd = [
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "rgba",
        "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
        "-i", audio_path,
    ]
    if vf_parts:
        cmd += ["-vf", ",".join(vf_parts)]
    cmd += enc_flags + [
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-shortest", "-movflags", "+faststart", out_mp4_path,
    ]

    creationflags = (0x08000000 | 0x00004000) if os.name == "nt" else 0
    proc = subprocess.Popen(
        cmd,
        cwd=work_dir,
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creationflags,
    )
    try:
        for fi in range(n_frames):
            frame = base_card.copy()
            _draw_wave_frame(
                frame, ws, bands[fi], float(rms[fi]),
                fi / float(fps), dur, tpl_id,
                logo_disc=logo_disc, static_prog_bars=static_prog_bars,
            )
            proc.stdin.write(frame.tobytes())
            if progress_cb and (fi % max(1, fps) == 0 or fi == n_frames - 1):
                progress_cb(fi / float(max(1, n_frames)))
    finally:
        if proc.stdin:
            try:
                proc.stdin.close()
            except Exception:
                pass
        _, err_b = proc.communicate()

    if proc.returncode != 0 or not os.path.isfile(out_mp4_path) or os.path.getsize(out_mp4_path) < 1024:
        err_s = (err_b or b"").decode("utf-8", errors="ignore").strip()
        raise RuntimeError(f"Audiogram FFmpeg failed: {err_s[-300:]}")
    return out_mp4_path
