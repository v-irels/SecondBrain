"""Local SQLite storage for SecondBrain. Includes version control and advanced task management."""

from contextlib import closing, contextmanager
import os
import re
import sqlite3
from pathlib import Path
from urllib.parse import urlparse
import datetime
from uuid import uuid4

# --- Timezone Setup (Requires dateutil) ---
try:
    from dateutil import tz
    CHICAGO_TZ = tz.gettz('America/Chicago')
except ImportError:
    print("Warning: python-dateutil not installed. Using naive datetime objects.")
    CHICAGO_TZ = None

DEFAULT_DATA_DIR = (
    Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    / "SecondBrain"
    / "data"
)
DATA_DIR = Path(os.environ.get("SECONDBRAIN_DATA_DIR", DEFAULT_DATA_DIR)).expanduser()
DB_PATH = DATA_DIR / "secondbrain.db"
LEGACY_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "secondbrain.db"


def _migrate_legacy_database() -> None:
    if DB_PATH != DEFAULT_DATA_DIR / "secondbrain.db":
        return
    if DB_PATH.exists() or not LEGACY_DB_PATH.is_file():
        return

    with closing(sqlite3.connect(LEGACY_DB_PATH)) as source:
        integrity = source.execute("PRAGMA quick_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise sqlite3.DatabaseError(
                f"The existing database at {LEGACY_DB_PATH} failed its integrity check."
            )
        with closing(sqlite3.connect(DB_PATH)) as destination:
            source.backup(destination)


def now_iso() -> str:
    """Returns current time in ISO format with timezone info."""
    if CHICAGO_TZ:
        return datetime.datetime.now(CHICAGO_TZ).strftime("%Y-%m-%dT%H:%M:%S")
    else:
        return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


# --- Schema Definition ---

def _table_exists(conn, name: str) -> bool:
    """Returns True if a table with this name already exists in the database."""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def _column_exists(conn, table: str, column: str) -> bool:
    return any(
        row["name"] == column
        for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    )


SCHEMA = (
    """CREATE TABLE IF NOT EXISTS preferences (key TEXT PRIMARY KEY, value TEXT)""",
    """CREATE TABLE IF NOT EXISTS notes (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           body TEXT NOT NULL,
           created_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS tasks (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           title TEXT NOT NULL,
           done INTEGER NOT NULL DEFAULT 0,
           created_at TEXT,
           due_date TEXT NULL)""",
    """CREATE TABLE IF NOT EXISTS messages (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           role TEXT NOT NULL,
           body TEXT NOT NULL,
           created_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS email_cache (
           uid TEXT PRIMARY KEY,
           sender TEXT NOT NULL,
           subject TEXT NOT NULL,
           received_at TEXT NOT NULL,
           preview TEXT NOT NULL DEFAULT '',
           important INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS shifts (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           shift_date TEXT NOT NULL,
           start_time TEXT NOT NULL,
           end_time TEXT NOT NULL,
           created_at TEXT NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS shifts_date_idx ON shifts (shift_date, start_time)""",
    """CREATE TABLE IF NOT EXISTS calendar_events (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           title TEXT NOT NULL,
           description TEXT NOT NULL DEFAULT '',
           starts_at TEXT NOT NULL,
           ends_at TEXT NOT NULL,
           all_day INTEGER NOT NULL DEFAULT 0,
           location TEXT NOT NULL DEFAULT '',
           url TEXT NOT NULL DEFAULT '',
           reminder_minutes INTEGER NULL,
           color TEXT NOT NULL DEFAULT '',
           ical_uid TEXT NOT NULL UNIQUE,
           created_at TEXT NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS calendar_events_start_idx
       ON calendar_events (starts_at)""",
    """CREATE TABLE IF NOT EXISTS calendar_ics_sources (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           filename TEXT NOT NULL,
           calendar_data BLOB NOT NULL,
           feed_account TEXT NOT NULL DEFAULT '',
           last_synced_at TEXT NULL,
           imported_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS subscriptions (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           name TEXT NOT NULL,
           amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
           first_due_date TEXT NOT NULL,
           active INTEGER NOT NULL DEFAULT 1,
           created_at TEXT NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS subscriptions_active_idx
       ON subscriptions (active, first_due_date)""",
    """CREATE TABLE IF NOT EXISTS schedule_imports (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           filename TEXT NOT NULL,
           image_data BLOB NOT NULL,
           ocr_text TEXT NOT NULL DEFAULT '',
           imported_at TEXT NOT NULL)""",
)


