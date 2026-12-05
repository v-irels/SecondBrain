"""Local calendar, recurring subscriptions, and calendar file import/export."""

import csv
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
import ipaddress
import io
from calendar import monthrange
from pathlib import Path
import re
import socket
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from icalendar import Alarm, Calendar, Event
import keyring
from keyring.errors import KeyringError
import requests
from recurring_ical_events import of

from database import (
    add_calendar_event,
    add_calendar_ics_source,
    add_subscription,
    add_subscriptions,
    delete_calendar_event,
    delete_calendar_ics_source,
    delete_subscription,
    get_calendar_ics_source,
    list_calendar_events,
    list_calendar_ics_sources,
    list_subscriptions,
    set_subscription_active,
    update_subscription,
    update_calendar_event,
    update_calendar_ics_source,
)


MAX_ICS_FILE_BYTES = 5 * 1024 * 1024
CALENDAR_FEED_KEYRING_SERVICE = "SecondBrain Calendar Feeds"
CALENDAR_FEED_TIMEOUT = (5, 20)
_MARKDOWN_URL = re.compile(r"\((https?://[^)\s]+)\)\s*$", re.IGNORECASE)


class CalendarFeedError(Exception):
    """An expected calendar-feed validation, download, or credential error."""


def normalize_calendar_feed_url(value: str) -> str:
    raw = value.strip()
    markdown_link = _MARKDOWN_URL.search(raw)
    if markdown_link:
        raw = markdown_link.group(1)
    raw = raw.strip().strip("<>").strip("\"'")

    if raw.casefold().startswith("webcal://[") and raw.endswith("]"):
        raw = "webcal://" + raw[len("webcal://[") : -1]

    try:
        parsed = urlsplit(raw)
        scheme = parsed.scheme.casefold()
        if scheme in {"webcal", "http"}:
            scheme = "https"
        elif scheme != "https":
            raise CalendarFeedError(
                "Enter a webcal:// or HTTPS calendar feed address."
            )
        if parsed.username or parsed.password:
            raise CalendarFeedError("Calendar feed URLs cannot contain a username or password.")
        if parsed.fragment:
            raise CalendarFeedError("Remove the fragment from the calendar feed URL.")
        host = parsed.hostname
        port = parsed.port
    except ValueError as error:
        raise CalendarFeedError("Enter a valid calendar feed address.") from error

    if not host or len(raw) > 4096:
        raise CalendarFeedError("Enter a valid calendar feed address.")
    if port not in (None, 443):
        raise CalendarFeedError("Calendar feeds must use the standard secure HTTPS port.")
    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError as error:
        raise CalendarFeedError("The calendar feed hostname is invalid.") from error
    netloc = f"[{host}]" if ":" in host else host
    if port:
        netloc = f"{netloc}:{port}"
    return urlunsplit(("https", netloc, parsed.path or "/", parsed.query, ""))


def _validate_public_feed_host(url: str) -> str:
    host = urlsplit(url).hostname
    if not host:
        raise CalendarFeedError("The calendar feed address has no hostname.")
    try:
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            addresses = [
                ipaddress.ip_address(result[4][0].split("%", 1)[0])
                for result in socket.getaddrinfo(
                    host, 443, type=socket.SOCK_STREAM
                )
            ]
    except (OSError, ValueError) as error:
        raise CalendarFeedError(
            f"Could not resolve the calendar feed host {host}."
        ) from error
    if not addresses or any(not address.is_global for address in addresses):
        raise CalendarFeedError(
            "Calendar feed hosts must resolve only to public internet addresses."
        )
    return host


def _download_calendar_feed(url: str) -> bytes:
    normalized_url = normalize_calendar_feed_url(url)
    host = _validate_public_feed_host(normalized_url)
    try:
        with requests.get(
            normalized_url,
            headers={"Accept": "text/calendar, application/ics, text/plain"},
            timeout=CALENDAR_FEED_TIMEOUT,
            allow_redirects=False,
            stream=True,
        ) as response:
            if response.is_redirect:
                raise CalendarFeedError(
                    f"The calendar feed at {host} redirected; add its final HTTPS address."
                )
            if response.status_code != 200:
                raise CalendarFeedError(
                    f"The calendar feed at {host} returned HTTP {response.status_code}."
                )
            content_length = response.headers.get("Content-Length")
            if content_length:
                try:
                    if int(content_length) > MAX_ICS_FILE_BYTES:
                        raise CalendarFeedError("The calendar feed is larger than 5 MB.")
                except ValueError:
                    pass
            chunks = bytearray()
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                chunks.extend(chunk)
                if len(chunks) > MAX_ICS_FILE_BYTES:
                    raise CalendarFeedError("The calendar feed is larger than 5 MB.")
    except requests.RequestException as error:
        raise CalendarFeedError(
            f"Could not download the calendar feed from {host} "
            f"({type(error).__name__})."
        ) from error
    return bytes(chunks)


