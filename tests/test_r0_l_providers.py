# -*- coding: utf-8 -*-
"""R0 / class L (local integration): Fournisseurs page, API discovery, review window.

Nothing leaves the machine and nothing is generated:
  * discover_api, check_api_connection and UniversalTTS are replaced AT THE POINT OF USE
    (scoped `inject`), each by its own fake with its own call counter;
  * the API key is a dummy held by an in-memory stand-in of the secure storage;
  * a pre-flight identity check refuses to open the window unless all three are fakes."""

import copy
import json
import re
import unittest

import customtkinter as ctk
import requests

import r0_support as S

SPEC = {
    "openapi": "3.0.0", "info": {"title": "Mock", "version": "1"},
    "servers": [{"url": "https://api.example.test"}],
    "components": {"securitySchemes": {"k": {"type": "apiKey", "in": "header", "name": "xi-api-key"}}},
    "security": [{"k": []}],
    "paths": {"/v1/text-to-speech/{voice_id}": {"post": {
        "operationId": "tts", "summary": "Create speech",
        "parameters": [{"name": "voice_id", "in": "path", "required": True, "schema": {"type": "string"}}],
        "requestBody": {"content": {"application/json": {"schema": {
            "type": "object", "required": ["text"],
            "properties": {"text": {"type": "string"}, "model_id": {"type": "string"}}}}}},
        "responses": {"200": {"description": "audio", "content": {
            "audio/mpeg": {"schema": {"type": "string", "format": "binary"}}}}}}}},
}


class _FakeSession:
    """requests-like session that answers with the OpenAPI spec: real parsing code, no network."""

    @staticmethod
    def _response(url):
        r = requests.Response()
        r.status_code, r.url, r.encoding = 200, url, "utf-8"
        r._content = json.dumps(SPEC).encode("utf-8")
        r.headers["Content-Type"] = "application/json"
        return r

    def get(self, url, *a, **k):
        return self._response(url)


_VOLATILE = re.compile(r"\d{8}_\d{6}")


_guard = None


def setUpModule():
    global _guard
    _guard = S.RealProjectGuard()


def tearDownModule():
    _guard.assert_untouched()