# --- Connection Management (Optimized for Setup vs. Usage) ---

@contextmanager
def get_connection():
    """Context manager for general application read/write operations."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception as e:
        print(f"Transaction failed: {e}")
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    """Initializes database schema with version control by manually managing connection lifecycle."""
    print("Initializing Database Schema...")
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    _migrate_legacy_database()
    fresh_database = not DB_PATH.exists()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        # Create the current tables up front, so a brand-new database is usable
        # before any migration runs. All statements are IF NOT EXISTS, so this is
        # a no-op on an existing database.
        for stmt in SCHEMA:
            conn.execute(stmt)

        # Metadata is the version tracker, so it goes first.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS app_metadata (key TEXT PRIMARY KEY, value TEXT);
        """)
        conn.commit()

        # 2. Check current version and run migrations
        version_row = conn.execute("SELECT * FROM app_metadata WHERE key = 'db_version'").fetchone()
        current_version = int(version_row[1]) if version_row else 0

        print(f"Database detected at version: {current_version}. Starting migrations...")

        if current_version < 2:
            migrate_v1_to_v2(conn)
            # Update version marker and commit immediately to lock in the new state.
            conn.execute("INSERT OR REPLACE INTO app_metadata (key, value) VALUES (?, ?)", ("db_version", "2"))
            conn.commit()
            current_version = 2

        if current_version < 3:
            conn.execute(
                "INSERT OR REPLACE INTO app_metadata (key, value) VALUES (?, ?)",
                ("db_version", "3"),
            )
            conn.commit()
            current_version = 3

        if current_version < 4:
            conn.execute(
                "INSERT OR REPLACE INTO app_metadata (key, value) VALUES (?, ?)",
                ("db_version", "4"),
            )
            conn.commit()
            current_version = 4

        if current_version < 5:
            if not _column_exists(conn, "email_cache", "important"):
                conn.execute(
                    "ALTER TABLE email_cache ADD COLUMN important INTEGER NOT NULL DEFAULT 0"
                )
            conn.execute(
                "INSERT OR REPLACE INTO app_metadata (key, value) VALUES (?, ?)",
                ("db_version", "5"),
            )
            conn.commit()
            current_version = 5

        if current_version < 6:
            conn.execute(
                "INSERT OR REPLACE INTO app_metadata (key, value) VALUES (?, ?)",
                ("db_version", "6"),
            )
            conn.commit()
            current_version = 6

        if current_version < 7:
            for name, declaration in (
                ("location", "TEXT NOT NULL DEFAULT ''"),
                ("url", "TEXT NOT NULL DEFAULT ''"),
                ("reminder_minutes", "INTEGER NULL"),
                ("color", "TEXT NOT NULL DEFAULT ''"),
            ):
                if not _column_exists(conn, "calendar_events", name):
                    conn.execute(
                        f"ALTER TABLE calendar_events ADD COLUMN {name} {declaration}"
                    )
            conn.execute(
                "INSERT OR REPLACE INTO app_metadata (key, value) VALUES (?, ?)",
                ("db_version", "7"),
            )
            conn.commit()
            current_version = 7

        if current_version < 8:
            for name, declaration in (
                ("feed_account", "TEXT NOT NULL DEFAULT ''"),
                ("last_synced_at", "TEXT NULL"),
            ):
                if not _column_exists(conn, "calendar_ics_sources", name):
                    conn.execute(
                        f"ALTER TABLE calendar_ics_sources ADD COLUMN {name} {declaration}"
                    )
            conn.execute(
                "INSERT OR REPLACE INTO app_metadata (key, value) VALUES (?, ?)",
                ("db_version", "8"),
            )
            conn.commit()
            current_version = 8

        if current_version < 9:
            conn.execute(
                "INSERT OR IGNORE INTO preferences (key, value) VALUES (?, ?)",
                ("onboarding_complete", "0" if fresh_database else "1"),
            )
            conn.execute(
                "INSERT OR REPLACE INTO app_metadata (key, value) VALUES (?, ?)",
                ("db_version", "9"),
            )
            conn.commit()

    finally:
        conn.close()


