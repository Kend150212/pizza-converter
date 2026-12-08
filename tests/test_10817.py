# 07/12/2026 - 1.0.8.17: lazy audiogram photo loader (Viec 0) + LIVE DEMO
# fills its panel (Viec 1, Ken 22:30 ET) + "AI · LLAMA" pill auto-shrinks
# with slice count (Viec 2, Ken 22:21 ET). See apply_10817.py.
import math
import os
import re
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
SRC = os.path.join(PROJECT_ROOT, "src")
for _p in (TESTS_DIR, PROJECT_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def read(p):
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read()


JS = os.path.join(SRC, "settings.js")
CSS = os.path.join(SRC, "settings_extra.css")
RADIAL = os.path.join(SRC, "radial.js")
STYLES = os.path.join(SRC, "styles.css")


def slice_badge_scale_mirror(n, label_r):
    """Python mirror of radial.js sliceBadgeScale (same constants)."""
    if not n or n <= 1 or not label_r:
        return 1
    chord = 2 * label_r * math.sin(math.pi / n)
    return max(0.6, min(1, (chord * 0.92) / 80))


def fit_mirror(wrap_w, wrap_h, head_h, foot_h, aspect):
    """Python mirror of settings.js fitAudiogramLiveCanvas (same math)."""
    avail_w = max(0, wrap_w - 18)
    avail_h = max(0, wrap_h - 18 - (head_h + 6) - (foot_h + 6))
    ratio = {"9:16": 9 / 16, "16:9": 16 / 9}.get(aspect, 1)
    w = min(avail_w, avail_h * ratio)
    h = w / ratio
    if h < 96:
        h = min(96, avail_h)
        w = h * ratio
    return round(w), round(h)


class TestLazyAudiogramLoader(unittest.TestCase):
    def test_no_eager_top_level_loader_call(self):
        js = read(JS)
        # The old 1.0.8.16 line was a bare statement at column 0. The only
        # remaining calls must be the guarded nav-handler trigger.
        eager = re.findall(r"^loadAudiogramBgPhotos\(\);", js, re.M)
        self.assertEqual(eager, [], "eager top-level loadAudiogramBgPhotos() still present")

    def test_loader_triggered_when_audiogram_view_opens(self):
        js = read(JS)
        self.assertIn("if (viewId === 'audiogram') {", js)
        self.assertIn("loadAudiogramBgPhotos();", js)
        # Opening the view must also re-fit the demo (view was hidden before).
        self.assertIn("setTimeout(updateAudiogramLiveDemo, 30);", js)

    def test_loader_single_flight_guard(self):
        js = read(JS)
        self.assertIn("let agBgPhotosLoaded = false;", js)
        self.assertIn("if (agBgPhotosLoaded || typeof invoke !== 'function') return;", js)
        self.assertIn("agBgPhotosLoaded = true;", js)

    def test_loader_still_invokes_command_per_template(self):
        js = read(JS)
        self.assertIn("async function loadAudiogramBgPhotos()", js)
        self.assertIn("invoke('audiogram_template_bg_cmd', { tpl })", js)
        self.assertIn("} catch (e) { /* keep the CSS gradient fallback */ }", js)

    def test_photos_still_applied_to_cards_and_demo(self):
        js = read(JS)
        self.assertIn("function applyAudiogramBgPhotos()", js)
        self.assertIn("const demoPhoto = agBgPhotos[tpl];", js)


class TestLiveDemoFillsPanel(unittest.TestCase):
    def test_fit_function_measures_panel(self):
        js = read(JS)
        self.assertIn("function fitAudiogramLiveCanvas()", js)
        self.assertIn("wrap.clientWidth", js)
        self.assertIn("wrap.clientHeight", js)
        self.assertIn("head.offsetHeight", js)
        self.assertIn("foot.offsetHeight", js)
        self.assertIn("canvas.style.width =", js)
        self.assertIn("canvas.style.height =", js)
        self.assertIn("canvas.style.margin = '0';", js)

    def test_fit_uses_aspect_ratios(self):
        js = read(JS)
        self.assertIn("9 / 16", js)
        self.assertIn("16 / 9", js)
        self.assertIn("Math.min(availW, availH * ratio)", js)

    def test_demo_update_calls_fit_and_paints_panel(self):
        js = read(JS)
        self.assertIn("fitAudiogramLiveCanvas();", js)
        self.assertIn("wrap.style.backgroundImage =", js)
        # Photo templates: dimmed photo behind the canvas.
        self.assertIn("rgba(9,13,24,0.62)", js)
        # Gradient templates: the canvas's own computed gradient + veil.
        self.assertIn("window.getComputedStyle(canvas).backgroundImage", js)
        self.assertIn("rgba(9,13,24,0.45)", js)

    def test_resize_refits_demo(self):
        js = read(JS)
        self.assertIn("window.addEventListener('resize'", js)
        self.assertIn("requestAnimationFrame", js)

    def test_css_dead_margins_gone_and_wrap_clips_backdrop(self):
        css = read(CSS)
        self.assertNotIn("margin: 36px 0;", css)
        self.assertIn("overflow: hidden;", css)

    def test_new_sizes_fill_panel_better_than_old_fixed_sizes(self):
        # Panel 248px wide (ag-studio-split right column) x 580px tall
        # (template grid height); head/foot ~18px each, as in the app.
        old = {"1:1": (196, 196), "9:16": (128, 204), "16:9": (208, 124)}
        for aspect, (ow, oh) in old.items():
            w, h = fit_mirror(248, 580, 18, 18, aspect)
            self.assertGreaterEqual(w, ow, aspect)
            self.assertGreaterEqual(h, oh, aspect)
        self.assertEqual(fit_mirror(248, 580, 18, 18, "1:1"), (230, 230))
        self.assertEqual(fit_mirror(248, 580, 18, 18, "9:16"), (230, 409))
        self.assertEqual(fit_mirror(248, 580, 18, 18, "16:9"), (230, 129))


class TestRadialBadgeScale(unittest.TestCase):
    def test_scale_function_defined_with_real_geometry(self):
        js = read(RADIAL)
        self.assertIn("function sliceBadgeScale(n, labelR) {", js)
        self.assertIn("2 * labelR * Math.sin(Math.PI / n)", js)
        self.assertIn("(chord * 0.92) / 80", js)
        self.assertIn("Math.max(0.6, Math.min(1,", js)

    def test_build_outer_sets_var_from_real_slice_count(self):
        js = read(RADIAL)
        self.assertIn("labelsEl.style.setProperty('--slice-badge-scale', sliceBadgeScale(n, OUT_LABEL_R));", js)
        self.assertIn("labelsEl.style.setProperty('--slice-badge-scale', sliceBadgeScale(nOut, DUAL_OUT_LABEL_R));", js)
        self.assertIn("labelsEl.style.removeProperty('--slice-badge-scale');", js)

    def test_css_badge_follows_var(self):
        css = read(STYLES)
        self.assertIn("font-size: calc(8.5px * var(--slice-badge-scale, 1));", css)
        self.assertIn("padding: calc(1px * var(--slice-badge-scale, 1)) calc(6.5px * var(--slice-badge-scale, 1));", css)

    def test_fourteen_slices_shrink_and_fit_the_slot(self):
        s14 = slice_badge_scale_mirror(14, 134)
        self.assertLess(s14, 1)
        self.assertGreater(s14, 0.6)
        self.assertAlmostEqual(s14, 0.69, delta=0.02)
        # Pill (~76px at full size) must fit inside its angular slot.
        chord = 2 * 134 * math.sin(math.pi / 14)
        self.assertLessEqual(s14 * 80, chord * 0.92 + 1e-9)

    def test_roomy_rings_keep_full_size(self):
        self.assertEqual(slice_badge_scale_mirror(6, 134), 1)
        self.assertEqual(slice_badge_scale_mirror(8, 134), 1)
        # Roomy dual-ring outer radius shrinks only ~5% even at 14 slices.
        self.assertAlmostEqual(slice_badge_scale_mirror(14, 186.5), 0.95, delta=0.02)
        self.assertLess(slice_badge_scale_mirror(14, 186.5), 1)

    def test_scale_shrinks_monotonically_with_slice_count(self):
        self.assertLess(slice_badge_scale_mirror(14, 134), slice_badge_scale_mirror(12, 134))
        self.assertLess(slice_badge_scale_mirror(12, 134), slice_badge_scale_mirror(8, 134))

    def test_changelog_mentions_build(self):
        cl = read(os.path.join(PROJECT_ROOT, "CHANGELOG.md"))
        self.assertIn("[1.0.8.17]", cl)
        self.assertIn("sliceBadgeScale", cl)
        self.assertIn("fitAudiogramLiveCanvas", cl)


if __name__ == "__main__":
    unittest.main()
