from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database


class DatabaseStorageTests(unittest.TestCase):
    def test_existing_database_is_copied_to_the_per_user_data_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            legacy = root / "legacy.db"
            data_dir = root / "profile" / "data"
            target = data_dir / "secondbrain.db"
            with closing(sqlite3.connect(legacy)) as conn:
                conn.execute(
                    "CREATE TABLE preferences (key TEXT PRIMARY KEY, value TEXT)"
                )
                conn.execute(
                    "INSERT INTO preferences (key, value) VALUES ('display_name', 'Alex')"
                )
                conn.commit()

            with (
                patch.object(database, "DB_PATH", target),
                patch.object(database, "DEFAULT_DATA_DIR", data_dir),
                patch.object(database, "LEGACY_DB_PATH", legacy),
            ):
                database.init_db()
                self.assertEqual(database.get_display_name(), "Alex")
                self.assertEqual(database.get_pref("onboarding_complete"), "1")

            self.assertTrue(legacy.is_file())
            self.assertTrue(target.is_file())

    def test_backup_and_restore_preserve_user_data(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db_path = root / "profile" / "secondbrain.db"
            backup = root / "backup.db"
            with patch.object(database, "DB_PATH", db_path):
                database.init_db()
                database.add_note("Saved before backup")
                database.add_shift("2026-03-09", "09:00", "17:00")
                database.add_calendar_event(
                    "Calendar backup",
                    "",
                    "2026-03-09T10:00",
                    "2026-03-09T11:00",
                )
                database.add_subscription("Backup subscription", 1299, "2026-03-12")
                database.add_calendar_ics_source("import.ics", b"sample calendar")
                database.add_schedule_import(
                    "schedule.png",
                    b"fake image bytes",
                    "Jordan Monday 9:00 AM - 5:00 PM",
                )
                database.backup_database(backup)
                database.add_note("Added after backup")
                database.add_shift("2026-03-10", "10:00", "18:00")

                database.restore_database(backup)
                notes = database.list_notes()
                shifts = database.list_shifts("2026-03-09", "2026-03-15")
                calendar_events = database.list_calendar_events()
                subscriptions = database.list_subscriptions()
                calendar_sources = database.list_calendar_ics_sources()
                imports = database.list_schedule_imports()
                image = database.get_schedule_import_image(imports[0]["id"])

            self.assertEqual([note["body"] for note in notes], ["Saved before backup"])
            self.assertEqual(len(shifts), 1)
            self.assertEqual(shifts[0]["start_time"], "09:00")
            self.assertEqual(calendar_events[0]["title"], "Calendar backup")
            self.assertEqual(subscriptions[0]["name"], "Backup subscription")
            self.assertEqual(calendar_sources[0]["filename"], "import.ics")
            self.assertEqual(bytes(image["image_data"]), b"fake image bytes")

    def test_reset_personal_data_clears_profile_and_keeps_database_schema(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "profile" / "secondbrain.db"
            with patch.object(database, "DB_PATH", db_path):
                database.init_db()
                database.set_display_name("Alex")
                database.set_hourly_wage(22.5)
                database.add_task("Finish setup")
                database.add_note("Private note")
                database.add_shift("2026-03-09", "09:00", "17:00")
                database.add_calendar_event(
                    "Private event",
                    "",
                    "2026-03-09T09:00",
                    "2026-03-09T10:00",
                )
                database.add_subscription("Private subscription", 1000, "2026-03-15")
                database.add_calendar_ics_source("private.ics", b"calendar")
                database.add_schedule_import("shift.png", b"image", "recognized text")
                database.replace_cached_emails(
                    [
                        {
                            "uid": "mail-1",
                            "sender": "sender@example.com",
                            "subject": "Subject",
                            "received_at": "2026-03-09T10:00:00+00:00",
                        }
                    ]
                )

                database.reset_personal_data()

                with database.get_connection() as conn:
                    version = conn.execute(
                        "SELECT value FROM app_metadata WHERE key='db_version'"
                    ).fetchone()["value"]
                self.assertEqual(database.get_display_name(), "")
                self.assertEqual(database.get_hourly_wage(), 0)
                self.assertEqual(database.list_all_tasks(), [])
                self.assertEqual(database.list_notes(), [])
                self.assertEqual(database.list_shifts("2026-03-09", "2026-03-15"), [])
                self.assertEqual(database.list_calendar_events(), [])
                self.assertEqual(database.list_subscriptions(), [])
                self.assertEqual(database.list_calendar_ics_sources(), [])
                self.assertEqual(database.list_schedule_imports(), [])
                self.assertEqual(database.list_cached_emails(), [])

            self.assertEqual(version, "9")

    def test_new_database_starts_with_onboarding_incomplete(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "profile" / "secondbrain.db"
            with patch.object(database, "DB_PATH", db_path):
                database.init_db()

                self.assertEqual(database.get_pref("onboarding_complete"), "0")

                with database.get_connection() as conn:
                    version = conn.execute(
                        "SELECT value FROM app_metadata WHERE key='db_version'"
                    ).fetchone()["value"]
            self.assertEqual(version, "9")

    def test_v6_database_migrates_calendar_event_and_feed_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "profile" / "secondbrain.db"
            db_path.parent.mkdir(parents=True)
            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute(
                    "CREATE TABLE app_metadata (key TEXT PRIMARY KEY, value TEXT)"
                )
                conn.execute(
                    "INSERT INTO app_metadata (key, value) VALUES ('db_version', '6')"
                )
                conn.execute(
                    """CREATE TABLE calendar_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        title TEXT NOT NULL,
                        description TEXT NOT NULL DEFAULT '',
                        starts_at TEXT NOT NULL,
                        ends_at TEXT NOT NULL,
                        all_day INTEGER NOT NULL DEFAULT 0,
                        ical_uid TEXT NOT NULL UNIQUE,
                        created_at TEXT NOT NULL
                    )"""
                )
                conn.execute(
                    """CREATE TABLE calendar_ics_sources (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        filename TEXT NOT NULL,
                        calendar_data BLOB NOT NULL,
                        imported_at TEXT NOT NULL
                    )"""
                )
                conn.commit()
            with patch.object(database, "DB_PATH", db_path):
                database.init_db()
                with database.get_connection() as conn:
                    columns = {
                        row["name"]
                        for row in conn.execute(
                            "PRAGMA table_info(calendar_events)"
                        ).fetchall()
                    }
                    feed_columns = {
                        row["name"]
                        for row in conn.execute(
                            "PRAGMA table_info(calendar_ics_sources)"
                        ).fetchall()
                    }
                    version = conn.execute(
                        "SELECT value FROM app_metadata WHERE key='db_version'"
                    ).fetchone()["value"]

            self.assertTrue(
                {"location", "url", "reminder_minutes", "color"}.issubset(columns)
            )
            self.assertTrue(
                {"feed_account", "last_synced_at"}.issubset(feed_columns)
            )
            self.assertEqual(version, "9")

    def test_shift_validation_rejects_equal_times(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "profile" / "secondbrain.db"
            with patch.object(database, "DB_PATH", db_path):
                database.init_db()
                with self.assertRaises(ValueError):
                    database.add_shift("2026-03-09", "09:00", "09:00")

    def test_v4_database_migrates_cached_email_importance(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "profile" / "secondbrain.db"
            db_path.parent.mkdir(parents=True)
            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute(
                    "CREATE TABLE app_metadata (key TEXT PRIMARY KEY, value TEXT)"
                )
                conn.execute(
                    "INSERT INTO app_metadata (key, value) VALUES ('db_version', '4')"
                )
                conn.execute(
                    """CREATE TABLE email_cache (
                       uid TEXT PRIMARY KEY, sender TEXT NOT NULL, subject TEXT NOT NULL,
                       received_at TEXT NOT NULL, preview TEXT NOT NULL DEFAULT '')"""
                )
                conn.execute(
                    """INSERT INTO email_cache
                       (uid, sender, subject, received_at, preview)
                       VALUES ('mail-1', 'sender@example.com', 'Subject', '2026-12-03', 'Preview')"""
                )
                conn.commit()

            with patch.object(database, "DB_PATH", db_path):
                database.init_db()
                email = database.list_cached_emails()[0]

            self.assertEqual(email["uid"], "mail-1")
            self.assertEqual(email["important"], 0)

    def test_restore_rejects_non_secondbrain_database(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db_path = root / "profile" / "secondbrain.db"
            invalid_backup = root / "unrelated.db"
            with closing(sqlite3.connect(invalid_backup)) as conn:
                conn.execute("CREATE TABLE unrelated (value TEXT)")
                conn.commit()

            with patch.object(database, "DB_PATH", db_path):
                database.init_db()
                with self.assertRaises(sqlite3.DatabaseError):
                    database.restore_database(invalid_backup)


if __name__ == "__main__":
    unittest.main()
