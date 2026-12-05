import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import database
import theme
from database import get_pref
from theme import COMMUNITY_COLOR_FIELDS
from pages.settings import SettingsPage, _ResetPersonalDataWorker


class ResetSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_reset_removes_google_and_spotify_tokens_before_clearing_profile(self):
        events = []
        with (
            patch(
                "pages.settings.disconnect_gmail",
                side_effect=lambda: events.append("gmail") or "Gmail disconnected.",
            ),
            patch(
                "pages.settings.disconnect_spotify",
                side_effect=lambda: events.append("spotify")
                or "Spotify disconnected.",
            ),
            patch(
                "pages.settings.disconnect_calendar_feeds",
                side_effect=lambda: events.append("calendar") or 2,
            ),
            patch(
                "pages.settings.reset_personal_data",
                side_effect=lambda: events.append("profile"),
            ),
        ):
            worker = _ResetPersonalDataWorker()
            results = []
            worker.succeeded.connect(results.append)
            worker.run()

        self.assertEqual(events, ["gmail", "spotify", "calendar", "profile"])
        self.assertEqual(
            results,
            [
                "Gmail disconnected. Spotify disconnected. "
                "Removed 2 saved calendar feed address(es)."
            ],
        )

    def test_weather_city_and_unit_are_saved_as_preferences(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(
                database, "DB_PATH", Path(folder) / "data" / "test.db"
            ):
                database.init_db()
                page = SettingsPage()
                page.weather_location_input.setText("Chicago, IL")
                page.weather_unit_box.setCurrentIndex(
                    page.weather_unit_box.findData("celsius")
                )

                page._save_weather_settings()

                self.assertEqual(get_pref("weather_location"), "Chicago, IL")
                self.assertEqual(get_pref("weather_unit"), "celsius")
                self.assertEqual(page.weather_status.text(), "Location saved.")

    def test_contact_button_opens_a_user_reviewable_email_draft(self):
        page = SettingsPage()
        page.contact_message.setPlainText("Please add a focus widget.")

        with patch(
            "pages.settings.QDesktopServices.openUrl", return_value=True
        ) as open_url:
            page._open_contact_email()

        draft_url = open_url.call_args.args[0].toString()
        self.assertIn("mailto:?", draft_url)
        self.assertIn("SecondBrain+feedback", draft_url)
        self.assertIn("Please+add+a+focus+widget.", draft_url)
        self.assertIn("Add a recipient", page.contact_status.text())

    def test_contact_draft_open_failure_is_reported(self):
        page = SettingsPage()
        page.contact_message.setPlainText("An idea")

        with patch("pages.settings.QDesktopServices.openUrl", return_value=False):
            page._open_contact_email()

        self.assertIn("Could not open", page.contact_status.text())

    def test_update_check_shows_latest_release_and_opens_github_on_request(self):
        page = SettingsPage()
        page._update_check_succeeded(
            {"tag_name": "v1.0.0", "name": "First release"}
        )

        self.assertIn("v1.0.0", page.update_status.text())
        self.assertFalse(page.open_release_button.isHidden())
        with patch(
            "pages.settings.QDesktopServices.openUrl", return_value=True
        ) as open_url:
            page._open_latest_release()
        self.assertIn(
            "github.com/v-irels/SecondBrain/releases",
            open_url.call_args.args[0].toString(),
        )

    def test_update_check_reports_when_no_release_exists(self):
        page = SettingsPage()
        page._update_check_succeeded(None)

        self.assertIn("No published GitHub release", page.update_status.text())
        self.assertTrue(page.open_release_button.isHidden())


class CommunityThemeSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_saving_a_community_theme_adds_it_to_the_theme_selector(self):
        with tempfile.TemporaryDirectory() as folder:
            profile_path = Path(folder) / "data" / "test.db"
            theme_folder = Path(folder) / "community themes"
            with (
                patch.object(database, "DB_PATH", profile_path),
                patch.object(theme, "COMMUNITY_THEME_DIR", theme_folder),
            ):
                database.init_db()
                page = SettingsPage()
                self.assertTrue(page.community_theme_editor.isHidden())
                page.community_theme_toggle.click()
                self.assertFalse(page.community_theme_editor.isHidden())
                self.assertEqual(
                    page.community_theme_toggle.text(),
                    "Hide custom settings",
                )
                page.community_theme_toggle.click()
                self.assertTrue(page.community_theme_editor.isHidden())
                self.assertGreaterEqual(
                    page.start_page_box.findData("focus"),
                    0,
                )
                self.assertGreaterEqual(
                    page.start_page_box.findData("calendar"),
                    0,
                )
                page.community_theme_name.setText("Soft Blue")
                for key, _label, _token in COMMUNITY_COLOR_FIELDS:
                    page.community_color_inputs[key].setText("#5080A0")

                page._save_new_community_theme()

                self.assertTrue((theme_folder / "soft-blue.json").is_file())
                self.assertEqual(get_pref("theme"), "community:soft-blue")
                self.assertEqual(
                    page.theme_box.currentData(),
                    "community:soft-blue",
                )
                self.assertIn(
                    "Saved soft-blue.json",
                    page.community_theme_status.text(),
                )


if __name__ == "__main__":
    unittest.main()
