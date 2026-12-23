# -*- coding: utf-8 -*-
"""R0 / class L (local integration): Audio Generation page.

No audio is ever generated: command building is observed through a fake subprocess
(injected at the point of use, scoped), and the only real processes started are the
engines' own --dry-run runs, in a network-guarded child with a dummy key."""

import os
import re
import sys
import threading
import types
import unittest

import r0_support as S

ENGINE_PROVIDERS = ("nutq", "sonex", "elevenlabs_io")


def normalise(env, value):
    """Machine independent text/paths: temp root -> <ROOT>, interpreter -> <python>."""
    text = str(value)
    for root in {str(env.root), str(env.root.resolve())}:
        text = text.replace(root, "<ROOT>")
    text = text.replace(sys.executable, "<python>")
    return text.replace("\\", "/")


class FakeProcess:
    """Stands in for subprocess.Popen: records the call, never starts anything."""

    launches = []
    release = None                       # optional threading.Event to hold the process "running"
    lines = ["fake engine line 1\n", "fake engine line 2\n"]

    def __init__(self, command, **kwargs):
        FakeProcess.launches.append({"command": list(command), "cwd": kwargs.get("cwd")})
        self.stdout = self._stream()

    def _stream(self):
        if FakeProcess.release is not None:
            FakeProcess.release.wait(10)
        yield from FakeProcess.lines

    def wait(self):
        return 0


class _SubprocessProxy:
    """The `subprocess` name seen by _start_audio_generation: real module, fake Popen."""

    def __getattr__(self, name):
        if name == "Popen":
            return FakeProcess
        import subprocess
        return getattr(subprocess, name)


_guard = None


def setUpModule():
    global _guard
    _guard = S.RealProjectGuard()


def tearDownModule():
    _guard.assert_untouched()