def add_calendar_feed(name: str, url: str) -> int:
    display_name = name.strip()
    if not display_name:
        raise CalendarFeedError("Enter a name for this calendar feed.")
    normalized_url = normalize_calendar_feed_url(url)
    calendar_data = _download_calendar_feed(normalized_url)
    _parse_calendar(calendar_data)
    feed_account = uuid4().hex
    source_id = add_calendar_ics_source(
        display_name,
        calendar_data,
        feed_account,
        datetime.now().astimezone().isoformat(timespec="seconds"),
    )
    try:
        keyring.set_password(
            CALENDAR_FEED_KEYRING_SERVICE,
            feed_account,
            normalized_url,
        )
    except KeyringError as error:
        delete_calendar_ics_source(source_id)
        raise CalendarFeedError(
            "Could not securely save the calendar feed address in Windows Credential Manager."
        ) from error
    return source_id


def sync_calendar_feed(source_id: int) -> None:
    source = get_calendar_ics_source(source_id)
    if source is None or not source["feed_account"]:
        raise CalendarFeedError("Select a saved web calendar feed to refresh.")
    try:
        feed_url = keyring.get_password(
            CALENDAR_FEED_KEYRING_SERVICE,
            source["feed_account"],
        )
    except KeyringError as error:
        raise CalendarFeedError(
            "Could not read the calendar feed address from Windows Credential Manager."
        ) from error
    if not feed_url:
        raise CalendarFeedError(
            "The saved feed address is unavailable. Remove and add this feed again."
        )
    calendar_data = _download_calendar_feed(feed_url)
    _parse_calendar(calendar_data)
    update_calendar_ics_source(
        source_id,
        calendar_data,
        datetime.now().astimezone().isoformat(timespec="seconds"),
    )


def _delete_feed_credential(feed_account: str) -> None:
    if not feed_account:
        return
    try:
        saved = keyring.get_password(CALENDAR_FEED_KEYRING_SERVICE, feed_account)
        if saved:
            keyring.delete_password(CALENDAR_FEED_KEYRING_SERVICE, feed_account)
    except KeyringError as error:
        raise CalendarFeedError(
            "Could not remove the calendar feed address from Windows Credential Manager."
        ) from error


def disconnect_calendar_feeds() -> int:
    removed = 0
    for source in list_calendar_ics_sources():
        if source["feed_account"]:
            _delete_feed_credential(source["feed_account"])
            removed += 1
    return removed


def _parse_calendar(calendar_data: bytes) -> Calendar:
    if not calendar_data:
        raise ValueError("The iCalendar file is empty.")
    if len(calendar_data) > MAX_ICS_FILE_BYTES:
        raise ValueError("The iCalendar file is larger than 5 MB.")
    try:
        calendar = Calendar.from_ical(calendar_data)
    except (TypeError, ValueError) as error:
        raise ValueError("The selected file is not a valid iCalendar calendar.") from error
    if not isinstance(calendar, Calendar) or calendar.name != "VCALENDAR":
        raise ValueError("The selected file is not a valid iCalendar calendar.")

    events = calendar.walk("VEVENT")
    if not events:
        raise ValueError("The iCalendar file contains no events.")
    for event in events:
        try:
            starts = event.decoded("dtstart")
            ends = _event_end(event)
            starts_is_date = isinstance(starts, date) and not isinstance(
                starts, datetime
            )
            ends_is_date = isinstance(ends, date) and not isinstance(
                ends, datetime
            )
            if (
                starts_is_date != ends_is_date
                or _local_datetime(ends) < _local_datetime(starts)
            ):
                raise ValueError("The event end must not precede its start.")
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(
                "Every imported event must have a valid date and end after its start."
            ) from error
    try:
        start = datetime.now().astimezone()
        list(of(calendar).between(start, start + timedelta(days=31)))
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(
            f"The iCalendar file contains an invalid recurrence rule: {error}"
        ) from error
    return calendar


