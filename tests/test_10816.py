# 07/12/2026 - 1.0.8.16: Audiogram picker + LIVE DEMO show the AI photos
# (Ken report 11:43 ET 07/12/2026 with screenshot: template grid + LIVE DEMO
# showed only code gradients, while the rendered video already used the photos).
import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
SRC = os.path.join(PROJECT_ROOT, "src")
RS = os.path.join(PROJECT_ROOT, "src-tauri", "src")
for _p in (TESTS_DIR, PROJECT_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def read(p):
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read()


JS = os.path.join(SRC, "settings.js")
CSS = os.path.join(SRC, "settings_extra.css")
HTML = os.path.join(SRC, "settings.html")
AI_STUDIO = os.path.join(RS, "ai_studio.rs")
LIB = os.path.join(RS, "lib.rs")
BG_DIR = os.path.join(PROJECT_ROOT, "src-tauri", "resources", "audiogram-bg")

NEW_TEMPLATES = ["retro_radio", "stage_live", "news_desk", "storybook_kids", "chefs_table"]
NEW_FILES = ["retro-radio.jpg", "stage-live.jpg", "news-desk.jpg",
             "storybook-kids.jpg", "chefs-table.jpg"]
OLD_TEMPLATES = ["daily_cafe", "vinyl_vibes", "after_dark", "studio_pulse",
                 "sunset_drive", "neon_city", "forest_calm", "ocean_wave",
                 "golden_hour"]


def photo_list_literal():
    js = read(JS)
    start = js.index("AG_PHOTO_TEMPLATES = [")
    end = js.index("];", start)
    return js[start:end]


class TestAudiogramPhotoCommand(unittest.TestCase):
    def test_command_defined_with_tauri_attribute(self):
        rs = read(AI_STUDIO)
        self.assertIn("pub fn audiogram_template_bg_cmd(", rs)
        idx = rs.index("pub fn audiogram_template_bg_cmd(")
        self.assertIn("#[tauri::command]", rs[max(0, idx - 500):idx])

    def test_command_registered_in_lib(self):
        self.assertIn("ai_studio::audiogram_template_bg_cmd,", read(LIB))

    def test_command_resolves_then_encodes(self):
        rs = read(AI_STUDIO)
        self.assertIn('resolve_audiogram_bg(&app, tpl, "")', rs)
        self.assertIn("audiogram_bg_data_url(std::path::Path::new(&path))", rs)
        self.assertIn("crate::cloud_ai::encode_image_b64", rs)

    def test_command_returns_none_when_no_photo(self):
        rs = read(AI_STUDIO)
        self.assertIn("if path.is_empty() {", rs)
        self.assertIn("data:image/jpeg;base64,", rs)

    def test_rust_unit_test_covers_data_url(self):
        rs = read(AI_STUDIO)
        self.assertIn("fn audiogram_bg_data_url_reads_bundled_photo()", rs)
        self.assertIn('env!("CARGO_MANIFEST_DIR")', rs)


class TestAudiogramPhotoPicker(unittest.TestCase):
    def test_five_photo_assets_exist(self):
        for fname in NEW_FILES:
            p = os.path.join(BG_DIR, fname)
            self.assertTrue(os.path.isfile(p), f"missing bundled photo {fname}")
            self.assertGreater(os.path.getsize(p), 50_000, fname)

    def test_photo_list_has_exactly_five_new_templates(self):
        lit = photo_list_literal()
        for tpl in NEW_TEMPLATES:
            self.assertIn(f"'{tpl}'", lit)
        for tpl in OLD_TEMPLATES:
            self.assertNotIn(f"'{tpl}'", lit)

    def test_loader_invokes_command(self):
        js = read(JS)
        self.assertIn("async function loadAudiogramBgPhotos()", js)
        self.assertIn("invoke('audiogram_template_bg_cmd', { tpl })", js)
        self.assertIn("loadAudiogramBgPhotos();", js)

    def test_cards_use_photo_as_background(self):
        js = read(JS)
        self.assertIn("function applyAudiogramBgPhotos()", js)
        self.assertIn("card.querySelector('.ag-tpl-art')", js)
        self.assertIn("art.style.backgroundImage =", js)
        self.assertIn("art.style.backgroundSize = 'cover'", js)
        self.assertIn("art.style.backgroundPosition = 'center'", js)

    def test_demo_canvas_uses_photo(self):
        js = read(JS)
        self.assertIn("const demoPhoto = agBgPhotos[tpl];", js)
        self.assertIn("canvas.style.backgroundImage =", js)

    def test_photo_url_validated_before_use(self):
        js = read(JS)
        self.assertIn("url.indexOf('data:image/') === 0", js)


class TestAudiogramPhotoFallback(unittest.TestCase):
    def test_old_templates_keep_gradient_classes(self):
        css = read(CSS)
        for cls in ["ag-art-daily", "ag-art-vinyl", "ag-art-dark", "ag-art-pulse",
                    "ag-art-sunset", "ag-art-neon", "ag-art-forest", "ag-art-ocean",
                    "ag-art-golden", "ag-art-radio", "ag-art-stage", "ag-art-news",
                    "ag-art-kids", "ag-art-chef"]:
            self.assertIn(f".{cls} {{", css)

    def test_demo_clears_photo_when_template_has_none(self):
        js = read(JS)
        self.assertIn("canvas.style.backgroundImage = '';", js)

    def test_loader_failure_keeps_gradient(self):
        js = read(JS)
        self.assertIn("} catch (e) { /* keep the CSS gradient fallback */ }", js)
        self.assertIn("if (!url) return;", js)

    def test_render_pipeline_untouched(self):
        rs = read(AI_STUDIO)
        self.assertIn('let bg_arg = resolve_audiogram_bg(app, tpl, &cfg.ag_bg_path);', rs)
        self.assertIn("pub fn run_ai_audiogram_task(", rs)

    def test_changelog_mentions_fix(self):
        cl = read(os.path.join(PROJECT_ROOT, "CHANGELOG.md"))
        self.assertIn("[1.0.8.16]", cl)
        self.assertIn("audiogram_template_bg_cmd", cl)


if __name__ == "__main__":
    unittest.main()