def backup_database(destination: str | Path) -> Path:
    """Writes a consistent SQLite backup without including OS credential-store tokens."""
    path = Path(destination).expanduser()
    if path.resolve() == DB_PATH.resolve():
        raise ValueError("Choose a backup file separate from the active database.")
    if not DB_PATH.is_file():
        init_db()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DB_PATH)) as source, closing(
        sqlite3.connect(path)
    ) as target:
        source.backup(target)
    return path


def restore_database(source_path: str | Path) -> None:
    """Validates and restores a SecondBrain database backup."""
    source_path = Path(source_path).expanduser()
    if not source_path.is_file():
        raise FileNotFoundError(f"Backup file not found: {source_path}")
    if source_path.resolve() == DB_PATH.resolve():
        raise ValueError("Choose a backup file separate from the active database.")

    required_tables = {"preferences", "notes", "tasks", "messages", "email_cache"}
    with closing(sqlite3.connect(source_path)) as source:
        integrity = source.execute("PRAGMA quick_check").fetchone()
        tables = {
            row[0]
            for row in source.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if not integrity or integrity[0] != "ok":
            raise sqlite3.DatabaseError("The selected backup failed its integrity check.")
        if not required_tables.issubset(tables):
            raise sqlite3.DatabaseError(
                "The selected file is not a complete SecondBrain database backup."
            )

        restore_path = DB_PATH.with_name(f"{DB_PATH.stem}.restore{DB_PATH.suffix}")
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(restore_path)) as destination:
            source.backup(destination)

    try:
        with closing(sqlite3.connect(restore_path)) as restored:
            integrity = restored.execute("PRAGMA quick_check").fetchone()
            if not integrity or integrity[0] != "ok":
                raise sqlite3.DatabaseError("The restored database failed validation.")
        restore_path.replace(DB_PATH)
        init_db()
    finally:
        if restore_path.exists():
            restore_path.unlink()


def reset_personal_data() -> None:
    """Clears local profile data while preserving the database schema version."""
    with get_connection() as conn:
        for table in (
            "email_cache",
            "calendar_ics_sources",
            "calendar_events",
            "subscriptions",
            "messages",
            "schedule_imports",
            "shifts",
            "tasks",
            "notes",
            "preferences",
        ):
            conn.execute(f"DELETE FROM {table}")
        if _table_exists(conn, "sqlite_sequence"):
            conn.execute("DELETE FROM sqlite_sequence")


