"""Weekly shift planner with manual entry and on-device schedule OCR."""

from datetime import date, datetime, timedelta
from pathlib import Path
import sqlite3

from PySide6.QtCore import QDate, QThread, QTime, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFrame,
    QDateEdit,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from database import (
    add_shift,
    add_shifts,
    add_schedule_import,
    delete_shift,
    get_display_name,
    get_hourly_wage,
    get_schedule_import_image,
    list_schedule_imports,
    list_shifts,
)
from pages.common import add_page_header
from shifts_service import (
    ScheduleOCRError,
    parse_schedule_candidates,
    read_schedule_image,
    schedule_week_start,
    shift_duration_hours,
    week_bounds,
)


MAX_IMAGE_BYTES = 10 * 1024 * 1024


class _OCRWorker(QThread):
    succeeded = Signal(str)
    failed = Signal(str)

    def __init__(self, image_data: bytes, user_name: str, parent=None):
        super().__init__(parent)
        self.image_data = image_data
        self.user_name = user_name

    def run(self):
        try:
            text = read_schedule_image(self.image_data, self.user_name)
        except ScheduleOCRError as error:
            self.failed.emit(str(error))
            return
        self.succeeded.emit(text)


class ShiftsPage(QWidget):
    data_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("page")
        self._selected_image_data = b""
        self._selected_filename = ""
        self._ocr_worker = None

        root = QVBoxLayout(self)
        root.setContentsMargins(30, 24, 30, 24)
        root.setSpacing(13)
        add_page_header(
            root,
            "Shifts",
            "Plan your week and estimate pay from your saved hourly rate.",
            "shifts",
        )

        self.week_card = QFrame()
        self.week_card.setObjectName("card")
        week_layout = QHBoxLayout(self.week_card)
        week_layout.setContentsMargins(18, 12, 18, 12)
        week_layout.setSpacing(18)

        week_picker_column = QVBoxLayout()
        week_picker_column.setSpacing(4)
        week_label = QLabel("WEEK OF")
        week_label.setObjectName("kicker")
        self.week_picker = QDateEdit()
        self.week_picker.setCalendarPopup(True)
        self.week_picker.setDisplayFormat("ddd, MMM d, yyyy")
        today = QDate.currentDate()
        self.week_picker.setDate(today.addDays(1 - today.dayOfWeek()))
        week_picker_column.addWidget(week_label)
        week_picker_column.addWidget(self.week_picker)
        week_layout.addLayout(week_picker_column)

        summary_column = QVBoxLayout()
        summary_column.setSpacing(2)
        self.week_range_label = QLabel()
        self.week_range_label.setObjectName("muted")
        self.week_pay_label = QLabel("$0.00")
        self.week_pay_label.setObjectName("metricValue")
        self.week_detail_label = QLabel()
        self.week_detail_label.setObjectName("muted")
        summary_column.addWidget(self.week_range_label)
        summary_column.addWidget(self.week_pay_label)
        summary_column.addWidget(self.week_detail_label)
        week_layout.addLayout(summary_column, 1)

        root.addWidget(self.week_card)
        self.day_card = QFrame()
        self.day_card.setObjectName("card")
        daily_layout = QHBoxLayout(self.day_card)
        daily_layout.setContentsMargins(10, 8, 10, 8)
        daily_layout.setSpacing(4)
        self.daily_values = []
        for _ in range(7):
            daily_cell = QVBoxLayout()
            daily_cell.setSpacing(2)
            day_label = QLabel()
            day_label.setObjectName("kicker")
            day_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            day_value = QLabel()
            day_value.setObjectName("muted")
            day_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
            daily_cell.addWidget(day_label)
            daily_cell.addWidget(day_value)
            daily_layout.addLayout(daily_cell, 1)
            self.daily_values.append((day_label, day_value))
        root.addWidget(self.day_card)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("shiftTabs")
        self.schedule_tab = self._build_schedule_tab()
        self.import_tab = self._build_import_tab()
        self.tabs.addTab(self.schedule_tab, "My shifts")
        self.tabs.addTab(self.import_tab, "Import a schedule image")
        root.addWidget(self.tabs, 1)

        self.week_picker.dateChanged.connect(self._week_changed)
        self._restore_latest_import()
        self.refresh()

    def _build_schedule_tab(self):
        tab = QWidget()
        layout = QHBoxLayout(tab)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(12)

        schedule_card = QFrame()
        schedule_card.setObjectName("card")
        schedule_layout = QVBoxLayout(schedule_card)
        schedule_layout.setContentsMargins(16, 14, 16, 14)
        schedule_layout.setSpacing(9)
        schedule_header = QHBoxLayout()
        title = QLabel("This week's shifts")
        title.setObjectName("section")
        self.shift_count_label = QLabel()
        self.shift_count_label.setObjectName("muted")
        schedule_header.addWidget(title)
        schedule_header.addStretch()
        schedule_header.addWidget(self.shift_count_label)
        schedule_layout.addLayout(schedule_header)

        self.shift_table = QTableWidget(0, 5)
        self.shift_table.setHorizontalHeaderLabels(
            ("Day", "Start", "End", "Hours", "Est. pay")
        )
        self.shift_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.shift_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.shift_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.shift_table.verticalHeader().setVisible(False)
        self.shift_table.horizontalHeader().setStretchLastSection(True)
        self.shift_table.setAlternatingRowColors(False)
        self.shift_table.setMinimumHeight(230)
        self.shift_empty_label = QLabel(
            "No shifts for this week yet. Add one or import a schedule image."
        )
        self.shift_empty_label.setObjectName("muted")
        self.shift_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.shift_empty_label.setMinimumHeight(150)
        schedule_layout.addWidget(self.shift_table, 1)
        schedule_layout.addWidget(self.shift_empty_label)

        self.schedule_status = QLabel("")
        self.schedule_status.setObjectName("muted")
        self.delete_button = QPushButton("Remove selected")
        self.delete_button.setObjectName("ghost")
        footer = QHBoxLayout()
        footer.addWidget(self.schedule_status, 1)
        footer.addWidget(self.delete_button)
        schedule_layout.addLayout(footer)
        layout.addWidget(schedule_card, 3)

        entry_card = QFrame()
        entry_card.setObjectName("card")
        entry_layout = QVBoxLayout(entry_card)
        entry_layout.setContentsMargins(16, 14, 16, 14)
        entry_layout.setSpacing(9)
        entry_title = QLabel("Add a shift")
        entry_title.setObjectName("section")
        entry_hint = QLabel("Overnight shifts are supported. Breaks are not deducted.")
        entry_hint.setObjectName("muted")
        entry_hint.setWordWrap(True)
        entry_layout.addWidget(entry_title)
        entry_layout.addWidget(entry_hint)

        self.shift_date = QDateEdit()
        self.shift_date.setCalendarPopup(True)
        self.shift_date.setDisplayFormat("ddd, MMM d, yyyy")
        self.shift_date.setDate(self.week_picker.date())
        self.start_time = QTimeEdit()
        self.start_time.setDisplayFormat("h:mm AP")
        self.start_time.setTime(QTime(9, 0))
        self.end_time = QTimeEdit()
        self.end_time.setDisplayFormat("h:mm AP")
        self.end_time.setTime(QTime(17, 0))

        for label, control in (
            ("Date", self.shift_date),
            ("Start", self.start_time),
            ("End", self.end_time),
        ):
            field_label = QLabel(label)
            field_label.setObjectName("kicker")
            entry_layout.addWidget(field_label)
            entry_layout.addWidget(control)

        self.add_button = QPushButton("Add shift")
        entry_layout.addStretch()
        entry_layout.addWidget(self.add_button)
        layout.addWidget(entry_card, 2)

        self.add_button.clicked.connect(self._add_manual_shift)
        self.delete_button.clicked.connect(self._delete_selected_shift)
        return tab

    def _build_import_tab(self):
        tab = QWidget()
        tab_layout = QVBoxLayout(tab)
        tab_layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(9)

        controls = QHBoxLayout()
        self.upload_button = QPushButton("Choose image")
        self.filename_label = QLabel("No image selected")
        self.filename_label.setObjectName("muted")
        self.filename_label.setMinimumWidth(80)
        self.filename_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.name_input = QLineEdit(get_display_name())
        self.name_input.setPlaceholderText("Your name as shown on the schedule")
        self.name_input.setMaximumWidth(230)
        self.read_image_button = QPushButton("Read image locally")
        self.read_image_button.setEnabled(False)
        controls.addWidget(self.upload_button)
        controls.addWidget(self.filename_label, 1)
        controls.addWidget(self.name_input)
        controls.addWidget(self.read_image_button)
        layout.addLayout(controls)

        local_notice = QLabel(
            "Image text is processed on this device. Review all matches before "
            "adding them; OCR can misread schedule details."
        )
        local_notice.setObjectName("muted")
        local_notice.setWordWrap(True)
        layout.addWidget(local_notice)

        image_text_row = QHBoxLayout()
        self.image_preview = QLabel("Schedule image preview")
        self.image_preview.setObjectName("imagePreview")
        self.image_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_preview.setMinimumSize(210, 150)
        self.image_preview.setMaximumWidth(280)
        image_text_row.addWidget(self.image_preview)

        text_column = QVBoxLayout()
        text_label = QLabel("Recognized text")
        text_label.setObjectName("section")
        self.ocr_text = QTextEdit()
        self.ocr_text.setPlaceholderText(
            "Choose an image and read it. You can correct the recognized text here."
        )
        self.ocr_text.setMinimumHeight(150)
        text_column.addWidget(text_label)
        text_column.addWidget(self.ocr_text, 1)
        image_text_row.addLayout(text_column, 1)
        layout.addLayout(image_text_row, 1)

        candidate_heading = QHBoxLayout()
        candidate_title = QLabel("Review matching shifts")
        candidate_title.setObjectName("section")
        self.parse_button = QPushButton("Find matches")
        self.parse_button.setObjectName("ghost")
        self.add_candidates_button = QPushButton("Add reviewed shifts")
        candidate_heading.addWidget(candidate_title, 1)
        candidate_heading.addWidget(self.parse_button)
        candidate_heading.addWidget(self.add_candidates_button)
        layout.addLayout(candidate_heading)

        self.candidate_table = QTableWidget(0, 3)
        self.candidate_table.setHorizontalHeaderLabels(("Date", "Start", "End"))
        self.candidate_table.horizontalHeader().setStretchLastSection(True)
        self.candidate_table.verticalHeader().setVisible(False)
        self.candidate_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.candidate_table.setMinimumHeight(105)
        self.candidate_table.setMaximumHeight(150)
        layout.addWidget(self.candidate_table)

        self.import_status = QLabel("")
        self.import_status.setObjectName("muted")
        self.import_status.setWordWrap(True)
        layout.addWidget(self.import_status)

        scroll.setWidget(content)
        tab_layout.addWidget(scroll)
        self.upload_button.clicked.connect(self._choose_image)
        self.read_image_button.clicked.connect(self._read_image)
        self.parse_button.clicked.connect(self._find_matches)
        self.add_candidates_button.clicked.connect(self._add_candidates)
        return tab

    def _week(self):
        selected = datetime.strptime(
            self.week_picker.date().toString("yyyy-MM-dd"), "%Y-%m-%d"
        ).date()
        return week_bounds(selected)

    def _week_changed(self, selected_date):
        selected = datetime.strptime(
            selected_date.toString("yyyy-MM-dd"), "%Y-%m-%d"
        ).date()
        monday, _ = week_bounds(selected)
        if selected != monday:
            self.week_picker.blockSignals(True)
            self.week_picker.setDate(QDate(monday.year, monday.month, monday.day))
            self.week_picker.blockSignals(False)
        self.shift_date.setDate(QDate(monday.year, monday.month, monday.day))
        self.refresh()

    def refresh(self):
        week_start, week_end = self._week()
        self.week_range_label.setText(
            f"{week_start.strftime('%a, %b %d')} – {week_end.strftime('%a, %b %d')}"
        )
        shifts = list_shifts(week_start.isoformat(), week_end.isoformat())
        wage = get_hourly_wage()
        daily_hours = {
            week_start + timedelta(days=day): 0.0 for day in range(7)
        }
        total_hours = sum(
            shift_duration_hours(shift["start_time"], shift["end_time"])
            for shift in shifts
        )
        for shift in shifts:
            shift_date = date.fromisoformat(shift["shift_date"])
            daily_hours[shift_date] += shift_duration_hours(
                shift["start_time"], shift["end_time"]
            )
        self.week_pay_label.setText(f"${total_hours * wage:,.2f}")
        if wage > 0:
            self.week_detail_label.setText(
                f"{total_hours:g} scheduled hours · {len(shifts)} "
                f"shift{'s' if len(shifts) != 1 else ''} · ${wage:,.2f}/hr"
            )
        else:
            self.week_detail_label.setText(
                f"{total_hours:g} scheduled hours · {len(shifts)} shifts · "
                "Set hourly pay in Settings for an estimate"
            )
        for day_index, (day_label, day_value) in enumerate(self.daily_values):
            current_day = week_start + timedelta(days=day_index)
            hours = daily_hours[current_day]
            day_label.setText(current_day.strftime("%a %d"))
            day_value.setText(
                f"{hours:g} h\n${hours * wage:,.2f}"
                if wage > 0
                else f"{hours:g} h\nPay unset"
            )

        self.shift_count_label.setText(
            f"{len(shifts)} shift{'s' if len(shifts) != 1 else ''}"
        )
        self.shift_table.setVisible(bool(shifts))
        self.shift_empty_label.setVisible(not shifts)
        self.shift_table.setRowCount(len(shifts))
        for row, shift in enumerate(shifts):
            hours = shift_duration_hours(shift["start_time"], shift["end_time"])
            shift_day = date.fromisoformat(shift["shift_date"])
            values = (
                shift_day.strftime("%a, %b %d"),
                datetime.strptime(shift["start_time"][:5], "%H:%M")
                .strftime("%I:%M %p")
                .lstrip("0"),
                datetime.strptime(shift["end_time"][:5], "%H:%M")
                .strftime("%I:%M %p")
                .lstrip("0"),
                f"{hours:g}",
                f"${hours * wage:,.2f}" if wage > 0 else "—",
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setData(Qt.ItemDataRole.UserRole, shift["id"])
                self.shift_table.setItem(row, column, item)

    def _add_manual_shift(self):
        shift_date = self.shift_date.date().toString("yyyy-MM-dd")
        start_time = self.start_time.time().toString("HH:mm")
        end_time = self.end_time.time().toString("HH:mm")
        try:
            add_shift(shift_date, start_time, end_time)
        except (OSError, sqlite3.Error, ValueError) as error:
            self.schedule_status.setText(f"Could not add the shift: {error}")
            return
        self.schedule_status.setText("Shift added.")
        self.refresh()
        self.data_changed.emit()

    def _delete_selected_shift(self):
        row = self.shift_table.currentRow()
        item = self.shift_table.item(row, 0) if row >= 0 else None
        shift_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        if shift_id is None:
            self.schedule_status.setText("Select a shift to remove.")
            return
        try:
            delete_shift(shift_id)
        except (OSError, sqlite3.Error) as error:
            self.schedule_status.setText(f"Could not remove the shift: {error}")
            return
        self.schedule_status.setText("Shift removed.")
        self.refresh()
        self.data_changed.emit()

    def _choose_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose a schedule image",
            "",
            "Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)",
        )
        if not path:
            return
        try:
            image_data = Path(path).read_bytes()
        except OSError as error:
            self.import_status.setText(f"Could not read the image: {error}")
            return
        if len(image_data) > MAX_IMAGE_BYTES:
            self.import_status.setText("Choose an image smaller than 10 MB.")
            return
        pixmap = QPixmap()
        if not pixmap.loadFromData(image_data):
            self.import_status.setText("The selected file is not a readable image.")
            return

        self._selected_image_data = image_data
        self._selected_filename = Path(path).name
        self.filename_label.setText(self._selected_filename)
        self._show_image(pixmap)
        self.read_image_button.setEnabled(True)
        self.import_status.setText("Image ready for local text extraction.")
        self.tabs.setCurrentWidget(self.import_tab)

    def _show_image(self, pixmap: QPixmap):
        self.image_preview.setPixmap(
            pixmap.scaled(
                self.image_preview.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        self.image_preview.setText("")

    def _read_image(self):
        if not self._selected_image_data:
            self.import_status.setText("Choose a schedule image first.")
            return
        if not self.name_input.text().strip():
            self.import_status.setText("Enter the name to look for on the schedule.")
            return
        self.read_image_button.setEnabled(False)
        self.import_status.setText("Reading image on this device…")
        worker = _OCRWorker(
            self._selected_image_data,
            self.name_input.text().strip(),
            self,
        )
        worker.succeeded.connect(self._ocr_succeeded)
        worker.failed.connect(self._ocr_failed)
        worker.finished.connect(lambda: setattr(self, "_ocr_worker", None))
        self._ocr_worker = worker
        worker.start()

    def _ocr_succeeded(self, text: str):
        self.read_image_button.setEnabled(bool(self._selected_image_data))
        self.ocr_text.setPlainText(text)
        detected_week = schedule_week_start(text)
        if detected_week:
            self.week_picker.setDate(
                QDate(detected_week.year, detected_week.month, detected_week.day)
            )
        save_error = None
        try:
            add_schedule_import(
                self._selected_filename,
                self._selected_image_data,
                text,
            )
        except (OSError, sqlite3.Error, ValueError) as error:
            save_error = error
        match_count = self._find_matches(update_status=False)
        if save_error:
            self.import_status.setText(
                f"Text was read, but the image could not be saved to local data: "
                f"{save_error}"
            )
        elif match_count:
            self.import_status.setText(
                f"Schedule read and saved locally. Review {match_count} possible "
                "shift(s) below."
            )
        else:
            self.import_status.setText(
                "Schedule text was saved locally, but no matching shifts were found. "
                "Check the name, week, and recognized text, or add shifts manually."
            )

    def _ocr_failed(self, message: str):
        self.read_image_button.setEnabled(bool(self._selected_image_data))
        self.import_status.setText(message)

    def _find_matches(self, update_status=True):
        week_start, _ = self._week()
        candidates = parse_schedule_candidates(
            self.ocr_text.toPlainText(),
            self.name_input.text(),
            week_start,
        )
        self.candidate_table.setRowCount(len(candidates))
        for row, candidate in enumerate(candidates):
            values = (
                candidate["shift_date"],
                candidate["start_time"],
                candidate["end_time"],
            )
            for column, value in enumerate(values):
                self.candidate_table.setItem(row, column, QTableWidgetItem(value))
        if candidates and update_status:
            self.import_status.setText(
                f"Found {len(candidates)} possible shift(s). Check and edit the rows "
                "before adding them."
            )
        elif update_status:
            self.import_status.setText(
                "No matching rows found. Add shifts manually or correct the OCR text "
                "and name, then try again."
            )
        return len(candidates)

    def _add_candidates(self):
        rows = []
        week_start, week_end = self._week()
        for row in range(self.candidate_table.rowCount()):
            values = [
                self.candidate_table.item(row, column).text().strip()
                if self.candidate_table.item(row, column)
                else ""
                for column in range(3)
            ]
            try:
                candidate_date = date.fromisoformat(values[0])
                if not week_start <= candidate_date <= week_end:
                    raise ValueError("Candidate dates must be within the selected week.")
                shift_duration_hours(values[1], values[2])
            except ValueError as error:
                self.import_status.setText(f"Check row {row + 1}: {error}")
                return
            rows.append((values[0], values[1], values[2]))

        if not rows:
            self.import_status.setText("There are no reviewed shifts to add.")
            return
        try:
            add_shifts(rows)
        except (OSError, sqlite3.Error, ValueError) as error:
            self.import_status.setText(f"Could not add the shifts: {error}")
            return

        self.import_status.setText(f"Added {len(rows)} reviewed shift(s).")
        self.candidate_table.setRowCount(0)
        self.refresh()
        self.data_changed.emit()

    def _restore_latest_import(self):
        imports = list_schedule_imports(limit=1)
        if not imports:
            return
        saved = get_schedule_import_image(imports[0]["id"])
        if not saved:
            return
        pixmap = QPixmap()
        image_data = bytes(saved["image_data"])
        if pixmap.loadFromData(image_data):
            self._selected_image_data = image_data
            self._selected_filename = saved["filename"]
            self.filename_label.setText(saved["filename"])
            self._show_image(pixmap)
            self.read_image_button.setEnabled(True)
            self.ocr_text.setPlainText(saved["ocr_text"])
            detected_week = schedule_week_start(saved["ocr_text"])
            if detected_week:
                self.week_picker.setDate(
                    QDate(
                        detected_week.year,
                        detected_week.month,
                        detected_week.day,
                    )
                )
            self._find_matches()
