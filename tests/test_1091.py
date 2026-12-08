#!/usr/bin/env python3
"""Pizza Converter 1.0.9.1 tests (Ken order 08/12/2026).

Smart Cut Studio fix:
- The one-click hero labels were hardcoded Vietnamese from 1.0.8.14; they now
  use short English defaults through the normal data-i18n mechanism.
- With Advanced closed, the left settings column was an empty 541px-wide
  column beside Live Preview. A closed-state Quick build summary now fills
  that column and swaps with the unchanged Advanced cards when opened.
- Every Advanced control from 1.0.8.14 remains present.
"""
import json
import os
import re
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
SRC = os.path.join(PROJECT_ROOT, "src")

NEW_KEYS = [
    "montage_quick_build", "montage_frame_label", "montage_advanced",
    "montage_quick_title", "montage_quick_sub", "montage_quick_badge",
    "montage_quick_director_title", "montage_quick_director_sub",
    "montage_quick_pacing_title", "montage_quick_pacing_sub",
    "montage_quick_captions_title", "montage_quick_captions_sub",
    "montage_quick_branding_title", "montage_quick_branding_sub",
    "montage_quick_bumpers_title", "montage_quick_bumpers_sub",
    "montage_quick_capcut_title", "montage_quick_capcut_sub",
    "montage_quick_advanced",
]
LOCALES = ["en", "vi", "es", "fr", "de", "pt-BR", "zh-CN", "ja", "ko"]


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def smart_cut_section(html):
    start = html.index('<section id="view-automontage"')
    end = html.index('<section id="view-cloud"', start)
    return html[start:end]


def advanced_wrap(html):
    wi = html.index('id="montage-advanced-wrap"')
    start = html.rfind("<div", 0, wi)
    depth = 0
    for m in re.finditer(r"<(/?)div\b[^>]*>", html[start:]):
        depth += 1 if m.group(1) == "" else -1
        if depth == 0:
            return html[start:start + m.end()]
    raise AssertionError("Advanced wrap div never closes")


class TestSmartCut1091(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = read(os.path.join(SRC, "settings.html"))
        cls.section = smart_cut_section(cls.html)
        cls.js = read(os.path.join(SRC, "settings.js"))
        cls.css = read(os.path.join(SRC, "settings_extra.css"))

    def test_no_hardcoded_vietnamese_hero_labels(self):
        for text in ("Chọn video → Dựng ngay", "Khung hình:", "Nâng cao"):
            self.assertNotIn(text, self.section)
            self.assertNotIn(text, self.js)

    def test_short_english_labels_use_i18n(self):
        self.assertIn(
            '<span data-i18n="montage_quick_build">Pick video → Build</span>',
            self.section,
        )
        self.assertIn('id="montage-frame-label" data-i18n="montage_frame_label"',
                      self.section)
        self.assertIn(">Frame:</span>", self.section)
        self.assertIn('<span data-i18n="montage_advanced">Advanced</span>',
                      self.section)
        self.assertIn('id="montage-advanced-arrow"', self.section)

    def test_all_new_i18n_keys_exist_in_all_locales(self):
        for code in LOCALES:
            with open(os.path.join(SRC, "i18n", code + ".json"),
                      encoding="utf-8") as f:
                data = json.load(f)
            for key in NEW_KEYS:
                self.assertIn(key, data, f"{code} missing {key}")
                self.assertTrue(str(data[key]).strip(),
                                f"{code} has empty {key}")

    def test_english_and_vietnamese_label_values(self):
        with open(os.path.join(SRC, "i18n", "en.json"), encoding="utf-8") as f:
            en = json.load(f)
        with open(os.path.join(SRC, "i18n", "vi.json"), encoding="utf-8") as f:
            vi = json.load(f)
        self.assertEqual(en["montage_quick_build"], "Pick video → Build")
        self.assertEqual(en["montage_frame_label"], "Frame:")
        self.assertEqual(en["montage_advanced"], "Advanced")
        self.assertEqual(vi["montage_quick_build"], "Chọn video → Dựng ngay")
        self.assertEqual(vi["montage_frame_label"], "Khung hình:")
        self.assertEqual(vi["montage_advanced"], "Nâng cao")

    def test_quick_panel_fills_closed_left_column(self):
        self.assertIn('class="card montage-quick-panel" id="montage-quick-panel"',
                      self.section)
        self.assertEqual(self.section.count('class="montage-quick-item"'), 6)
        self.assertIn('id="btn-montage-open-advanced"', self.section)
        # Quick panel is a sibling before Advanced, not inside it.
        self.assertLess(self.section.index('id="montage-quick-panel"'),
                        self.section.index('id="montage-advanced-wrap"'))
        self.assertNotIn('id="montage-quick-panel"',
                         advanced_wrap(self.html))

    def test_quick_panel_css_stretches_and_is_responsive(self):
        self.assertIn("align-items: stretch;", self.css)
        self.assertRegex(self.css, r"\.montage-quick-panel\s*\{[^}]*flex:\s*1;",
                         )
        self.assertRegex(self.css, r"\.montage-quick-grid\s*\{[^}]*"
                                   r"grid-template-columns:\s*repeat\(2,")
        self.assertIn("#view-automontage .btn-outline", self.css)
        self.assertIn("body.light-theme .montage-quick-item", self.css)

    def test_toggle_swaps_quick_panel_and_advanced(self):
        self.assertIn("const quickPanel = document.getElementById('montage-quick-panel');",
                      self.js)
        self.assertIn("quickPanel.style.display = open ? 'none' : 'flex';",
                      self.js)
        self.assertIn("btnOpenAdv.addEventListener('click', () => setMontageAdvancedOpen(true))",
                      self.js)
        self.assertIn("advArrow.textContent = open ? '▾' : '▸';", self.js)
        self.assertIn("advancedOpen: false,", self.js)

    def test_advanced_controls_still_complete(self):
        inside = advanced_wrap(self.html)
        ids = re.findall(r'id="([^"]+)"', inside)
        controls = re.findall(r"<(?:button|input|select|textarea)\b", inside)
        # 56 ids including the wrap itself; 47 interactive controls. The
        # Open Draft Folder button stays hidden until a draft exists.
        self.assertEqual(len(ids), 56)
        self.assertEqual(len(set(ids)), 56)
        self.assertEqual(len(controls), 47)
        for marker in ("card-montage-director", "tgl-montage-cut-fillers",
                       "tgl-montage-caption-enable", "btn-montage-start-batch",
                       "btn-montage-pick-folder", "card-script-capcut-director",
                       "btn-sd-generate-draft", "btn-sd-open-draft"):
            self.assertIn(marker, inside)


if __name__ == "__main__":
    unittest.main()