# --- MIGRATION FUNCTIONS (V1 to V2) ---
def migrate_v1_to_v2(conn):
    """Migrates database schema from V1 (original) to V2 (time-aware tasks/better structure)."""
    print("Running migration: v1 -> v2...")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS app_metadata (key TEXT PRIMARY KEY, value TEXT);
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS preferences (key TEXT PRIMARY KEY, value TEXT);
    """)

    # --- Handle Old User Settings/Wage Logic ---
    # A brand-new database has no user_settings table, so guard on its existence
    # instead of letting the SELECT raise and abort the whole migration.
    if _table_exists(conn, "user_settings"):
        old_user_settings = conn.execute(
            "SELECT id, hourly_wage FROM user_settings ORDER BY id ASC"
        ).fetchall()

        if old_user_settings:
            wage = 0.0
            try:
                wage = float(old_user_settings[0]["hourly_wage"])
            except (ValueError, IndexError, TypeError):
                print("Warning: Could not reliably extract old wage.")

            # Collapse legacy settings into a single preference row.
            conn.execute(
                "INSERT OR REPLACE INTO preferences (key, value) VALUES (?, ?)",
                ("hourly_wage", f"{wage:.2f}"),
            )

        # Drop the old table that the migration has now consumed.
        conn.execute("DROP TABLE IF EXISTS user_settings;")
    else:
        print("No legacy user_settings table; skipping wage migration.")

    # 2. Modify Tasks Table (Adding due_date)
    if _table_exists(conn, "tasks"):
        try:
            conn.execute("""
                ALTER TABLE tasks ADD COLUMN due_date TEXT NULL;
            """)
        except sqlite3.OperationalError:
            # If the column already exists, ignore this error during migration
            pass

    print("Migration v1 -> v2 complete.")


def get_pref(key: str, default: str = "") -> str:
    """Retrieves a preference value safely."""
    with get_connection() as conn:
        row = conn.execute("SELECT value FROM preferences WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

def set_pref(key: str, value: str) -> None:
    """Sets or updates a preference value."""
    with get_connection() as conn:
        conn.execute("""
            INSERT OR REPLACE INTO preferences (key, value) VALUES (?, ?)
        """, (key, value))

def get_hourly_wage() -> float:
    """Gets the currently saved hourly wage."""
    raw = get_pref("hourly_wage", "")
    if raw == "": return 0.0
    try:
        return float(raw)
    except ValueError:
        print("Warning: Invalid stored wage.")
        return 0.0

def set_hourly_wage(wage: float) -> None:
    """Stores the hourly wage and updates related settings."""
    set_pref("hourly_wage", f"{float(wage):.2f}")


def get_display_name() -> str:
    """Gets the user's display name."""
    return get_pref("display_name", "").strip()

def set_display_name(name: str) -> None:
    """Sets the user's display name."""
    set_pref("display_name", name.strip())


# --- EMAIL CACHE ---
def list_cached_emails(limit: int | None = None):
    """Lists cached inbox headers, newest first."""
    sql = """
        SELECT uid, sender, subject, received_at, preview, important
        FROM email_cache
        ORDER BY received_at DESC, CAST(uid AS INTEGER) DESC
    """
    params = ()
    if limit is not None:
        sql += " LIMIT ?"
        params = (limit,)
    return _rows(sql, params)


def replace_cached_emails(emails: list[dict]) -> None:
    """Replaces the cached inbox headers after a successful sync."""
    with get_connection() as conn:
        conn.execute("DELETE FROM email_cache")
        _upsert_cached_emails(conn, emails)


def cache_emails(emails: list[dict]) -> None:
    """Adds or refreshes one page of cached inbox headers without dropping older pages."""
    with get_connection() as conn:
        _upsert_cached_emails(conn, emails)


def _upsert_cached_emails(conn, emails: list[dict]) -> None:
    conn.executemany(
        """INSERT OR REPLACE INTO email_cache
           (uid, sender, subject, received_at, preview, important)
           VALUES (?, ?, ?, ?, ?, ?)""",
        [
            (
                str(item["uid"]),
                item["sender"],
                item["subject"],
                item["received_at"],
                item.get("preview", ""),
                int(bool(item.get("important", False))),
            )
            for item in emails
        ],
    )


def clear_cached_emails() -> None:
    """Removes cached headers when the connected inbox account changes."""
    with get_connection() as conn:
        conn.execute("DELETE FROM email_cache")


def add_shift(shift_date: str, start_time: str, end_time: str) -> int:
    """Adds a local shift after validating its date and 24-hour time fields."""
    return add_shifts([(shift_date, start_time, end_time)])[0]


