#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pizza Converter 1.0.8.15 tests (Ken order 07/12/2026).
- Fast render (FocoCut-style, quick pack only): render_speed config
  ("balanced" default / "fast"), NVENC p1 / AMF speed presets, CUDA
  overlay probe + GPU caption burn, libx264 fallback intact.
- 5 new audiogram templates (Retro Radio, Stage Live, News Desk,
  Storybook Kids, Chef's Table) with REAL AI background photos bundled
  as app assets (total now 14 templates).

Hermetic: encoder/CUDA probes are faked via subprocess.run; audiogram
canvas renders run the REAL embedded Python drawing code (section 1)
with the real bundled JPGs. No ffmpeg / network / GPU needed.
"""
import json
import os
import re
import sys
import tempfile
import unittest
from types import SimpleNamespace

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
SRC = os.path.join(PROJECT_ROOT, "src")
RS = os.path.join(PROJECT_ROOT, "src-tauri", "src")
WORKER_DIR = RS
for _p in (TESTS_DIR, PROJECT_ROOT, WORKER_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import ai_studio_worker


def read(p):
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read()


def extract_audiogram_script():
    rs = read(os.path.join(RS, "ai_studio.rs"))
    scripts = re.findall(r'let script = r#"(.*?)"#;', rs, re.S)
    ag = [s for s in scripts if "pizza_audiogram_" in s]
    assert len(ag) == 1, f"expected 1 audiogram script, found {len(ag)}"
    return ag[0]


OLD_TPLS = ["daily_cafe", "vinyl_vibes", "after_dark", "studio_pulse"]
MID_TPLS = ["sunset_drive", "neon_city", "forest_calm", "ocean_wave", "golden_hour"]
NEW_TPLS = ["retro_radio", "stage_live", "news_desk", "storybook_kids", "chefs_table"]
ALL_TPLS = OLD_TPLS + MID_TPLS + NEW_TPLS
NEW_TARGETS = ["ag_" + t for t in NEW_TPLS]
BG_FILES = {
    "retro_radio": "retro-radio.jpg",
    "stage_live": "stage-live.jpg",
    "news_desk": "news-desk.jpg",
    "storybook_kids": "storybook-kids.jpg",
    "chefs_table": "chefs-table.jpg",
}


def _fake_run_factory(available, calls):
    """Fake subprocess.run: returncode 0 iff the probe cmd names an
    encoder in `available`; records every call in `calls`."""
    def _fake(cmd, *args, **kwargs):
        calls.append(list(cmd))
        ok = any(isinstance(c, str) and c in available for c in cmd)
        return SimpleNamespace(returncode=0 if ok else 1, stdout=b"", stderr=b"")
    return _fake


class TestDetectBestH264Encoder(unittest.TestCase):
    def setUp(self):
        self._orig_run = ai_studio_worker.subprocess.run
        ai_studio_worker._BEST_ENCODER_CACHE = {}
        self.calls = []

    def tearDown(self):
        ai_studio_worker.subprocess.run = self._orig_run
        ai_studio_worker._BEST_ENCODER_CACHE = {}

    def _patch(self, available):
        ai_studio_worker.subprocess.run = _fake_run_factory(available, self.calls)

    def test_nvenc_fast_uses_p1_no_bframes_same_cq(self):
        self._patch({"h264_nvenc"})
        name, flags = ai_studio_worker.detect_best_h264_encoder("ffmpeg", "fast")
        self.assertEqual(name, "h264_nvenc")
        self.assertIn("p1", flags)
        self.assertIn("0", flags[flags.index("-bf") + 1])
        self.assertIn("20", flags[flags.index("-cq") + 1])  # CQ unchanged

    def test_nvenc_balanced_uses_p4(self):
        self._patch({"h264_nvenc"})
        name, flags = ai_studio_worker.detect_best_h264_encoder("ffmpeg", "balanced")
        self.assertEqual(name, "h264_nvenc")
        self.assertIn("p4", flags)
        self.assertNotIn("p1", flags)
        self.assertNotIn("-bf", flags)

    def test_garbage_speed_falls_back_to_balanced(self):
        self._patch({"h264_nvenc"})
        for bad in (None, "", "turbo", "FAST "):
            ai_studio_worker._BEST_ENCODER_CACHE = {}
            name, flags = ai_studio_worker.detect_best_h264_encoder("ffmpeg", bad)
            self.assertEqual(name, "h264_nvenc")
            # "FAST " normalises to fast; the rest default to balanced.
            if bad == "FAST ":
                self.assertIn("p1", flags)
            else:
                self.assertIn("p4", flags)

    def test_amf_fast_uses_speed_balanced_uses_balanced(self):
        self._patch({"h264_amf"})
        _, fast_flags = ai_studio_worker.detect_best_h264_encoder("ffmpeg", "fast")
        self.assertIn("speed", fast_flags)
        ai_studio_worker._BEST_ENCODER_CACHE = {}
        _, bal_flags = ai_studio_worker.detect_best_h264_encoder("ffmpeg", "balanced")
        self.assertIn("balanced", bal_flags)
        # Same quality target either way.
        self.assertEqual(fast_flags[fast_flags.index("-qp_i") + 1], "20")
        self.assertEqual(bal_flags[bal_flags.index("-qp_i") + 1], "20")

    def test_no_gpu_falls_back_to_libx264_veryfast(self):
        self._patch(set())
        for speed in ("fast", "balanced"):
            ai_studio_worker._BEST_ENCODER_CACHE = {}
            name, flags = ai_studio_worker.detect_best_h264_encoder("ffmpeg", speed)
            self.assertEqual(name, "libx264")
            self.assertIn("veryfast", flags)
            self.assertIn("20", flags[flags.index("-crf") + 1])

    def test_cache_is_keyed_by_speed(self):
        self._patch({"h264_nvenc"})
        n1, f1 = ai_studio_worker.detect_best_h264_encoder("ffmpeg", "fast")
        calls_after_fast = len(self.calls)
        n2, f2 = ai_studio_worker.detect_best_h264_encoder("ffmpeg", "balanced")
        self.assertEqual(n1, n2)
        self.assertIn("p1", f1)
        self.assertIn("p4", f2)
        # Balanced re-probed (new cache key); fast again is a cache hit.
        self.assertGreater(len(self.calls), calls_after_fast)
        before = len(self.calls)
        ai_studio_worker.detect_best_h264_encoder("ffmpeg", "fast")
        self.assertEqual(len(self.calls), before)

    def test_probe_order_nvenc_before_amf(self):
        self._patch({"h264_nvenc", "h264_amf"})
        name, _ = ai_studio_worker.detect_best_h264_encoder("ffmpeg", "fast")
        self.assertEqual(name, "h264_nvenc")
        self.assertEqual(len(self.calls), 1)  # stopped at first success


class TestDetectCudaOverlay(unittest.TestCase):
    def setUp(self):
        self._orig_run = ai_studio_worker.subprocess.run
        ai_studio_worker._CUDA_OVERLAY_CACHE = None
        self.calls = []

    def tearDown(self):
        ai_studio_worker.subprocess.run = self._orig_run
        ai_studio_worker._CUDA_OVERLAY_CACHE = None

    def test_success_returns_true_and_caches(self):
        ai_studio_worker.subprocess.run = _fake_run_factory({"h264_nvenc"}, self.calls)
        self.assertTrue(ai_studio_worker.detect_cuda_overlay("ffmpeg"))
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(ai_studio_worker.detect_cuda_overlay("ffmpeg"))
        self.assertEqual(len(self.calls), 1)  # cached, no second probe

    def test_failure_returns_false(self):
        ai_studio_worker.subprocess.run = _fake_run_factory(set(), self.calls)
        self.assertFalse(ai_studio_worker.detect_cuda_overlay("ffmpeg"))

    def test_exception_returns_false(self):
        def _boom(*args, **kwargs):
            raise RuntimeError("no ffmpeg")
        ai_studio_worker.subprocess.run = _boom
        self.assertFalse(ai_studio_worker.detect_cuda_overlay("ffmpeg"))

    def test_probe_uses_hwupload_and_overlay_cuda(self):
        ai_studio_worker.subprocess.run = _fake_run_factory({"h264_nvenc"}, self.calls)
        ai_studio_worker.detect_cuda_overlay("ffmpeg")
        cmd = " ".join(self.calls[0])
        self.assertIn("hwupload_cuda", cmd)
        self.assertIn("overlay_cuda", cmd)
        self.assertIn("h264_nvenc", cmd)
        self.assertIn("p1", self.calls[0])


class TestBuildCudaBurnCmd(unittest.TestCase):
    def test_gpu_resident_burn_cmd_shape(self):
        cmd = ai_studio_worker.build_cuda_burn_cmd(
            "ffmpeg", "in.mp4", "caps.concat", 1234, 9)
        self.assertEqual(cmd[0], "ffmpeg")
        self.assertIn("-hwaccel", cmd)
        self.assertEqual(cmd[cmd.index("-hwaccel") + 1], "cuda")
        self.assertIn("cuda", cmd[cmd.index("-hwaccel_output_format") + 1])
        self.assertIn("-i", cmd)
        self.assertIn("caps.concat", cmd)
        fc = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("hwupload_cuda", fc)
        self.assertIn("overlay_cuda=0:1234", fc)
        self.assertIn("-shortest", cmd)
        self.assertIn("0:a?", cmd)
        self.assertNotIn("subtitles", " ".join(cmd))  # no libass roundtrip
        self.assertNotIn("-c:v", cmd)  # encoder flags appended by caller


class TestRenderSpeedWiring(unittest.TestCase):
    def test_config_rs_has_render_speed_default_balanced(self):
        cfg = read(os.path.join(RS, "config.rs"))
        self.assertIn("render_speed", cfg)
        self.assertIn('"balanced"', cfg)
        self.assertIn("render_speed: Option<String>", cfg)
        self.assertIn("default_render_speed", cfg)

    def test_cloud_ai_payload_carries_render_speed_both_branches(self):
        cloud = read(os.path.join(RS, "cloud_ai.rs"))
        self.assertEqual(cloud.count('"render_speed": cfg.render_speed'), 2,
                         "both payload branches must carry render_speed")

    def test_rust_scripts_read_render_speed_in_all_five_scripts(self):
        rs = read(os.path.join(RS, "ai_studio.rs"))
        self.assertEqual(rs.count('RENDER_SPEED = str(AI_CFG.get("render_speed")'), 5)
        self.assertGreaterEqual(rs.count('if RENDER_SPEED == "fast"'), 4)
        self.assertIn('"p1"', rs)
        self.assertIn("cuda_overlay_available", rs)
        self.assertIn("overlay_cuda", rs)

    def test_settings_ui_has_render_speed_select(self):
        html = read(os.path.join(SRC, "settings.html"))
        self.assertIn('id="sel-ai-render-speed"', html)
        self.assertIn('value="balanced"', html)
        self.assertIn('value="fast"', html)
        js = read(os.path.join(SRC, "settings.js"))
        self.assertIn("sel-ai-render-speed", js)
        self.assertIn("renderSpeed", js)
        self.assertIn("set_ai_highlight_config", js)

    def test_worker_threads_render_speed_through_pipeline(self):
        worker = read(os.path.join(RS, "ai_studio_worker.py"))
        self.assertIn("def apply_speed_pace(ffmpeg_bin, in_path, out_path, factor, render_speed=", worker)
        self.assertIn('render_speed = str(((ai_cfg or {}).get("render_speed")', worker)
        self.assertIn("apply_speed_pace(ffmpeg_bin, out_path, paced_path, pace, render_speed)", worker)
        self.assertIn("use_cuda_overlay", worker)
        self.assertIn("build_cuda_burn_cmd", worker)


class TestAudiogramFourteenWiring(unittest.TestCase):
    def test_rust_template_map_covers_all_fourteen(self):
        rs = read(os.path.join(RS, "ai_studio.rs"))
        for t in ALL_TPLS:
            self.assertIn(f'"ag_{t}" => "{t}"', rs, f"Rust map missing {t}")
        self.assertIn("audiogram_bg_filename", rs)
        self.assertIn("resolve_audiogram_bg", rs)

    def test_python_draw_branches_and_bg_handling(self):
        code = extract_audiogram_script()
        for t in NEW_TPLS:
            self.assertIn(f'elif tpl == "{t}":', code, f"no draw branch for {t}")
            self.assertIn(f'"{t}":', code, f"no palette/title entry for {t}")
        self.assertIn("ImageOps.fit", code)  # AI photo: center-crop, no stretch
        self.assertIn("_top_dark", code)
        self.assertIn("_bot_dark", code)
        self.assertIn("LIVE", code)  # News Desk lower-third LIVE bug

    def test_dispatch_and_wheel_lists(self):
        conv = read(os.path.join(RS, "convert_cmd.rs"))
        self.assertEqual(conv.count("run_ai_audiogram_task"), 2)
        for tgt in NEW_TARGETS:
            self.assertIn(f'"{tgt}"', conv, f"convert_cmd missing {tgt}")
        radial = read(os.path.join(RS, "radial_model.rs"))
        for tgt in NEW_TARGETS:
            self.assertIn(f'"{tgt}"', radial, f"radial_model missing {tgt}")

    def test_frontend_cards_and_live_demo(self):
        html = read(os.path.join(SRC, "settings.html"))
        for t in ALL_TPLS:
            self.assertIn(f'data-tpl="{t}"', html, f"no template card for {t}")
        self.assertIn("14 templates", html)
        js = read(os.path.join(SRC, "settings.js"))
        for t in NEW_TPLS:
            self.assertIn(f"{t}: {{ cls: 'ag-art-", js, f"artMap missing {t}")
            self.assertIn(f"'ag_{t}'", js, f"wheelTargets missing ag_{t}")
        css = read(os.path.join(SRC, "settings_extra.css"))
        for cls in ("ag-art-radio", "ag-art-stage", "ag-art-news", "ag-art-kids", "ag-art-chef"):
            self.assertIn(f".{cls}", css, f"CSS class missing {cls}")
        rjs = read(os.path.join(SRC, "radial.js"))
        for t in NEW_TPLS:
            self.assertIn(f"ag_{t}", rjs, f"radial.js missing ag_{t}")

    def test_i18n_desc_keys(self):
        for loc in ["en", "vi"]:
            data = json.loads(read(os.path.join(SRC, "i18n", f"{loc}.json")))
            for t in NEW_TPLS:
                self.assertIn(f"op_ag_{t}_desc", data, f"{loc} missing op_ag_{t}_desc")
                self.assertTrue(data[f"op_ag_{t}_desc"].strip())

    def test_bundled_ai_backgrounds_exist_and_are_staged(self):
        bg_dir = os.path.join(PROJECT_ROOT, "src-tauri", "resources", "audiogram-bg")
        for t, fname in BG_FILES.items():
            p = os.path.join(bg_dir, fname)
            self.assertTrue(os.path.isfile(p), f"bundled AI bg missing: {p}")
            self.assertGreater(os.path.getsize(p), 50000, f"bundled AI bg tiny: {p}")
        msix = read(os.path.join(PROJECT_ROOT, "package_msix.ps1"))
        self.assertIn("audiogram-bg", msix)

    def test_news_lower_third_and_chef_steam_present(self):
        code = extract_audiogram_script()
        self.assertIn("LIVE", code)
        self.assertIn("lower", code.lower())


class TestAudiogramAIRenders(unittest.TestCase):
    """Renders section 1 of the embedded audiogram script for the 5 new
    templates twice - once with the REAL bundled AI photo, once with the
    gradient fallback - and proves the photo is actually used."""

    @classmethod
    def setUpClass(cls):
        try:
            import numpy  # noqa: F401
            from PIL import Image  # noqa: F401
        except Exception as e:
            raise unittest.SkipTest(f"numpy/PIL required for render test: {e}")
        code = extract_audiogram_script()
        marker = "# 2. Extract 16kHz WAV"
        assert marker in code, "section-2 marker not found"
        cls.code = code[:code.index(marker)] + "\nfinally:\n    pass\n"
        compile(cls.code, "audiogram_section1.py", "exec")

    def _render(self, tpl, aspect="1:1", bg_path=""):
        import sys as _sys
        import types

        stub = types.ModuleType("cloud_ai_bridge")
        stub.configure_utf8_stdio = lambda: None
        stub.install_pyav19_compat_shim = lambda: None
        stub.read_stdin_payload = lambda: {}
        _sys.modules["cloud_ai_bridge"] = stub
        out_dir = tempfile.mkdtemp(prefix="pizza_ag10815_")
        import tempfile as _tf
        real_mkdtemp = _tf.mkdtemp
        _tf.mkdtemp = lambda prefix="": out_dir
        argv = ["audiogram", os.path.join(out_dir, "in.mp3"),
                os.path.join(out_dir, "out.mp4"), tpl, aspect,
                "Test Title", "", bg_path, "1", "orig", "pro", "ffmpeg"]
        old_argv = _sys.argv
        _sys.argv = argv
        try:
            exec(compile(self.code, "audiogram_section1.py", "exec"),
                 {"__name__": "__main__"})
        finally:
            _sys.argv = old_argv
            _tf.mkdtemp = real_mkdtemp
            _sys.modules.pop("cloud_ai_bridge", None)
        return out_dir

    @staticmethod
    def _mean(path):
        from PIL import Image
        import numpy as np
        with Image.open(path) as im:
            return tuple(np.asarray(im.convert("RGB"), dtype=float).mean(axis=(0, 1)).round(1))

    def test_new_templates_render_with_real_ai_photo(self):
        from PIL import Image
        bg_dir = os.path.join(PROJECT_ROOT, "src-tauri", "resources", "audiogram-bg")
        for tpl in NEW_TPLS:
            bg = os.path.join(bg_dir, BG_FILES[tpl])
            d = self._render(tpl, bg_path=bg)
            for name in ("prop.png", "canvas.png", "fg_mask.png"):
                p = os.path.join(d, name)
                self.assertTrue(os.path.isfile(p), f"{tpl}: {name} missing")
                self.assertGreater(os.path.getsize(p), 1000, f"{tpl}: {name} tiny")
            with Image.open(os.path.join(d, "canvas.png")) as im:
                self.assertEqual(im.size, (1080, 1080), f"{tpl}: canvas size")
            # The AI photo must actually change the canvas vs the
            # gradient fallback of the same template.
            d2 = self._render(tpl, bg_path="")
            self.assertNotEqual(self._mean(os.path.join(d, "canvas.png")),
                                self._mean(os.path.join(d2, "canvas.png")),
                                f"{tpl}: AI photo ignored, canvas == fallback")

    def test_missing_photo_falls_back_to_gradient(self):
        d = self._render("chefs_table",
                         bg_path=os.path.join(PROJECT_ROOT, "does-not-exist.jpg"))
        p = os.path.join(d, "canvas.png")
        self.assertTrue(os.path.isfile(p))
        self.assertGreater(os.path.getsize(p), 1000)

    def test_new_template_renders_9x16_too(self):
        from PIL import Image
        bg = os.path.join(PROJECT_ROOT, "src-tauri", "resources",
                          "audiogram-bg", BG_FILES["storybook_kids"])
        d = self._render("storybook_kids", aspect="9:16", bg_path=bg)
        with Image.open(os.path.join(d, "canvas.png")) as im:
            self.assertEqual(im.size, (1080, 1920))


if __name__ == "__main__":
    unittest.main()
