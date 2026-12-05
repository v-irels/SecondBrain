"""Calendar month view, event editor, and recurring subscription tracker."""

from datetime import date, datetime, timedelta
from pathlib import Path
import sqlite3

from PySide6.QtCore import QDate, QTime, Qt, QThread, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
    QApplication,
)

from calendar_service import (
    CalendarFeedError,
    add_calendar_event,
    add_calendar_feed,
    add_monthly_subscription,
    edit_monthly_subscription,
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
    remove_monthly_subscription,
    sync_calendar_feed,
    update_calendar_event,
)
from database import get_pref, set_pref
from pages.common import add_page_header
from theme import theme_palette


REMINDER_OPTIONS = (
    ("No alert", None),
    ("At time of event", 0),
    ("5 minutes before", 5),
    ("15 minutes before", 15),
    ("30 minutes before", 30),
    ("1 hour before", 60),
    ("1 day before", 1440),
)


def _python_date(value: QDate) -> date:
    return date(value.year(), value.month(), value.day())


def _qdate(value: str) -> QDate:
    return QDate.fromString(value[:10], Qt.DateFormat.ISODate)


def _event_overlaps_date(event: dict, selected: date) -> bool:
    start = datetime.fromisoformat(event["starts_at"])
    end = datetime.fromisoformat(event["ends_at"])
    day_start = datetime.combine(selected, datetime.min.time())
    day_end = day_start + timedelta(days=1)
    if start.tzinfo is not None:
        start = start.astimezone().replace(tzinfo=None)
    if end.tzinfo is not None:
        end = end.astimezone().replace(tzinfo=None)
    return start < day_end and end > day_start


