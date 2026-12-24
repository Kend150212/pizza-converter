#!/usr/bin/env python3
"""
Pizza Converter — Auto Video Watermark Remover (Reverse Alpha v2 Engine)
100% Local using numpy + FFmpeg (no heavy AI model downloads required).

Usage:
    python watermark_worker.py <input_video> <output_video>
"""
import json
import os
import subprocess
import sys
import time
import numpy as np


def emit(pct: int, msg: str):
    print(f"PROGRESS:{max(0, min(100, int(pct)))}:{msg}", flush=True)


def probe_video(path: str):
    cmd = [
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate,avg_frame_rate,nb_frames,duration",
        "-show_entries", "format=duration",
        "-of", "json", path
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    data = json.loads(res.stdout)
    streams = data.get("streams") or []
    if not streams:
        raise RuntimeError("No video stream found in file.")
    st = streams[0]
    w = int(st["width"])
    h = int(st["height"])
    rate = st.get("avg_frame_rate") or st.get("r_frame_rate") or "24/1"
    if rate in ("0/0", "0"):
        rate = st.get("r_frame_rate") or "24/1"
    try:
        num, den = map(float, rate.split("/"))
        fps_val = num / den if den > 0 else 24.0
    except Exception:
        fps_val = 24.0
        rate = "24/1"
    dur = float(st.get("duration") or data.get("format", {}).get("duration") or 0.0)
    return w, h, rate, fps_val, dur


def sample_frames(path: str, w: int, h: int, dur: float, target_samples: int = 36) -> np.ndarray:
    if dur > 0.5:
        sample_fps = max(0.25, min(6.0, target_samples / dur))
    else:
        sample_fps = 4.0
    cmd = [
        "ffmpeg", "-v", "error", "-i", path,
        "-vf", f"fps={sample_fps:.4f}",
        "-frames:v", str(target_samples),
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"
    ]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    fb = w * h * 3
    n = len(raw) // fb
    if n < 3:
        raise RuntimeError("Video is too short to auto-detect a static watermark.")
    return np.frombuffer(raw[:n * fb], dtype=np.uint8).reshape((n, h, w, 3)).astype(np.float32)


def local_box_mean(arr: np.ndarray, r: int) -> np.ndarray:
    pad = np.pad(arr, ((0, 0), (r, r), (r, r)), mode="edge")
    k = 2 * r + 1
    csy = np.pad(pad, ((0, 0), (1, 0), (0, 0)), mode="constant").cumsum(axis=1)
    vy = (csy[:, k:, :] - csy[:, :-k, :]) / k
    csx = np.pad(vy, ((0, 0), (0, 0), (1, 0)), mode="constant").cumsum(axis=2)
    return (csx[:, :, k:] - csx[:, :, :-k]) / k


def detect_watermark_in_corners(frames: np.ndarray, w: int, h: int):
    """
    Scan all 4 corners for a static translucent (bright or dark) watermark.
    Returns dict: {x0, y0, x1, y1, mode ('bright'|'dark'), score, corner} or None.
    """
    luma = 0.299 * frames[:, :, :, 0] + 0.587 * frames[:, :, :, 1] + 0.114 * frames[:, :, :, 2]
    cw = max(120, int(w * 0.34))
    ch = max(100, int(h * 0.24))
    r_bg = max(10, min(20, int(min(w, h) * 0.018)))
    pad_px = max(3, int(min(w, h) * 0.0055))

    corners = [
        ("bottom-right", w - cw, h - ch, w, h),
        ("bottom-left", 0, h - ch, cw, h),
        ("top-right", w - cw, 0, w, ch),
        ("top-left", 0, 0, cw, ch),
    ]

    best = None
    for cname, rx0, ry0, rx1, ry1 in corners:
        roi = luma[:, ry0:ry1, rx0:rx1]
        bg = local_box_mean(roi, r=r_bg)
        diff = roi - bg
        med_diff = np.median(diff, axis=0)

        for mode, signed_diff, signed_med in (
            ("bright", diff, med_diff),
            ("dark", -diff, -med_diff),
        ):
            pos_frac = np.mean(signed_diff > 10.0, axis=0)
            core = (signed_med > 17.5) & (pos_frac > 0.78)
            ys, xs = np.where(core)
            px_count = len(xs)
            # Filter out tiny noise or huge static scene elements
            if px_count < 80 or px_count > int(w * h * 0.05):
                continue
            cx0, cx1 = int(xs.min()), int(xs.max())
            cy0, cy1 = int(ys.min()), int(ys.max())
            bw_c = cx1 - cx0 + 1
            bh_c = cy1 - cy0 + 1
            if bw_c < 14 or bh_c < 14:
                continue
            # Reject overly thin lines (border edges / shadows) or huge regions
            fill_ratio = px_count / float(bw_c * bh_c)
            if fill_ratio < 0.10 or bw_c > int(w * 0.28) or bh_c > int(h * 0.20):
                continue

            strength = float(np.median(signed_med[core]))
            consistency = float(np.median(pos_frac[core]))
            score = strength * consistency * min(1.5, fill_ratio * 2.5)

            bx0 = max(2, rx0 + cx0 - pad_px)
            by0 = max(2, ry0 + cy0 - pad_px)
            bx1 = min(w - 2, rx0 + cx1 + pad_px + 1)
            by1 = min(h - 2, ry0 + cy1 + pad_px + 1)

            if best is None or score > best["score"]:
                best = {
                    "corner": cname,
                    "mode": mode,
                    "x0": bx0, "y0": by0, "x1": bx1, "y1": by1,
                    "w": bx1 - bx0, "h": by1 - by0,
                    "px_count": px_count,
                    "strength": strength,
                    "consistency": consistency,
                    "score": score,
                }
    return best


def estimate_alpha_map(frames: np.ndarray, det: dict) -> np.ndarray:
    bx0, by0, bx1, by1 = det["x0"], det["y0"], det["x1"], det["y1"]
    bw, bh = det["w"], det["h"]

    # 2px outer border ring interpolation per frame
    ring = frames[:, by0 - 2:by1 + 2, bx0 - 2:bx1 + 2, :]
    top = np.median(ring[:, 0:2, 2:-2, :], axis=1)
    bot = np.median(ring[:, -2:, 2:-2, :], axis=1)
    lef = np.median(ring[:, 2:-2, 0:2, :], axis=2)
    rig = np.median(ring[:, 2:-2, -2:, :], axis=2)
    wy = np.linspace(0.0, 1.0, bh, dtype=np.float32)[None, :, None, None]
    wx = np.linspace(0.0, 1.0, bw, dtype=np.float32)[None, None, :, None]
    v_i = top[:, None, :, :] * (1.0 - wy) + bot[:, None, :, :] * wy
    h_i = lef[:, :, None, :] * (1.0 - wx) + rig[:, :, None, :] * wx
    bg_est = 0.5 * (v_i + h_i)

    sub = frames[:, by0:by1, bx0:bx1, :]
    if det["mode"] == "bright":
        denom = np.maximum(255.0 - bg_est, 20.0)
        alpha_raw = np.median((sub - bg_est) / denom, axis=(0, 3))
    else:
        denom = np.maximum(bg_est, 20.0)
        alpha_raw = np.median((bg_est - sub) / denom, axis=(0, 3))

    alpha_clean = np.clip(alpha_raw, 0.0, 0.85)
    alpha_clean[alpha_clean < 0.13] = 0.0

    # Smooth slight noise inside uniform translucent logo interior while keeping crisp AA edges
    core_a = alpha_clean[alpha_clean > 0.22]
    if len(core_a) > 30:
        uniform_a = float(np.median(core_a))
        interior = alpha_clean > 0.22
        alpha_clean[interior] = 0.6 * alpha_clean[interior] + 0.4 * uniform_a

    return alpha_clean


def remove_watermark_video(in_path: str, out_path: str):
    t_start = time.time()
    emit(5, "Inspecting video stream...")
    w, h, rate_str, fps_val, dur = probe_video(in_path)

    emit(14, "Scanning video frames for static watermark...")
    frames = sample_frames(in_path, w, h, dur, target_samples=36)

    emit(28, "Locating watermark in all 4 corners...")
    det = detect_watermark_in_corners(frames, w, h)
    if det is None:
        raise RuntimeError(
            "No static translucent watermark detected in any corner. "
            "Try a video with a fixed corner logo (e.g., Gemini/Veo)."
        )

    emit(38, f"Found {det['mode']} logo ({det['corner']}, {det['w']}x{det['h']}) — estimating alpha mask...")
    alpha_map = estimate_alpha_map(frames, det)
    nonzero_px = int((alpha_map > 0).sum())
    if nonzero_px < 40:
        raise RuntimeError("Detected watermark alpha mask was too faint to restore cleanly.")

    bx0, by0, bx1, by1 = det["x0"], det["y0"], det["x1"], det["y1"]
    a3 = alpha_map[:, :, None]
    inv = 1.0 / np.maximum(1.0 - a3, 0.15)
    overlay_val = 255.0 if det["mode"] == "bright" else 0.0

    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    tmp_out = out_path + ".tmp.mp4"
    if os.path.exists(tmp_out):
        os.remove(tmp_out)

    emit(45, "Restoring clean frames (Reverse Alpha v2)...")
    p_in = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", in_path, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        stdout=subprocess.PIPE,
    )
    p_out = subprocess.Popen(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", rate_str, "-i", "-",
            "-i", in_path, "-map", "0:v:0", "-map", "1:a?",
            "-c:v", "libx264", "-crf", "16", "-preset", "fast", "-pix_fmt", "yuv420p",
            "-c:a", "copy", "-movflags", "+faststart", "-shortest", tmp_out,
        ],
        stdin=subprocess.PIPE,
    )

    est_total = max(1, int(round(dur * fps_val))) if dur > 0 else 240
    frame_bytes = w * h * 3
    fcount = 0
    try:
        while True:
            buf = p_in.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            fr = np.frombuffer(buf, dtype=np.uint8).reshape((h, w, 3)).copy()
            patch = fr[by0:by1, bx0:bx1, :].astype(np.float32)
            fr[by0:by1, bx0:bx1, :] = np.clip((patch - a3 * overlay_val) * inv, 0, 255).astype(np.uint8)
            p_out.stdin.write(fr.tobytes())
            fcount += 1
            if fcount % 12 == 0:
                pct = 45 + min(50, int(50 * fcount / est_total))
                emit(pct, f"Cleaning frames ({fcount}/{est_total})...")
    finally:
        if p_in.stdout:
            p_in.stdout.close()
        if p_out.stdin:
            p_out.stdin.close()
        rc_in = p_in.wait()
        rc_out = p_out.wait()

    if rc_in != 0 or rc_out != 0 or not os.path.isfile(tmp_out) or os.path.getsize(tmp_out) == 0:
        if os.path.exists(tmp_out):
            try:
                os.remove(tmp_out)
            except Exception as _err:
                sys.stderr.write(f"[WARN] watermark_worker.py: failed to remove tmp_out: {_err}\n")
        raise RuntimeError(f"FFmpeg pipeline failed (in={rc_in}, out={rc_out}).")

    if os.path.exists(out_path):
        os.remove(out_path)
    os.replace(tmp_out, out_path)
    elapsed = time.time() - t_start
    emit(100, f"Done in {elapsed:.1f}s — {det['corner']} ({det['w']}x{det['h']}, {fcount} frames)")
    print(f"OUTPUT:{out_path}", flush=True)


def main():
    if len(sys.argv) < 3:
        sys.stderr.write("Usage: watermark_worker.py <input_video> <output_video>\n")
        sys.exit(2)
    in_path = sys.argv[1]
    out_path = sys.argv[2]
    if not os.path.isfile(in_path):
        sys.stderr.write(f"Input file not found: {in_path}\n")
        sys.exit(1)
    remove_watermark_video(in_path, out_path)


if __name__ == "__main__":
    main()
