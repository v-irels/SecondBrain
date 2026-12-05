import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QStyleOptionViewItem

import database
from database import add_shift, cache_emails, list_all_tasks
from pages.dashboard import DashboardPage


class DashboardTests(unittest.TestCase):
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

    def test_quick_capture_saves_task_and_refreshes_dashboard(self):
        dashboard = DashboardPage()
        dashboard.quick_task_input.setText("Prepare weekly plan")

        dashboard._quick_add_task()

        self.assertEqual(list_all_tasks()[0]["title"], "Prepare weekly plan")
        self.assertEqual(dashboard.task_value.text(), "1")
        self.assertEqual(dashboard.task_list.item(0).text(), "Prepare weekly plan")
        self.assertEqual(dashboard.quick_status.text(), "Added to your task list.")

    def test_week_strip_summarizes_scheduled_hours_on_the_correct_day(self):
        today = date.today()
        add_shift(today.isoformat(), "09:00", "14:00")
        dashboard = DashboardPage()

        day_button = dashboard.week_buttons[today.weekday()]

        self.assertIn(today.strftime("%a"), day_button.text())
        self.assertIn("9a–2p", day_button.text())
        self.assertTrue(day_button.property("hasShift"))
        self.assertTrue(day_button.property("today"))

    def test_email_preview_stays_compact_and_accessible(self):
        cache_emails(
            [
                {
                    "uid": "message_1",
                    "sender": "Alex Example <alex@example.com>",
                    "subject": "A useful subject",
                    "received_at": "2026-12-03T10:00:00+00:00",
                    "preview": "A short preview of the message.",
                    "important": True,
                },
                {
                    "uid": "old_message",
                    "sender": "Alex Example <alex@example.com>",
                    "subject": "An older subject",
                    "received_at": "2026-12-03T08:00:00+00:00",
                    "preview": "An older preview.",
                    "important": False,
                },
            ]
        )
        dashboard = DashboardPage(
            new_email_since="2026-12-03T09:00:00+00:00"
        )
        item = dashboard.email_list.item(0)
        delegate = dashboard.email_list.itemDelegate()

        self.assertEqual(
            delegate.sizeHint(QStyleOptionViewItem(), dashboard.email_list.model().index(0, 0)).height(),
            54,
        )
        accessible_text = item.data(Qt.ItemDataRole.AccessibleTextRole)
        self.assertIn("A useful subject", accessible_text)
        self.assertIn("A short preview", accessible_text)
        self.assertEqual(dashboard.email_value.text(), "1")
        self.assertEqual(dashboard.email_list.count(), 1)
        self.assertEqual(item.data(Qt.ItemDataRole.UserRole), "message_1")

    def test_dashboard_can_be_edited_and_saved_inline(self):
        dashboard = DashboardPage()
        dashboard.edit_dashboard_button.click()
        task_index = dashboard.edit_widget_box.findData("tasks")
        dashboard.edit_widget_box.setCurrentIndex(task_index)
        dashboard.move_widget_up_button.click()

        self.assertEqual(
            [entry["id"] for entry in dashboard._dashboard_configuration][1],
            "tasks",
        )
        dashboard.edit_widget_width.setCurrentIndex(
            dashboard.edit_widget_width.findData("full")
        )
        self.assertEqual(
            dashboard.widget_grid.getItemPosition(
                dashboard.widget_grid.indexOf(dashboard.task_card)
            )[3],
            2,
        )
        dashboard.edit_widget_height.setCurrentIndex(
            dashboard.edit_widget_height.findData("small")
        )
        self.assertEqual(dashboard.task_list.maximumHeight(), 60)
        self.assertEqual(dashboard.task_card.maximumHeight(), 130)
        self.assertEqual(dashboard.task_card.minimumHeight(), 130)
        dashboard.toggle_widget_visibility_button.click()
        self.assertTrue(dashboard.task_card.isHidden())
        dashboard.add_widget_box.setCurrentIndex(
            dashboard.add_widget_box.findData("tasks")
        )
        dashboard.add_widget_button.click()

        task = next(
            entry
            for entry in dashboard._dashboard_configuration
            if entry["id"] == "tasks"
        )
        self.assertTrue(task["visible"])
        self.assertEqual(task["width"], "full")
        self.assertEqual(task["height"], "small")
        self.assertFalse(dashboard.task_card.isHidden())
        self.assertIn('"id": "tasks"', database.get_pref("dashboard_layout", ""))
        self.assertFalse(dashboard.dashboard_editor.isHidden())

    def test_dashboard_metrics_stay_inside_their_card(self):
        dashboard = DashboardPage()
        self.assertEqual(dashboard.metrics_card.layout().count(), 1)

    def test_dashboard_layout_corrupt_preference_falls_back_to_all_widgets(self):
        from database import set_pref

        set_pref("dashboard_layout", "{bad json")
        dashboard = DashboardPage()
        self.assertEqual(len(dashboard._dashboard_configuration), 6)
        self.assertTrue(all(entry["visible"] for entry in dashboard._dashboard_configuration))

    def test_dashboard_migrates_saved_sizes_to_independent_dimensions(self):
        from database import set_pref

        set_pref(
            "dashboard_layout",
            '[{"id":"tasks","size":"compact"},{"id":"weather","size":"wide"}]',
        )
        dashboard = DashboardPage()
        tasks = next(
            entry for entry in dashboard._dashboard_configuration
            if entry["id"] == "tasks"
        )
        weather = next(
            entry for entry in dashboard._dashboard_configuration
            if entry["id"] == "weather"
        )

        self.assertEqual((tasks["width"], tasks["height"]), ("half", "small"))
        self.assertEqual((weather["width"], weather["height"]), ("full", "large"))

    def test_dashboard_ignores_invalid_saved_widget_dimensions(self):
        from database import set_pref

        set_pref(
            "dashboard_layout",
            '[{"id":[],"size":"wide"},{"id":"tasks","size":[],"width":[]}]',
        )
        dashboard = DashboardPage()
        tasks = next(
            entry for entry in dashboard._dashboard_configuration
            if entry["id"] == "tasks"
        )

        self.assertEqual((tasks["width"], tasks["height"]), ("half", "medium"))

    def test_weather_forecast_cards_keep_a_readable_minimum_height(self):
        database.set_pref("weather_location", "Austin, TX")
        database.set_pref("weather_unit", "fahrenheit")
        dashboard = DashboardPage()
        dashboard._weather_request_key = ("austin, tx", "fahrenheit")
        dashboard._weather_loaded(
            {
                "unit": "fahrenheit",
                "location": "Austin, Texas",
                "current": {
                    "temperature": 70,
                    "apparent_temperature": 69,
                    "description": "Clear",
                },
                "hours": [
                    {
                        "time": f"2026-12-03T{hour:02d}:00",
                        "temperature": 70 - index,
                        "description": "Partly cloudy",
                        "precipitation_probability": 10,
                    }
                    for index, hour in enumerate(range(12, 18))
                ],
            }
        )

        self.assertEqual(dashboard.weather_hours_layout.count(), 6)
        self.assertGreaterEqual(dashboard.weather_hours_host.minimumHeight(), 102)
        for index in range(dashboard.weather_hours_layout.count()):
            self.assertGreaterEqual(
                dashboard.weather_hours_layout.itemAt(index).widget().minimumHeight(),
                92,
            )

    def test_dashboard_shift_summary_does_not_show_hourly_pay(self):
        dashboard = DashboardPage()
        self.assertFalse(hasattr(dashboard, "shift_pay"))


if __name__ == "__main__":
    unittest.main()
