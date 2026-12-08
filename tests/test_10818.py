#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pizza Converter 1.0.8.18 regression tests (Ken orders 08/12/2026).

The AI Video Review embedded script used RENDER_SPEED without defining it,
so review rendering died with NameError after the script/metadata files had
already been written.  The old 1.0.8.15 test only counted definitions and
uses across the whole Rust file; it never checked that a definition and its
uses lived in the same embedded Python script.

This suite therefore audits every embedded Python script in src-tauri/src:
compile + scope-aware undefined-name analysis, AI_CFG definition/payload
keys, and Balanced/Fast encoder wiring (including Smart Cut/montage).
"""
import ast
import builtins
import os
import re
import sys
import unittest
from types import SimpleNamespace

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
RS = os.path.join(PROJECT_ROOT, "src-tauri", "src")
for _p in (TESTS_DIR, PROJECT_ROOT, RS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

BUILTINS = set(dir(builtins)) | {
    "__name__", "__file__", "__builtins__", "__doc__", "__package__",
}


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


class _Scope:
    def __init__(self, kind, node, parent=None):
        self.kind = kind
        self.node = node
        self.parent = parent
        self.bindings = set()
        self.globals_declared = set()
        self.nonlocals_declared = set()
        self.star_import = False


def _target_names(node):
    if isinstance(node, ast.Name):
        yield node.id
    elif isinstance(node, (ast.Tuple, ast.List)):
        for elt in node.elts:
            yield from _target_names(elt)
    elif isinstance(node, ast.Starred):
        yield from _target_names(node.value)


def _collect_bindings(node, scope):
    """Collect names bound directly in scope (not in nested scopes)."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scope.bindings.add(child.name)
            for part in child.decorator_list:
                _collect_bindings(part, scope)
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                parts = list(child.args.defaults)
                parts += [d for d in child.args.kw_defaults if d]
            else:
                parts = list(child.bases) + [k.value for k in child.keywords]
            for part in parts:
                _collect_bindings(part, scope)
            continue
        if isinstance(child, ast.Lambda):
            for part in list(child.args.defaults) + [d for d in child.args.kw_defaults if d]:
                _collect_bindings(part, scope)
            continue
        if isinstance(child, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            # Walrus targets inside comprehensions bind in the containing scope.
            for sub in ast.walk(child):
                if isinstance(sub, ast.NamedExpr):
                    scope.bindings.update(_target_names(sub.target))
            continue
        if isinstance(child, ast.Import):
            for alias in child.names:
                scope.bindings.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(child, ast.ImportFrom):
            for alias in child.names:
                if alias.name == "*":
                    scope.star_import = True
                else:
                    scope.bindings.add(alias.asname or alias.name)
        elif isinstance(child, ast.Name) and isinstance(child.ctx, (ast.Store, ast.Del)):
            scope.bindings.add(child.id)
        elif isinstance(child, ast.ExceptHandler) and child.name:
            scope.bindings.add(child.name)
        elif isinstance(child, ast.Global):
            scope.globals_declared.update(child.names)
        elif isinstance(child, ast.Nonlocal):
            scope.nonlocals_declared.update(child.names)
        _collect_bindings(child, scope)


def _make_scope(kind, node, parent):
    scope = _Scope(kind, node, parent)
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        args = node.args
        for arg in list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs):
            scope.bindings.add(arg.arg)
        if args.vararg:
            scope.bindings.add(args.vararg.arg)
        if args.kwarg:
            scope.bindings.add(args.kwarg.arg)
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        for gen in node.generators:
            scope.bindings.update(_target_names(gen.target))
    _collect_bindings(node, scope)
    return scope


class _UndefinedFinder(ast.NodeVisitor):
    def __init__(self, tree):
        self.module = _make_scope("module", tree, None)
        self.scope = self.module
        self.undefined = {}

    def _resolves(self, name):
        if name in BUILTINS:
            return True
        scope = self.scope
        if name in scope.globals_declared:
            return name in self.module.bindings or self.module.star_import
        skip_current = name in scope.nonlocals_declared
        first = True
        while scope is not None:
            if not (first and skip_current):
                if name in scope.bindings or scope.star_import:
                    return True
            parent = scope.parent
            # Methods/comprehensions do not close over class scope.
            if parent is not None and parent.kind == "class" and scope.kind in (
                    "function", "lambda", "comprehension"):
                scope = parent.parent
            else:
                scope = parent
            first = False
        return False

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load) and not self._resolves(node.id):
            self.undefined.setdefault(node.id, []).append(node.lineno)

    def _visit_scoped(self, node, kind):
        old = self.scope
        self.scope = _make_scope(kind, node, old)
        self.generic_visit(node)
        self.scope = old

    def visit_FunctionDef(self, node):
        self._visit_scoped(node, "function")

    def visit_AsyncFunctionDef(self, node):
        self._visit_scoped(node, "function")

    def visit_Lambda(self, node):
        self._visit_scoped(node, "lambda")

    def visit_ClassDef(self, node):
        self._visit_scoped(node, "class")

    def visit_ListComp(self, node):
        self._visit_scoped(node, "comprehension")

    visit_SetComp = visit_ListComp
    visit_DictComp = visit_ListComp
    visit_GeneratorExp = visit_ListComp


