#!/usr/bin/env python3
"""
Pizza Converter — Radial Studio Voice tests (01/12/2026, Ken order:
"Sua tooltip + hien ten giong").

Covers the 1.0.8.5 Studio Voice fix on the dub voice wheel:
- `activeVoiceDisplayName()` resolves the Voice Studio active voice id
  (cfg.vs_active_voice) to a short display name via the shared Edge Neural
  catalog (voices_catalog.js) or the user's cloned voices; empty/unset
  means Auto; an unknown id is shown as-is;
- `shortVoiceName()` strips the " · style" suffix from catalog names
  ("Andrew · Cinematic Multilingual" -> "Andrew");
- wiring: the dub_vc_active slice label + tooltip + Step 2/3 center header
  all use the active voice name, the tooltip no longer says "Select voice
  or cloned timbre" for Studio Voice, index.html loads voices_catalog.js
  before radial.js, and all three get_config -> aiCfg mappings carry
  vs_active_voice.

The two JS helpers are extracted from the shipped src/radial.js and run
under node with stubs (no DOM, no Tauri) — the tests execute the real
shipped code, not a copy.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
SRC = os.path.join(PROJECT_ROOT, "src")
RADIAL_JS = os.path.join(SRC, "radial.js")
INDEX_HTML = os.path.join(SRC, "index.html")
CATALOG_JS = os.path.join(SRC, "voices_catalog.js")

NODE = shutil.which("node")

CATALOG_SAMPLE = [
    {"id": "en_andrew", "name": "Andrew \u00b7 Cinematic Multilingual"},
    {"id": "vi_nam_minh", "name": "Nam Minh \u00b7 Standard Neural (Classic)"},
    {"id": "en_brian", "name": "Brian"},
]


def _extract_function(source, name):
    """Extract a top-level `function <name>(...) { ... }` by brace matching."""
    m = re.search(r"function %s\([^)]*\) \{" % re.escape(name), source)
    assert m, "function %s not found in radial.js" % name
    i = m.start()
    depth = 0
    j = m.end() - 1  # at the opening brace
    while j < len(source):
        ch = source[j]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[i:j + 1]
        j += 1
    raise AssertionError("unbalanced braces in function %s" % name)


def _run_js_helpers(cases):
    """Run the extracted helpers under node; `cases` is a list of dicts
    {voice, clones, catalog} plus shortVoiceName probes; returns the
    parsed JSON output list."""
    with open(RADIAL_JS, encoding="utf-8") as f:
        source = f.read()
    helpers = _extract_function(source, "shortVoiceName")
    helpers += "\n" + _extract_function(source, "activeVoiceDisplayName")
    driver = (
        "let aiCfg = { vs_active_voice: '' };\n"
        "let userClonedVoices = [];\n"
        "var window = {};\n"
        + helpers
        + "\nconst cases = " + json.dumps(cases) + ";\n"
        + "const out = [];\n"
        + "for (const c of cases) {\n"
        + "  if (c.fn === 'short') { out.push({ got: shortVoiceName(c.arg) }); continue; }\n"
        + "  aiCfg.vs_active_voice = c.voice;\n"
        + "  userClonedVoices = c.clones || [];\n"
        + "  window.GLOBAL_VOICE_CATALOG = ('catalog' in c) ? c.catalog : " + json.dumps(CATALOG_SAMPLE) + ";\n"
        + "  out.push({ got: activeVoiceDisplayName() });\n"
        + "}\n"
        + "console.log(JSON.stringify(out));\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(driver)
        tmp = f.name
    try:
        proc = subprocess.run(
            [NODE, tmp], capture_output=True, text=True, timeout=30
        )
    finally:
        os.unlink(tmp)
    assert proc.returncode == 0, "node harness failed: %s" % proc.stderr
    return json.loads(proc.stdout)


@unittest.skipIf(not NODE, "node not available")
class TestRadialStudioVoice(unittest.TestCase):
    def test_active_voice_display_name(self):
        cases = [
            {"voice": "en_andrew", "expect": "Andrew"},
            {"voice": "vi_nam_minh", "expect": "Nam Minh"},
            {"voice": "en_brian", "expect": "Brian"},
            {"voice": "", "expect": "Auto"},
            {"voice": "active", "expect": "Auto"},
            {"voice": "vs_active", "expect": "Auto"},
            {"voice": "xx_nope", "expect": "xx_nope"},
            {"voice": "en_andrew", "catalog": None, "expect": "en_andrew"},
            {"voice": "clone_abc", "clones": [{"id": "clone_abc", "name": "My Clone"}], "expect": "My Clone"},
        ]
        got = _run_js_helpers(cases)
        self.assertEqual(len(got), len(cases))
        for case, row in zip(cases, got):
            self.assertEqual(row["got"], case["expect"],
                             "voice %r" % case["voice"])

    def test_short_voice_name(self):
        cases = [
            {"fn": "short", "arg": "Andrew \u00b7 Cinematic Multilingual", "expect": "Andrew"},
            {"fn": "short", "arg": "Nam Minh", "expect": "Nam Minh"},
            {"fn": "short", "arg": "", "expect": ""},
        ]
        got = _run_js_helpers(cases)
        for case, row in zip(cases, got):
            self.assertEqual(row["got"], case["expect"])

    def test_wiring_label_tooltip_header(self):
        with open(RADIAL_JS, encoding="utf-8") as f:
            src = f.read()
        # Slice label shows the active voice name.
        self.assertEqual(
            src.count("if (id === 'dub_vc_active') return"),
            1)
        self.assertIn(
            "return '\u26a1 Studio Voice \u00b7 ' + activeVoiceDisplayName();",
            src)
        # Tooltip: Studio Voice has its own text (no "select a voice" promise).
        m = re.search(
            r"if \(!tipDesc && fmt\.id === 'dub_vc_active'\) \{\n\s+tipDesc = `([^`]+)`;",
            src)
        self.assertIsNotNone(m, "dub_vc_active tooltip branch missing")
        self.assertIn("Uses your Voice Studio active voice", m.group(1))
        self.assertNotIn("Select voice or cloned timbre", m.group(1))
        # The generic branch still covers the other dub_vc_* slices.
        self.assertIn("Select voice or cloned timbre for video dubbing", src)
        # Step 2/3 center header shows which voice Studio Voice will use.
        self.assertIn("Studio Voice: ${activeVoiceDisplayName()}", src)
        # Other slices are untouched.
        self.assertIn("if (id === 'dub_vc_auto') return 'Auto (F0)';", src)
        self.assertIn("if (id === 'dub_vc_namminh') return 'Nam Minh (VN)';", src)

    def test_wiring_config_and_catalog(self):
        with open(RADIAL_JS, encoding="utf-8") as f:
            src = f.read()
        # All three get_config -> aiCfg mappings carry vs_active_voice.
        self.assertEqual(
            src.count("vs_active_voice: cfg.vs_active_voice || '',"), 3)
        # Default aiCfg has the field so the helpers never read undefined.
        self.assertEqual(src.count("vs_active_voice: '',"), 1)
        # index.html loads the voice catalog before radial.js.
        with open(INDEX_HTML, encoding="utf-8") as f:
            html = f.read()
        cat_pos = html.find('<script src="voices_catalog.js"></script>')
        rad_pos = html.find('<script src="radial.js"></script>')
        self.assertGreater(cat_pos, -1, "voices_catalog.js not in index.html")
        self.assertGreater(rad_pos, cat_pos,
                           "voices_catalog.js must load before radial.js")
        # The catalog really contains the voices Ken can pick.
        with open(CATALOG_JS, encoding="utf-8") as f:
            cat = f.read()
        self.assertIn('"id": "en_andrew"', cat)
        self.assertIn('"id": "vi_nam_minh"', cat)

    @unittest.skipIf(not NODE, "node not available")
    def test_radial_js_syntax(self):
        proc = subprocess.run(
            [NODE, "--check", RADIAL_JS],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
