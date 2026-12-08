#!/usr/bin/env python3
"""Pizza Converter 1.0.8.14 tests (Ken order 07/12/2026).
- Voice Local API removed: no module, no Tauri commands, no server spawn, no UI.
- 5 new audiogram templates (Sunset Drive, Neon City, Forest Calm, Ocean Wave,
  Golden Hour): wiring in Rust/Python/JS/CSS/radial/i18n + REAL canvas render
  of the embedded Python drawing code for every template.
- Smart Cut one-click (option A): Advanced panel closed by default, all
  defaults unchanged, build pipeline (montage_worker.py) untouched.
"""
import json
import os
import re
import sys
import tempfile
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
SRC = os.path.join(PROJECT_ROOT, "src")
RS = os.path.join(PROJECT_ROOT, "src-tauri", "src")


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def extract_audiogram_script():
    rs = read(os.path.join(RS, "ai_studio.rs"))
    scripts = re.findall(r'let script = r#"(.*?)"#;', rs, re.S)
    ag = [s for s in scripts if "pizza_audiogram_" in s]
    assert len(ag) == 1, f"expected 1 audiogram script, found {len(ag)}"
    return ag[0]


NEW_TPLS = ["sunset_drive", "neon_city", "forest_calm", "ocean_wave", "golden_hour"]
OLD_TPLS = ["daily_cafe", "vinyl_vibes", "after_dark", "studio_pulse"]
ALL_TPLS = OLD_TPLS + NEW_TPLS
NEW_TARGETS = ["ag_" + t for t in NEW_TPLS]


class TestVoiceApiRemoved(unittest.TestCase):
    def test_module_file_deleted(self):
        self.assertFalse(os.path.exists(os.path.join(RS, "voice_api.rs")),
                         "voice_api.rs must be deleted")

    def test_lib_rs_has_no_voice_api(self):
        lib = read(os.path.join(RS, "lib.rs"))
        self.assertNotIn("voice_api", lib)
        self.assertNotIn("8933", lib)
        # Voice Studio itself must stay (TTS / dub / audiogram use it).
        self.assertIn("voice_studio::voice_studio_synthesize_text", lib)
        self.assertIn("voice_studio::voice_studio_dub_subtitles", lib)

    def test_config_rs_has_no_voice_api(self):
        cfg = read(os.path.join(RS, "config.rs"))
        self.assertNotIn("voice_api", cfg)
        self.assertNotIn("8933", cfg)
        self.assertIn("vs_enabled", cfg)  # Voice Studio config stays

    def test_settings_html_has_no_voice_api(self):
        html = read(os.path.join(SRC, "settings.html"))
        self.assertNotIn("voiceapi", html)
        self.assertNotIn("Voice Local REST API", html)
        self.assertNotIn("Voice Studio Local REST API", html)
        self.assertNotIn("8933", html)
        self.assertIn('data-view="voicestudio"', html)  # Voice Studio tab stays

    def test_settings_js_has_no_voice_api(self):
        js = read(os.path.join(SRC, "settings.js"))
        self.assertNotIn("voice_api", js)
        self.assertNotIn("voiceapi", js.lower())
        self.assertNotIn("vapi", js.lower())
        self.assertNotIn("refreshVoiceApiTab", js)

    def test_settings_css_has_no_voice_api(self):
        css = read(os.path.join(SRC, "settings_extra.css"))
        self.assertNotIn("voiceapi", css)
        self.assertNotIn("vapi", css)


