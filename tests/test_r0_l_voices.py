# -*- coding: utf-8 -*-
"""R0 / class L (local integration): Voix page. Disposable copy, fake dialogs, no network."""

import unittest

import customtkinter as ctk

import r0_support as S

PID = "elevenlabs_io"

_guard = None


def setUpModule():
    global _guard
    _guard = S.RealProjectGuard()


def tearDownModule():
    _guard.assert_untouched()


@unittest.skipUnless(S.display_available(), S.GUI_SKIP_REASON)
class VoicesPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = S.AppEnv().start()
        cls.app = cls.env.start_app()

    @classmethod
    def tearDownClass(cls):
        attempts = cls.env.network_attempts
        cls.env.stop()
        assert attempts == 0, f"{attempts} network attempt(s) during the Voix tests"

    def setUp(self):
        self.env.reset_state()
        self.dialogs = S.DialogRecorder()
        self.enterContext(self.dialogs.active())
        self.app.show_voices(PID)
        S.pump(self.app, 0.1)

    # -- helpers
    def voices(self):
        return self.env.settings()["providers"][PID]["voices"]

    def voice(self, voice_id):
        return next((v for v in self.voices() if v["voice_id"] == voice_id), None)

    def fill(self, name="", voice_id="", language="", description=""):
        for placeholder, value in (("Nom de la voix", name), ("Voice ID", voice_id),
                                   ("Langue (ex: ar-SA)", language),
                                   ("Description facultative", description)):
            entry = S.entries(self.app.content, placeholder)[0]
            entry.delete(0, "end")
            if value:
                entry.insert(0, value)

    def add(self, **fields):
        self.fill(**fields)
        S.buttons(self.app.content, "Ajouter")[0].invoke()
        S.pump(self.app, 0.1)

    # -- tests
    def test_page_shows_one_row_per_voice_with_all_actions(self):
        voices = self.voices()
        self.assertGreaterEqual(len(voices), 1)
        for label in ("Modifier", "Definir par defaut", "Supprimer"):
            self.assertEqual(len(S.buttons(self.app.content, label)), len(voices), label)
        self.assertEqual(len(S.buttons(self.app.content, contains="activer")
                             + S.buttons(self.app.content, contains="Activer")), len(voices))

    def test_provider_menu_lists_every_provider(self):
        menus = S.option_menus(self.app.content)
        self.assertTrue(menus)
        values = list(menus[0].cget("values"))
        provider_ids = list(self.env.settings()["providers"])
        self.assertEqual(len(values), len(provider_ids))
        for pid in provider_ids:
            self.assertTrue(any(pid in value for value in values), pid)

    def test_add_voice_persists_with_defaults(self):
        before = len(self.voices())
        self.add(name="Voix test", voice_id="voice-test-1", language="ar-SA", description="d")
        added = self.voice("voice-test-1")
        self.assertIsNotNone(added)
        self.assertEqual(len(self.voices()), before + 1)
        self.assertEqual((added["name"], added["language"], added["description"]),
                         ("Voix test", "ar-SA", "d"))
        self.assertTrue(added["enabled"])
        self.assertFalse(self.dialogs.kinds().count("showerror"))

    def test_add_voice_with_missing_fields_is_refused(self):
        before = self.voices()
        self.add(name="", voice_id="")
        self.assertEqual(self.voices(), before)
        self.assertIn("showwarning", self.dialogs.kinds())

    def test_add_duplicate_voice_id_is_reported_and_does_not_duplicate(self):
        existing = self.voices()[0]["voice_id"]
        before = len(self.voices())
        self.add(name="Doublon", voice_id=existing, language="ar-SA")
        self.assertEqual(len(self.voices()), before)
        self.assertTrue({"showerror", "showwarning"} & set(self.dialogs.kinds()))

    def test_toggle_voice_flips_enabled_and_back(self):
        voice_id = self.voices()[0]["voice_id"]
        start = self.voice(voice_id)["enabled"]
        toggle = [b for b in S.buttons(self.app.content)
                  if str(b.cget("text")) in ("Activer", "Desactiver")][0]
        toggle.invoke()
        self.assertEqual(self.voice(voice_id)["enabled"], not start)
        toggle = [b for b in S.buttons(self.app.content)
                  if str(b.cget("text")) in ("Activer", "Desactiver")][0]
        toggle.invoke()
        self.assertEqual(self.voice(voice_id)["enabled"], start)

    def test_set_default_keeps_exactly_one_default(self):
        self.add(name="Seconde", voice_id="voice-test-2", language="ar-SA")
        self.assertIsNotNone(self.voice("voice-test-2"))
        defaults = S.buttons(self.app.content, "Definir par defaut")
        defaults[-1].invoke()                      # second voice becomes the default
        flags = [v["is_default"] for v in self.voices()]
        self.assertEqual(flags.count(True), 1)
        self.assertTrue(self.voice("voice-test-2")["is_default"])

    def test_edit_voice_with_fake_input_dialogs(self):
        voice_id = self.voices()[0]["voice_id"]
        fake = S.FakeInputDialog(["Nouveau nom", "ar-EG", "Nouvelle description"])
        with S.inject(self.app.show_voices, ctk=_CtkProxy(fake.factory())):
            S.buttons(self.app.content, "Modifier")[0].invoke()
        self.assertEqual(len(fake.asked), 3)
        v = self.voice(voice_id)
        self.assertEqual((v["name"], v["language"], v["description"]),
                         ("Nouveau nom", "ar-EG", "Nouvelle description"))

    def test_edit_voice_cancelled_changes_nothing(self):
        before = self.voices()
        fake = S.FakeInputDialog([None])
        with S.inject(self.app.show_voices, ctk=_CtkProxy(fake.factory())):
            S.buttons(self.app.content, "Modifier")[0].invoke()
        self.assertEqual(self.voices(), before)

    def test_delete_voice_is_confirmed_and_can_be_declined(self):
        self.add(name="A supprimer", voice_id="voice-del", language="ar-SA")
        self.assertIsNotNone(self.voice("voice-del"))
        self.dialogs.ask_answers = False
        S.buttons(self.app.content, "Supprimer")[-1].invoke()
        self.assertIsNotNone(self.voice("voice-del"), "declined confirmation must keep the voice")
        self.dialogs.ask_answers = True
        S.buttons(self.app.content, "Supprimer")[-1].invoke()
        self.assertIsNone(self.voice("voice-del"))
        self.assertGreaterEqual(self.dialogs.kinds().count("askyesno"), 2)

    def test_switching_provider_shows_that_providers_voices(self):
        other = next(pid for pid, p in self.env.settings()["providers"].items()
                     if pid != PID and p.get("voices"))
        self.app.show_voices(other)
        S.pump(self.app, 0.1)
        count = len(self.env.settings()["providers"][other]["voices"])
        self.assertEqual(len(S.buttons(self.app.content, "Modifier")), count)


class _CtkProxy:
    """Stand-in for the `ctk` name read by show_voices: everything is delegated to the real
    customtkinter except CTkInputDialog (injected at the point of use, scoped)."""

    def __init__(self, dialog_class):
        self._dialog = dialog_class

    def __getattr__(self, name):
        if name == "CTkInputDialog":
            return self._dialog
        return getattr(ctk, name)


if __name__ == "__main__":
    unittest.main()
