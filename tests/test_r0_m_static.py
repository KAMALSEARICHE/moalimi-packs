# -*- coding: utf-8 -*-
"""R0 / class M (mock, static): nothing is started, nothing touches the network.

Everything here is compared with golden files recorded from the BASELINE version."""

import ast
import contextlib
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

import r0_support as S

MAIN = S.PROJECT_ROOT / "main.py"
NET_NAMES = ("discover_api", "check_api_connection", "UniversalTTS", "urlopen", "requests")
PURE_NAMES = ("operation_score", "field_label", "initial_field_value", "convert_discovered_value")


def _main_tree():
    return ast.parse(MAIN.read_text(encoding="utf-8"))


def _class_methods(tree):
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "MoalimiStudio")
    return cls, {m.name: m for m in cls.body if isinstance(m, ast.FunctionDef)}


def _function_chain(node, parents):
    names = []
    while node in parents:
        node = parents[node]
        if isinstance(node, ast.FunctionDef):
            names.append(node.name)
    return ".".join(reversed(names))


class GoldenFilesAreFrozen(unittest.TestCase):
    def test_every_golden_file_matches_its_frozen_hash(self):
        frozen = S.load_golden("frozen")
        self.assertEqual(S.golden_hashes(), frozen["golden_file_sha256"],
                         "a golden file was added, removed or edited after freezing")

    def test_legacy_phase4_test_file_is_untouched(self):
        self.assertTrue(S.LEGACY_TEST.exists())
        info = {"bytes": S.LEGACY_TEST.stat().st_size, "sha256": S.normalized_sha256(S.LEGACY_TEST)}
        S.check_golden(self, "legacy_test_file", info)


class BaselineIdentity(unittest.TestCase):
    def test_main_py_matches_the_frozen_baseline(self):
        frozen = S.load_golden("frozen")
        self.assertEqual(S.normalized_sha256(MAIN), frozen["baseline_main_py_normalized_sha256"],
                         "main.py differs from the version the goldens were recorded from")

    def test_class_method_inventory(self):
        _, methods = _class_methods(_main_tree())
        S.check_golden(self, "class_methods", sorted(methods))
        self.assertEqual(len(methods), 39)

    def test_ast_fingerprint_of_every_function_and_nested_function(self):
        S.check_golden(self, "ast_fingerprints", S.ast_fingerprints(MAIN.read_text(encoding="utf-8")))

    def test_protected_files_are_byte_identical_to_baseline(self):
        actual = {rel: S.normalized_sha256(S.PROJECT_ROOT / rel)
                  for rel in S.PROTECTED_FILES if (S.PROJECT_ROOT / rel).exists()}
        S.check_golden(self, "protected_files", actual)

    def test_every_python_source_compiles(self):
        bad = []
        for p in list(S.PROJECT_ROOT.glob("*.py")) + list((S.PROJECT_ROOT / "engine").glob("*.py")) \
                + list((S.PROJECT_ROOT / "services").glob("*.py")):
            if "backup" in p.name:
                continue
            try:
                compile(p.read_text(encoding="utf-8-sig"), str(p), "exec")
            except SyntaxError as exc:
                bad.append((p.name, str(exc)))
        self.assertEqual(bad, [])


class PathContract(unittest.TestCase):
    """The six Path(__file__) expressions of main.py and the cwd-relative curriculum path."""

    def test_file_expression_sites_match_golden(self):
        sites = S.file_expression_sites(MAIN, S.PROJECT_ROOT)
        S.check_golden(self, "paths_manifest", {
            "file_sites": sites, "cwd_relative_literals": S.cwd_relative_literals(MAIN)})
        self.assertEqual(len(sites), 6)

    def test_file_expressions_do_not_depend_on_the_working_directory(self):
        reference = S.file_expression_sites(MAIN, S.PROJECT_ROOT)
        previous = os.getcwd()
        with tempfile.TemporaryDirectory() as other:
            os.chdir(other)
            try:
                again = S.file_expression_sites(MAIN, S.PROJECT_ROOT)
                relative_main = Path(os.path.relpath(MAIN, other))
                third = S.file_expression_sites(relative_main, S.PROJECT_ROOT)
            finally:
                # must happen before the folder is removed (Windows refuses to delete the cwd)
                os.chdir(previous)
        self.assertEqual(reference, again)
        self.assertEqual(reference, third)

    def test_every_site_resolves_inside_the_project(self):
        for site in S.file_expression_sites(MAIN, S.PROJECT_ROOT):
            self.assertFalse(site["value_relative_to_root"].startswith("<outside"), site)