def add_shifts(shifts: list[tuple[str, str, str]]) -> list[int]:
    """Adds multiple shifts in one transaction."""
    for shift_date, start_time, end_time in shifts:
        try:
            datetime.date.fromisoformat(shift_date)
            start = datetime.time.fromisoformat(start_time)
            end = datetime.time.fromisoformat(end_time)
        except ValueError as error:
            raise ValueError(
                "Enter a valid shift date and start/end time."
            ) from error
        if start == end:
            raise ValueError("A shift must have different start and end times.")

    with get_connection() as conn:
        identifiers = []
        for shift_date, start_time, end_time in shifts:
            cursor = conn.execute(
                """INSERT INTO shifts (shift_date, start_time, end_time, created_at)
                   VALUES (?, ?, ?, ?)""",
                (shift_date, start_time, end_time, now_iso()),
            )
            identifiers.append(int(cursor.lastrowid))
        return identifiers


def list_shifts(start_date: str, end_date: str):
    """Lists shifts whose start dates fall within the inclusive date range."""
    return _rows(
        """SELECT id, shift_date, start_time, end_time, created_at
           FROM shifts
           WHERE shift_date >= ? AND shift_date <= ?
           ORDER BY shift_date, start_time, id""",
        (start_date, end_date),
    )


def delete_shift(shift_id: int) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM shifts WHERE id = ?", (shift_id,))


# --- CALENDAR ---
def _validate_calendar_range(starts_at: str, ends_at: str, all_day: bool) -> None:
    try:
        if all_day:
            starts = datetime.date.fromisoformat(starts_at)
            ends = datetime.date.fromisoformat(ends_at)
        else:
            starts = datetime.datetime.fromisoformat(starts_at)
            ends = datetime.datetime.fromisoformat(ends_at)
        if ends <= starts:
            raise ValueError("An event must end after it starts.")
    except (TypeError, ValueError) as error:
        raise ValueError(
            "Enter a valid event date and time range; the end must be after the start."
        ) from error


def _validate_calendar_fields(
    url: str,
    reminder_minutes: int | None,
    color: str,
) -> None:
    if reminder_minutes is not None and (
        not isinstance(reminder_minutes, int) or not 0 <= reminder_minutes <= 10080
    ):
        raise ValueError("Choose a reminder from zero minutes to seven days.")
    if color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ValueError("Choose an event color in #RRGGBB format.")
    if url.strip():
        parsed_url = urlparse(url.strip())
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise ValueError("An event link must start with http:// or https://.")