class TestAudiogramTemplatesWiring(unittest.TestCase):
    def test_rust_template_map_covers_all_nine(self):
        rs = read(os.path.join(RS, "ai_studio.rs"))
        for t in ALL_TPLS:
            self.assertIn(f'"ag_{t}" => "{t}"', rs, f"Rust map missing {t}")
        self.assertIn("audiogram_tpl_from_target", rs)

    def test_python_draw_branches_for_new_templates(self):
        code = extract_audiogram_script()
        for t in NEW_TPLS:
            self.assertIn(f'elif tpl == "{t}":', code, f"no draw branch for {t}")
            self.assertIn(f'"{t}":', code, f"no palette/title entry for {t}")
        self.assertIn('wave_col_map', code)
        self.assertIn('spin_map', code)

    def test_dispatch_and_wheel_lists(self):
        conv = read(os.path.join(RS, "convert_cmd.rs"))
        self.assertEqual(conv.count("run_ai_audiogram_task"), 2,
                         "both dispatch arms must call run_ai_audiogram_task")
        for tgt in NEW_TARGETS:
            self.assertIn(f'"{tgt}"', conv, f"convert_cmd missing {tgt}")
        radial = read(os.path.join(RS, "radial_model.rs"))
        for tgt in NEW_TARGETS:
            self.assertIn(f'"{tgt}"', radial, f"radial_model missing {tgt}")

    def test_frontend_cards_and_live_demo(self):
        html = read(os.path.join(SRC, "settings.html"))
        for t in ALL_TPLS:
            self.assertIn(f'data-tpl="{t}"', html, f"no template card for {t}")
        # 07/12/2026 (1.0.8.15): 5 more templates added - the count text now says 14.
        self.assertIn("14 templates", html)
        js = read(os.path.join(SRC, "settings.js"))
        for t in NEW_TPLS:
            self.assertIn(f"{t}: {{ cls: 'ag-art-", js, f"artMap missing {t}")
            self.assertIn(f"'ag_{t}'", js, f"wheelTargets missing ag_{t}")
        css = read(os.path.join(SRC, "settings_extra.css"))
        for t in NEW_TPLS:
            short = t.split("_")[0]
            self.assertIn(f".ag-art-{short}", css, f"CSS class missing for {t}")
        rjs = read(os.path.join(SRC, "radial.js"))
        for t in NEW_TPLS:
            self.assertIn(f"ag_{t}", rjs, f"radial.js missing ag_{t}")
            self.assertIn(f"return '{t.replace('_', ' ').title()}'", rjs,
                          f"radial.js name missing for {t}")

    def test_i18n_desc_keys(self):
        for loc in ["en", "vi"]:
            data = json.loads(read(os.path.join(SRC, "i18n", f"{loc}.json")))
            for t in NEW_TPLS:
                self.assertIn(f"op_ag_{t}_desc", data, f"{loc} missing op_ag_{t}_desc")
                self.assertTrue(data[f"op_ag_{t}_desc"].strip())


class TestAudiogramCanvasRenders(unittest.TestCase):
    """Runs the REAL canvas-drawing part of the embedded audiogram script
    (section 1: gradient + prop + emblem + frame + caption pill) for every
    template and checks the produced PNGs."""

    @classmethod
    def setUpClass(cls):
        try:
            import numpy  # noqa: F401
            from PIL import Image  # noqa: F401
        except Exception as e:
            raise unittest.SkipTest(f"numpy/PIL required for render test: {e}")
        rs = read(os.path.join(RS, "ai_studio.rs"))
        code = extract_audiogram_script()
        marker = "# 2. Extract 16kHz WAV"
        assert marker in code, "section-2 marker not found"
        cls.code = code[:code.index(marker)] + "\nfinally:\n    pass\n"  # close the try: opened for section 1
        compile(cls.code, "audiogram_section1.py", "exec")

    def _render(self, tpl, aspect="1:1"):
        import sys as _sys
        import types

        stub = types.ModuleType("cloud_ai_bridge")
        stub.configure_utf8_stdio = lambda: None
        stub.install_pyav19_compat_shim = lambda: None
        stub.read_stdin_payload = lambda: {}
        _sys.modules["cloud_ai_bridge"] = stub
        out_dir = tempfile.mkdtemp(prefix="pizza_ag10814_")
        import tempfile as _tf
        real_mkdtemp = _tf.mkdtemp
        _tf.mkdtemp = lambda prefix="": out_dir
        argv = ["audiogram", os.path.join(out_dir, "in.mp3"),
                os.path.join(out_dir, "out.mp4"), tpl, aspect,
                "Test Title", "", "", "1", "orig", "pro", "ffmpeg"]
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

    def test_all_nine_templates_render_canvas(self):
        from PIL import Image
        import numpy as np
        means = {}
        for tpl in ALL_TPLS:
            d = self._render(tpl)
            for name in ("prop.png", "canvas.png", "fg_mask.png"):
                p = os.path.join(d, name)
                self.assertTrue(os.path.isfile(p), f"{tpl}: {name} missing")
                self.assertGreater(os.path.getsize(p), 1000, f"{tpl}: {name} tiny")
            with Image.open(os.path.join(d, "canvas.png")) as im:
                self.assertEqual(im.size, (1080, 1080), f"{tpl}: canvas size")
                means[tpl] = tuple(np.asarray(im.convert("RGB"), dtype=float).mean(axis=(0, 1)).round(1))
        # Canvases must actually differ per template (no silent fall-through
        # to the Studio Pulse default for a new template).
        uniq = {tuple(v) for v in means.values()}
        self.assertEqual(len(uniq), len(ALL_TPLS),
                         f"canvas means collide: {means}")

    def test_new_templates_render_9x16_too(self):
        from PIL import Image
        d = self._render("neon_city", aspect="9:16")
        with Image.open(os.path.join(d, "canvas.png")) as im:
            self.assertEqual(im.size, (1080, 1920))


