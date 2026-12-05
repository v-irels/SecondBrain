import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import database
from pages.email import EmailPage


class EmailPageStartupTests(unittest.TestCase):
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

    def test_connected_account_checks_new_messages_once_at_startup(self):
        with (
            patch("pages.email.has_gmail_credentials", return_value=True),
            patch.object(EmailPage, "_check_new_messages") as check_new_messages,
        ):
            page = EmailPage(new_email_since="2026-12-03T09:00:00+00:00")
            page.refresh()

        check_new_messages.assert_called_once_with()

    def test_connect_prompts_for_secret_once_and_saves_it(self):
        with (
            patch("pages.email.has_gmail_credentials", return_value=False),
            patch("pages.email.has_google_client_secret", return_value=False),
            patch(
                "pages.email.QInputDialog.getText",
                return_value=("prompt-secret", True),
            ),
            patch("pages.email.save_google_client_secret") as save_secret,
            patch("pages.email._GmailWorker") as worker_class,
        ):
            page = EmailPage()
            page._connect_account()

        save_secret.assert_called_once_with("prompt-secret")
        worker_class.return_value.start.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