def _rust_label(text, start):
    fns = list(re.finditer(r"(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z0-9_]+)\s*\(",
                           text[:start]))
    return fns[-1].group(1) if fns else "?"


def extract_embedded_scripts():
    """Return [(location, rust_fn, python_code)] for embedded Python.

    Covers Rust raw-string scripts in every src-tauri/src/*.rs file plus
    include_str!("*.py") workers (de-duplicated by resolved .py path).
    """
    scripts = []
    seen_py = set()
    for name in sorted(os.listdir(RS)):
        if not name.endswith(".rs"):
            continue
        path = os.path.join(RS, name)
        text = read(path)
        for m in re.finditer(r'r(#+)"(.*?)"\1', text, re.S):
            code = m.group(2)
            if len(code) < 100:
                continue
            if not re.search(r"(^|\n)\s*(import|from)\s+[A-Za-z_]", code):
                continue
            if "sys.argv" not in code and "AI_CFG" not in code and "print(" not in code:
                continue
            line = text.count("\n", 0, m.start()) + 1
            scripts.append((f"{name}:{line}", _rust_label(text, m.start()), code))
        for m in re.finditer(r'include_str!\("([^"]+\.py)"\)', text):
            py_path = os.path.join(RS, m.group(1))
            if py_path in seen_py or not os.path.exists(py_path):
                continue
            seen_py.add(py_path)
            line = text.count("\n", 0, m.start()) + 1
            scripts.append((f"{name}:{line} -> {m.group(1)}",
                            _rust_label(text, m.start()), read(py_path)))
    return scripts


def analyze_script(code):
    tree = ast.parse(code)
    finder = _UndefinedFinder(tree)
    finder.visit(tree)
    ai_keys = set()
    render_defs = []
    render_uses = []
    ai_uses = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if (isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "AI_CFG"
                    and node.func.attr == "get"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)):
                ai_keys.add(node.args[0].value)
        if (isinstance(node, ast.Subscript)
                and isinstance(node.value, ast.Name)
                and node.value.id == "AI_CFG"
                and isinstance(node.slice, ast.Constant)
                and isinstance(node.slice.value, str)):
            ai_keys.add(node.slice.value)
        if isinstance(node, ast.Name):
            if node.id == "AI_CFG" and isinstance(node.ctx, ast.Load):
                ai_uses.append(node.lineno)
            if node.id == "RENDER_SPEED":
                if isinstance(node.ctx, ast.Load):
                    render_uses.append(node.lineno)
                elif isinstance(node.ctx, ast.Store):
                    render_defs.append(node.lineno)
    return {
        "undefined": {k: sorted(set(v)) for k, v in sorted(finder.undefined.items())},
        "module_bindings": finder.module.bindings,
        "ai_keys": ai_keys,
        "ai_uses": sorted(set(ai_uses)),
        "render_defs": sorted(set(render_defs)),
        "render_uses": sorted(set(render_uses)),
    }


class TestEmbeddedScriptUndefinedNames(unittest.TestCase):
    def test_every_embedded_script_compiles_with_no_undefined_names(self):
        scripts = extract_embedded_scripts()
        self.assertGreaterEqual(len(scripts), 30,
                                "embedded-script extraction regressed")
        failures = []
        for loc, fn, code in scripts:
            try:
                result = analyze_script(code)
            except SyntaxError as e:
                failures.append(f"{loc} fn={fn}: SyntaxError {e.msg} line {e.lineno}")
                continue
            if result["undefined"]:
                failures.append(f"{loc} fn={fn}: undefined {result['undefined']}")
        self.assertEqual(failures, [])

    def test_render_speed_defined_in_every_script_that_uses_it(self):
        failures = []
        referencing = 0
        for loc, fn, code in extract_embedded_scripts():
            result = analyze_script(code)
            if result["render_uses"]:
                referencing += 1
                if not result["render_defs"]:
                    failures.append(
                        f"{loc} fn={fn}: RENDER_SPEED used at script lines "
                        f"{result['render_uses']} with no definition")
        self.assertGreaterEqual(referencing, 4)
        self.assertEqual(failures, [])

    def test_ai_cfg_defined_and_keys_exist_in_worker_payload(self):
        cloud = read(os.path.join(RS, "cloud_ai.rs"))
        start = cloud.index("pub fn build_worker_ai_payload")
        end = cloud.index("/// Full UI state", start)
        payload_keys = set(re.findall(r'"([a-z_]+)":', cloud[start:end]))
        self.assertIn("render_speed", payload_keys)
        self.assertIn("cloud_only_dubbing", payload_keys)
        failures = []
        for loc, fn, code in extract_embedded_scripts():
            result = analyze_script(code)
            if result["ai_uses"] and "AI_CFG" not in result["module_bindings"]:
                failures.append(f"{loc} fn={fn}: AI_CFG used but never defined")
            missing = result["ai_keys"] - payload_keys
            if missing:
                failures.append(
                    f"{loc} fn={fn}: AI_CFG keys missing from payload: {sorted(missing)}")
        self.assertEqual(failures, [])


