import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from icalendar import Calendar
from PySide6.QtCore import QDate
from PySide6.QtWidgets import QApplication

import database
from calendar_service import (
    CalendarFeedError,
    add_calendar_event,
    add_calendar_feed,
    add_monthly_subscription,
    edit_monthly_subscription,
    disconnect_calendar_feeds,
    events_for_range,
    export_ics_calendar,
    export_subscriptions_csv,
    import_ics_calendar,
    import_subscriptions_csv,
    list_calendar_ics_sources,
    monthly_subscriptions,
    normalize_calendar_feed_url,
    pause_monthly_subscription,
    remove_calendar_event,
    remove_ics_calendar,
    sync_calendar_feed,
    update_calendar_event,
)
from pages.calendar import CalendarEventDialog, CalendarPage


ICS_WITH_RECURRING_EVENTS = b"""BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:weekly@example.test
DTSTART:20261202T090000
DTEND:20261202T100000
RRULE:FREQ=WEEKLY;COUNT=3
SUMMARY:Weekly review
END:VEVENT
BEGIN:VEVENT
UID:holiday@example.test
DTSTART;VALUE=DATE:20261205
DTEND;VALUE=DATE:20261206
SUMMARY:Family day
END:VEVENT
END:VCALENDAR
"""


class CalendarTests(unittest.TestCase):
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

    def test_local_event_crud_and_date_range_filtering(self):
        event_id = add_calendar_event(
            "Planning",
            "Bring notes",
            "2026-12-03T09:00",
            "2026-12-03T10:00",
            False,
            "Office",
            "https://example.test/plan",
            15,
            "#123456",
        )
        add_calendar_event(
            "Family day",
            "",
            "2026-12-04",
            "2026-12-05",
            True,
        )

        self.assertEqual(
            [event["title"] for event in events_for_range(date(2026, 12, 3), date(2026, 12, 3))],
            ["Planning"],
        )
        stored = database.list_calendar_events()[0]
        self.assertEqual(stored["location"], "Office")
        self.assertEqual(stored["url"], "https://example.test/plan")
        self.assertEqual(stored["reminder_minutes"], 15)
        self.assertEqual(stored["color"], "#123456")
        update_calendar_event(
            event_id,
            "Updated planning",
            "",
            "2026-12-03T11:00",
            "2026-12-03T12:00",
            False,
            "Home",
            "",
            None,
            "",
        )
        remove_calendar_event(event_id)
        self.assertEqual(
            [event["title"] for event in events_for_range(date(2026, 12, 3), date(2026, 12, 3))],
            [],
        )
        self.assertEqual(
            [event["title"] for event in events_for_range(date(2026, 12, 4), date(2026, 12, 4))],
            ["Family day"],
        )

    def test_ics_import_expands_recurring_and_all_day_events(self):
        source_id = import_ics_calendar("family.ics", ICS_WITH_RECURRING_EVENTS)

        events = events_for_range(date(2026, 12, 1), date(2026, 12, 31))
        self.assertEqual(
            [event["title"] for event in events],
            ["Weekly review", "Family day", "Weekly review", "Weekly review"],
        )
        self.assertTrue(
            next(event for event in events if event["title"] == "Family day")["all_day"]
        )
        self.assertEqual(list_calendar_ics_sources()[0]["id"], source_id)
        with self.assertRaisesRegex(ValueError, "already imported"):
            import_ics_calendar("duplicate.ics", ICS_WITH_RECURRING_EVENTS)

    def test_ics_import_rejects_invalid_calendar_data(self):
        with self.assertRaisesRegex(ValueError, "valid iCalendar"):
            import_ics_calendar("invalid.ics", b"not a calendar")
        with self.assertRaisesRegex(ValueError, "no events"):
            import_ics_calendar(
                "empty.ics",
                b"BEGIN:VCALENDAR\nVERSION:2.0\nEND:VCALENDAR\n",
            )
        with self.assertRaisesRegex(ValueError, "invalid recurrence rule"):
            import_ics_calendar(
                "bad-rule.ics",
                b"""BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:bad-rule@example.test
DTSTART:20261202T090000
RRULE:FREQ=NOPE
SUMMARY:Invalid recurrence
END:VEVENT
END:VCALENDAR
""",
            )

    def test_export_contains_local_events_with_stable_uids(self):
        add_calendar_event(
            "Export test",
            "Calendar description",
            "2026-12-03T09:00",
            "2026-12-03T10:00",
        )
        with tempfile.TemporaryDirectory() as folder:
            path = export_ics_calendar(Path(folder) / "events.ics")
            calendar = Calendar.from_ical(path.read_bytes())

        exported = calendar.walk("VEVENT")
        self.assertEqual(len(exported), 1)
        self.assertEqual(str(exported[0].get("summary")), "Export test")
        self.assertIn("@secondbrain.local", str(exported[0].get("uid")))

    def test_export_preserves_event_details_and_reminder(self):
        add_calendar_event(
            "Dentist",
            "Bring insurance card",
            "2026-12-03T09:00",
            "2026-12-03T10:00",
            False,
            "Main Street",
            "https://example.test/appointment",
            30,
            "#345678",
        )
        with tempfile.TemporaryDirectory() as folder:
            path = export_ics_calendar(Path(folder) / "events.ics")
            exported = Calendar.from_ical(path.read_bytes()).walk("VEVENT")[0]

        self.assertEqual(str(exported.get("location")), "Main Street")
        self.assertEqual(str(exported.get("url")), "https://example.test/appointment")
        alarm = next(part for part in exported.subcomponents if part.name == "VALARM")
        self.assertEqual(alarm.decoded("trigger").total_seconds(), -1800)

    def test_subscription_occurrences_clamp_month_end_and_can_be_paused(self):
        subscription_id = add_monthly_subscription(
            "Internet", 7599, "2027-01-31"
        )

        february = events_for_range(date(2027, 2, 1), date(2027, 2, 28))
        march = events_for_range(date(2027, 3, 1), date(2027, 3, 31))
        self.assertEqual(february[0]["starts_at"], "2027-02-28")
        self.assertEqual(march[0]["starts_at"], "2027-03-31")
        self.assertEqual(february[0]["amount_cents"], 7599)

        pause_monthly_subscription(subscription_id, True)
        self.assertEqual(events_for_range(date(2027, 4, 1), date(2027, 4, 30)), [])
        self.assertFalse(monthly_subscriptions()[0]["active"])

    def test_editing_subscription_does_not_create_an_extra_record(self):
        subscription_id = add_monthly_subscription(
            "Internet", 7599, "2027-01-31"
        )
        edit_monthly_subscription(subscription_id, "Fiber", 8999, "2027-02-15")

        subscriptions = monthly_subscriptions()
        self.assertEqual(len(subscriptions), 1)
        self.assertEqual(subscriptions[0]["id"], subscription_id)
        self.assertEqual(subscriptions[0]["name"], "Fiber")
        self.assertEqual(subscriptions[0]["amount_cents"], 8999)

    def test_subscription_csv_import_export_and_validation(self):
        imported = import_subscriptions_csv(
            b"name,amount,first_due_date,active\n"
            b"Streaming,12.99,2027-01-31,true\n"
            b"Cloud,2.50,2027-02-05,false\n"
        )
        self.assertEqual(len(imported), 2)
        self.assertEqual(
            [subscription["active"] for subscription in monthly_subscriptions()],
            [1, 0],
        )
        with tempfile.TemporaryDirectory() as folder:
            path = export_subscriptions_csv(Path(folder) / "subscriptions.csv")
            exported = path.read_text(encoding="utf-8")
        self.assertIn("Streaming,12.99,2027-01-31,true", exported)
        self.assertIn("Cloud,2.50,2027-02-05,false", exported)

        with self.assertRaisesRegex(ValueError, "valid first billing date"):
            import_subscriptions_csv(
                b"name,amount,first_due_date\nGym,9.99,2027-02-30\n"
            )
        self.assertEqual(len(monthly_subscriptions()), 2)

    def test_imports_orbit_subscription_export_with_metadata_and_archived_state(self):
        csv_data = b"""# Orbit Subscription Export
version,1.0
export_date,2026-12-04 13:25:21

# Summary
active_subscriptions,2
archived_subscriptions,1

# Subscriptions
name,category,price,billing_cycle,currency_code,purchase_date,is_free_trial,is_archived,reminder_setting,notes,logo_name
Music,Streaming,24.99,Month,USD,2026-08-28 13:34:50,false,false,oneDayBefore,,logo_music
"Phone, home",Phone,70.76,Month,USD,2026-09-06 13:41:00,false,false,oneDayBefore,"Bundle, included",logo_phone
Old service,Other,5.00,Month,USD,2026-01-10 10:00:00,false,true,oneDayBefore,,logo_old
"""
        imported = import_subscriptions_csv(csv_data)
        subscriptions = monthly_subscriptions()

        self.assertEqual(len(imported), 3)
        self.assertEqual(
            [(item["name"], item["amount_cents"], item["active"]) for item in subscriptions],
            [
                ("Music", 2499, 1),
                ("Phone, home", 7076, 1),
                ("Old service", 500, 0),
            ],
        )

    def test_webcal_and_markdown_link_normalize_to_https(self):
        url = (
            "webcal://[api.example.test/ical/calendar?partnerScope=Family&key=A%2Fvalue%3D]"
            "(http://api.example.test/ical/calendar?partnerScope=Family&key=A%2Fvalue%3D)"
        )

        self.assertEqual(
            normalize_calendar_feed_url(url),
            "https://api.example.test/ical/calendar?partnerScope=Family&key=A%2Fvalue%3D",
        )
        self.assertEqual(
            normalize_calendar_feed_url("webcal://api.example.test/calendar.ics"),
            "https://api.example.test/calendar.ics",
        )

    def test_calendar_feed_is_cached_and_refreshed_without_storing_url_in_database(self):
        initial_ics = b"""BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:feed-event@example.test
DTSTART:20261205T090000
DTEND:20261205T100000
SUMMARY:Family breakfast
END:VEVENT
END:VCALENDAR
"""
        refreshed_ics = initial_ics.replace(
            b"Family breakfast", b"Updated breakfast"
        )
        url = "webcal://calendar.example.test/family?key=private"

        def response_with(data):
            response = MagicMock()
            response.__enter__.return_value = response
            response.status_code = 200
            response.is_redirect = False
            response.headers = {}
            response.iter_content.return_value = iter((data,))
            return response

        with (
            patch(
                "calendar_service.socket.getaddrinfo",
                return_value=[(2, 1, 6, "", ("8.8.8.8", 443))],
            ),
            patch(
                "calendar_service.requests.get",
                side_effect=[response_with(initial_ics), response_with(refreshed_ics)],
            ),
            patch("calendar_service.keyring.set_password") as save_feed,
            patch(
                "calendar_service.keyring.get_password",
                return_value="https://calendar.example.test/family?key=private",
            ),
        ):
            source_id = add_calendar_feed("Family", url)
            sync_calendar_feed(source_id)

        source = database.get_calendar_ics_source(source_id)
        self.assertTrue(source["feed_account"])
        self.assertNotIn("key=private", str(source))
        self.assertTrue(source["last_synced_at"])
        save_feed.assert_called_once_with(
            "SecondBrain Calendar Feeds",
            source["feed_account"],
            "https://calendar.example.test/family?key=private",
        )
        self.assertEqual(
            events_for_range(date(2026, 12, 5), date(2026, 12, 5))[0]["title"],
            "Updated breakfast",
        )

    def test_calendar_feed_rejects_private_hosts_and_removal_clears_credential(self):
        with self.assertRaisesRegex(CalendarFeedError, "public internet"):
            add_calendar_feed("Private", "https://127.0.0.1/calendar.ics")

        source_id = database.add_calendar_ics_source(
            "Feed", b"sample", "feed-key-id"
        )
        with (
            patch("calendar_service.keyring.get_password", return_value="https://example.test"),
            patch("calendar_service.keyring.delete_password") as delete_feed,
        ):
            remove_ics_calendar(source_id)
        delete_feed.assert_called_once_with("SecondBrain Calendar Feeds", "feed-key-id")

    def test_reset_helper_clears_saved_feed_addresses_only(self):
        database.add_calendar_ics_source("Local file", b"calendar")
        database.add_calendar_ics_source("Web feed", b"calendar", "feed-key-id")
        with (
            patch(
                "calendar_service.keyring.get_password",
                return_value="https://calendar.example.test/feed",
            ),
            patch("calendar_service.keyring.delete_password") as delete_feed,
        ):
            removed = disconnect_calendar_feeds()

        self.assertEqual(removed, 1)
        delete_feed.assert_called_once_with("SecondBrain Calendar Feeds", "feed-key-id")

    def test_page_defaults_to_apple_and_shows_selected_day_events(self):
        today = date.today().isoformat()
        add_calendar_event(
            "Today event",
            "",
            f"{today}T09:00",
            f"{today}T10:00",
        )
        page = CalendarPage()

        self.assertEqual(page.provider_box.currentData(), "apple")
        self.assertIn("account sign-in is not connected", page.provider_status.text())
        self.assertEqual(page.event_list.count(), 1)
        self.assertIn("Today event", page.event_list.item(0).text())
        page.provider_box.setCurrentIndex(page.provider_box.findData("familywall"))
        self.assertIn("Paste a FamilyWall webcal:// link", page.provider_status.text())
        page.close()

    def test_imported_calendar_events_are_read_only(self):
        today = date.today().strftime("%Y%m%d")
        ics = (
            "BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\n"
            "UID:imported@example.test\n"
            f"DTSTART:{today}T090000\nDTEND:{today}T100000\n"
            "SUMMARY:Imported event\nEND:VEVENT\nEND:VCALENDAR\n"
        ).encode("ascii")
        import_ics_calendar("imported.ics", ics)
        page = CalendarPage()
        page.event_list.setCurrentRow(0)

        self.assertIn("read-only", page.event_list.item(0).text())
        self.assertFalse(page.edit_event_button.isEnabled())
        self.assertFalse(page.remove_event_button.isEnabled())
        page.close()

    def test_subscription_appears_in_selected_day_agenda(self):
        today = date.today().isoformat()
        add_monthly_subscription("Music", 1099, today)
        page = CalendarPage()
        page.event_list.setCurrentRow(0)

        self.assertIn("$10.99", page.event_list.item(0).text())
        self.assertTrue(page.edit_event_button.isEnabled())
        self.assertFalse(page.remove_event_button.isEnabled())
        page.close()

    def test_all_day_event_dialog_uses_an_exclusive_end_date(self):
        dialog = CalendarEventDialog(selected_date=QDate(2026, 12, 3))
        dialog.title_input.setText("All day test")
        dialog.all_day.setChecked(True)
        dialog._accept_if_valid()

        self.assertEqual(
            dialog.event_values(),
            ("All day test", "", "2026-12-03", "2026-12-04", True, "", "", None, ""),
        )
        dialog.close()


if __name__ == "__main__":
    unittest.main()