@unittest.skipUnless(S.display_available(), S.GUI_SKIP_REASON)
class AudioGenerationPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = S.AppEnv().start()
        cls.app = cls.env.start_app()
        cls.App = type(cls.app)

    @classmethod
    def tearDownClass(cls):
        attempts = cls.env.network_attempts
        cls.env.stop()
        assert attempts == 0, f"{attempts} network attempt(s) during the Audio Generation tests"

    def setUp(self):
        self.env.reset_state()
        self.app.provider_manager.set_engine_config("elevenlabs_io", {"enabled": True, "type": "universal_api"})
        self.dialogs = S.DialogRecorder()
        self.enterContext(self.dialogs.active())
        FakeProcess.launches.clear()
        FakeProcess.release = None
        FakeProcess.lines = ["fake engine line 1\n", "fake engine line 2\n"]
        self.app._audio_task_running = False
        self.app.navigate("G\u00e9n\u00e9ration audio")
        S.pump(self.app, 0.15)

    # -- helpers
    def label_of(self, options, wanted):
        return next(label for label, value in options.items() if value == wanted)

    def select(self, pid, level=None, subject=None, voice=None):
        app = self.app
        if level:
            label = self.label_of(app._audio_level_options, level)
            app._audio_level_menu.set(label)
            app._on_audio_level_changed(label)
        if subject:
            label = self.label_of(app._audio_subject_options, subject)
            app._audio_subject_menu.set(label)
            app._on_audio_subject_changed(label)
        label = self.label_of(app._audio_provider_options, pid)
        app._audio_provider_menu.set(label)
        app._on_audio_provider_changed(label)
        if voice:
            app._audio_voice_menu.set(self.label_of(app._audio_voice_options, voice))

    def usable_voice(self, pid):
        manager = self.app.provider_manager
        default = manager.get_default_voice(pid)
        if default and default.get("enabled", True):
            return default["voice_id"]
        return next(v["voice_id"] for v in manager.list_voices(pid) if v.get("enabled", True))

    def levels_and_subjects(self):
        pairs = []
        for level_label, level in self.app._audio_level_options.items():
            for subject in self.app.curriculum_service.get_subjects(level):
                pairs.append((level, subject["subject_id"]))
        return pairs

    def config_view(self, pid, level, subject, explicit_voice=False):
        self.select(pid, level, subject, voice=self.usable_voice(pid) if explicit_voice else None)
        try:
            cfg = self.app._get_audio_generation_config()
        except Exception as exc:
            return {"error": normalise(self.env, exc)}
        return {k: (normalise(self.env, v) if not isinstance(v, (list, int, bool)) else
                    [normalise(self.env, x) for x in v] if isinstance(v, list) else v)
                for k, v in sorted(cfg.items())}

    def run_task(self, dry_run, timeout=150):
        with S.inject(self.App._start_audio_generation, subprocess=_SubprocessProxy()) as _:
            self.app._start_audio_generation(dry_run=dry_run)
            S.pump(self.app, timeout, lambda: not self.app._audio_task_running)

    # ---------------------------------------------------------------- selection / labels
    def test_provider_menu_orders_ready_engines_first_and_tags_the_others(self):
        labels = [normalise(self.env, l) for l in self.app._audio_provider_options]
        S.check_golden(self, "audio_provider_menu", labels)
        ready = [l for l in labels if "Sans moteur" not in l]
        self.assertEqual(labels[:len(ready)], ready)
        self.assertTrue(all("Sans moteur" in l for l in labels[len(ready):]))

    def test_default_selection_is_sonex_when_its_engine_is_ready(self):
        self.assertIn("sonex", self.app._audio_provider_menu.get())
        self.assertNotIn("Sans moteur", self.app._audio_provider_menu.get())

    def test_voice_menu_lists_only_enabled_voices_and_picks_the_default(self):
        provider = self.app.provider_manager
        pid = "elevenlabs_io"
        voice_id = provider.list_voices(pid)[0]["voice_id"]
        provider.update_voice(pid, voice_id, enabled=False) if hasattr(provider, "update_voice") else None
        self.select("elevenlabs_io")
        enabled = [v for v in provider.list_voices(pid) if v.get("enabled", True)]
        self.assertEqual(sorted(self.app._audio_voice_options.values()), sorted(v["voice_id"] for v in enabled))
        self.select("nutq")
        default = provider.get_default_voice("nutq")
        if default and default.get("enabled", True):
            self.assertIn(default["voice_id"], self.app._audio_voice_menu.get())

    def test_engine_problem_messages_match_golden(self):
        problems = {pid: self.app._audio_engine_problem(pid) for pid in self.app.provider_manager.list_providers()}
        S.check_golden(self, "audio_engine_problems", problems)

    # ---------------------------------------------------------------- configuration matrix
    def test_config_matrix_for_every_engine_level_and_subject_matches_golden(self):
        matrix = {}
        for pid in ENGINE_PROVIDERS:
            for level, subject in self.levels_and_subjects():
                matrix[f"{pid}|{level}|{subject}|default_selection"] = self.config_view(pid, level, subject)
                matrix[f"{pid}|{level}|{subject}|explicit_voice"] = self.config_view(pid, level, subject, True)
        S.check_golden(self, "audio_config_matrix", matrix)
        for pid in ENGINE_PROVIDERS:
            for level, subject in self.levels_and_subjects():
                self.assertNotIn("error", matrix[f"{pid}|{level}|{subject}|explicit_voice"], pid)

    def test_config_errors_for_unready_providers(self):
        level, subject = self.levels_and_subjects()[0]
        messages = {pid: self.config_view(pid, level, subject) for pid in ("ondoku", "chatgpt")}
        S.check_golden(self, "audio_config_errors", messages)

    # ---------------------------------------------------------------- command building (no process)
    def test_command_matrix_without_launching_anything_matches_golden(self):
        self.dialogs.ask_answers = True
        out = {}
        for pid in ENGINE_PROVIDERS:
            for level, subject in self.levels_and_subjects():
                for dry in (True, False):
                    self.select(pid, level, subject, voice=self.usable_voice(pid))
                    FakeProcess.launches.clear()
                    self.run_task(dry)
                    out[f"{pid}|{level}|{subject}|{'dry' if dry else 'real'}"] = [
                        {"command": [normalise(self.env, c) for c in launch["command"]],
                         "cwd": normalise(self.env, launch["cwd"])} for launch in FakeProcess.launches]
        S.check_golden(self, "audio_command_matrix", out)
        for key, launches in out.items():
            self.assertEqual(len(launches), 1, key)
            self.assertEqual("--dry-run" in launches[0]["command"], key.endswith("|dry"), key)
            self.assertNotIn(S.DUMMY_KEY, " ".join(launches[0]["command"]))

    def test_real_generation_asks_confirmation_and_declining_starts_nothing(self):
        self.select("sonex")
        self.dialogs.ask_answers = False
        self.run_task(False, timeout=1)
        self.assertEqual(FakeProcess.launches, [])
        self.assertIn("askyesno", self.dialogs.kinds())
        self.assertFalse(self.app._audio_task_running)

    def test_dry_run_never_asks_for_confirmation(self):
        self.select("sonex")
        self.run_task(True)
        self.assertNotIn("askyesno", self.dialogs.kinds())
        self.assertEqual(len(FakeProcess.launches), 1)

    def test_output_streams_into_the_log_and_the_buttons_come_back(self):
        self.select("sonex")
        self.run_task(True)
        log = self.app._audio_generation_log.get("1.0", "end")
        self.assertIn("Commande :", log)
        self.assertIn("fake engine line 1", log)
        self.assertIn("fake engine line 2", log)
        self.assertEqual(self.app._audio_generation_dry_button.cget("state"), "normal")
        self.assertEqual(self.app._audio_generation_run_button.cget("state"), "normal")
        self.assertIn("avec succ", self.app._audio_generation_status.cget("text"))
        self.assertFalse(self.app._audio_task_running)

    def test_a_second_start_while_a_task_runs_is_ignored(self):
        self.select("sonex")
        FakeProcess.release = threading.Event()
        with S.inject(self.App._start_audio_generation, subprocess=_SubprocessProxy()):
            self.app._start_audio_generation(dry_run=True)
            S.pump(self.app, 0.3)
            self.assertTrue(self.app._audio_task_running)
            self.assertEqual(self.app._audio_generation_dry_button.cget("state"), "disabled")
            self.app._start_audio_generation(dry_run=True)       # must be ignored silently
            self.assertEqual(len(FakeProcess.launches), 1)
            FakeProcess.release.set()
            S.pump(self.app, 5, lambda: not self.app._audio_task_running)
        self.assertFalse(self.app._audio_task_running)

    def test_provider_without_engine_reports_an_error_and_starts_nothing(self):
        self.select("ondoku")
        self.run_task(True, timeout=1)
        self.assertEqual(FakeProcess.launches, [])
        self.assertIn("showerror", self.dialogs.kinds())

    # ---------------------------------------------------------------- real dry-runs (offline)
    def _real_dry_run(self, pid, level, subject):
        self.select(pid, level, subject, voice=self.usable_voice(pid))
        self.app._start_audio_generation(dry_run=True)       # real subprocess: dry-run only
        S.pump(self.app, 150, lambda: not self.app._audio_task_running)
        return {"status": self.app._audio_generation_status.cget("text"),
                "log": normalise(self.env, self.app._audio_generation_log.get("1.0", "end")).replace("\r\n", "\n")}

    def test_real_dry_run_of_each_engine_matches_golden_and_never_touches_the_network(self):
        level, subject = "year2", "arabic"
        if (level, subject) not in self.levels_and_subjects():
            self.skipTest("year2/arabic not present")
        results = {pid: self._real_dry_run(pid, level, subject) for pid in ENGINE_PROVIDERS}
        for pid, res in results.items():
            self.assertIn("avec succ", res["status"], pid)
            self.assertNotIn(S.DUMMY_KEY, res["log"])
        self.assertEqual(self.env.network_attempts, 0)
        S.check_golden(self, "audio_real_dry_runs", results)
        self.assertFalse((self.env.root / "engine" / "test_output").exists() and
                         any((self.env.root / "engine" / "test_output").rglob("*.mp3")))

    def test_universal_api_dry_run_without_a_key_fails_with_exit_code_1(self):
        os.environ["R0_STUB_KEYS"] = ""
        try:
            res = self._real_dry_run("elevenlabs_io", "year2", "arabic")
        finally:
            os.environ["R0_STUB_KEYS"] = ",".join(self.env.stub_keys)
        self.assertIn("code 1", res["status"])
        self.assertNotIn(S.DUMMY_KEY, res["log"])


if __name__ == "__main__":
    unittest.main()