class NetworkEntryPoints(unittest.TestCase):
    """Where main.py can reach the network, and what triggers it (frozen behaviour)."""

    def _entries(self):
        tree = _main_tree()
        parents = {c: p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}
        out = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id in NET_NAMES and isinstance(node.ctx, ast.Load):
                out.append({"name": node.id, "enclosing_functions": _function_chain(node, parents)})
        return sorted(out, key=lambda d: (d["name"], d["enclosing_functions"]))

    def test_network_entry_points_match_golden(self):
        entries = self._entries()
        S.check_golden(self, "network_entry_points", entries)
        self.assertEqual([e["name"] for e in entries],
                         ["UniversalTTS", "check_api_connection", "discover_api"])

    def test_review_window_auto_starts_the_safe_check_exactly_once(self):
        source = MAIN.read_text(encoding="utf-8")
        self.assertEqual(source.count("window.after(300, start_safe_connection_check)"), 1)
        self.assertEqual(source.count("self.after(150, review_action_button.invoke)"), 1)

    def test_check_api_connection_and_universaltts_are_in_different_functions(self):
        by_name = {e["name"]: e["enclosing_functions"] for e in self._entries()}
        self.assertIn("safe_worker", by_name["check_api_connection"])
        self.assertIn("test_reviewed_connection", by_name["UniversalTTS"])
        self.assertNotEqual(by_name["check_api_connection"].split(" < ")[0], by_name["UniversalTTS"])


def _extract_pure_functions(tree):
    """Original source of the four pure helpers nested in review_discovered_api."""
    source = MAIN.read_text(encoding="utf-8")
    funcs = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in PURE_NAMES:
            import textwrap
            segment = textwrap.dedent(ast.get_source_segment(source, node))
            ns = {}
            exec(compile(segment, f"<{node.name}>", "exec"), ns)
            funcs[node.name] = ns[node.name]
    return funcs


OPERATIONS = [
    {"method": "POST", "path": "/v1/text-to-speech/{voice_id}", "operation_id": "tts",
     "summary": "Create speech", "tags": ["text-to-speech"], "request_fields": ["text", "model_id"],
     "responses": [{"fields": []}]},
    {"method": "POST", "path": "/v1/speech-to-text", "operation_id": "stt", "summary": "Transcribe",
     "tags": ["speech-to-text"], "request_fields": ["file"], "responses": [{"fields": ["text"]}]},
    {"method": "GET", "path": "/v1/voices", "operation_id": "voices", "summary": "List voices",
     "tags": ["voices"], "request_fields": [], "responses": [{"fields": ["voices"]}]},
    {"method": "DELETE", "path": "/v1/voices/{id}", "operation_id": "del", "summary": "Delete",
     "tags": [], "request_fields": [], "responses": []},
    {"method": "post", "path": "/synthesize", "operation_id": "", "summary": "Synthesize audio",
     "description": "Generate audio from text", "tags": ["audio"], "request_fields": ["text", "voice"],
     "responses": [{"fields": ["audio_url"]}]},
    {},
]
FIELD_ITEMS = [
    ("text", {"type": "string", "required": True}, "body"),
    ("speed", {"required": False}, "query"),
    ("voice", {}, "path"),
]
DEFAULT_ITEMS = [{"default": 1.0}, {"example": "abc"}, {"default": 0}, {"default": None, "example": None}, {}]
CONVERT_CASES = [
    ("12", {"type": "integer"}), ("3.5", {"type": "number"}), ("yes", {"type": "boolean"}),
    ("0", {"type": "bool"}), ("maybe", {"type": "boolean"}), ('{"a": [1, 2]}', {"type": "object"}),
    ("[1, 2", {"type": "array"}), ("hello", {"type": "string"}), ("x", {}), ("abc", {"type": "integer"}),
]


def _compute_pure_results(funcs):
    out = {"operation_score": [], "field_label": [], "initial_field_value": [], "convert_discovered_value": []}
    for item in OPERATIONS:
        try:
            out["operation_score"].append({"input": item, "result": funcs["operation_score"](item)})
        except Exception as exc:
            out["operation_score"].append({"input": item, "raises": type(exc).__name__})
    for name, item, loc in FIELD_ITEMS:
        out["field_label"].append({"input": [name, item, loc], "result": funcs["field_label"](name, item, loc)})
    for item in DEFAULT_ITEMS:
        out["initial_field_value"].append({"input": item, "result": funcs["initial_field_value"](item)})
    for raw, info in CONVERT_CASES:
        try:
            out["convert_discovered_value"].append(
                {"input": [raw, info], "result": funcs["convert_discovered_value"](raw, info)})
        except Exception as exc:
            out["convert_discovered_value"].append({"input": [raw, info], "raises": type(exc).__name__})
    return out


class PureFunctionsGolden(unittest.TestCase):
    """Input/output pairs of the helpers that will later move to services/api_review.py."""

    def test_original_nested_helpers_match_golden(self):
        funcs = _extract_pure_functions(_main_tree())
        self.assertEqual(sorted(funcs), sorted(PURE_NAMES))
        S.check_golden(self, "pure_functions", _compute_pure_results(funcs))


if __name__ == "__main__":
    unittest.main()