class TestSmartCutOneClick(unittest.TestCase):
    def test_hero_is_one_click_only(self):
        html = read(os.path.join(SRC, "settings.html"))
        # 08/12/2026 (1.0.9.1): short English label via i18n, not hardcoded VI.
        self.assertIn('<span data-i18n="montage_quick_build">Pick video → Build</span>', html)
        self.assertNotIn("Chọn video → Dựng ngay", html)
        self.assertNotIn("Select Videos &amp; Build Montage", html)
        seg = html[html.index('id="montage-aspect-segmented-hero"'):]
        seg = seg[:seg.index("</div>", seg.index("1:1 Square"))]
        for asp in ('data-aspect="16:9"', 'data-aspect="9:16"', 'data-aspect="1:1"'):
            self.assertIn(asp, seg, f"hero aspect missing {asp}")
        self.assertIn('id="btn-montage-toggle-advanced"', html)
        self.assertIn('aria-expanded="false"', html)

    def test_advanced_closed_by_default_and_holds_all_cards(self):
        html = read(os.path.join(SRC, "settings.html"))
        self.assertIn('id="montage-advanced-wrap" style="display:none;"', html)
        start = html.index('id="montage-advanced-wrap"')
        end = html.index('<!-- RIGHT COLUMN: STICKY LIVE PREVIEW & HISTORY -->')
        inside = html[start:end]
        for marker in ("card-montage-director", "tgl-montage-cut-fillers",
                       "tgl-montage-cut-stutters", "tgl-montage-logo-enable",
                       "tgl-montage-caption-enable", "tgl-montage-intro-enable",
                       "tgl-montage-outro-enable", "card-script-capcut-director",
                       "btn-montage-start-batch", "btn-montage-pick-folder"):
            self.assertIn(marker, inside, f"Advanced wrap missing {marker}")
        # Live Preview + History stay on the main face.
        self.assertIn('id="montage-pane-preview"', html)
        self.assertIn('id="montage-pane-history"', html)
        self.assertIn('id="montage-aspect-segmented"', html)

    def test_advanced_keeps_every_control(self):
        # 07/12/2026 10:15 ET (Ken clarification): Smart Cut simplification is
        # UI-only - the Advanced panel must keep EVERY pre-change control:
        # 3 director modes, 4 story arcs, 7 AI providers, Max Silence Gap,
        # logo position, 8 caption styles, intro/outro files, and Card 6
        # CapCut (7 languages, 6 voices, 4 highlight colors, 2 targets).
        # Any control missing here is a FAIL, not a simplification.
        html = read(os.path.join(SRC, "settings.html"))
        wi = html.index('id="montage-advanced-wrap"')
        start = html.rfind("<div", 0, wi)
        depth = 0
        end = None
        for m in re.finditer(r"<(/?)div\b[^>]*>", html[start:]):
            depth += 1 if m.group(1) == "" else -1
            if depth == 0:
                end = start + m.end()
                break
        self.assertIsNotNone(end, "Advanced wrap div never closes")
        inside = html[start:end]
        expected_ids = {
            "montage-advanced-wrap", "card-montage-director",
            "montage-director-mode-segmented", "row-montage-story-arc",
            "sel-montage-story-arc", "row-montage-ai-provider",
            "sel-montage-ai-provider", "row-montage-ai-key",
            "montage-vault-status-pill", "btn-montage-goto-cloudai",
            "tgl-montage-cut-fillers", "tgl-montage-cut-stutters",
            "inp-montage-max-silence", "tgl-montage-logo-enable",
            "row-montage-logo-file", "inp-montage-logo-path",
            "btn-montage-browse-logo", "btn-montage-clear-logo",
            "row-montage-logo-params", "sel-montage-logo-pos",
            "rng-montage-logo-scale", "lbl-montage-logo-scale",
            "rng-montage-logo-opacity", "lbl-montage-logo-opacity",
            "tgl-montage-caption-enable", "row-montage-caption-style",
            "montage-cap-chips", "row-montage-caption-srt",
            "inp-montage-srt-path", "btn-montage-browse-srt",
            "btn-montage-clear-srt", "tgl-montage-intro-enable",
            "row-montage-intro-file", "inp-montage-intro-path",
            "btn-montage-browse-intro", "btn-montage-clear-intro",
            "tgl-montage-outro-enable", "row-montage-outro-file",
            "inp-montage-outro-path", "btn-montage-browse-outro",
            "btn-montage-clear-outro", "btn-montage-start-batch",
            "btn-montage-pick-folder", "card-script-capcut-director",
            "sd-folder-summary", "inp-sd-folder-path",
            "btn-sd-pick-folder", "sd-script-source-badge",
            "txt-sd-script", "sel-sd-lang", "sel-sd-voice",
            "sel-sd-highlight", "sel-sd-target",
            "btn-sd-generate-draft", "btn-sd-open-draft",
            "sd-result-banner",
        }
        found_ids = set(re.findall(r'id="([^"]+)"', inside))
        self.assertEqual(found_ids, expected_ids,
                         f"Advanced wrap id diff: missing={expected_ids - found_ids} "
                         f"extra={found_ids - expected_ids}")

        def selopts(sid):
            m = re.search(r'<select[^>]*id="%s"[^>]*>(.*?)</select>' % sid,
                          inside, re.S)
            self.assertIsNotNone(m, f"select {sid} missing from Advanced")
            return re.findall(r'<option[^>]*value="([^"]*)"', m.group(1))

        self.assertEqual(selopts("sel-montage-story-arc"),
                         ["viral_reel", "vlog_life", "product_unboxing",
                          "cinematic"])
        self.assertEqual(selopts("sel-montage-ai-provider"),
                         ["gemini", "openai", "meta", "claude", "openrouter",
                          "deepseek", "local_offline"])
        self.assertEqual(selopts("sel-montage-logo-pos"),
                         ["top-right", "top-left", "bottom-right",
                          "bottom-left"])
        self.assertEqual(selopts("sel-sd-lang"),
                         ["en", "vi", "ja", "zh", "ko", "es", "fr"])
        self.assertEqual(selopts("sel-sd-voice"),
                         ["auto", "andrew", "ava", "brian", "namminh",
                          "hoaimy"])
        self.assertEqual(selopts("sel-sd-highlight"),
                         ["#FACC15", "#38BDF8", "#4ADE80", "#FB7185"])
        self.assertEqual(selopts("sel-sd-target"), ["capcut", "project"])
        modes = re.findall(r'data-mode="([^"]*)"', inside)
        self.assertEqual(modes, ["smart_story", "script_match",
                                 "filename_order"])
        chips = re.findall(r'data-(?:style|cap-style|value)="([^"]*)"',
                           inside[inside.index('id="montage-cap-chips"'):])
        self.assertEqual(chips[:8], ["beasty", "roleplay", "popline",
                                     "deep_diver", "one_punch", "glow",
                                     "classic", "netflix"])

    def test_defaults_unchanged_and_toggle_wired(self):
        js = read(os.path.join(SRC, "settings.js"))
        for default in ("aspect: '16:9',", "cut_fillers: true,", "cut_stutters: true,",
                        "caption_enabled: true,", "caption_style: 'beasty',",
                        "story_arc: 'viral_reel',", "ai_provider: 'gemini',",
                        "advancedOpen: false,"):
            self.assertIn(default, js, f"montage default changed/missing: {default}")
        self.assertIn("setMontageAspect", js)
        self.assertIn("montage-aspect-segmented-hero", js)
        self.assertIn("setMontageAdvancedOpen", js)
        self.assertIn("run_auto_montage_cmd", js)

    def test_engine_untouched(self):
        worker = read(os.path.join(RS, "montage_worker.py"))
        self.assertIn("def main():", worker)
        self.assertIn('clean_fillers = job.get("clean_fillers", True)', worker)
        self.assertNotIn("advanced", worker.lower())
        conv = read(os.path.join(RS, "convert_cmd.rs"))
        self.assertIn("pub fn run_auto_montage_cmd(", conv)


if __name__ == "__main__":
    unittest.main()
