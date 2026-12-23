# -*- coding: utf-8 -*-
"""R0 / engines and previous suites: regression protection (all offline).

(The `z` only makes this module run last.)"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import r0_support as S

# Exactly the stand-in used when tests/phase4_gui_test.py was run for the Phase 4 report.
LEGACY_STUB = r'''
import os, sys, types
m = types.ModuleType("secure_storage")
def _load(p):
    keys = os.environ.get("GUI_TEST_KEYS", "").split(",")
    return "DUMMY-GUI-TEST-KEY-12345" if p in keys else None
m.load_secret = _load
m.save_secret = lambda *a, **k: None
m.delete_secret = lambda *a, **k: False
sys.modules["secure_storage"] = m
sys.modules["engine.secure_storage"] = m
'''

_guard = None


def setUpModule():
    global _guard
    _guard = S.RealProjectGuard()


def tearDownModule():
    _guard.assert_untouched()


class PreviousSuitesStillPass(unittest.TestCase):
    def _disposable(self):
        tmp = Path(tempfile.mkdtemp(prefix="r0_reg_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = tmp / "Moalimi_Studio"
        shutil.copytree(S.PROJECT_ROOT, root, ignore=S._copy_ignore(S.PROJECT_ROOT))
        return tmp, root

    def _guarded_env(self, tmp, extra_source=""):
        site = tmp / "site"
        site.mkdir()
        (site / "sitecustomize.py").write_text(S.NET_GUARD_SOURCE + extra_source, encoding="utf-8")
        env = dict(os.environ)
        env.update({"PYTHONPATH": str(site), "GR_NET_BLOCK_LOG": str(tmp / "net.log"),
                    "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"})
        env["GUI_TEST_KEYS"] = "elevenlabs_io,ondoku,chatgpt"
        return env

    def _attempts(self, tmp):
        log = tmp / "net.log"
        return len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0

    def test_generic_runner_suite_51_tests_pass_unchanged(self):
        tmp, root = self._disposable()
        self.assertTrue((root / "engine" / "test_generic_runner.py").exists(),
                        "engine/test_generic_runner.py (Phase 2-3) is required")
        code, output = S.run_child([sys.executable, "-B", "-m", "unittest", "test_generic_runner"],
                                   cwd=root / "engine", env=self._guarded_env(tmp), timeout=300)
        self.assertEqual(code, 0, output[-2000:])
        self.assertIn("Ran 51 tests", output)
        self.assertEqual(self._attempts(tmp), 0)

    @unittest.skipUnless(S.display_available(), S.GUI_SKIP_REASON)
    def test_legacy_phase4_gui_test_still_runs_exactly_as_before(self):
        before = S.LEGACY_TEST.read_bytes()
        tmp, root = self._disposable()
        out = tmp / "legacy_result.json"
        code, output = S.run_child(
            [sys.executable, "-B", str(S.LEGACY_TEST), str(root), "patched", str(out)],
            cwd=S.PROJECT_ROOT, env=self._guarded_env(tmp, LEGACY_STUB), timeout=600)
        self.assertEqual(code, 0, output[-2000:])
        self.assertIn("TOTAL: 39 FAILED: 0", output)
        result = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(len(result["checks"]), 39)
        self.assertEqual(self._attempts(tmp), 0)
        self.assertEqual(S.LEGACY_TEST.read_bytes(), before)


class SuiteInventory(unittest.TestCase):
    def test_the_set_of_r0_tests_matches_the_frozen_list(self):
        """Prevents tests from silently disappearing or being renamed."""
        loader = unittest.TestLoader()
        suite = loader.discover(str(S.TESTS_DIR), pattern="test_r0_*.py", top_level_dir=str(S.TESTS_DIR))
        self.assertEqual(loader.errors, [])

        def ids(node):
            for item in node:
                if isinstance(item, unittest.TestSuite):
                    yield from ids(item)
                else:
                    yield item.id()
        S.check_golden(self, "r0_test_inventory", sorted(ids(suite)))


if __name__ == "__main__":
    unittest.main()