def import_ics_calendar(filename: str, calendar_data: bytes) -> int:
    _parse_calendar(calendar_data)
    for source in list_calendar_ics_sources():
        existing = get_calendar_ics_source(source["id"])
        if existing and bytes(existing["calendar_data"]) == calendar_data:
            raise ValueError(
                f"This file is already imported as {source['filename']}."
            )
    return add_calendar_ics_source(filename, calendar_data)


def _local_datetime(value: date | datetime) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone().replace(tzinfo=None)
        return value
    return datetime.combine(value, time.min)


def _temporal_string(value: date | datetime) -> str:
    if isinstance(value, datetime):
        return _local_datetime(value).isoformat(timespec="auto")
    return value.isoformat()


def _event_end(event) -> date | datetime:
    if event.get("dtend") is not None:
        return event.decoded("dtend")
    if event.get("duration") is not None:
        return event.decoded("dtstart") + event.decoded("duration")
    start = event.decoded("dtstart")
    if isinstance(start, date) and not isinstance(start, datetime):
        return start + timedelta(days=1)
    return start


def _event_overlaps(
    starts_at: str,
    ends_at: str,
    start: datetime,
    end: datetime,
) -> bool:
    event_start = _local_datetime(datetime.fromisoformat(starts_at))
    event_end = _local_datetime(datetime.fromisoformat(ends_at))
    return event_start < end and event_end > start


def _event_sort_key(event: dict) -> datetime:
    return _local_datetime(datetime.fromisoformat(event["starts_at"]))


def events_for_range(start_date: date, end_date: date) -> list[dict]:
    if end_date < start_date:
        raise ValueError("The calendar range end must not precede its start.")
    start = datetime.combine(start_date, time.min)
    end = datetime.combine(end_date + timedelta(days=1), time.min)
    range_start = start.astimezone()
    range_end = end.astimezone()

    events = []
    for event in list_calendar_events():
        if _event_overlaps(event["starts_at"], event["ends_at"], start, end):
            events.append({**event, "source": "local", "source_name": "This device"})

    for source in list_calendar_ics_sources():
        stored_source = get_calendar_ics_source(source["id"])
        if stored_source is None:
            continue
        calendar = _parse_calendar(bytes(stored_source["calendar_data"]))
        for event in of(calendar).between(range_start, range_end):
            starts = event.decoded("dtstart")
            ends = _event_end(event)
            starts_at = _temporal_string(starts)
            ends_at = _temporal_string(ends)
            if not _event_overlaps(starts_at, ends_at, start, end):
                continue
            events.append(
                {
                    "id": None,
                    "title": str(event.get("summary", "Untitled event")),
                    "description": str(event.get("description", "")),
                    "starts_at": starts_at,
                    "ends_at": ends_at,
                    "all_day": int(
                        isinstance(starts, date) and not isinstance(starts, datetime)
                    ),
                    "location": str(event.get("location", "")),
                    "url": str(event.get("url", "")),
                    "reminder_minutes": _event_reminder_minutes(event),
                    "color": "",
                    "source": "ics",
                    "source_id": source["id"],
                    "source_name": source["filename"],
                }
            )

    events.extend(_subscription_occurrences(start_date, end_date))
    events.sort(key=_event_sort_key)
    return events