@unittest.skipUnless(S.display_available(), S.GUI_SKIP_REASON)
class ProvidersPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = S.AppEnv().start()
        cls.app = cls.env.start_app()
        cls.App = type(cls.app)

    @classmethod
    def tearDownClass(cls):
        attempts = cls.env.network_attempts
        cls.env.stop()
        assert attempts == 0, f"{attempts} network attempt(s) during the Fournisseurs tests"

    def setUp(self):
        self.env.reset_state()
        self.dialogs = S.DialogRecorder()
        self.enterContext(self.dialogs.active())
        self.go()

    # -- helpers
    def go(self):
        for top in S.toplevels(self.app):
            top.destroy()
        self.app.navigate("Fournisseurs")
        S.pump(self.app, 0.15)

    def pids(self):
        return list(self.app.provider_manager.list_providers())

    def provider(self, pid):
        return self.env.settings()["providers"].get(pid)

    def idx(self, pid):
        return self.pids().index(pid)

    def card(self, pid):
        return S.buttons(self.app.content, "Enregistrer le moteur")[self.idx(pid)].master

    def card_button(self, pid, text):
        return S.buttons(self.card(pid), text)[0]

    def fill_add_form(self, name="", url="", key="", auth="none"):
        for ph, value in (("Nom du fournisseur", name), ("API URL (https://...)", url),
                          ("Cle API (si necessaire)", key)):
            e = S.entries(self.app.content, ph)[0]
            e.delete(0, "end")
            if value:
                e.insert(0, value)
        S.option_menus(self.app.content)[0].set(auth)

    def add_provider(self, **fields):
        self.fill_add_form(**fields)
        S.buttons(self.app.content, "Ajouter le fournisseur")[0].invoke()
        S.pump(self.app, 0.15)

    def kinds(self):
        return self.dialogs.kinds()

    # ---------------------------------------------------------------- page / add
    def test_page_builds_one_card_per_provider(self):
        self.assertEqual(len(S.buttons(self.app.content, "Enregistrer le moteur")), len(self.pids()))
        for label in ("Modifier", "Supprimer la cle", "Supprimer le fournisseur",
                      "Enregistrer la connexion", "Decouvrir l'API"):
            self.assertEqual(len(S.buttons(self.app.content, label)), len(self.pids()), label)

    def test_add_provider_requires_name_and_url(self):
        before = self.provider("zz")
        self.add_provider(name="", url="")
        self.assertIn("showwarning", self.kinds())
        self.assertEqual(self.pids(), list(self.env.settings()["providers"]))
        self.assertIsNone(before)

    def test_add_provider_without_authentication(self):
        self.add_provider(name="Test Provider X", url="https://x.example.test", auth="none")
        added = self.provider("test_provider_x")
        self.assertIsNotNone(added)
        self.assertEqual((added["name"], added["api_url"], added["auth_type"]),
                         ("Test Provider X", "https://x.example.test", "none"))
        self.assertIn("showinfo", self.kinds())
        self.assertEqual(self.env.secret_calls, [])

    def test_add_provider_with_key_stores_the_secret_in_secure_storage(self):
        self.add_provider(name="Keyed One", url="https://k.example.test", key="DUMMY-KEY-1234", auth="bearer")
        self.assertIsNotNone(self.provider("keyed_one"))
        self.assertIn(("save", "keyed_one"), self.env.secret_calls)
        self.assertEqual(self.env.secret_store["keyed_one"], "DUMMY-KEY-1234")
        self.assertNotIn("DUMMY-KEY-1234", json.dumps(self.env.settings()),
                         "the key must never be written to the settings file")

    def test_add_provider_with_authentication_but_no_key_is_refused(self):
        self.add_provider(name="NoKey", url="https://n.example.test", key="", auth="bearer")
        self.assertIn("showwarning", self.kinds())
        self.assertIsNone(self.provider("nokey"))

    def test_add_duplicate_provider_is_reported(self):
        before = len(self.pids())
        self.add_provider(name="elevenlabs.io", url="https://elevenlabs.io", auth="none")
        self.assertIn("showerror", self.kinds())
        self.assertEqual(len(self.env.settings()["providers"]), before)

    # ---------------------------------------------------------------- edit / keys / delete
    def _edit_entries(self, pid):
        card = self.card(pid)
        url = [e for e in S.entries(card) if not str(e.cget("placeholder_text") or "")
               and str(e.cget("placeholder_text")) in ("", "None")][0]
        key = S.entries(card, "Nouvelle cle API (optionnelle)")[0]
        return card, url, key

    def test_edit_provider_saves_url_and_authentication(self):
        pid = "chatgpt"
        card, url, key = self._edit_entries(pid)
        self.card_button(pid, "Modifier").invoke()
        url.delete(0, "end")
        url.insert(0, "https://changed.example.test")
        S.buttons(card, "Enregistrer")[0].invoke()
        self.assertEqual(self.provider(pid)["api_url"], "https://changed.example.test")
        self.assertIn("showinfo", self.kinds())

    def test_edit_provider_cancel_restores_the_original_values(self):
        pid = "chatgpt"
        original = self.provider(pid)["api_url"]
        card, url, key = self._edit_entries(pid)
        self.card_button(pid, "Modifier").invoke()
        url.delete(0, "end")
        url.insert(0, "https://never-saved.example.test")
        S.buttons(card, "Annuler")[0].invoke()
        self.assertEqual(self.provider(pid)["api_url"], original)
        self.assertEqual(url.get(), original)

    def test_edit_provider_key_requires_an_authentication_type(self):
        pid = "chatgpt"
        self.env.settings()  # sanity
        self.app.provider_manager.update_provider(pid, auth_type="none")
        self.go()
        card, url, key = self._edit_entries(pid)
        self.card_button(pid, "Modifier").invoke()
        key.insert(0, "DUMMY-KEY-NEW")
        S.buttons(card, "Enregistrer")[0].invoke()
        self.assertIn("showwarning", self.kinds())
        self.assertNotIn(("save", pid), self.env.secret_calls)

    def test_edit_provider_with_key_and_authentication_stores_the_secret(self):
        pid = "chatgpt"
        self.assertNotEqual(self.provider(pid)["auth_type"], "none")
        card, url, key = self._edit_entries(pid)
        self.card_button(pid, "Modifier").invoke()
        key.insert(0, "DUMMY-KEY-NEW")
        S.buttons(card, "Enregistrer")[0].invoke()
        self.assertIn(("save", pid), self.env.secret_calls)
        self.assertEqual(self.env.secret_store[pid], "DUMMY-KEY-NEW")

    def test_delete_key_asks_for_confirmation(self):
        pid = "chatgpt"
        self.env.secret_store[pid] = "DUMMY-KEY"
        self.dialogs.ask_answers = False
        self.card_button(pid, "Supprimer la cle").invoke()
        self.assertEqual(self.env.secret_store.get(pid), "DUMMY-KEY")
        self.dialogs.ask_answers = True
        self.card_button(pid, "Supprimer la cle").invoke()
        self.assertIn(("delete", pid), self.env.secret_calls)
        self.assertNotIn(pid, self.env.secret_store)

    def test_delete_provider_asks_for_confirmation(self):
        pid = "chatgpt"
        self.dialogs.ask_answers = False
        self.card_button(pid, "Supprimer le fournisseur").invoke()
        self.assertIsNotNone(self.provider(pid))
        self.dialogs.ask_answers = True
        self.card_button(pid, "Supprimer le fournisseur").invoke()
        S.pump(self.app, 0.15)
        self.assertIsNone(self.provider(pid))
        self.assertEqual(self.provider("nutq")["engine"]["type"], "python_script")

    # ---------------------------------------------------------------- engine panel
    def _save_engine(self, pid, engine_type, enabled):
        card = self.card(pid)
        menu = [m for m in S.option_menus(card) if list(m.cget("values")) == ["python_script", "universal_api"]][0]
        check = [c for c in S.walk(card) if isinstance(c, ctk.CTkCheckBox)
                 and str(c.cget("text")).startswith("Activer le moteur")][0]
        menu.set(engine_type)
        check.select() if enabled else check.deselect()
        self.dialogs.events.clear()
        S.buttons(card, "Enregistrer le moteur")[0].invoke()
        S.pump(self.app, 0.1)

    def test_python_script_engines_keep_their_exact_configuration(self):
        for pid in ("nutq", "sonex"):
            original = copy.deepcopy(self.provider(pid)["engine"])
            self._save_engine(pid, "python_script", True)
            self.assertEqual(self.provider(pid)["engine"], original, pid)
            self.go()

    def test_universal_api_engine_round_trip_and_type_is_preserved(self):
        self._save_engine("elevenlabs_io", "universal_api", True)
        self.assertEqual(self.provider("elevenlabs_io")["engine"], {"enabled": True, "type": "universal_api"})
        self.go()
        self._save_engine("elevenlabs_io", "universal_api", True)
        self.assertEqual(self.provider("elevenlabs_io")["engine"]["type"], "universal_api")
        self.go()
        self._save_engine("elevenlabs_io", "universal_api", False)
        self.assertEqual(self.provider("elevenlabs_io")["engine"], {"enabled": False, "type": "universal_api"})

    def test_universal_api_refused_without_an_endpoint(self):
        profile = self.app.provider_manager.get_connection_profile("ondoku")
        profile["endpoint"] = ""
        self.app.provider_manager.set_connection_profile("ondoku", profile)
        self.go()
        self._save_engine("ondoku", "universal_api", True)
        self.assertIn("showwarning", self.kinds())
        self.assertNotEqual((self.provider("ondoku").get("engine") or {}).get("type"), "universal_api")

    def test_extra_engine_metadata_is_preserved(self):
        self._save_engine("elevenlabs_io", "universal_api", True)
        engine = self.app.provider_manager.get_engine_config("elevenlabs_io")
        engine["verification"] = {"audio": "pending"}
        self.app.provider_manager.set_engine_config("elevenlabs_io", engine)
        self.go()
        self._save_engine("elevenlabs_io", "universal_api", True)
        self.assertEqual(self.provider("elevenlabs_io")["engine"].get("verification"), {"audio": "pending"})

    # ---------------------------------------------------------------- connection profile
    def test_save_connection_profile_writes_an_unconfirmed_profile(self):
        pid = "elevenlabs_io"
        self.card_button(pid, "Enregistrer la connexion").invoke()
        S.pump(self.app, 0.1)
        profile = self.env.profiles()["providers"][pid]
        self.assertIs(profile["confirmed"], False)
        S.check_golden(self, "providers_save_connection_profile", profile)

    # ---------------------------------------------------------------- discovery / review window
    def _fixture(self):
        real = self.App.show_providers.__globals__["discover_api"]
        return real("https://api.example.test/openapi.json", session=_FakeSession(), timeout=5)

    def _fakes(self):
        fixture = self._fixture()
        self.discover = S.CallLog(result=lambda *a, **k: fixture)
        self.safe = S.CallLog(result={"ok": True, "status_code": 200, "message": "fake safe check"})
        S.FakeTTS.audio = None
        return {"discover_api": self.discover, "check_api_connection": self.safe, "UniversalTTS": S.FakeTTS}

    def open_review(self, clicked="elevenlabs_io"):
        """Preflight (all three network names are fakes) -> discovery click -> review window."""
        if not getattr(self, "_injected", False):
            fakes = self._fakes()
            real = {n: self.App.show_providers.__globals__[n] for n in fakes}
            ctx = S.inject(self.App.show_providers, **fakes)
            ctx.__enter__()
            self.addCleanup(ctx.__exit__, None, None, None)
            self._injected = True
            for name in fakes:
                self.assertIsNot(self.App.show_providers.__globals__[name], real[name], f"{name} not faked")
        self.go()
        before = len(S.toplevels(self.app))
        S.buttons(self.app.content, "Decouvrir l'API")[self.idx(clicked)].invoke()
        S.pump(self.app, 8, lambda: len(S.toplevels(self.app)) > before)
        tops = S.toplevels(self.app)
        self.assertGreater(len(tops), before, "the review window did not open")
        return tops[-1]

    def test_discovery_opens_the_review_window_and_calls_only_discover_api(self):
        window = self.open_review()
        self.assertEqual(self.discover.count, 1)
        self.assertEqual(S.FakeTTS.instances, [])
        self.assertTrue(window.title().startswith("Configuration API - "))

    def test_review_window_auto_starts_the_safe_check_through_check_api_connection(self):
        self.open_review()
        S.pump(self.app, 1.0)
        self.assertEqual(self.safe.count, 1, "the 300 ms auto-trigger must reach the injected fake")
        self.assertEqual(S.FakeTTS.instances, [], "the safe check must never build UniversalTTS")

    def test_generation_test_button_uses_universaltts_and_never_check_api_connection(self):
        window = self.open_review()
        S.pump(self.app, 1.0)
        safe_before = self.safe.count
        S.FakeTTS.audio = S.make_mp3()
        self.env.secret_store["elevenlabs_io"] = S.DUMMY_KEY
        S.entries(window)[5].insert(0, "voice-test-123")
        S.buttons(window, "Tester la connexion")[0].invoke()
        S.pump(self.app, 4, lambda: any(i.generate_calls for i in S.FakeTTS.instances))
        calls = [c for i in S.FakeTTS.instances for c in i.generate_calls]
        self.assertEqual(calls, [("Test de connexion Moalimi Studio.", "voice-test-123")])
        self.assertEqual(self.safe.count, safe_before, "check_api_connection is a different action")
        saved = list((self.env.root / "test_audio").glob("elevenlabs_io_*.mp3"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].read_bytes(), S.make_mp3())

    def test_a_real_generation_can_never_start_the_fake_refuses(self):
        window = self.open_review()
        S.pump(self.app, 0.5)
        self.env.secret_store["elevenlabs_io"] = S.DUMMY_KEY
        S.entries(window)[5].insert(0, "voice-test-123")
        S.buttons(window, "Tester la connexion")[0].invoke()
        S.pump(self.app, 3, lambda: any(i.generate_calls for i in S.FakeTTS.instances))
        self.assertTrue(any(i.generate_calls for i in S.FakeTTS.instances))
        self.assertEqual(list((self.env.root / "test_audio").glob("*.mp3")) if (self.env.root / "test_audio").exists() else [], [])

    def test_review_window_inventory_matches_golden(self):
        window = self.open_review()
        S.pump(self.app, 0.3)
        inventory = {
            "title": window.title(),
            "buttons": sorted(str(b.cget("text")) for b in S.buttons(window)),
            "entry_values": [e.get() for e in S.entries(window)],
            "option_menus": [{"value": m.get(), "values": list(m.cget("values"))} for m in S.option_menus(window)],
            "labels": [str(l.cget("text")) for l in S.walk(window) if isinstance(l, ctk.CTkLabel)],
        }
        S.check_golden(self, "review_window_inventory", inventory)

    def test_review_save_writes_the_reviewed_profile_and_keeps_the_provider_disabled(self):
        window = self.open_review()
        S.pump(self.app, 0.5)
        S.buttons(window, "Enregistrer la configuration")[0].invoke()
        S.pump(self.app, 0.5)
        self.assertIn(("showinfo", "Succes", "Configuration enregistree. Le fournisseur reste desactive."),
                      self.dialogs.events)
        profile = self.env.profiles()["providers"]["elevenlabs_io"]
        self.assertIs(profile["enabled"], False)
        self.assertIs(profile["confirmed"], False)
        S.check_golden(self, "review_saved_profile", profile)

    def test_KNOWN_BASELINE_DEFECT_discovery_always_targets_the_last_provider(self):
        """Characterisation of the CURRENT behaviour (not an endorsement): the discovery
        callbacks read loop variables late, so running discovery from ANY card opens the review
        window of the LAST provider card. A refactoring must keep this until the owner decides
        to fix it deliberately."""
        pids = self.pids()
        last = pids[-1]
        outcome = {}
        for clicked in pids:
            window = self.open_review(clicked)
            outcome[clicked] = window.title().replace("Configuration API - ", "")
            window.destroy()
            S.pump(self.app, 0.2)
        self.assertEqual(set(outcome.values()), {last})
        S.check_golden(self, "known_defect_discovery_target", {"provider_order": pids, "review_target": outcome})


if __name__ == "__main__":
    unittest.main()