class TestRenderSpeedEncoderWiring(unittest.TestCase):
    def _encoder_lines(self):
        for name in ("ai_studio.rs", "ai_studio_worker.py", "montage_worker.py"):
            for lineno, line in enumerate(read(os.path.join(RS, name)).splitlines(), 1):
                yield name, lineno, line

    def test_amf_quality_follows_render_speed_everywhere(self):
        failures = []
        for name, lineno, line in self._encoder_lines():
            if '"h264_amf"' in line and '"-quality"' in line:
                if 'RENDER_SPEED == "fast"' not in line and "if fast else" not in line:
                    failures.append(f"{name}:{lineno}: AMF quality ignores render speed")
        self.assertEqual(failures, [])

    def test_nvenc_preset_follows_render_speed_everywhere(self):
        failures = []
        for name in ("ai_studio.rs", "ai_studio_worker.py", "montage_worker.py"):
            lines = read(os.path.join(RS, name)).splitlines()
            for idx, line in enumerate(lines):
                lineno = idx + 1
                if '"h264_nvenc"' not in line or '"-preset"' not in line:
                    continue
                context = "\n".join(lines[max(0, idx - 5):idx + 1])
                if "overlay_cuda" in context:
                    continue  # CUDA-overlay capability probe; fast path only
                if 'RENDER_SPEED == "fast"' not in line and "if fast else" not in line:
                    failures.append(f"{name}:{lineno}: NVENC preset ignores render speed")
        self.assertEqual(failures, [])

    def test_montage_job_and_worker_carry_render_speed(self):
        rs = read(os.path.join(RS, "ai_studio.rs"))
        self.assertTrue('"render_speed": cfg.render_speed' in rs,
                        "montage job payload must carry render_speed as fallback")
        worker = read(os.path.join(RS, "montage_worker.py"))
        self.assertIn("def detect_best_h264_encoder(ffmpeg_bin, render_speed=",
                      worker)
        self.assertIn("detect_best_h264_encoder(ffmpeg_bin, render_speed)",
                      worker)
        # The speed must be resolved before encoder probing in main().
        main = worker[worker.index("def main():"):]
        self.assertLess(main.index("render_speed"),
                        main.index("detect_best_h264_encoder(ffmpeg_bin, render_speed)"))

    def test_montage_encoder_flags_balanced_vs_fast(self):
        import montage_worker

        def fake_factory(wanted):
            def fake_run(cmd, *args, **kwargs):
                ok = wanted in cmd
                return SimpleNamespace(returncode=0 if ok else 1,
                                       stdout=b"", stderr=b"")
            return fake_run

        original_run = montage_worker.subprocess.run
        try:
            cases = [
                ("balanced", "h264_nvenc", ["-preset", "p4"]),
                ("fast", "h264_nvenc", ["-preset", "p1", "-bf", "0"]),
                ("balanced", "h264_amf", ["-quality", "balanced"]),
                ("fast", "h264_amf", ["-quality", "speed"]),
                ("garbage", "h264_nvenc", ["-preset", "p4"]),
            ]
            for speed, wanted, expected in cases:
                montage_worker._BEST_ENCODER_CACHE = {}
                montage_worker.subprocess.run = fake_factory(wanted)
                name, flags = montage_worker.detect_best_h264_encoder(
                    "ffmpeg", speed)
                self.assertEqual(name, wanted, f"{speed}/{wanted}")
                for token in expected:
                    self.assertIn(token, flags, f"{speed}/{wanted}: {flags}")
        finally:
            montage_worker.subprocess.run = original_run
            montage_worker._BEST_ENCODER_CACHE = {}


if __name__ == "__main__":
    unittest.main()
