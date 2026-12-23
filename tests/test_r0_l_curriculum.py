# -*- coding: utf-8 -*-
"""R0 / class L (local integration): Contenu pedagogique (levels, subjects, units, lessons).

Everything runs on a disposable copy of `_test_curriculum`; the real curriculum folders are
fingerprinted before/after the module to prove they were never touched. Qt modal dialogs are
driven by `qt_dialog_driver`, the text prompts and delete confirmations are injected on the
app instance (scoped, explicit)."""

import copy
import unittest
from unittest import mock

import r0_support as S

_guard = None


def setUpModule():
    global _guard
    _guard = S.RealProjectGuard()


def tearDownModule():
    _guard.assert_untouched()


@unittest.skipUnless(S.display_available(), S.GUI_SKIP_REASON)
class CurriculumPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = S.AppEnv().start()
        cls.app = cls.env.start_app()

    @classmethod
    def tearDownClass(cls):
        attempts = cls.env.network_attempts
        cls.env.stop()
        assert attempts == 0, f"{attempts} network attempt(s) during the curriculum tests"

    def setUp(self):
        self.env.reset_state()
        self.dialogs = S.DialogRecorder()
        self.enterContext(self.dialogs.active())
        self.baseline = self.data()
        self.open_subject()

    # -- helpers
    def data(self):
        return self.env.read_json("_test_curriculum/year2/curriculum.json")

    def arabic(self, data=None):
        return next(s for s in (data or self.data())["subjects"] if s["subject_id"] == "arabic")

    def summary(self):
        return [{"no": u.get("no"), "title": u["title"], "lessons": [l["title"] for l in u["lessons"]]}
                for u in self.arabic()["units"]]

    def open_subject(self):
        app = self.app
        app.navigate("Contenu p\u00e9dagogique")
        S.pump(app, 0.15)
        S.buttons(app.content, "Ouvrir")[0].invoke()
        S.pump(app, 0.15)
        app.select_subject("arabic")
        S.pump(app, 0.3)

    def cards(self):
        return list(self.app._curriculum_unit_cards)

    def card_buttons(self, index, text=None, contains=None):
        return S.buttons(self.cards()[index], text, contains)

    def lesson_rows(self, card_index):
        """Button groups of the lesson rows of a unit card, sorted top-to-bottom as displayed."""
        S.pump(self.app, 0.05)
        groups = {}
        for b in S.buttons(self.cards()[card_index]):
            groups.setdefault(b.master, []).append(b)
        # lesson rows are created as Monter, Descendre, Modifier, Supprimer; the unit header
        # group (also 4 buttons) starts with Modifier, so it is excluded here
        rows = [(m, g) for m, g in groups.items() if len(g) == 4 and "Monter" in str(g[0].cget("text"))]
        rows.sort(key=lambda item: item[0].winfo_rooty())
        return [{("Monter" if "Monter" in str(b.cget("text")) else "Descendre" if "Descendre" in str(b.cget("text"))
                  else str(b.cget("text"))): b for b in g} for _, g in rows]

    def prompt(self, *answers):
        log = S.CallLog(result=lambda *a, **k: log_answers.pop(0))
        log_answers = list(answers)
        return mock.patch.object(self.app, "ask_text", log), log

    def confirm(self, answer):
        return mock.patch.object(self.app, "confirm_delete", S.CallLog(result=answer))

    def integrity(self):
        """The edited curriculum must still be loadable and buildable into audio jobs."""
        level = self.app.curriculum_service.load_level("year2")
        self.assertTrue(level)
        from engine.audio_jobs import build_jobs
        index, jobs = build_jobs("year2", "arabic", content_dir="_test_curriculum")
        self.assertEqual(len(index), len(jobs))
        self.assertGreater(len(jobs), 0)

    def other_subjects_unchanged(self):
        before = [s for s in self.baseline["subjects"] if s["subject_id"] != "arabic"]
        after = [s for s in self.data()["subjects"] if s["subject_id"] != "arabic"]
        self.assertEqual(before, after)

    def lesson_driver(self, values):
        from PySide6.QtWidgets import QPushButton, QTextEdit

        def drive(dialog):
            edits = dialog.findChildren(QTextEdit)
            for edit, value in zip(edits, values):
                if value is not None:
                    edit.setPlainText(value)
            [b for b in dialog.findChildren(QPushButton) if b.text() == "Enregistrer"][0].click()
        return S.qt_dialog_driver(drive)

    # ---------------------------------------------------------------- levels / subjects
    def test_level_and_subject_pages_reflect_the_data(self):
        self.assertEqual(self.app.selected_level, "year2")
        self.assertEqual(len(self.cards()), len(self.arabic()["units"]))
        self.assertEqual(len(S.buttons(self.app.content, contains="Ajouter une unit")), 1)

    def test_back_buttons_return_to_the_previous_pages(self):
        S.buttons(self.app.content, contains="Retour aux mati")[0].invoke()
        S.pump(self.app, 0.2)
        self.assertTrue(S.buttons(self.app.content, "Retour aux ann\u00e9es"))
        S.buttons(self.app.content, "Retour aux ann\u00e9es")[0].invoke()
        S.pump(self.app, 0.2)
        self.assertIsNone(self.app.selected_level)

    # ---------------------------------------------------------------- units
    def test_add_unit(self):
        before = self.summary()
        patch, log = self.prompt("Unit\u00e9 R0")
        with patch:
            S.buttons(self.app.content, contains="Ajouter une unit")[0].invoke()
        S.pump(self.app, 0.3)
        after = self.summary()
        self.assertEqual(len(after), len(before) + 1)
        self.assertEqual(after[-1]["title"], "Unit\u00e9 R0")
        self.assertEqual(after[:-1], before)
        self.assertEqual(len(self.cards()), len(after))
        self.other_subjects_unchanged()
        self.integrity()
        S.check_golden(self, "curriculum_op_add_unit", after[-1])

    def test_add_unit_cancelled_changes_nothing(self):
        patch, log = self.prompt(None)
        with patch:
            S.buttons(self.app.content, contains="Ajouter une unit")[0].invoke()
        self.assertEqual(self.data(), self.baseline)

    def test_edit_unit_title_and_cancel(self):
        patch, log = self.prompt("Titre modifi\u00e9")
        with patch:
            self.card_buttons(0, "Modifier")[0].invoke()
        S.pump(self.app, 0.3)
        self.assertEqual(self.summary()[0]["title"], "Titre modifi\u00e9")
        self.assertEqual(self.summary()[1:], [u for u in self.summary()[1:]])
        self.other_subjects_unchanged()
        before = self.data()
        patch, log = self.prompt(None)
        with patch:
            self.card_buttons(0, "Modifier")[0].invoke()
        self.assertEqual(self.data(), before)
        self.integrity()

    def test_delete_unit_asks_for_confirmation(self):
        before = self.summary()
        with self.confirm(False):
            self.card_buttons(1, "Supprimer")[0].invoke()
        self.assertEqual(self.summary(), before)
        with self.confirm(True):
            self.card_buttons(1, "Supprimer")[0].invoke()
        S.pump(self.app, 0.3)
        after = self.summary()
        self.assertEqual(len(after), len(before) - 1)
        self.assertNotIn(before[1]["title"], [u["title"] for u in after])
        self.other_subjects_unchanged()
        self.integrity()
        S.check_golden(self, "curriculum_op_delete_unit", after)

    def test_move_unit_down_then_up_restores_the_order(self):
        before = self.summary()
        self.card_buttons(0, contains="Descendre")[0].invoke()
        S.pump(self.app, 0.3)
        moved = self.summary()
        self.assertEqual([u["title"] for u in moved[:2]], [before[1]["title"], before[0]["title"]])
        self.card_buttons(1, contains="Monter")[0].invoke()
        S.pump(self.app, 0.3)
        self.assertEqual([u["title"] for u in self.summary()], [u["title"] for u in before])
        self.other_subjects_unchanged()
        S.check_golden(self, "curriculum_op_move_unit", moved)

    def test_first_unit_cannot_move_up_and_last_cannot_move_down(self):
        before = self.data()
        self.card_buttons(0, contains="Monter")[0].invoke()
        self.card_buttons(len(self.cards()) - 1, contains="Descendre")[0].invoke()
        S.pump(self.app, 0.2)
        self.assertEqual(self.data(), before)

    # ---------------------------------------------------------------- lessons
    def test_add_lesson_through_the_editor_dialog(self):
        before = self.summary()
        with self.lesson_driver(["Le\u00e7on R0", "Texte R0", "Phrase un\nPhrase deux", "", "Mot un\nMot deux"]):
            S.buttons(self.cards()[0], contains="Ajouter une le")[0].invoke()
        S.pump(self.app, 0.4)
        after = self.summary()
        self.assertEqual(after[0]["lessons"], before[0]["lessons"] + ["Le\u00e7on R0"])
        self.assertEqual(after[1:], before[1:])
        saved = self.arabic()["units"][0]["lessons"][-1]
        self.assertEqual(saved["sentences"], ["Phrase un", "Phrase deux"])
        self.assertEqual(saved["words"], ["Mot un", "Mot deux"])
        self.other_subjects_unchanged()
        self.integrity()
        S.check_golden(self, "curriculum_op_add_lesson", saved)

    def test_edit_lesson_through_the_editor_dialog(self):
        before = self.arabic()["units"][0]["lessons"][0]
        with self.lesson_driver(["Titre le\u00e7on modifi\u00e9", None, None, None, None]):
            self.lesson_rows(0)[0]["Modifier"].invoke()
        S.pump(self.app, 0.4)
        edited = self.arabic()["units"][0]["lessons"][0]
        self.assertEqual(edited["title"], "Titre le\u00e7on modifi\u00e9")
        self.assertEqual(edited["text"], before["text"])
        self.assertEqual(edited["words"], before["words"])
        self.integrity()

    def test_delete_lesson_asks_for_confirmation(self):
        before = self.summary()
        with self.confirm(False):
            self.lesson_rows(0)[0]["Supprimer"].invoke()
        self.assertEqual(self.summary(), before)
        with self.confirm(True):
            self.lesson_rows(0)[0]["Supprimer"].invoke()
        S.pump(self.app, 0.3)
        after = self.summary()
        self.assertEqual(len(after[0]["lessons"]), len(before[0]["lessons"]) - 1)
        self.assertEqual(after[1:], before[1:])
        self.integrity()
        S.check_golden(self, "curriculum_op_delete_lesson", after[0])

    def test_move_lesson_down_then_up_restores_the_order(self):
        before = self.summary()[0]["lessons"]
        self.lesson_rows(0)[0]["Descendre"].invoke()
        S.pump(self.app, 0.3)
        moved = self.summary()[0]["lessons"]
        self.assertEqual(moved[:2], [before[1], before[0]])
        self.lesson_rows(0)[1]["Monter"].invoke()
        S.pump(self.app, 0.3)
        self.assertEqual(self.summary()[0]["lessons"], before)
        self.integrity()
        S.check_golden(self, "curriculum_op_move_lesson", moved)

    def test_curriculum_data_stays_valid_after_a_sequence_of_edits(self):
        patch, log = self.prompt("S\u00e9quence")
        with patch:
            S.buttons(self.app.content, contains="Ajouter une unit")[0].invoke()
        S.pump(self.app, 0.3)
        with self.confirm(True):
            self.lesson_rows(0)[0]["Supprimer"].invoke()
        S.pump(self.app, 0.3)
        self.card_buttons(2, contains="Monter")[0].invoke()
        S.pump(self.app, 0.3)
        self.integrity()
        self.other_subjects_unchanged()
        self.assertEqual(copy.deepcopy(self.data())["schema_version"], self.baseline["schema_version"])


if __name__ == "__main__":
    unittest.main()
