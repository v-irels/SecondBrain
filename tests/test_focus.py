import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import database
from database import get_pref
from pages.focus import FocusPage


class FocusPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary_folder = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_folder.cleanup)
        patcher = patch.object(
            database, "DB_PATH", Path(temporary_folder.name) / "data" / "test.db"
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        database.init_db()

    def test_timer_modes_reset_to_their_selected_duration(self):
        page = FocusPage()
        page.mode_box.setCurrentIndex(1)

        self.assertEqual(page.timer_label.text(), "05:00")
        self.assertEqual(page.start_button.text(), "Start break")
        page.mode_box.setCurrentIndex(2)
        self.assertEqual(page.timer_label.text(), "15:00")

    def test_completed_focus_session_is_saved_locally(self):
        page = FocusPage()
        page._remaining_seconds = 1
        page._deadline = time.monotonic() - 1

        page._tick()

        self.assertEqual(get_pref("focus_sessions"), "1")
        self.assertIn("complete", page.status_label.text().lower())
        self.assertEqual(page.sessions_label.text(), "Completed focus sessions: 1")
        self.assertEqual(page.timer_label.text(), "25:00")


if __name__ == "__main__":
    unittest.main()
