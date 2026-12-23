# -*- coding: utf-8 -*-
"""R0 / class L (local integration): window shell, sidebar navigation, dashboard, startup."""

import unittest

import customtkinter as ctk

import r0_support as S

PAGES = ["Tableau de bord", "Contenu p\u00e9dagogique", "Fournisseurs", "Voix", "G\u00e9n\u00e9ration audio",
         "Correction audio", "Gestion des packs", "Param\u00e8tres"]
PLACEHOLDERS = ["Correction audio", "Gestion des packs", "Param\u00e8tres"]

_guard = None


def setUpModule():
    global _guard
    _guard = S.RealProjectGuard()


def tearDownModule():
    _guard.assert_untouched()


@unittest.skipUnless(S.display_available(), S.GUI_SKIP_REASON)
class Shell(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = S.AppEnv().start()
        cls.app = cls.env.start_app()

    @classmethod
    def tearDownClass(cls):
        attempts = cls.env.network_attempts
        cls.env.stop()
        assert attempts == 0, f"{attempts} network attempt(s) during the shell tests"

    def setUp(self):
        self.env.reset_state()
        self.dialogs = S.DialogRecorder()
        self.enterContext(self.dialogs.active())

    def test_main_module_exposes_the_application_class(self):
        self.assertTrue(hasattr(self.env.main, "MoalimiStudio"))
        self.assertTrue(issubclass(self.env.main.MoalimiStudio, ctk.CTk))

    def test_sidebar_lists_every_page_in_order(self):
        self.assertEqual(list(self.app.menu_buttons), PAGES)

    def test_every_page_opens_titles_itself_and_highlights_its_button(self):
        for page in PAGES:
            self.app.navigate(page)
            S.pump(self.app, 0.1)
            self.assertEqual(self.app.page_title.cget("text"), page)
            self.assertTrue(self.app.content.winfo_children(), page)
            highlighted = [n for n, b in self.app.menu_buttons.items() if b.cget("fg_color") != "transparent"]
            self.assertEqual(highlighted, [page])
        self.assertEqual(self.dialogs.events, [])

    def test_unimplemented_pages_show_a_placeholder_with_their_name(self):
        for page in PLACEHOLDERS:
            self.app.navigate(page)
            S.pump(self.app, 0.1)
            texts = [str(l.cget("text")) for l in S.walk(self.app.content) if isinstance(l, ctk.CTkLabel)]
            self.assertIn(page, " ".join(texts))

    def test_dashboard_content_matches_golden(self):
        self.app.navigate("Tableau de bord")
        S.pump(self.app, 0.2)
        labels = [str(l.cget("text")) for l in S.walk(self.app.content) if isinstance(l, ctk.CTkLabel)]
        S.check_golden(self, "dashboard_labels", labels)

    def test_navigation_does_not_leak_widgets(self):
        self.app.navigate("Voix")
        S.pump(self.app, 0.1)
        first = len(list(S.walk(self.app.content)))
        for _ in range(3):
            self.app.navigate("Fournisseurs")
            self.app.navigate("Voix")
        S.pump(self.app, 0.1)
        self.assertEqual(len(list(S.walk(self.app.content))), first)

    def test_initial_state_created_by_the_constructor(self):
        for attr in ("curriculum_service", "provider_manager", "selected_level", "content",
                     "menu_buttons", "page_title", "_audio_task_queue", "_audio_task_id",
                     "_audio_task_running"):
            self.assertTrue(hasattr(self.app, attr), attr)
        self.assertEqual(str(self.app.curriculum_service.content_dir), "_test_curriculum")
        self.assertFalse(self.app._audio_task_running)


if __name__ == "__main__":
    unittest.main()
