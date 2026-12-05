import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt

import database
from database import get_pref, set_pref
from main_window import MainWindow, _NavigationOrderDialog


class NavigationOrderTests(unittest.TestCase):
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
        set_pref("onboarding_complete", "1")

    def test_navigation_order_dialog_returns_reordered_page_names(self):
        names = MainWindow.PAGE_NAMES
        dialog = _NavigationOrderDialog(names, MainWindow.PAGE_LABELS, list(names))
        email_index = next(
            index
            for index in range(dialog.items.count())
            if dialog.items.item(index).data(Qt.ItemDataRole.UserRole) == "email"
        )
        item = dialog.items.takeItem(email_index)
        dialog.items.insertItem(0, item)

        order = dialog.ordered_names()
        self.assertEqual(order[0], "email")
        self.assertEqual(set(order), set(names))

    def test_main_window_persists_custom_navigation_order(self):
        order = [
            "email",
            "dashboard",
            "music",
            "tasks",
            "notes",
            "shifts",
            "settings",
        ]
        set_pref("navigation_order", json.dumps(order))
        with (
            patch("pages.email.has_gmail_credentials", return_value=False),
            patch("pages.music.has_spotify_credentials", return_value=False),
        ):
            window = MainWindow()

        expected_order = order + ["calendar", "focus"]
        self.assertEqual(window.nav_order, expected_order)
        self.assertEqual(
            [
                window.nav_layout.itemAt(index).widget().accessibleName()
                for index in range(window.nav_layout.count())
            ],
            [
                MainWindow.PAGE_LABELS[MainWindow.PAGE_NAMES.index(name)]
                for name in expected_order
            ],
        )
        self.assertEqual(get_pref("navigation_order"), json.dumps(order))
        window.close()

    def test_calendar_can_be_selected_as_the_start_page(self):
        set_pref("start_page", "calendar")
        with (
            patch("pages.email.has_gmail_credentials", return_value=False),
            patch("pages.music.has_spotify_credentials", return_value=False),
        ):
            window = MainWindow()

        self.assertIs(window.panel.currentWidget(), window.calendar)
        self.assertEqual(window.nav_buttons_by_name["calendar"].accessibleName(), "Calendar")
        if window._page_animation:
            animation = window._page_animation
            animation.stop()
            window._finish_page_transition(window._animated_page, animation)
        window.close()

    def test_new_user_sees_only_setup_until_finishing(self):
        set_pref("onboarding_complete", "0")
        with (
            patch("pages.email.has_gmail_credentials", return_value=False),
            patch("pages.music.has_spotify_credentials", return_value=False),
        ):
            window = MainWindow()

        self.assertIs(window.panel.currentWidget(), window.startup_page)
        self.assertFalse(window.startup_button.isHidden())
        self.assertTrue(all(button.isHidden() for button in window.nav_buttons))

        window.startup_page.name_input.setText("Alex")
        window.startup_page.wage_input.setText("21.50")
        window.startup_page.weather_location_input.setText("Austin, Texas")
        window.startup_page.finish_button.click()

        self.assertEqual(get_pref("onboarding_complete"), "1")
        self.assertEqual(database.get_display_name(), "Alex")
        self.assertEqual(database.get_hourly_wage(), 21.5)
        self.assertEqual(get_pref("weather_location"), "Austin, Texas")
        self.assertIs(window.panel.currentWidget(), window.dashboard)
        self.assertTrue(window.startup_button.isHidden())
        self.assertTrue(all(not button.isHidden() for button in window.nav_buttons))
        if window._page_animation:
            animation = window._page_animation
            animation.stop()
            window._finish_page_transition(window._animated_page, animation)
        window.close()

    def test_page_changes_use_a_short_fade_and_replace_interrupted_fades(self):
        with (
            patch("pages.email.has_gmail_credentials", return_value=False),
            patch("pages.music.has_spotify_credentials", return_value=False),
        ):
            window = MainWindow()

        focus_index = MainWindow.PAGE_NAMES.index("focus")
        window._show_page(focus_index)
        first_animation = window._page_animation
        self.assertIs(window.panel.currentWidget(), window.focus)
        self.assertEqual(first_animation.duration(), 170)
        self.assertIsNotNone(window.focus.graphicsEffect())

        window._show_page(0)
        self.assertIs(window.panel.currentWidget(), window.dashboard)
        self.assertIsNone(window.focus.graphicsEffect())
        self.assertEqual(window._page_animation.duration(), 170)
        current_animation = window._page_animation
        current_animation.stop()
        window._finish_page_transition(window._animated_page, current_animation)
        window.close()

    def test_sidebar_width_uses_a_short_animation_when_toggled(self):
        with (
            patch("pages.email.has_gmail_credentials", return_value=False),
            patch("pages.music.has_spotify_credentials", return_value=False),
        ):
            window = MainWindow()

        window._toggle_sidebar()
        self.assertIsNotNone(window._sidebar_animation)
        self.assertEqual(window._sidebar_animation.duration(), 160)
        QTest.qWait(250)
        self.assertEqual(window.sidebar.width(), 78)

        window._toggle_sidebar()
        QTest.qWait(250)
        self.assertEqual(window.sidebar.width(), 260)
        window.close()


if __name__ == "__main__":
    unittest.main()
