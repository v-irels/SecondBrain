import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest

import database
from database import add_note, list_notes
from pages.notes import NotesPage


class NotesTransferTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary_folder = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_folder.cleanup)
        self.root = Path(temporary_folder.name)
        patcher = patch.object(
            database, "DB_PATH", self.root / "profile" / "secondbrain.db"
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        database.init_db()

    def test_text_export_and_import_skips_duplicate_notes(self):
        export_folder = self.root / "export"
        import_folder = self.root / "import"
        export_folder.mkdir()
        import_folder.mkdir()
        add_note("Existing note")
        (import_folder / "existing.txt").write_text(
            "Existing note", encoding="utf-8"
        )
        (import_folder / "from-icloud.txt").write_text(
            "Imported from iCloud", encoding="utf-8"
        )
        page = NotesPage()
        with patch(
            "pages.notes.QFileDialog.getExistingDirectory",
            side_effect=[str(export_folder), str(import_folder)],
        ):
            page._export_notes()
            page._import_notes()

        self.assertEqual(len(list(export_folder.glob("*.txt"))), 1)
        self.assertEqual(
            {note["body"] for note in list_notes()},
            {"Existing note", "Imported from iCloud"},
        )
        self.assertEqual(page.status.text(), "Imported 1 text note(s).")

    def test_icloud_button_opens_the_official_notes_site(self):
        page = NotesPage()
        with patch("pages.notes.QDesktopServices.openUrl", return_value=True) as open_url:
            page._open_icloud_notes()

        self.assertEqual(open_url.call_args.args[0].toString(), "https://www.icloud.com/notes/")

    def test_search_filters_cached_notes_after_typing_pauses(self):
        add_note("Plan the weekend")
        add_note("Buy groceries")
        page = NotesPage()
        with patch("pages.notes.list_notes", wraps=list_notes) as load_notes:
            page.search_input.setText("P")
            page.search_input.setText("Pl")
            page.search_input.setText("Plan")
            self.app.processEvents()
            self.assertEqual(load_notes.call_count, 0)
            self.assertEqual(page.note_list.count(), 2)

            QTest.qWait(160)

        self.assertEqual(page.note_list.count(), 1)
        self.assertEqual(page.note_list.item(0).text(), "Plan the weekend")


if __name__ == "__main__":
    unittest.main()