def add_calendar_event(
    title: str,
    description: str,
    starts_at: str,
    ends_at: str,
    all_day: bool = False,
    location: str = "",
    url: str = "",
    reminder_minutes: int | None = None,
    color: str = "",
) -> int:
    text = title.strip()
    if not text:
        raise ValueError("An event title is required.")
    _validate_calendar_range(starts_at, ends_at, all_day)
    _validate_calendar_fields(url, reminder_minutes, color)
    with get_connection() as conn:
        cursor = conn.execute(
            """INSERT INTO calendar_events
               (title, description, starts_at, ends_at, all_day, location, url,
                reminder_minutes, color, ical_uid, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                text,
                description.strip(),
                starts_at,
                ends_at,
                int(all_day),
                location.strip(),
                url.strip(),
                reminder_minutes,
                color.upper(),
                uuid4().hex,
                now_iso(),
            ),
        )
        return int(cursor.lastrowid)


def update_calendar_event(
    event_id: int,
    title: str,
    description: str,
    starts_at: str,
    ends_at: str,
    all_day: bool = False,
    location: str = "",
    url: str = "",
    reminder_minutes: int | None = None,
    color: str = "",
) -> None:
    text = title.strip()
    if not text:
        raise ValueError("An event title is required.")
    _validate_calendar_range(starts_at, ends_at, all_day)
    _validate_calendar_fields(url, reminder_minutes, color)
    with get_connection() as conn:
        conn.execute(
            """UPDATE calendar_events
               SET title = ?, description = ?, starts_at = ?, ends_at = ?, all_day = ?,
                   location = ?, url = ?, reminder_minutes = ?, color = ?
               WHERE id = ?""",
            (
                text,
                description.strip(),
                starts_at,
                ends_at,
                int(all_day),
                location.strip(),
                url.strip(),
                reminder_minutes,
                color.upper(),
                event_id,
            ),
        )


def delete_calendar_event(event_id: int) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM calendar_events WHERE id = ?", (event_id,))


def list_calendar_events():
    return _rows(
        """SELECT id, title, description, starts_at, ends_at, all_day,
                  location, url, reminder_minutes, color, ical_uid, created_at
           FROM calendar_events ORDER BY starts_at, id"""
    )


def add_calendar_ics_source(
    filename: str,
    calendar_data: bytes,
    feed_account: str = "",
    last_synced_at: str | None = None,
) -> int:
    if not filename or not calendar_data:
        raise ValueError("A non-empty iCalendar file is required.")
    with get_connection() as conn:
        cursor = conn.execute(
            """INSERT INTO calendar_ics_sources
               (filename, calendar_data, feed_account, last_synced_at, imported_at)
               VALUES (?, ?, ?, ?, ?)""",
            (
                Path(filename).name,
                sqlite3.Binary(calendar_data),
                feed_account,
                last_synced_at,
                now_iso(),
            ),
        )
        return int(cursor.lastrowid)


def list_calendar_ics_sources():
    return _rows(
        """SELECT id, filename, feed_account, last_synced_at, imported_at
           FROM calendar_ics_sources ORDER BY id"""
    )


def get_calendar_ics_source(source_id: int):
    rows = _rows(
        """SELECT id, filename, calendar_data, feed_account, last_synced_at
           FROM calendar_ics_sources WHERE id = ?""",
        (source_id,),
    )
    return rows[0] if rows else None


def update_calendar_ics_source(
    source_id: int,
    calendar_data: bytes,
    last_synced_at: str,
) -> None:
    if not calendar_data:
        raise ValueError("A non-empty iCalendar feed is required.")
    with get_connection() as conn:
        conn.execute(
            """UPDATE calendar_ics_sources
               SET calendar_data = ?, last_synced_at = ?
               WHERE id = ? AND feed_account != ''""",
            (sqlite3.Binary(calendar_data), last_synced_at, source_id),
        )


def delete_calendar_ics_source(source_id: int) -> None:
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM calendar_ics_sources WHERE id = ?",
            (source_id,),
        )


def add_subscription(
    name: str,
    amount_cents: int,
    first_due_date: str,
    active: bool = True,
) -> int:
    return add_subscriptions(
        [
            {
                "name": name,
                "amount_cents": amount_cents,
                "first_due_date": first_due_date,
                "active": active,
            }
        ]
    )[0]


def add_subscriptions(subscriptions: list[dict]) -> list[int]:
    validated = [_validated_subscription(subscription) for subscription in subscriptions]

    with get_connection() as conn:
        identifiers = []
        for name, amount_cents, first_due_date, active in validated:
            cursor = conn.execute(
                """INSERT INTO subscriptions
                   (name, amount_cents, first_due_date, active, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (name, amount_cents, first_due_date, active, now_iso()),
            )
            identifiers.append(int(cursor.lastrowid))
        return identifiers


def _validated_subscription(subscription: dict) -> tuple[str, int, str, int]:
    name = str(subscription.get("name", "")).strip()
    amount_cents = subscription.get("amount_cents")
    first_due_date = subscription.get("first_due_date", "")
    active = bool(subscription.get("active", True))
    if not name:
        raise ValueError("Every subscription needs a name.")
    if not isinstance(amount_cents, int) or amount_cents < 0:
        raise ValueError(f"{name}: amount must be a non-negative number of cents.")
    try:
        datetime.date.fromisoformat(first_due_date)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{name}: enter a valid first billing date.") from error
    return name, amount_cents, first_due_date, int(active)


def update_subscription(
    subscription_id: int,
    name: str,
    amount_cents: int,
    first_due_date: str,
) -> None:
    name, amount_cents, first_due_date, _active = _validated_subscription(
        {
            "name": name,
            "amount_cents": amount_cents,
            "first_due_date": first_due_date,
        }
    )
    with get_connection() as conn:
        conn.execute(
            """UPDATE subscriptions
               SET name = ?, amount_cents = ?, first_due_date = ?
               WHERE id = ?""",
            (name.strip(), amount_cents, first_due_date, subscription_id),
        )


def list_subscriptions(active_only: bool = False):
    sql = """SELECT id, name, amount_cents, first_due_date, active, created_at
             FROM subscriptions"""
    if active_only:
        sql += " WHERE active = 1"
    sql += " ORDER BY active DESC, first_due_date, name COLLATE NOCASE"
    return _rows(sql)


def set_subscription_active(subscription_id: int, active: bool) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE subscriptions SET active = ? WHERE id = ?",
            (int(active), subscription_id),
        )


