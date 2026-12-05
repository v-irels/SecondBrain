import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import database
from database import add_task, list_all_tasks
from pages.tasks import TasksPage


class TaskSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary_folder = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_folder.cleanup)
        patcher = patch.object(
            database, "DB_PATH", Path(temporary_folder.name) / "profile" / "test.db"
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        database.init_db()

    def test_search_filters_cached_tasks_after_typing_pauses(self):
        add_task("Plan the weekend")
        add_task("Buy groceries")
        page = TasksPage()
        with patch("pages.tasks.list_all_tasks", wraps=list_all_tasks) as load_tasks:
            page.search_input.setText("P")
            page.search_input.setText("Pl")
            page.search_input.setText("Plan")
            self.app.processEvents()
            self.assertEqual(load_tasks.call_count, 0)
            self.assertEqual(page.task_list.count(), 2)

            QTest.qWait(160)

        self.assertEqual(page.task_list.count(), 1)
        self.assertEqual(page.task_list.item(0).text(), "Plan the weekend")


if __name__ == "__main__":
    unittest.main()