def _refresh_style(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class CalendarEventDialog(QDialog):
    def __init__(
        self,
        event: dict | None = None,
        selected_date: QDate | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Edit event" if event else "Add event")
        self.setMinimumWidth(500)
        self._event_color = (event or {}).get("color", "")

        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.title_input = QLineEdit()
        self.title_input.setPlaceholderText("Event name")
        self.start_date = QDateEdit()
        self.start_date.setCalendarPopup(True)
        self.start_date.setDisplayFormat("ddd, MMM d, yyyy")
        self.end_date = QDateEdit()
        self.end_date.setCalendarPopup(True)
        self.end_date.setDisplayFormat("ddd, MMM d, yyyy")
        self.start_time = QTimeEdit(QTime(9, 0))
        self.start_time.setDisplayFormat("h:mm AP")
        self.end_time = QTimeEdit(QTime(10, 0))
        self.end_time.setDisplayFormat("h:mm AP")
        self.all_day = QCheckBox("All-day event")
        self.location_input = QLineEdit()
        self.location_input.setPlaceholderText("Optional location")
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("https://")
        self.description_input = QTextEdit()
        self.description_input.setPlaceholderText("Notes or other details")
        self.description_input.setMinimumHeight(72)

        self.reminder_box = QComboBox()
        for label, minutes in REMINDER_OPTIONS:
            self.reminder_box.addItem(label, minutes)
        self.color_button = QPushButton()
        self.color_button.setObjectName("ghost")
        self.clear_color_button = QPushButton("Reset")
        self.clear_color_button.setObjectName("ghost")
        color_row = QWidget()
        color_layout = QHBoxLayout(color_row)
        color_layout.setContentsMargins(0, 0, 0, 0)
        color_layout.addWidget(self.color_button)
        color_layout.addWidget(self.clear_color_button)
        color_layout.addStretch(1)

        self.validation_message = QLabel("")
        self.validation_message.setObjectName("muted")
        self.validation_message.setWordWrap(True)

        default_date = selected_date or QDate.currentDate()
        self.start_date.setDate(default_date)
        self.end_date.setDate(default_date)
        form.addRow("Title", self.title_input)
        form.addRow("Starts", self._date_time_row(self.start_date, self.start_time))
        form.addRow("Ends", self._date_time_row(self.end_date, self.end_time))
        form.addRow("", self.all_day)
        form.addRow("Location", self.location_input)
        form.addRow("Link", self.url_input)
        form.addRow("Alert", self.reminder_box)
        form.addRow("Event color", color_row)
        form.addRow("Notes", self.description_input)
        layout.addLayout(form)
        layout.addWidget(self.validation_message)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.all_day.toggled.connect(self.start_time.setDisabled)
        self.all_day.toggled.connect(self.end_time.setDisabled)
        self.color_button.clicked.connect(self._choose_color)
        self.clear_color_button.clicked.connect(self._clear_color)

        if event:
            self.title_input.setText(event["title"])
            self.description_input.setPlainText(event.get("description", ""))
            self.location_input.setText(event.get("location", ""))
            self.url_input.setText(event.get("url", ""))
            reminder_index = self.reminder_box.findData(event.get("reminder_minutes"))
            self.reminder_box.setCurrentIndex(max(0, reminder_index))
            start = datetime.fromisoformat(event["starts_at"])
            end = datetime.fromisoformat(event["ends_at"])
            self.start_date.setDate(QDate(start.year, start.month, start.day))
            if event["all_day"]:
                end_date = end.date() - timedelta(days=1)
                self.end_date.setDate(QDate(end_date.year, end_date.month, end_date.day))
                self.all_day.setChecked(True)
            else:
                self.end_date.setDate(QDate(end.year, end.month, end.day))
                self.start_time.setTime(QTime(start.hour, start.minute))
                self.end_time.setTime(QTime(end.hour, end.minute))
        self._update_color_button()

    @staticmethod
    def _date_time_row(date_input: QDateEdit, time_input: QTimeEdit) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(date_input, 1)
        layout.addWidget(time_input)
        return row

    def _choose_color(self):
        palette = theme_palette(get_pref("theme", "dark"))
        initial = QColor(self._event_color or palette["ACCENT"])
        selected = QColorDialog.getColor(initial, self, "Choose event color")
        if selected.isValid():
            self._event_color = selected.name().upper()
            self._update_color_button()

    def _clear_color(self):
        self._event_color = ""
        self._update_color_button()

    def _update_color_button(self):
        if self._event_color:
            self.color_button.setText(self._event_color)
            self.color_button.setStyleSheet(
                f"background-color: {self._event_color}; "
                f"color: {'#111111' if QColor(self._event_color).lightness() > 140 else '#FFFFFF'};"
            )
        else:
            self.color_button.setText("Use theme color")
            self.color_button.setStyleSheet("")

    def event_values(self) -> tuple:
        title = self.title_input.text().strip()
        description = self.description_input.toPlainText().strip()
        location = self.location_input.text().strip()
        url = self.url_input.text().strip()
        start = self.start_date.date()
        end = self.end_date.date()
        if self.all_day.isChecked():
            starts_at = start.toString(Qt.DateFormat.ISODate)
            ends_at = end.addDays(1).toString(Qt.DateFormat.ISODate)
            all_day = True
        else:
            starts_at = (
                f"{start.toString(Qt.DateFormat.ISODate)}T"
                f"{self.start_time.time().toString('HH:mm')}"
            )
            ends_at = (
                f"{end.toString(Qt.DateFormat.ISODate)}T"
                f"{self.end_time.time().toString('HH:mm')}"
            )
            all_day = False
        return (
            title,
            description,
            starts_at,
            ends_at,
            all_day,
            location,
            url,
            self.reminder_box.currentData(),
            self._event_color,
        )

    def _accept_if_valid(self):
        title, _, _, _, all_day, _, url, _, _ = self.event_values()
        if not title:
            self.validation_message.setText("Enter an event title.")
            return
        if self.end_date.date() < self.start_date.date():
            self.validation_message.setText(
                "The end date must not be before the start date."
            )
            return
        if not all_day:
            start = datetime.combine(
                _python_date(self.start_date.date()),
                self.start_time.time().toPython(),
            )
            end = datetime.combine(
                _python_date(self.end_date.date()),
                self.end_time.time().toPython(),
            )
            if end <= start:
                self.validation_message.setText("The end time must be after the start.")
                return
        if url:
            from urllib.parse import urlparse

            parsed_url = urlparse(url)
            if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
                self.validation_message.setText(
                    "Enter a full link starting with http:// or https://."
                )
                return
        self.accept()


class CalendarFeedDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add calendar feed")
        self.setMinimumWidth(500)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("For example, FamilyWall")
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("webcal:// or https:// calendar feed")
        self.url_input.setClearButtonEnabled(True)
        form.addRow("Calendar name", self.name_input)
        form.addRow("Feed address", self.url_input)
        layout.addLayout(form)

        info = QLabel(
            "The feed is cached locally and refreshed only when you choose Refresh. "
            "Its private address is stored in Windows Credential Manager."
        )
        info.setObjectName("muted")
        info.setWordWrap(True)
        layout.addWidget(info)
        self.error_label = QLabel("")
        self.error_label.setObjectName("muted")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> tuple[str, str]:
        return self.name_input.text().strip(), self.url_input.text().strip()

    def _accept_if_valid(self):
        name, url = self.values()
        if not name:
            self.error_label.setText("Enter a name for this calendar.")
            return
        try:
            normalize_calendar_feed_url(url)
        except CalendarFeedError as error:
            self.error_label.setText(str(error))
            return
        self.accept()


class _CalendarFeedWorker(QThread):
    succeeded = Signal(int, str)
    failed = Signal(str)

    def __init__(
        self,
        *,
        name: str = "",
        url: str = "",
        source_id: int | None = None,
    ):
        super().__init__(QApplication.instance())
        self.name = name
        self.url = url
        self.source_id = source_id

    def run(self):
        try:
            if self.source_id is None:
                source_id = add_calendar_feed(self.name, self.url)
                message = f"Added and synced {self.name}."
            else:
                source_id = self.source_id
                sync_calendar_feed(source_id)
                message = "Calendar feed refreshed."
        except (CalendarFeedError, ValueError, OSError, sqlite3.Error) as error:
            self.failed.emit(str(error))
            return
        self.succeeded.emit(source_id, message)


class SubscriptionDialog(QDialog):
    def __init__(self, subscription: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit subscription" if subscription else "Add subscription")
        self.setMinimumWidth(390)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("For example, music streaming")
        self.amount_input = QDoubleSpinBox()
        self.amount_input.setPrefix("$")
        self.amount_input.setDecimals(2)
        self.amount_input.setRange(0, 999999.99)
        self.amount_input.setSingleStep(1)
        self.first_due_date = QDateEdit()
        self.first_due_date.setCalendarPopup(True)
        self.first_due_date.setDisplayFormat("ddd, MMM d, yyyy")
        self.first_due_date.setDate(QDate.currentDate())
        self.explanation = QLabel(
            "Repeats monthly on this day. Months without that day use their final day."
        )
        self.explanation.setObjectName("muted")
        self.explanation.setWordWrap(True)
        self.error_label = QLabel("")
        self.error_label.setObjectName("muted")

        form.addRow("Name", self.name_input)
        form.addRow("Monthly amount", self.amount_input)
        form.addRow("First bill date", self.first_due_date)
        layout.addLayout(form)
        layout.addWidget(self.explanation)
        layout.addWidget(self.error_label)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        if subscription:
            self.name_input.setText(subscription["name"])
            self.amount_input.setValue(subscription["amount_cents"] / 100)
            self.first_due_date.setDate(_qdate(subscription["first_due_date"]))

    def values(self) -> tuple[str, int, str]:
        return (
            self.name_input.text().strip(),
            int(round(self.amount_input.value() * 100)),
            self.first_due_date.date().toString(Qt.DateFormat.ISODate),
        )

    def _accept_if_valid(self):
        if not self.name_input.text().strip():
            self.error_label.setText("Enter a subscription name.")
            return
        self.accept()


class MonthDayCell(QFrame):
    daySelected = Signal(object)
    eventSelected = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("monthDayCell")
        self.setMinimumHeight(68)
        self.setFrameShape(QFrame.Shape.StyledPanel)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 3, 4, 3)
        layout.setSpacing(2)
        self.day_button = QPushButton()
        self.day_button.setObjectName("monthDayNumber")
        self.day_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.day_button.setFixedHeight(23)
        layout.addWidget(self.day_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.events_layout = QVBoxLayout()
        self.events_layout.setContentsMargins(0, 0, 0, 0)
        self.events_layout.setSpacing(2)
        layout.addLayout(self.events_layout)
        layout.addStretch(1)
        self._day = QDate.currentDate()
        self.day_button.clicked.connect(lambda: self.daySelected.emit(self._day))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.daySelected.emit(self._day)
        super().mousePressEvent(event)

    def set_day(
        self,
        day: QDate,
        *,
        selected: bool,
        today: bool,
        outside_month: bool,
        events: list[dict],
    ):
        self._day = day
        self.day_button.setText(str(day.day()))
        self.setProperty("selectedDay", selected)
        self.setProperty("todayCell", today)
        self.setProperty("outsideMonth", outside_month)
        self.day_button.setProperty("todayNumber", today)
        _refresh_style(self)
        _refresh_style(self.day_button)

        while self.events_layout.count():
            item = self.events_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

        for event in events[:3]:
            chip = QPushButton(self._chip_text(event))
            chip.setObjectName("monthEventChip")
            chip.setProperty(
                "eventKind",
                "subscription"
                if event["source"] == "subscription"
                else "imported"
                if event["source"] == "ics"
                else "local",
            )
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setFixedHeight(19)
            chip.setToolTip(self._chip_tooltip(event))
            if event.get("color"):
                background = QColor(event["color"])
                foreground = (
                    "#111111" if background.lightness() > 140 else "#FFFFFF"
                )
                chip.setStyleSheet(
                    f"background-color: {background.name()}; color: {foreground};"
                )
            chip.clicked.connect(
                lambda _checked=False, selected_event=event: self.eventSelected.emit(
                    selected_event
                )
            )
            self.events_layout.addWidget(chip)
        if len(events) > 3:
            more = QLabel(f"+{len(events) - 3} more")
            more.setObjectName("muted")
            more.setProperty("monthMoreEvents", True)
            self.events_layout.addWidget(more)

    @staticmethod
    def _chip_text(event: dict) -> str:
        if event["source"] == "subscription":
            title = f"${event['amount_cents'] / 100:.2f} {event['title']}"
        elif event["all_day"]:
            title = event["title"]
        else:
            start = datetime.fromisoformat(event["starts_at"])
            title = f"{QTime(start.hour, start.minute).toString('h:mm')} {event['title']}"
        return QFontMetrics(QFont()).elidedText(
            title, Qt.TextElideMode.ElideRight, 155
        )

    @staticmethod
    def _chip_tooltip(event: dict) -> str:
        if event["source"] == "subscription":
            return f"{event['title']} · ${event['amount_cents'] / 100:.2f} monthly"
        return event["title"]


class MonthCalendarGrid(QWidget):
    dateSelected = Signal(object)
    monthChanged = Signal(int, int)
    eventSelected = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("monthCalendarView")
        self.setMinimumHeight(430)
        self._selected_date = QDate.currentDate()
        self._visible_month = QDate(
            self._selected_date.year(), self._selected_date.month(), 1
        )
        self._events: list[dict] = []
        self._cells: list[MonthDayCell] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)
        toolbar = QHBoxLayout()
        self.previous_button = QPushButton("‹")
        self.previous_button.setObjectName("monthNavigationButton")
        self.previous_button.setToolTip("Previous month")
        self.previous_button.setFixedWidth(40)
        self.next_button = QPushButton("›")
        self.next_button.setObjectName("monthNavigationButton")
        self.next_button.setToolTip("Next month")
        self.next_button.setFixedWidth(40)
        self.month_label = QLabel()
        self.month_label.setObjectName("calendarMonthTitle")
        self.today_button = QPushButton("Today")
        self.today_button.setObjectName("ghost")
        toolbar.addWidget(self.previous_button)
        toolbar.addWidget(self.next_button)
        toolbar.addWidget(self.month_label, 1)
        toolbar.addWidget(self.today_button)
        layout.addLayout(toolbar)

        grid_frame = QFrame()
        grid_frame.setObjectName("monthGrid")
        grid_layout = QGridLayout(grid_frame)
        grid_layout.setContentsMargins(0, 0, 0, 0)
        grid_layout.setHorizontalSpacing(5)
        grid_layout.setVerticalSpacing(5)
        for column, weekday in enumerate(
            ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
        ):
            label = QLabel(weekday)
            label.setObjectName("monthWeekday")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            grid_layout.addWidget(label, 0, column)
            grid_layout.setColumnStretch(column, 1)
        for index in range(42):
            cell = MonthDayCell()
            cell.daySelected.connect(self._select_date)
            cell.eventSelected.connect(self.eventSelected.emit)
            row, column = divmod(index, 7)
            grid_layout.addWidget(cell, row + 1, column)
            grid_layout.setRowStretch(row + 1, 1)
            self._cells.append(cell)
        layout.addWidget(grid_frame, 1)

        self.previous_button.clicked.connect(lambda: self._change_month(-1))
        self.next_button.clicked.connect(lambda: self._change_month(1))
        self.today_button.clicked.connect(self._select_today)
        self._render()

    @property
    def selected_date(self) -> QDate:
        return self._selected_date

    def set_events(self, events: list[dict]):
        self._events = events
        self._render()

    def _change_month(self, offset: int):
        target = self._visible_month.addMonths(offset)
        day = min(self._selected_date.day(), target.daysInMonth())
        self._visible_month = QDate(target.year(), target.month(), 1)
        self._selected_date = QDate(target.year(), target.month(), day)
        self._render()
        self.monthChanged.emit(target.year(), target.month())
        self.dateSelected.emit(self._selected_date)

    def _select_today(self):
        today = QDate.currentDate()
        month_changed = (
            today.year() != self._visible_month.year()
            or today.month() != self._visible_month.month()
        )
        self._selected_date = today
        self._visible_month = QDate(today.year(), today.month(), 1)
        self._render()
        if month_changed:
            self.monthChanged.emit(today.year(), today.month())
        self.dateSelected.emit(today)

    def _select_date(self, day: QDate):
        month_changed = (
            day.year() != self._visible_month.year()
            or day.month() != self._visible_month.month()
        )
        self._selected_date = day
        if month_changed:
            self._visible_month = QDate(day.year(), day.month(), 1)
            self._render()
            self.monthChanged.emit(day.year(), day.month())
        else:
            self._render()
        self.dateSelected.emit(day)

    def select_date(self, day: QDate):
        self._select_date(day)

    def _render(self):
        self.month_label.setText(self._visible_month.toString("MMMM yyyy"))
        first = QDate(self._visible_month.year(), self._visible_month.month(), 1)
        grid_start = first.addDays(-(first.dayOfWeek() - 1))
        today = QDate.currentDate()
        for index, cell in enumerate(self._cells):
            day = grid_start.addDays(index)
            python_day = date(day.year(), day.month(), day.day())
            day_events = [
                event
                for event in self._events
                if _event_overlaps_date(event, python_day)
            ]
            cell.set_day(
                day,
                selected=day == self._selected_date,
                today=day == today,
                outside_month=day.month() != self._visible_month.month(),
                events=day_events,
            )

    def visible_range(self) -> tuple[date, date]:
        first = QDate(self._visible_month.year(), self._visible_month.month(), 1)
        start = first.addDays(-(first.dayOfWeek() - 1))
        end = start.addDays(41)
        return _python_date(start), _python_date(end)


class CalendarPage(QWidget):
    def __init__(self, parent=None, *, load_events=True):
        super().__init__(parent)
        self.setObjectName("page")
        self._month_events: list[dict] = []
        self._selected_events: list[dict] = []
        self._subscriptions: list[dict] = []
        self._feed_worker: _CalendarFeedWorker | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(12)
        add_page_header(
            root,
            "Calendar",
            "Plan your days and keep recurring bills in view.",
            "calendar",
        )

        self.tabs = QTabWidget()
        self.calendar_tab = QWidget()
        self.subscriptions_tab = QWidget()
        self.tabs.addTab(self.calendar_tab, "Calendar")
        self.tabs.addTab(self.subscriptions_tab, "Subscriptions")
        root.addWidget(self.tabs, 1)
        self._build_calendar_tab()
        self._build_subscriptions_tab()

        provider_key = get_pref("calendar_provider", "apple")
        provider_index = self.provider_box.findData(provider_key)
        self.provider_box.setCurrentIndex(provider_index if provider_index >= 0 else 0)
        self.provider_box.currentIndexChanged.connect(self._provider_changed)
        self.month_grid.dateSelected.connect(self._on_date_selected)
        self.month_grid.monthChanged.connect(self._refresh_month_events)
        self.month_grid.eventSelected.connect(self._select_grid_event)
        self.event_list.itemSelectionChanged.connect(self._update_event_actions)
        self.source_box.currentIndexChanged.connect(self._update_source_actions)
        self.remove_source_button.clicked.connect(self._remove_source)
        self.add_feed_button.clicked.connect(self._add_calendar_feed)
        self.refresh_feed_button.clicked.connect(self._refresh_calendar_feed)
        self.add_event_button.clicked.connect(self._add_event)
        self.edit_event_button.clicked.connect(self._edit_event)
        self.remove_event_button.clicked.connect(self._remove_event)
        self.import_button.clicked.connect(self._import_calendar)
        self.export_button.clicked.connect(self._export_calendar)
        self.add_subscription_button.clicked.connect(self._add_subscription)
        self.edit_subscription_button.clicked.connect(self._edit_subscription)
        self.pause_subscription_button.clicked.connect(self._toggle_subscription)
        self.remove_subscription_button.clicked.connect(self._remove_subscription)
        self.import_subscriptions_button.clicked.connect(self._import_subscriptions)
        self.export_subscriptions_button.clicked.connect(self._export_subscriptions)

        self._update_provider_status()
        if load_events:
            self.refresh()

    def _build_calendar_tab(self):
        layout = QVBoxLayout(self.calendar_tab)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        provider_row = QHBoxLayout()
        self.provider_box = QComboBox()
        self.provider_box.addItem("Apple Calendar (.ics)", "apple")
        self.provider_box.addItem("Google Calendar (feed or .ics)", "google")
        self.provider_box.addItem("FamilyWall (feed URL)", "familywall")
        self.provider_box.setFixedWidth(245)
        self.provider_status = QLabel()
        self.provider_status.setObjectName("muted")
        self.provider_status.setWordWrap(True)
        self.provider_status.setMaximumHeight(38)
        self.import_button = QPushButton("Import .ics")
        self.import_button.setObjectName("ghost")
        self.export_button = QPushButton("Export .ics")
        self.export_button.setObjectName("ghost")
        self.add_feed_button = QPushButton("Add feed URL")
        self.add_feed_button.setObjectName("ghost")
        provider_row.addWidget(self.provider_box)
        provider_row.addWidget(self.import_button)
        provider_row.addWidget(self.export_button)
        provider_row.addWidget(self.add_feed_button)
        provider_row.addStretch(1)
        layout.addLayout(provider_row)
        layout.addWidget(self.provider_status)

        source_row = QHBoxLayout()
        source_row.addWidget(QLabel("Imported calendars"))
        self.source_box = QComboBox()
        self.source_box.setMinimumWidth(180)
        self.remove_source_button = QPushButton("Remove")
        self.remove_source_button.setObjectName("ghost")
        self.remove_source_button.setToolTip("Remove the selected imported calendar")
        self.refresh_feed_button = QPushButton("Refresh feed")
        self.refresh_feed_button.setObjectName("ghost")
        self.refresh_feed_button.setEnabled(False)
        source_row.addWidget(self.source_box)
        source_row.addWidget(self.refresh_feed_button)
        source_row.addWidget(self.remove_source_button)
        source_row.addStretch(1)
        layout.addLayout(source_row)

        splitter = QSplitter(Qt.Orientation.Vertical)
        self.month_grid = MonthCalendarGrid()
        splitter.addWidget(self.month_grid)

        agenda_card = QFrame()
        agenda_card.setObjectName("card")
        agenda_layout = QVBoxLayout(agenda_card)
        agenda_layout.setContentsMargins(12, 9, 12, 9)
        agenda_layout.setSpacing(6)
        self.selected_date_label = QLabel()
        self.selected_date_label.setObjectName("section")
        agenda_layout.addWidget(self.selected_date_label)
        self.event_list = QListWidget()
        self.event_list.setObjectName("inset")
        self.event_list.setWordWrap(True)
        self.event_list.setSpacing(2)
        self.event_list.setMinimumHeight(92)
        agenda_layout.addWidget(self.event_list, 1)

        actions = QHBoxLayout()
        self.add_event_button = QPushButton("Add event")
        self.edit_event_button = QPushButton("Edit")
        self.edit_event_button.setObjectName("ghost")
        self.remove_event_button = QPushButton("Remove")
        self.remove_event_button.setObjectName("ghost")
        actions.addWidget(self.add_event_button)
        actions.addWidget(self.edit_event_button)
        actions.addWidget(self.remove_event_button)
        actions.addStretch(1)
        agenda_layout.addLayout(actions)
        self.status = QLabel("")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        agenda_layout.addWidget(self.status)
        splitter.addWidget(agenda_card)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([500, 190])
        layout.addWidget(splitter, 1)

    def _build_subscriptions_tab(self):
        layout = QVBoxLayout(self.subscriptions_tab)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        title = QLabel("Monthly subscriptions")
        title.setObjectName("section")
        description = QLabel(
            "Track recurring charges locally. Active subscriptions appear on each "
            "monthly bill date in your calendar."
        )
        description.setObjectName("muted")
        description.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(description)

        self.subscription_list = QListWidget()
        self.subscription_list.setObjectName("inset")
        self.subscription_list.setSpacing(2)
        layout.addWidget(self.subscription_list, 1)
        self.subscription_status = QLabel("")
        self.subscription_status.setObjectName("muted")
        self.subscription_status.setWordWrap(True)
        layout.addWidget(self.subscription_status)

        actions = QHBoxLayout()
        self.add_subscription_button = QPushButton("Add subscription")
        self.edit_subscription_button = QPushButton("Edit")
        self.edit_subscription_button.setObjectName("ghost")
        self.pause_subscription_button = QPushButton("Pause")
        self.pause_subscription_button.setObjectName("ghost")
        self.remove_subscription_button = QPushButton("Delete")
        self.remove_subscription_button.setObjectName("ghost")
        self.import_subscriptions_button = QPushButton("Import CSV")
        self.import_subscriptions_button.setObjectName("ghost")
        self.export_subscriptions_button = QPushButton("Export CSV")
        self.export_subscriptions_button.setObjectName("ghost")
        for button in (
            self.add_subscription_button,
            self.edit_subscription_button,
            self.pause_subscription_button,
            self.remove_subscription_button,
            self.import_subscriptions_button,
            self.export_subscriptions_button,
        ):
            actions.addWidget(button)
        layout.addLayout(actions)
        self.subscription_list.itemSelectionChanged.connect(
            self._update_subscription_actions
        )

    def refresh(self):
        provider_index = self.provider_box.findData(
            get_pref("calendar_provider", "apple")
        )
        self.provider_box.blockSignals(True)
        self.provider_box.setCurrentIndex(provider_index if provider_index >= 0 else 0)
        self.provider_box.blockSignals(False)
        self._update_provider_status()
        self._refresh_sources()
        self._refresh_subscriptions()
        self._refresh_month_events(
            self.month_grid._visible_month.year(),
            self.month_grid._visible_month.month(),
        )

    def refresh_theme(self):
        self.month_grid._render()

    def _provider_changed(self, _index: int):
        set_pref("calendar_provider", str(self.provider_box.currentData()))
        self._update_provider_status()

    def _update_provider_status(self):
        messages = {
            "apple": (
                "Apple Calendar is the default. Add a webcal:// or HTTPS feed, or "
                "import an .ics file; account sign-in is not connected."
            ),
            "google": (
                "Google sign-in is not connected; you can add a public/private iCalendar "
                "feed or import an .ics file."
            ),
            "familywall": (
                "Paste a FamilyWall webcal:// link with Add feed URL. Feed addresses "
                "are stored in Windows Credential Manager."
            ),
        }
        self.provider_status.setText(messages[str(self.provider_box.currentData())])

    def _refresh_sources(self, selected_id: int | None = None):
        self.source_box.blockSignals(True)
        self.source_box.clear()
        self.source_box.addItem("No imported calendar selected", None)
        for source in list_calendar_ics_sources():
            is_feed = bool(source["feed_account"])
            label = f"{source['filename']} · web feed" if is_feed else source["filename"]
            self.source_box.addItem(label, source["id"])
            index = self.source_box.count() - 1
            self.source_box.setItemData(
                index,
                is_feed,
                Qt.ItemDataRole.UserRole + 1,
            )
            if source["last_synced_at"]:
                self.source_box.setItemData(
                    index,
                    f"Last refreshed {source['last_synced_at']}",
                    Qt.ItemDataRole.ToolTipRole,
                )
        if selected_id is not None:
            selected_index = self.source_box.findData(selected_id)
            if selected_index >= 0:
                self.source_box.setCurrentIndex(selected_index)
        self.source_box.blockSignals(False)
        self._update_source_actions()

    def _update_source_actions(self, _index: int = 0):
        index = self.source_box.currentIndex()
        has_source = self.source_box.currentData() is not None
        is_feed = bool(
            index >= 0
            and self.source_box.itemData(index, Qt.ItemDataRole.UserRole + 1)
        )
        self.remove_source_button.setEnabled(has_source)
        self.refresh_feed_button.setEnabled(
            is_feed and self._feed_worker is None
        )

    def _add_calendar_feed(self):
        dialog = CalendarFeedDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name, url = dialog.values()
        self._start_calendar_feed_worker(name=name, url=url)

    def _refresh_calendar_feed(self):
        source_id = self.source_box.currentData()
        index = self.source_box.currentIndex()
        if (
            source_id is None
            or index < 0
            or not self.source_box.itemData(index, Qt.ItemDataRole.UserRole + 1)
        ):
            return
        self._start_calendar_feed_worker(source_id=source_id)

    def _start_calendar_feed_worker(
        self,
        *,
        name: str = "",
        url: str = "",
        source_id: int | None = None,
    ):
        worker = _CalendarFeedWorker(name=name, url=url, source_id=source_id)
        self._feed_worker = worker
        worker.succeeded.connect(self._calendar_feed_succeeded)
        worker.failed.connect(self._calendar_feed_failed)
        worker.finished.connect(self._calendar_feed_finished)
        worker.finished.connect(worker.deleteLater)
        self.add_feed_button.setEnabled(False)
        self.refresh_feed_button.setEnabled(False)
        self.status.setText(
            f"Connecting to {name}…" if source_id is None else "Refreshing calendar feed…"
        )
        worker.start()

    def _calendar_feed_succeeded(self, source_id: int, message: str):
        self._refresh_sources(source_id)
        self._reload_visible_month()
        self.status.setText(message)

    def _calendar_feed_failed(self, message: str):
        self.status.setText(f"Calendar feed could not be updated: {message}")

    def _calendar_feed_finished(self):
        self._feed_worker = None
        self.add_feed_button.setEnabled(True)
        self._update_source_actions()

    def _refresh_month_events(self, year: int, month: int):
        first = QDate(year, month, 1)
        grid_start = first.addDays(-(first.dayOfWeek() - 1))
        grid_end = grid_start.addDays(41)
        self._month_events = events_for_range(
            _python_date(grid_start),
            _python_date(grid_end),
        )
        self.month_grid.set_events(self._month_events)
        self._render_selected_day()

    def _on_date_selected(self, selected: QDate):
        self._render_selected_day()

    def _render_selected_day(self):
        selected = self.month_grid.selected_date
        self.selected_date_label.setText(selected.toString("dddd, MMMM d"))
        day = _python_date(selected)
        self._selected_events = [
            event for event in self._month_events if _event_overlaps_date(event, day)
        ]
        self.event_list.clear()
        for event in self._selected_events:
            item = QListWidgetItem(self._event_label(event))
            item.setData(Qt.ItemDataRole.UserRole, event.get("id"))
            item.setData(Qt.ItemDataRole.UserRole + 1, event["source"])
            item.setData(Qt.ItemDataRole.UserRole + 2, event.get("source_id"))
            item.setData(Qt.ItemDataRole.UserRole + 3, event["starts_at"])
            item.setToolTip(self._event_tooltip(event))
            self.event_list.addItem(item)
        if not self._selected_events:
            item = QListWidgetItem("No events for this day.")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.event_list.addItem(item)
        self._update_event_actions()

    @staticmethod
    def _event_label(event: dict) -> str:
        if event["source"] == "subscription":
            return (
                f"Monthly · ${event['amount_cents'] / 100:.2f} · "
                f"{event['title']}"
            )
        if event["all_day"]:
            time_label = "All day"
        else:
            start = datetime.fromisoformat(event["starts_at"])
            end = datetime.fromisoformat(event["ends_at"])
            start_label = QTime(start.hour, start.minute).toString("h:mm AP")
            end_label = QTime(end.hour, end.minute).toString("h:mm AP")
            time_label = f"{start_label} – {end_label}"
        source_label = (
            ""
            if event["source"] == "local"
            else f" · {event['source_name']} · read-only"
        )
        return f"{time_label}  {event['title']}{source_label}"

    @staticmethod
    def _event_tooltip(event: dict) -> str:
        details = [event.get("description", "")]
        if event.get("location"):
            details.append(f"Location: {event['location']}")
        if event.get("url"):
            details.append(f"Link: {event['url']}")
        if event.get("reminder_minutes") is not None:
            details.append(f"Alert: {event['reminder_minutes']} minutes before")
        if event["source"] != "local":
            details.append(event["source_name"])
        return "\n".join(detail for detail in details if detail) or event["title"]

    def _selected_event(self) -> dict | None:
        item = self.event_list.currentItem()
        if not item:
            return None
        event_id = item.data(Qt.ItemDataRole.UserRole)
        source = item.data(Qt.ItemDataRole.UserRole + 1)
        source_id = item.data(Qt.ItemDataRole.UserRole + 2)
        starts_at = item.data(Qt.ItemDataRole.UserRole + 3)
        return next(
            (
                event
                for event in self._selected_events
                if event.get("id") == event_id
                and event["source"] == source
                and event.get("source_id") == source_id
                and event["starts_at"] == starts_at
            ),
            None,
        )

    def _select_grid_event(self, event: dict):
        self.month_grid.select_date(_qdate(event["starts_at"]))
        for index, selected_event in enumerate(self._selected_events):
            if (
                selected_event.get("id") == event.get("id")
                and selected_event.get("source_id") == event.get("source_id")
                and selected_event["source"] == event["source"]
                and selected_event["starts_at"] == event["starts_at"]
            ):
                self.event_list.setCurrentRow(index)
                break

    def _update_event_actions(self):
        event = self._selected_event()
        can_edit = bool(event and event["source"] == "local")
        is_subscription = bool(event and event["source"] == "subscription")
        self.edit_event_button.setText(
            "Edit subscription" if is_subscription else "Edit"
        )
        self.edit_event_button.setEnabled(can_edit or is_subscription)
        self.remove_event_button.setEnabled(can_edit)
        if event and event["source"] == "ics":
            self.status.setText("Imported calendar events are read-only.")
        elif event and is_subscription:
            self.status.setText("This charge repeats monthly; edit it in Subscriptions.")
        elif self.status.text() in {
            "Imported calendar events are read-only.",
            "This charge repeats monthly; edit it in Subscriptions.",
        }:
            self.status.clear()

    def _add_event(self):
        dialog = CalendarEventDialog(
            selected_date=self.month_grid.selected_date,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            add_calendar_event(*dialog.event_values())
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.status.setText("Event added.")
        self._reload_visible_month()

    def _edit_event(self):
        event = self._selected_event()
        if not event:
            return
        if event["source"] == "subscription":
            self.tabs.setCurrentWidget(self.subscriptions_tab)
            self._select_subscription(event["source_id"])
            self._edit_subscription()
            return
        if event["source"] != "local":
            return
        dialog = CalendarEventDialog(event=event, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            update_calendar_event(event["id"], *dialog.event_values())
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.status.setText("Event updated.")
        self._reload_visible_month()

    def _remove_event(self):
        event = self._selected_event()
        if not event or event["source"] != "local":
            return
        answer = QMessageBox.question(
            self,
            "Remove event",
            f"Remove “{event['title']}” from this calendar?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        remove_calendar_event(event["id"])
        self.status.setText("Event removed.")
        self._reload_visible_month()

    def _reload_visible_month(self):
        self._refresh_month_events(
            self.month_grid._visible_month.year(),
            self.month_grid._visible_month.month(),
        )

    def _import_calendar(self):
        filename, _selected_filter = QFileDialog.getOpenFileName(
            self,
            "Import an iCalendar file",
            str(Path.home()),
            "iCalendar files (*.ics);;All files (*)",
        )
        if not filename:
            return
        path = Path(filename)
        try:
            source_id = import_ics_calendar(path.name, path.read_bytes())
        except (OSError, ValueError) as error:
            self.status.setText(f"Could not import calendar: {error}")
            return
        self._refresh_sources(source_id)
        self._reload_visible_month()
        self.status.setText(f"Imported {path.name}. Its events are read-only.")

    def _export_calendar(self):
        filename, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export local events",
            str(Path.home() / "SecondBrain-calendar.ics"),
            "iCalendar files (*.ics)",
        )
        if not filename:
            return
        path = Path(filename)
        if path.suffix.casefold() != ".ics":
            path = path.with_suffix(".ics")
        try:
            export_ics_calendar(path)
        except OSError as error:
            self.status.setText(f"Could not export calendar: {error}")
            return
        self.status.setText(f"Exported local events to {path.name}.")

    def _remove_source(self):
        source_id = self.source_box.currentData()
        if source_id is None:
            return
        source_name = self.source_box.currentText()
        answer = QMessageBox.question(
            self,
            "Remove imported calendar",
            f"Remove {source_name} and its imported events from SecondBrain?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            remove_ics_calendar(source_id)
        except CalendarFeedError as error:
            self.status.setText(str(error))
            return
        self._refresh_sources()
        self._reload_visible_month()
        self.status.setText(f"Removed {source_name}.")

    def _refresh_subscriptions(self, selected_id: int | None = None):
        self.subscription_list.clear()
        subscriptions = monthly_subscriptions()
        self._subscriptions = subscriptions
        for subscription in subscriptions:
            bill_date = date.fromisoformat(subscription["first_due_date"])
            state = "Active" if subscription["active"] else "Paused"
            item = QListWidgetItem(
                f"{subscription['name']}  ·  "
                f"${subscription['amount_cents'] / 100:.2f}/month  ·  "
                f"bills {bill_date.strftime('%b')} {bill_date.day}  ·  "
                f"{state}"
            )
            item.setData(Qt.ItemDataRole.UserRole, subscription["id"])
            item.setData(Qt.ItemDataRole.UserRole + 1, subscription["active"])
            item.setToolTip(
                "The bill repeats monthly; short months use their final day."
            )
            self.subscription_list.addItem(item)
            if selected_id == subscription["id"]:
                self.subscription_list.setCurrentItem(item)
        self._update_subscription_actions()

    def _selected_subscription(self) -> dict | None:
        item = self.subscription_list.currentItem()
        if not item:
            return None
        subscription_id = item.data(Qt.ItemDataRole.UserRole)
        return next(
            (
                subscription
                for subscription in self._subscriptions
                if subscription["id"] == subscription_id
            ),
            None,
        )

    def _select_subscription(self, subscription_id: int):
        for index in range(self.subscription_list.count()):
            item = self.subscription_list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == subscription_id:
                self.subscription_list.setCurrentItem(item)
                return

    def _update_subscription_actions(self):
        subscription = self._selected_subscription()
        enabled = subscription is not None
        self.edit_subscription_button.setEnabled(enabled)
        self.pause_subscription_button.setEnabled(enabled)
        self.remove_subscription_button.setEnabled(enabled)
        self.pause_subscription_button.setText(
            "Resume" if subscription and not subscription["active"] else "Pause"
        )

    def _add_subscription(self):
        dialog = SubscriptionDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            subscription_id = add_monthly_subscription(*dialog.values())
        except ValueError as error:
            self.subscription_status.setText(str(error))
            return
        self.subscription_status.setText("Subscription added.")
        self._refresh_subscriptions(subscription_id)
        self._reload_visible_month()

    def _edit_subscription(self):
        subscription = self._selected_subscription()
        if not subscription:
            return
        dialog = SubscriptionDialog(subscription, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            edit_monthly_subscription(subscription["id"], *dialog.values())
        except ValueError as error:
            self.subscription_status.setText(str(error))
            return
        self.subscription_status.setText("Subscription updated.")
        self._refresh_subscriptions(subscription["id"])
        self._reload_visible_month()

    def _toggle_subscription(self):
        subscription = self._selected_subscription()
        if not subscription:
            return
        paused = bool(subscription["active"])
        pause_monthly_subscription(subscription["id"], paused)
        self.subscription_status.setText(
            "Subscription paused." if paused else "Subscription resumed."
        )
        self._refresh_subscriptions(subscription["id"])
        self._reload_visible_month()

    def _remove_subscription(self):
        subscription = self._selected_subscription()
        if not subscription:
            return
        answer = QMessageBox.question(
            self,
            "Delete subscription",
            f"Delete {subscription['name']} and remove its future calendar entries?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        remove_monthly_subscription(subscription["id"])
        self.subscription_status.setText("Subscription deleted.")
        self._refresh_subscriptions()
        self._reload_visible_month()

    def _import_subscriptions(self):
        filename, _selected_filter = QFileDialog.getOpenFileName(
            self,
            "Import subscriptions from CSV",
            str(Path.home()),
            "CSV files (*.csv);;All files (*)",
        )
        if not filename:
            return
        path = Path(filename)
        try:
            csv_data = path.read_bytes()
            imported_ids = import_subscriptions_csv(csv_data)
        except (OSError, ValueError) as error:
            self.subscription_status.setText(f"Could not import CSV: {error}")
            return
        message = f"Imported {len(imported_ids)} subscription(s) from {path.name}."
        if b"purchase_date" in csv_data and b"is_free_trial" in csv_data:
            message += " Review first bill dates for free-trial entries."
        self.subscription_status.setText(message)
        self._refresh_subscriptions(imported_ids[-1] if imported_ids else None)
        self._reload_visible_month()

    def _export_subscriptions(self):
        filename, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export subscriptions",
            str(Path.home() / "SecondBrain-subscriptions.csv"),
            "CSV files (*.csv)",
        )
        if not filename:
            return
        path = Path(filename)
        if path.suffix.casefold() != ".csv":
            path = path.with_suffix(".csv")
        try:
            export_subscriptions_csv(path)
        except OSError as error:
            self.subscription_status.setText(f"Could not export CSV: {error}")
            return
        self.subscription_status.setText(f"Exported subscriptions to {path.name}.")