def delete_subscription(subscription_id: int) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM subscriptions WHERE id = ?", (subscription_id,))


def add_schedule_import(filename: str, image_data: bytes, ocr_text: str) -> int:
    """Stores a local schedule image and its OCR text in the profile database."""
    if not filename or not image_data:
        raise ValueError("A schedule image is required.")
    with get_connection() as conn:
        cursor = conn.execute(
            """INSERT INTO schedule_imports (filename, image_data, ocr_text, imported_at)
               VALUES (?, ?, ?, ?)""",
            (Path(filename).name, sqlite3.Binary(image_data), ocr_text, now_iso()),
        )
        return int(cursor.lastrowid)


def list_schedule_imports(limit: int = 10):
    return _rows(
        """SELECT id, filename, ocr_text, imported_at
           FROM schedule_imports ORDER BY id DESC LIMIT ?""",
        (limit,),
    )


def get_schedule_import_image(import_id: int):
    rows = _rows(
        "SELECT id, filename, image_data, ocr_text FROM schedule_imports WHERE id = ?",
        (import_id,),
    )
    return rows[0] if rows else None


# --- NOTES CRUD ---
def _rows(sql: str, params=()):
    """Utility to execute a query and return list of dicts."""
    with get_connection() as conn:
        cursor = conn.execute(sql, params)
        return [dict(row) for row in cursor.fetchall()]

def list_notes():
    """Lists all saved notes."""
    sql = "SELECT id, body, created_at FROM notes ORDER BY id DESC"
    return _rows(sql)

def add_note(body: str) -> int | None:
    """Adds a new note. Returns the new note ID or None on failure."""
    text = body.strip()
    if not text: return None
    with get_connection() as conn:
        cur = conn.execute("INSERT INTO notes (body, created_at) VALUES (?, ?)", (text, now_iso()))
        return cur.lastrowid

def delete_note(note_id: int) -> None:
    """Deletes a note by ID."""
    with get_connection() as conn:
        conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))

def count_notes() -> int:
    """Returns the total number of saved notes."""
    with get_connection() as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM notes").fetchone()
        return int(row["n"])


# --- TASKS CRUD (Enhanced with Dates) ---
def list_tasks(due_date: str | None = None):
    """Lists tasks, optionally filtered by due date."""
    params = []
    if due_date:
        sql = "SELECT id, title, done, created_at, due_date FROM tasks WHERE (done = 0 AND due_date <= ?) ORDER BY COALESCE(due_date, created_at) ASC"
        params = [due_date]
    else:
        # Default view: All open tasks sorted by urgency/creation date
        sql = "SELECT id, title, done, created_at, due_date FROM tasks WHERE done = 0 ORDER BY COALESCE(due_date, created_at) ASC LIMIT 10"
    return _rows(sql, tuple(params))


def list_all_tasks():
    """Lists open and completed tasks for the dedicated task manager."""
    sql = """
        SELECT id, title, done, created_at, due_date
        FROM tasks
        ORDER BY done ASC, COALESCE(due_date, created_at) ASC, id DESC
    """
    return _rows(sql)


