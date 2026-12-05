"""Compact home dashboard with clickable summaries for each section."""

from datetime import date, datetime, timedelta
from email.utils import parseaddr
import json
import logging
import time

from PySide6.QtCore import QSize, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QStyledItemDelegate,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from database import (
    add_task,
    count_notes,
    count_open_tasks,
    get_display_name,
    get_pref,
    list_all_tasks,
    list_cached_emails,
    list_notes,
    list_shifts,
    set_pref,
)
from pages.common import PageIconLabel
from shifts_service import shift_duration_hours, week_bounds
from weather_service import WeatherError, fetch_weather


_DASHBOARD_WIDGETS = (
    ("shifts", "This week's shifts", "full", "medium"),
    ("metrics", "At a glance", "full", "medium"),
    ("tasks", "Up next", "half", "medium"),
    ("notes", "Recent notes", "half", "medium"),
    ("email", "New emails", "half", "medium"),
    ("weather", "Weather", "full", "large"),
)


class _WeatherWorker(QThread):
    result = Signal(object)
    failed = Signal(str)

    def __init__(self, location: str, unit: str, parent=None):
        super().__init__(parent)
        self.location = location
        self.unit = unit

    def run(self):
        try:
            self.result.emit(fetch_weather(self.location, self.unit))
        except WeatherError as error:
            self.failed.emit(str(error))
        except Exception as error:
            logging.getLogger(__name__).exception("Weather lookup failed")
            self.failed.emit(
                f"Weather could not load: {type(error).__name__}: {error}"
            )


class _EmailPreviewDelegate(QStyledItemDelegate):
    def sizeHint(self, option, _index):
        return QSize(option.rect.width(), 54)

    def paint(self, painter, option, index):
        email = index.data(Qt.ItemDataRole.UserRole + 1) or {}
        sender, address = parseaddr(email.get("sender", ""))
        sender = sender or address or email.get("sender", "Unknown sender")
        subject = email.get("subject", "(no subject)")
        preview = email.get("preview", "").strip() or "No preview available."
        light_mode = (
            option.palette.color(QPalette.ColorRole.Window).lightness() > 128
        )
        if email.get("important"):
            subject_color = QColor("#9c202a" if light_mode else "#ffb5b8")
        else:
            subject_color = option.palette.color(QPalette.ColorRole.Text)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        row = option.rect.adjusted(2, 2, -2, -2)
        fill = option.palette.color(QPalette.ColorRole.AlternateBase)
        if option.state & QStyle.StateFlag.State_Selected:
            fill = self._blend(
                fill, option.palette.color(QPalette.ColorRole.Highlight), 0.2
            )
        elif option.state & QStyle.StateFlag.State_MouseOver:
            fill = self._blend(
                fill, option.palette.color(QPalette.ColorRole.Highlight), 0.08
            )
        painter.setPen(option.palette.color(QPalette.ColorRole.Mid))
        painter.setBrush(fill)
        painter.drawRoundedRect(row, 7, 7)

        text_rect = row.adjusted(9, 2, -8, -2)
        base_size = option.font.pixelSize()
        if base_size < 0:
            base_size = 14
        lines = (
            (sender, 12, True, option.palette.color(QPalette.ColorRole.Text)),
            (subject, 11, True, subject_color),
            (preview, 10, False, option.palette.color(QPalette.ColorRole.PlaceholderText)),
        )
        line_height = 15
        for line_index, (text, size, bold, color) in enumerate(lines):
            font = QFont(option.font)
            font.setPixelSize(min(size, base_size))
            font.setBold(bold)
            painter.setFont(font)
            painter.setPen(color)
            metrics = QFontMetrics(font)
            elided = metrics.elidedText(
                text, Qt.TextElideMode.ElideRight, text_rect.width()
            )
            line_rect = text_rect.adjusted(0, line_index * line_height, 0, 0)
            line_rect.setHeight(line_height)
            painter.drawText(
                line_rect,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                elided,
            )
        painter.restore()

    @staticmethod
    def _blend(background: QColor, foreground: QColor, amount: float) -> QColor:
        return QColor(
            round(background.red() * (1 - amount) + foreground.red() * amount),
            round(background.green() * (1 - amount) + foreground.green() * amount),
            round(background.blue() * (1 - amount) + foreground.blue() * amount),
        )