def _event_reminder_minutes(event) -> int | None:
    for component in event.subcomponents:
        if component.name != "VALARM" or component.get("action") != "DISPLAY":
            continue
        trigger = component.get("trigger")
        if trigger is None:
            continue
        try:
            duration = component.decoded("trigger")
        except (TypeError, ValueError):
            continue
        if isinstance(duration, timedelta):
            return max(0, int(-duration.total_seconds() // 60))
    return None


def _subscription_occurrences(start_date: date, end_date: date) -> list[dict]:
    events = []
    start_month = start_date.year * 12 + start_date.month - 1
    end_month = end_date.year * 12 + end_date.month - 1
    for subscription in list_subscriptions(active_only=True):
        first_due = date.fromisoformat(subscription["first_due_date"])
        first_month = first_due.year * 12 + first_due.month - 1
        month_index = max(start_month, first_month)
        while month_index <= end_month:
            year, month_offset = divmod(month_index, 12)
            month = month_offset + 1
            due_date = date(
                year,
                month,
                min(first_due.day, monthrange(year, month)[1]),
            )
            if first_due <= due_date and start_date <= due_date <= end_date:
                events.append(
                    {
                        "id": None,
                        "title": subscription["name"],
                        "description": "Monthly subscription",
                        "starts_at": due_date.isoformat(),
                        "ends_at": (due_date + timedelta(days=1)).isoformat(),
                        "all_day": 1,
                        "location": "",
                        "url": "",
                        "reminder_minutes": None,
                        "color": "",
                        "source": "subscription",
                        "source_id": subscription["id"],
                        "subscription_id": subscription["id"],
                        "amount_cents": subscription["amount_cents"],
                        "source_name": "Monthly subscription",
                    }
                )
            month_index += 1
    return events


def _orbit_subscriptions(text: str) -> list[dict] | None:
    rows = list(csv.reader(io.StringIO(text)))
    required_headers = {
        "name",
        "price",
        "billing_cycle",
        "currency_code",
        "purchase_date",
        "is_archived",
    }
    header_row = None
    header_index = None
    for index, row in enumerate(rows):
        headers = {cell.strip().casefold() for cell in row}
        if required_headers.issubset(headers):
            header_row = [cell.strip().casefold() for cell in row]
            header_index = index
            break
    if header_row is None or header_index is None:
        return None

    field_indices = {name: index for index, name in enumerate(header_row)}

    def field(row: list[str], name: str) -> str:
        index = field_indices[name]
        return row[index].strip() if index < len(row) else ""

    subscriptions = []
    for row_index, row in enumerate(rows[header_index + 1 :], start=header_index + 2):
        if not row or not any(cell.strip() for cell in row):
            continue
        if row[0].lstrip().startswith("#"):
            continue
        name = field(row, "name")
        cycle = field(row, "billing_cycle").casefold()
        currency = field(row, "currency_code").upper()
        if cycle not in {"month", "monthly"}:
            raise ValueError(
                f"Orbit CSV row {row_index}: {name or 'subscription'} uses "
                f"unsupported billing cycle {cycle or '(blank)'}; only monthly "
                "subscriptions can be added to this tracker."
            )
        if currency != "USD":
            raise ValueError(
                f"Orbit CSV row {row_index}: {name or 'subscription'} uses "
                f"{currency or 'an unknown currency'}; this tracker currently supports USD."
            )
        try:
            amount = Decimal(field(row, "price").replace("$", "").replace(",", ""))
            if not amount.is_finite() or amount < 0:
                raise InvalidOperation
            if amount != amount.quantize(Decimal("0.01")):
                raise ValueError("price has more than two decimal places")
            purchase_date = datetime.fromisoformat(
                field(row, "purchase_date").replace("Z", "+00:00")
            ).date()
        except (InvalidOperation, ValueError) as error:
            raise ValueError(
                f"Orbit CSV row {row_index}: enter a valid price and purchase_date."
            ) from error

        archived_text = field(row, "is_archived").casefold()
        if archived_text not in {"true", "false", "1", "0", "yes", "no"}:
            raise ValueError(
                f"Orbit CSV row {row_index}: is_archived must be true or false."
            )
        subscriptions.append(
            {
                "name": name,
                "amount_cents": int(amount * 100),
                "first_due_date": purchase_date.isoformat(),
                "active": archived_text in {"false", "0", "no"},
            }
        )
    if not subscriptions:
        raise ValueError("The Orbit CSV does not contain any subscription rows.")
    return subscriptions


def import_subscriptions_csv(csv_data: bytes) -> list[int]:
    if not csv_data:
        raise ValueError("The CSV file is empty.")
    if len(csv_data) > 2 * 1024 * 1024:
        raise ValueError("The CSV file is larger than 2 MB.")
    try:
        text = csv_data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError("The CSV file must use UTF-8 encoding.") from error
    orbit_subscriptions = _orbit_subscriptions(text)
    if orbit_subscriptions is not None:
        return add_subscriptions(orbit_subscriptions)

    reader = csv.DictReader(io.StringIO(text))
    headers = {
        header.strip().casefold()
        for header in (reader.fieldnames or [])
        if header is not None
    }
    required = {"name", "amount", "first_due_date"}
    if not required.issubset(headers):
        raise ValueError(
            "CSV needs these columns: name, amount, first_due_date; active is optional."
        )

    subscriptions = []
    for row_number, row in enumerate(reader, start=2):
        normalized = {
            key.strip().casefold(): value
            for key, value in row.items()
            if key is not None
        }
        name = (normalized.get("name") or "").strip()
        amount_text = (normalized.get("amount") or "").strip()
        date_text = (normalized.get("first_due_date") or "").strip()
        try:
            amount = Decimal(amount_text.replace("$", "").replace(",", ""))
            if not amount.is_finite() or amount < 0:
                raise InvalidOperation
            if amount != amount.quantize(Decimal("0.01")):
                raise ValueError("amount has more than two decimal places")
        except (InvalidOperation, ValueError) as error:
            raise ValueError(f"CSV row {row_number}: enter a valid amount.") from error

        active_text = (normalized.get("active") or "true").strip().casefold()
        if active_text not in {"true", "1", "yes", "active", "false", "0", "no", "paused"}:
            raise ValueError(
                f"CSV row {row_number}: active must be true/false, yes/no, or 1/0."
            )
        subscriptions.append(
            {
                "name": name,
                "amount_cents": int(amount * 100),
                "first_due_date": date_text,
                "active": active_text in {"true", "1", "yes", "active"},
            }
        )
    if not subscriptions:
        raise ValueError("The CSV file does not contain any subscriptions.")
    return add_subscriptions(subscriptions)


def export_subscriptions_csv(destination: str | Path) -> Path:
    path = Path(destination).expanduser()
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(("name", "amount", "first_due_date", "active"))
        for subscription in list_subscriptions():
            amount = Decimal(subscription["amount_cents"]) / Decimal(100)
            writer.writerow(
                (
                    subscription["name"],
                    f"{amount:.2f}",
                    subscription["first_due_date"],
                    "true" if subscription["active"] else "false",
                )
            )
    return path


def add_monthly_subscription(
    name: str,
    amount_cents: int,
    first_due_date: str,
) -> int:
    return add_subscription(name, amount_cents, first_due_date)


def edit_monthly_subscription(
    subscription_id: int,
    name: str,
    amount_cents: int,
    first_due_date: str,
) -> None:
    update_subscription(subscription_id, name, amount_cents, first_due_date)


def pause_monthly_subscription(subscription_id: int, paused: bool) -> None:
    set_subscription_active(subscription_id, not paused)


def remove_monthly_subscription(subscription_id: int) -> None:
    delete_subscription(subscription_id)


def monthly_subscriptions():
    return list_subscriptions()


def remove_calendar_event(event_id: int) -> None:
    delete_calendar_event(event_id)


def remove_ics_calendar(source_id: int) -> None:
    source = get_calendar_ics_source(source_id)
    if source and source["feed_account"]:
        _delete_feed_credential(source["feed_account"])
    delete_calendar_ics_source(source_id)


def export_ics_calendar(destination: str | Path) -> Path:
    calendar = Calendar()
    calendar.add("prodid", "-//SecondBrain//Local Calendar//EN")
    calendar.add("version", "2.0")
    for event in list_calendar_events():
        component = Event()
        component.add("uid", f"{event['ical_uid']}@secondbrain.local")
        component.add("dtstamp", datetime.now(timezone.utc))
        component.add("summary", event["title"])
        if event["description"]:
            component.add("description", event["description"])
        if event["location"]:
            component.add("location", event["location"])
        if event["url"]:
            component.add("url", event["url"])
        if event["all_day"]:
            component.add("dtstart", date.fromisoformat(event["starts_at"]))
            component.add("dtend", date.fromisoformat(event["ends_at"]))
        else:
            component.add("dtstart", datetime.fromisoformat(event["starts_at"]))
            component.add("dtend", datetime.fromisoformat(event["ends_at"]))
        if event["reminder_minutes"] is not None:
            alarm = Alarm()
            alarm.add("action", "DISPLAY")
            alarm.add("description", event["title"])
            alarm.add("trigger", timedelta(minutes=-event["reminder_minutes"]))
            component.add_component(alarm)
        calendar.add_component(component)

    path = Path(destination).expanduser()
    path.write_bytes(calendar.to_ical())
    return path


__all__ = [
    "MAX_ICS_FILE_BYTES",
    "CALENDAR_FEED_KEYRING_SERVICE",
    "CalendarFeedError",
    "add_calendar_event",
    "add_calendar_feed",
    "add_monthly_subscription",
    "events_for_range",
    "export_ics_calendar",
    "export_subscriptions_csv",
    "edit_monthly_subscription",
    "disconnect_calendar_feeds",
    "import_ics_calendar",
    "import_subscriptions_csv",
    "list_calendar_events",
    "list_calendar_ics_sources",
    "monthly_subscriptions",
    "normalize_calendar_feed_url",
    "pause_monthly_subscription",
    "remove_monthly_subscription",
    "remove_calendar_event",
    "remove_ics_calendar",
    "update_calendar_event",
    "sync_calendar_feed",
]