def add_task(title: str, due_date: str | None = None) -> int | None:
    """Adds a new task. Returns the new task ID."""
    text = title.strip()
    if not text: return None

    # No date means SQL NULL, not an empty string. Empty strings sort before every
    # real date and would silently break the due_date <= ? filters above.
    safe_due_date = due_date if due_date else None
    sql = "INSERT INTO tasks (title, done, created_at, due_date) VALUES (?, 0, ?, ?)"
    params = (text, now_iso(), safe_due_date)
    with get_connection() as conn:
        cur = conn.execute(sql, params)
        return cur.lastrowid

def set_task_done(task_id: int, done: bool) -> None:
    """Marks a task as complete."""
    with get_connection() as conn:
        conn.execute("UPDATE tasks SET done = ? WHERE id = ?", (1 if done else 0, task_id))

def delete_task(task_id: int) -> None:
    """Deletes a task by ID."""
    with get_connection() as conn:
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))

def count_open_tasks(due_date: str | None = None) -> int:
    """Counts open tasks, optionally filtered by due date."""
    if due_date:
        sql = "SELECT COUNT(*) AS n FROM tasks WHERE done = 0 AND due_date <= ?"
        params: tuple = (due_date,)
    else:
        sql = "SELECT COUNT(*) AS n FROM tasks WHERE done = 0"
        params = ()
    with get_connection() as conn:
        row = conn.execute(sql, params).fetchone()
        return int(row["n"])

def mark_task_complete_by_title(title: str) -> str | None:
    """Attempts to find and mark a task as complete by title (handles partial matches). Returns the title if successful."""
    needle = title.strip().lower()
    if not needle: return None

    # 1. Try exact match first
    sql_exact = "SELECT id, title FROM tasks WHERE done = 0 AND lower(title) = ? LIMIT 1"
    rows = _rows(sql_exact, (needle,))
    row = rows[0] if rows else None

    if row:
        with get_connection() as conn:
            conn.execute("UPDATE tasks SET done = 1 WHERE id = ?", (row["id"],))
        return row["title"]

    # 2. If no exact match, try fuzzy search (must ensure the query handles potential null due_date)
    sql_fuzzy = """
    SELECT id, title FROM tasks
    WHERE done = 0 AND lower(title) LIKE ?
    ORDER BY COALESCE(due_date, created_at) ASC
    LIMIT 1
    """
    rows = _rows(sql_fuzzy, (f"%{needle}%",))
    if rows:
        row = rows[0]
        with get_connection() as conn:
            conn.execute("UPDATE tasks SET done = 1 WHERE id = ?", (row["id"],))
        return row["title"]

    return None

def complete_task_by_title(title: str) -> str | None:
    """Alias for mark_task_complete_by_title, used by pages/assistant.py.

    Returns the matched task title, or None if nothing matched.
    """
    return mark_task_complete_by_title(title)


# --- MESSAGES CRUD ---
def list_messages(limit: int = 50):
    """Retrieves the most recent messages from the chat."""
    sql = "SELECT id, role, body, created_at FROM messages ORDER BY id DESC LIMIT ?"
    return _rows(sql, (limit,))

def add_message(role: str, body: str) -> int:
    """Adds a message and returns the new ID."""
    text = body.strip()
    if not text: return -1 # Indicate failure
    with get_connection() as conn:
        cur = conn.execute("INSERT INTO messages (role, body, created_at) VALUES (?, ?, ?)", (role, text, now_iso()))
        return cur.lastrowid

def clear_messages() -> None:
    """Deletes all messages."""
    with get_connection() as conn:
        conn.execute("DELETE FROM messages")


# --- INITIALIZATION POINT ---
if __name__ == "__main__":
    print("\n--- Initializing SecondBrain Database ---")
    try:
        init_db()
        print("==============================================")
        print("✅ Database initialized/migrated successfully.")
        print("==============================================")
    except Exception as e:
        print(f"\n\n🚨 FATAL ERROR during database initialization. Check permissions or schema manually. Error: {e}")