class _MetricCard(QFrame):
    clicked = Signal()

    def __init__(self, accessible_name: str):
        super().__init__()
        self.setObjectName("metricCard")
        self.setMinimumHeight(98)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(accessible_name)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (
            Qt.Key.Key_Space,
            Qt.Key.Key_Enter,
            Qt.Key.Key_Return,
        ):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class DashboardPage(QWidget):
    open_page = Signal(str)
    open_email = Signal(str)

    def __init__(self, parent=None, new_email_since: str = ""):
        super().__init__(parent)
        self.setObjectName("page")
        self._new_email_since = new_email_since

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 20, 28, 20)
        root.setSpacing(9)

        heading_frame = QFrame()
        heading_frame.setObjectName("dashboardHeader")
        heading = QVBoxLayout(heading_frame)
        heading.setContentsMargins(14, 10, 14, 10)
        heading.setSpacing(6)
        title_row = QHBoxLayout()
        title_row.setSpacing(12)
        icon = PageIconLabel("dashboard", 40)
        title_row.addWidget(icon, alignment=Qt.AlignmentFlag.AlignVCenter)
        titles = QVBoxLayout()
        titles.setSpacing(5)
        self.greeting = QLabel()
        self.greeting.setObjectName("pageTitle")
        self.date_label = QLabel()
        self.date_label.setObjectName("muted")
        titles.addWidget(self.greeting)
        titles.addWidget(self.date_label)
        title_row.addLayout(titles, 1)
        self.edit_dashboard_button = QPushButton("Edit dashboard")
        self.edit_dashboard_button.setObjectName("ghost")
        self.edit_dashboard_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_dashboard_button.clicked.connect(self._toggle_dashboard_edit)
        title_row.addWidget(self.edit_dashboard_button)
        heading.addLayout(title_row)

        capture_row = QHBoxLayout()
        capture_row.setSpacing(9)
        capture_kicker = QLabel("QUICK CAPTURE")
        capture_kicker.setObjectName("heroKicker")
        capture_row.addWidget(capture_kicker)
        self.quick_task_input = QLineEdit()
        self.quick_task_input.setObjectName("quickCaptureInput")
        self.quick_task_input.setPlaceholderText("Add a task to your list…")
        self.quick_add_button = QPushButton("Add task")
        self.quick_add_button.setObjectName("quickAddButton")
        self.quick_add_button.setCursor(Qt.CursorShape.PointingHandCursor)
        capture_row.addWidget(self.quick_task_input, 1)
        capture_row.addWidget(self.quick_add_button)
        heading.addLayout(capture_row)
        self.quick_status = QLabel("")
        self.quick_status.setObjectName("quickStatus")
        self.quick_status.setVisible(False)
        heading.addWidget(self.quick_status)
        root.addWidget(heading_frame)

        self.quick_add_button.clicked.connect(self._quick_add_task)
        self.quick_task_input.returnPressed.connect(self._quick_add_task)

        self.shift_card = QFrame()
        self.shift_card.setObjectName("card")
        shift_layout = QVBoxLayout(self.shift_card)
        shift_layout.setContentsMargins(12, 8, 12, 8)
        shift_layout.setSpacing(6)

        shift_summary = QHBoxLayout()
        shift_summary.setSpacing(9)
        shift_summary.addWidget(PageIconLabel("shifts", 30))
        shift_copy = QVBoxLayout()
        shift_copy.setSpacing(3)
        shift_title = QLabel("This week's shifts")
        shift_title.setObjectName("section")
        self.shift_detail = QLabel()
        self.shift_detail.setObjectName("muted")
        shift_copy.addWidget(shift_title)
        shift_copy.addWidget(self.shift_detail)
        shift_summary.addLayout(shift_copy, 1)
        shift_button = QPushButton("Open planner")
        shift_button.setObjectName("linkButton")
        shift_button.setCursor(Qt.CursorShape.PointingHandCursor)
        shift_button.clicked.connect(
            lambda: self.open_page.emit("shifts")
        )
        shift_summary.addWidget(shift_button)
        shift_layout.addLayout(shift_summary)

        week_strip = QHBoxLayout()
        week_strip.setSpacing(6)
        self.week_buttons = []
        for _day_index in range(7):
            day_button = QPushButton()
            day_button.setObjectName("dayChip")
            day_button.setCursor(Qt.CursorShape.PointingHandCursor)
            day_button.clicked.connect(
                lambda _checked=False: self.open_page.emit("shifts")
            )
            week_strip.addWidget(day_button, 1)
            self.week_buttons.append(day_button)
        shift_layout.addLayout(week_strip)

        self.metrics_card = QFrame()
        self.metrics_card.setObjectName("card")
        metrics_layout = QVBoxLayout(self.metrics_card)
        metrics_layout.setContentsMargins(10, 10, 10, 10)
        self.metrics = QHBoxLayout()
        self.metrics.setSpacing(12)
        metrics_layout.addLayout(self.metrics)
        self.task_value = self._metric(
            "Open tasks", "0", "See your list", "tasks", "tasks"
        )
        self.note_value = self._metric(
            "Notes", "0", "Browse saved notes", "notes", "notes"
        )
        self.email_value = self._metric(
            "New emails", "0", "Since your last visit", "email", "email"
        )

        self.task_list, self.task_card = self._preview_card(
            "Up next", "tasks", "View tasks"
        )
        self.note_list, self.note_card = self._preview_card(
            "Recent notes", "notes", "View notes"
        )
        self.email_list, self.email_card = self._preview_card(
            "Inbox", "email", "View inbox"
        )
        self.weather_card = self._build_weather_card()
        self.dashboard_widgets = {
            "shifts": self.shift_card,
            "metrics": self.metrics_card,
            "tasks": self.task_card,
            "notes": self.note_card,
            "email": self.email_card,
            "weather": self.weather_card,
        }
        self._dashboard_configuration = self._read_dashboard_configuration()
        self._dashboard_editing = False
        self.dashboard_editor = self._build_dashboard_editor()
        root.addWidget(self.dashboard_editor)
        self.widget_grid_host = QWidget()
        self.widget_grid = QGridLayout(self.widget_grid_host)
        self.widget_grid.setContentsMargins(0, 0, 0, 0)
        self.widget_grid.setHorizontalSpacing(12)
        self.widget_grid.setVerticalSpacing(12)
        self.widget_grid.setColumnStretch(0, 1)
        self.widget_grid.setColumnStretch(1, 1)
        scroll = QScrollArea()
        scroll.setObjectName("dashboardScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(self.widget_grid_host)
        root.addWidget(scroll, 1)
        self._apply_dashboard_layout()
        self._weather_worker = None
        self._weather_cached_at = 0.0
        self._weather_cache_key = None
        self._weather_request_key = None
        self._midnight_timer = QTimer(self)
        self._midnight_timer.setSingleShot(True)
        self._midnight_timer.timeout.connect(self._refresh_at_midnight)
        self._arm_midnight_refresh()
        self.refresh()

    def _build_dashboard_editor(self):
        editor = QFrame()
        editor.setObjectName("dashboardEditBar")
        layout = QVBoxLayout(editor)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(7)
        help_text = QLabel(
            "Choose a widget to resize, move, or hide it. Add hidden widgets below."
        )
        help_text.setObjectName("muted")
        help_text.setWordWrap(True)
        layout.addWidget(help_text)

        controls = QHBoxLayout()
        self.edit_widget_box = QComboBox()
        self.edit_widget_width = QComboBox()
        self.edit_widget_width.addItem("Half width", "half")
        self.edit_widget_width.addItem("Full width", "full")
        self.edit_widget_height = QComboBox()
        self.edit_widget_height.addItem("Small height", "small")
        self.edit_widget_height.addItem("Medium height", "medium")
        self.edit_widget_height.addItem("Large height", "large")
        self.move_widget_up_button = QPushButton("Move up")
        self.move_widget_up_button.setObjectName("ghost")
        self.move_widget_down_button = QPushButton("Move down")
        self.move_widget_down_button.setObjectName("ghost")
        self.toggle_widget_visibility_button = QPushButton("Hide widget")
        self.toggle_widget_visibility_button.setObjectName("ghost")
        controls.addWidget(self.edit_widget_box, 1)
        controls.addWidget(self.edit_widget_width)
        controls.addWidget(self.edit_widget_height)
        layout.addLayout(controls)

        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(self.move_widget_up_button)
        actions.addWidget(self.move_widget_down_button)
        actions.addWidget(self.toggle_widget_visibility_button)
        layout.addLayout(actions)

        add_row = QHBoxLayout()
        add_label = QLabel("Add supported widget")
        add_label.setObjectName("kicker")
        self.add_widget_box = QComboBox()
        self.add_widget_button = QPushButton("Add widget")
        self.add_widget_button.setObjectName("ghost")
        add_row.addWidget(add_label)
        add_row.addWidget(self.add_widget_box, 1)
        add_row.addWidget(self.add_widget_button)
        layout.addLayout(add_row)

        self.edit_widget_box.currentIndexChanged.connect(
            self._dashboard_editor_selection_changed
        )
        self.edit_widget_width.currentIndexChanged.connect(
            self._dashboard_editor_width_changed
        )
        self.edit_widget_height.currentIndexChanged.connect(
            self._dashboard_editor_height_changed
        )
        self.move_widget_up_button.clicked.connect(
            lambda: self._move_dashboard_widget(-1)
        )
        self.move_widget_down_button.clicked.connect(
            lambda: self._move_dashboard_widget(1)
        )
        self.toggle_widget_visibility_button.clicked.connect(
            self._toggle_dashboard_widget_visibility
        )
        self.add_widget_button.clicked.connect(self._add_dashboard_widget)
        editor.setVisible(False)
        self._update_dashboard_editor()
        return editor

    def _metric(
        self, title: str, value: str, hint: str, page: str, icon_name: str
    ):
        card = _MetricCard(f"Open {page}: {title}")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(11, 8, 11, 8)
        layout.setSpacing(2)
        card.setMinimumHeight(100)
        header = QHBoxLayout()
        header.setSpacing(8)
        icon = PageIconLabel(icon_name, 25)
        icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        heading = QLabel(title.upper())
        heading.setObjectName("kicker")
        heading.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        header.addWidget(icon)
        header.addWidget(heading, 1)
        value_label = QLabel(value)
        value_label.setObjectName("metricValue")
        value_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        hint_label = QLabel(hint)
        hint_label.setObjectName("muted")
        hint_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addLayout(header)
        layout.addWidget(value_label)
        layout.addWidget(hint_label)
        card.clicked.connect(lambda target=page: self.open_page.emit(target))
        self.metrics.addWidget(card, 1)
        return value_label

    def _preview_card(self, title: str, page: str, action: str):
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(5)

        header = QHBoxLayout()
        icon = PageIconLabel(page, 26)
        label = QLabel(title)
        label.setObjectName("section")
        button = QPushButton(action)
        button.setObjectName("linkButton")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(
            lambda _checked=False, target=page: self.open_page.emit(target)
        )
        header.addWidget(icon)
        header.addWidget(label, 1)
        header.addWidget(button)
        layout.addLayout(header)

        items = QListWidget()
        items.setObjectName("previewList")
        items.setFrameShape(QFrame.Shape.NoFrame)
        items.setWordWrap(True)
        items.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        items.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        items.setSpacing(1)
        if page == "email":
            items.setItemDelegate(_EmailPreviewDelegate(items))
        items.itemClicked.connect(
            lambda item, target=page: self._open_preview_item(target, item)
        )
        layout.addWidget(items, 1)
        return items, card

    def _build_weather_card(self):
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.addWidget(PageIconLabel("dashboard", 26))
        title = QLabel("Weather")
        title.setObjectName("section")
        header.addWidget(title, 1)
        self.weather_refresh_button = QPushButton("Refresh")
        self.weather_refresh_button.setObjectName("linkButton")
        self.weather_refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.weather_refresh_button.clicked.connect(
            lambda: self._refresh_weather(force=True)
        )
        header.addWidget(self.weather_refresh_button)
        layout.addLayout(header)

        self.weather_location_label = QLabel("")
        self.weather_location_label.setObjectName("muted")
        self.weather_status = QLabel("")
        self.weather_status.setObjectName("statusBanner")
        self.weather_status.setWordWrap(True)
        self.weather_status.setVisible(False)
        layout.addWidget(self.weather_location_label)
        layout.addWidget(self.weather_status)

        self.weather_current_label = QLabel("Set a city in Settings for a forecast.")
        self.weather_current_label.setObjectName("metricValue")
        layout.addWidget(self.weather_current_label)
        self.weather_description_label = QLabel("")
        self.weather_description_label.setObjectName("muted")
        layout.addWidget(self.weather_description_label)

        self.weather_hours_host = QWidget()
        self.weather_hours_layout = QHBoxLayout(self.weather_hours_host)
        self.weather_hours_layout.setContentsMargins(0, 0, 0, 0)
        self.weather_hours_layout.setSpacing(6)
        self.weather_hours_host.setMinimumHeight(102)
        layout.addWidget(self.weather_hours_host)
        self.weather_attribution = QLabel(
            '<a href="https://open-meteo.com/">Weather data by Open-Meteo.com</a>'
        )
        self.weather_attribution.setObjectName("muted")
        self.weather_attribution.setOpenExternalLinks(True)
        layout.addWidget(self.weather_attribution)
        return card

    def _read_dashboard_configuration(self) -> list[dict]:
        defaults = [
            {"id": widget_id, "visible": True, "width": width, "height": height}
            for widget_id, _label, width, height in _DASHBOARD_WIDGETS
        ]
        raw = get_pref("dashboard_layout", "")
        if not raw:
            return defaults
        try:
            saved = json.loads(raw)
        except json.JSONDecodeError:
            return defaults
        if not isinstance(saved, list):
            return defaults
        allowed = {
            widget_id
            for widget_id, _label, _width, _height in _DASHBOARD_WIDGETS
        }
        default_dimensions = {
            widget_id: (width, height)
            for widget_id, _label, width, height in _DASHBOARD_WIDGETS
        }
        configuration = []
        seen = set()
        for entry in saved:
            if not isinstance(entry, dict):
                continue
            widget_id = entry.get("id")
            if (
                not isinstance(widget_id, str)
                or widget_id not in allowed
                or widget_id in seen
            ):
                continue
            seen.add(widget_id)
            default_width, default_height = default_dimensions[widget_id]
            legacy_size = entry.get("size")
            legacy_dimensions = {
                "compact": ("half", "small"),
                "standard": ("half", "medium"),
                "wide": ("full", "large"),
            }
            legacy_width, legacy_height = (
                legacy_dimensions.get(legacy_size, (None, None))
                if isinstance(legacy_size, str)
                else (None, None)
            )
            width = entry.get("width")
            height = entry.get("height")
            if not isinstance(width, str) or width not in {"half", "full"}:
                width = (
                    legacy_width
                    if legacy_width is not None
                    else default_width
                )
            if (
                not isinstance(height, str)
                or height not in {"small", "medium", "large"}
            ):
                height = legacy_height or default_height
            configuration.append(
                {
                    "id": widget_id,
                    "visible": entry.get("visible") is not False,
                    "width": width,
                    "height": height,
                }
            )
        configuration.extend(
            entry for entry in defaults if entry["id"] not in seen
        )
        return configuration

    def _toggle_dashboard_edit(self):
        self._dashboard_editing = not self._dashboard_editing
        self.dashboard_editor.setVisible(self._dashboard_editing)
        self.edit_dashboard_button.setText(
            "Done editing" if self._dashboard_editing else "Edit dashboard"
        )
        self._update_dashboard_editor()

    def _selected_dashboard_widget(self):
        widget_id = self.edit_widget_box.currentData()
        return next(
            (
                entry
                for entry in self._dashboard_configuration
                if entry["id"] == widget_id
            ),
            None,
        )

    def _dashboard_editor_selection_changed(self, _index):
        entry = self._selected_dashboard_widget()
        if not entry:
            return
        blocked = self.edit_widget_width.blockSignals(True)
        self.edit_widget_width.setCurrentIndex(
            max(0, self.edit_widget_width.findData(entry["width"]))
        )
        self.edit_widget_width.blockSignals(blocked)
        blocked = self.edit_widget_height.blockSignals(True)
        self.edit_widget_height.setCurrentIndex(
            max(0, self.edit_widget_height.findData(entry["height"]))
        )
        self.edit_widget_height.blockSignals(blocked)
        self.toggle_widget_visibility_button.setText(
            "Hide widget" if entry["visible"] else "Show widget"
        )
        selected_index = self.edit_widget_box.currentIndex()
        self.move_widget_up_button.setEnabled(selected_index > 0)
        self.move_widget_down_button.setEnabled(
            selected_index < self.edit_widget_box.count() - 1
        )

    def _update_dashboard_editor(self, selected_id=None):
        if selected_id is None:
            selected_id = self.edit_widget_box.currentData()
        label_by_id = {
            widget_id: label
            for widget_id, label, _width, _height in _DASHBOARD_WIDGETS
        }
        blocked = self.edit_widget_box.blockSignals(True)
        self.edit_widget_box.clear()
        for entry in self._dashboard_configuration:
            self.edit_widget_box.addItem(label_by_id[entry["id"]], entry["id"])
        selected_index = self.edit_widget_box.findData(selected_id)
        self.edit_widget_box.setCurrentIndex(max(0, selected_index))
        self.edit_widget_box.blockSignals(blocked)

        blocked = self.add_widget_box.blockSignals(True)
        self.add_widget_box.clear()
        hidden_entries = [
            entry for entry in self._dashboard_configuration if not entry["visible"]
        ]
        for entry in hidden_entries:
            self.add_widget_box.addItem(label_by_id[entry["id"]], entry["id"])
        self.add_widget_box.blockSignals(blocked)
        self.add_widget_box.setEnabled(bool(hidden_entries))
        self.add_widget_button.setEnabled(bool(hidden_entries))
        self._dashboard_editor_selection_changed(
            self.edit_widget_box.currentIndex()
        )

    def _save_dashboard_configuration(self, selected_id=None):
        set_pref(
            "dashboard_layout",
            json.dumps(self._dashboard_configuration),
        )
        self._apply_dashboard_layout()
        self._update_dashboard_editor(selected_id)

    def _dashboard_editor_width_changed(self, index):
        entry = self._selected_dashboard_widget()
        if not entry or index < 0:
            return
        entry["width"] = self.edit_widget_width.itemData(index)
        self._save_dashboard_configuration(entry["id"])

    def _dashboard_editor_height_changed(self, index):
        entry = self._selected_dashboard_widget()
        if not entry or index < 0:
            return
        entry["height"] = self.edit_widget_height.itemData(index)
        self._save_dashboard_configuration(entry["id"])

    def _move_dashboard_widget(self, direction):
        index = self.edit_widget_box.currentIndex()
        target = index + direction
        if index < 0 or target < 0 or target >= len(self._dashboard_configuration):
            return
        self._dashboard_configuration[index], self._dashboard_configuration[target] = (
            self._dashboard_configuration[target],
            self._dashboard_configuration[index],
        )
        self._save_dashboard_configuration(
            self._dashboard_configuration[target]["id"]
        )

    def _toggle_dashboard_widget_visibility(self):
        entry = self._selected_dashboard_widget()
        if not entry:
            return
        entry["visible"] = not entry["visible"]
        self._save_dashboard_configuration(entry["id"])

    def _add_dashboard_widget(self):
        widget_id = self.add_widget_box.currentData()
        entry = next(
            (
                item
                for item in self._dashboard_configuration
                if item["id"] == widget_id
            ),
            None,
        )
        if not entry:
            return
        entry["visible"] = True
        self._save_dashboard_configuration(widget_id)

    def _apply_dashboard_layout(self):
        while self.widget_grid.count():
            item = self.widget_grid.takeAt(0)
            if item.widget():
                item.widget().hide()
        for widget in self.dashboard_widgets.values():
            widget.hide()

        card_heights = {
            "shifts": {"small": 220, "medium": 280, "large": 350},
            "metrics": {"small": 120, "medium": 150, "large": 190},
            "tasks": {"small": 130, "medium": 205, "large": 270},
            "notes": {"small": 130, "medium": 205, "large": 270},
            "email": {"small": 145, "medium": 205, "large": 270},
            "weather": {"small": 360, "medium": 400, "large": 440},
        }
        row = 0
        column = 0
        for entry in self._dashboard_configuration:
            widget_id = entry["id"]
            widget = self.dashboard_widgets[widget_id]
            visible = entry.get("visible", True)
            if widget_id == "email":
                visible = visible and get_pref("dashboard_email_preview", "1") == "1"
            height = entry.get("height", "medium")
            width = entry.get("width", "half")
            widget.setFixedHeight(card_heights[widget_id][height])
            list_widget = {
                "tasks": self.task_list,
                "notes": self.note_list,
                "email": self.email_list,
            }.get(widget_id)
            if list_widget:
                list_heights = (
                    {"small": 54, "medium": 108, "large": 162}
                    if widget_id == "email"
                    else {"small": 60, "medium": 112, "large": 170}
                )
                list_widget.setMaximumHeight(list_heights[height])
            if not visible:
                continue
            widget.setProperty("dashboardWidth", width)
            widget.setProperty("dashboardHeight", height)
            if width == "full":
                if column:
                    row += 1
                    column = 0
                self.widget_grid.addWidget(widget, row, 0, 1, 2)
                row += 1
                column = 0
            else:
                if column == 2:
                    row += 1
                    column = 0
                self.widget_grid.addWidget(widget, row, column)
                column += 1
                if column == 2:
                    row += 1
                    column = 0
            widget.show()

    def _refresh_weather(self, force=False):
        location = get_pref("weather_location", "").strip()
        unit = get_pref("weather_unit", "fahrenheit")
        if not location:
            self.weather_location_label.setText("Location not set")
            self.weather_current_label.setText("Set a city or postal code in Settings.")
            self.weather_description_label.clear()
            self._clear_weather_hours()
            self.weather_status.setVisible(False)
            return
        cache_key = (location.casefold(), unit)
        if (
            not force
            and cache_key == self._weather_cache_key
            and time.monotonic() - self._weather_cached_at < 20 * 60
        ):
            return
        if self._weather_worker is not None:
            return
        self._weather_request_key = cache_key
        self.weather_location_label.setText(location)
        self.weather_status.setText("Loading current conditions and 6-hour forecast…")
        self.weather_status.setProperty("error", False)
        self.weather_status.setVisible(True)
        self.weather_status.style().unpolish(self.weather_status)
        self.weather_status.style().polish(self.weather_status)
        worker = _WeatherWorker(location, unit, parent=self)
        self._weather_worker = worker
        worker.result.connect(self._weather_loaded)
        worker.failed.connect(self._weather_failed)
        worker.finished.connect(self._weather_finished)
        worker.start()

    def _weather_finished(self):
        worker = self._weather_worker
        self._weather_worker = None
        if worker:
            worker.deleteLater()
        location = get_pref("weather_location", "").strip()
        current_key = (
            location.casefold(),
            get_pref("weather_unit", "fahrenheit"),
        )
        if location and current_key != self._weather_request_key:
            QTimer.singleShot(0, self._refresh_weather)

    def _weather_loaded(self, data: dict):
        current_key = (
            get_pref("weather_location", "").strip().casefold(),
            get_pref("weather_unit", "fahrenheit"),
        )
        if current_key != self._weather_request_key:
            return
        self._weather_cache_key = self._weather_request_key
        self._weather_cached_at = time.monotonic()
        current = data["current"]
        unit_mark = "°F" if data["unit"] == "fahrenheit" else "°C"
        temperature = current.get("temperature")
        temp_text = f"{round(temperature)}{unit_mark}" if temperature is not None else "—"
        self.weather_location_label.setText(data["location"])
        self.weather_current_label.setText(temp_text)
        feels_like = current.get("apparent_temperature")
        feels_text = (
            f" · feels like {round(feels_like)}{unit_mark}"
            if feels_like is not None
            else ""
        )
        self.weather_description_label.setText(
            f"{current['description']}{feels_text}"
        )
        self.weather_status.setText("Updated just now")
        self.weather_status.setProperty("error", False)
        self.weather_status.setVisible(True)
        self.weather_status.style().unpolish(self.weather_status)
        self.weather_status.style().polish(self.weather_status)
        self._clear_weather_hours()
        for hour in data["hours"]:
            block = QFrame()
            block.setObjectName("weatherHour")
            block.setMinimumHeight(92)
            block_layout = QVBoxLayout(block)
            block_layout.setContentsMargins(7, 5, 7, 5)
            block_layout.setSpacing(2)
            time_label = QLabel(self._weather_hour_label(hour["time"]))
            time_label.setObjectName("kicker")
            value = hour.get("temperature")
            value_label = QLabel(
                f"{round(value)}{unit_mark}" if value is not None else "—"
            )
            value_label.setObjectName("section")
            description = QLabel(hour["description"])
            description.setObjectName("muted")
            description.setWordWrap(True)
            block_layout.addWidget(time_label)
            block_layout.addWidget(value_label)
            block_layout.addWidget(description)
            probability = hour.get("precipitation_probability")
            if probability is not None:
                rain_label = QLabel(f"{round(probability)}% rain")
                rain_label.setObjectName("muted")
                block_layout.addWidget(rain_label)
            self.weather_hours_layout.addWidget(block, 1)
        if not data["hours"]:
            label = QLabel("No hourly forecast is available right now.")
            label.setObjectName("muted")
            self.weather_hours_layout.addWidget(label)

    def _weather_failed(self, message: str):
        current_key = (
            get_pref("weather_location", "").strip().casefold(),
            get_pref("weather_unit", "fahrenheit"),
        )
        if current_key != self._weather_request_key:
            return
        self.weather_status.setText(message)
        self.weather_status.setProperty("error", True)
        self.weather_status.setVisible(True)
        self.weather_status.style().unpolish(self.weather_status)
        self.weather_status.style().polish(self.weather_status)
        self.weather_current_label.setText("Forecast unavailable")

    def _clear_weather_hours(self):
        while self.weather_hours_layout.count():
            item = self.weather_hours_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

    @staticmethod
    def _weather_hour_label(timestamp: str) -> str:
        try:
            return datetime.fromisoformat(timestamp).strftime("%I %p").lstrip("0")
        except ValueError:
            return timestamp

    def refresh(self):
        self._refresh_weather()
        self._dashboard_configuration = self._read_dashboard_configuration()
        self._apply_dashboard_layout()
        self._update_dashboard_editor()
        name = get_display_name()
        greeting = self._time_greeting()
        self.greeting.setText(
            f"Good {greeting}, {name}" if name else f"Good {greeting}"
        )
        today = datetime.now().astimezone()
        self.date_label.setText(today.strftime("%A, %B %d"))

        self.task_value.setText(str(count_open_tasks()))
        self.note_value.setText(str(count_notes()))
        week_start, week_end = week_bounds(date.today())
        shifts = list_shifts(week_start.isoformat(), week_end.isoformat())
        shifts_by_day = {}
        for shift in shifts:
            shifts_by_day.setdefault(shift["shift_date"], []).append(shift)
        hours = sum(
            shift_duration_hours(shift["start_time"], shift["end_time"])
            for shift in shifts
        )
        for index, day_button in enumerate(self.week_buttons):
            day = week_start + timedelta(days=index)
            day_shifts = shifts_by_day.get(day.isoformat(), [])
            if day_shifts:
                first_shift = day_shifts[0]
                detail = (
                    f"{self._compact_time(first_shift['start_time'])}–"
                    f"{self._compact_time(first_shift['end_time'])}"
                )
                if len(day_shifts) > 1:
                    detail += f" +{len(day_shifts) - 1}"
            else:
                detail = "No shift"
            day_button.setText(f"{day.strftime('%a')} {day.day}\n{detail}")
            day_button.setToolTip(
                "\n".join(
                    f"{self._display_time(shift['start_time'])}–"
                    f"{self._display_time(shift['end_time'])}"
                    for shift in day_shifts
                )
                or "No shift scheduled"
            )
            day_button.setAccessibleName(
                f"Open shifts for {day.strftime('%A, %B %d')}"
            )
            day_button.setProperty("hasShift", bool(day_shifts))
            day_button.setProperty("today", day == date.today())
            day_button.style().unpolish(day_button)
            day_button.style().polish(day_button)
            day_button.update()
        if shifts:
            next_shift = shifts[0]
            shift_day = date.fromisoformat(next_shift["shift_date"])
            start_label = datetime.strptime(
                next_shift["start_time"][:5], "%H:%M"
            ).strftime("%I:%M %p").lstrip("0")
            self.shift_detail.setText(
                f"{len(shifts)} shifts · {hours:g} hours · next: "
                f"{shift_day.strftime('%a')} at {start_label}"
            )
        else:
            self.shift_detail.setText(
                "No shifts planned this week. Add a shift to see your estimate."
            )
        emails = [
            email
            for email in list_cached_emails()
            if self._email_received_after(email, self._new_email_since)
        ]
        self.email_value.setText(str(len(emails)))
        self._fill_list(
            self.task_list,
            [
                self._short_text(task["title"], 72)
                for task in list_all_tasks()
                if not task["done"]
            ][:3],
            "No open tasks. Your day is clear.",
        )
        self._fill_list(
            self.note_list,
            [self._short_text(note["body"], 90) for note in list_notes()[:3]],
            "No notes saved yet.",
        )
        self.email_list.clear()
        if not emails:
            message = (
                "No new emails since you last opened SecondBrain."
                if get_pref("gmail_account")
                else "Connect Google to check for new emails."
            )
            self._empty_item(self.email_list, message)
            return
        for email in emails[:3]:
            preview = email.get("preview", "").strip()
            text = f"{email['sender']}\n{email['subject']}"
            if preview:
                text += f"\n{preview[:90]}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, email["uid"])
            item.setData(Qt.ItemDataRole.UserRole + 1, email)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, text)
            item.setToolTip(email["subject"])
            self.email_list.addItem(item)

    def set_new_email_since(self, timestamp: str):
        self._new_email_since = timestamp
        self.refresh()

    def _refresh_at_midnight(self):
        self.refresh()
        self._arm_midnight_refresh()

    def _arm_midnight_refresh(self):
        now = datetime.now()
        midnight = (now + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        self._midnight_timer.start(
            max(1, int((midnight - now).total_seconds() * 1000))
        )

    @staticmethod
    def _email_received_after(email: dict, timestamp: str) -> bool:
        if not timestamp:
            return False
        try:
            received = datetime.fromisoformat(
                email["received_at"].replace("Z", "+00:00")
            ).astimezone()
            baseline = datetime.fromisoformat(
                timestamp.replace("Z", "+00:00")
            ).astimezone()
        except (KeyError, TypeError, ValueError):
            return False
        return received > baseline

    @staticmethod
    def _compact_time(value: str) -> str:
        parsed = datetime.strptime(value[:5], "%H:%M")
        hour = parsed.strftime("%I").lstrip("0")
        minute = parsed.strftime("%M")
        suffix = parsed.strftime("%p").lower()[0]
        return f"{hour}{':' + minute if minute != '00' else ''}{suffix}"

    @staticmethod
    def _display_time(value: str) -> str:
        return datetime.strptime(value[:5], "%H:%M").strftime("%I:%M %p").lstrip("0")

    def _quick_add_task(self):
        title = self.quick_task_input.text().strip()
        if not title:
            self._set_quick_status("Type a task before adding it.", error=True)
            return
        if add_task(title) is None:
            self._set_quick_status("The task could not be added.", error=True)
            return
        self.quick_task_input.clear()
        self._set_quick_status("Added to your task list.", success=True)
        self.refresh()

    def _set_quick_status(self, text: str, *, success=False, error=False):
        self.quick_status.setText(text)
        self.quick_status.setVisible(bool(text))
        self.quick_status.setProperty("success", success)
        self.quick_status.setProperty("error", error)
        self.quick_status.style().unpolish(self.quick_status)
        self.quick_status.style().polish(self.quick_status)
        self.quick_status.update()

    def _open_preview_item(self, page: str, item: QListWidgetItem):
        if page == "email":
            message_id = item.data(Qt.ItemDataRole.UserRole)
            if message_id:
                self.open_email.emit(str(message_id))
                return
        self.open_page.emit(page)

    @staticmethod
    def _time_greeting():
        hour = datetime.now().hour
        if hour < 12:
            return "morning"
        if hour < 17:
            return "afternoon"
        return "evening"

    @staticmethod
    def _short_text(value: str, limit: int) -> str:
        normalized = " ".join(value.split())
        if len(normalized) <= limit:
            return normalized
        return normalized[: limit - 1].rstrip() + "…"

    @classmethod
    def _fill_list(cls, widget, values, empty_text):
        widget.clear()
        if not values:
            cls._empty_item(widget, empty_text)
            return
        for value in values:
            item = QListWidgetItem(value)
            item.setToolTip(value)
            widget.addItem(item)

    @staticmethod
    def _empty_item(widget, text):
        item = QListWidgetItem(text)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        app = QApplication.instance()
        if app:
            item.setForeground(app.palette().color(QPalette.ColorRole.PlaceholderText))
        widget.addItem(item)
