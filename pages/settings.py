"""Profile, appearance, navigation, and local data settings."""

import sqlite3
from pathlib import Path
from urllib.parse import urlencode

import requests
from PySide6.QtCore import QThread, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QColorDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from database import (
    DATA_DIR,
    backup_database,
    get_display_name,
    get_hourly_wage,
    get_pref,
    init_db,
    restore_database,
    reset_personal_data,
    set_display_name,
    set_hourly_wage,
    set_pref,
)
from pages.common import add_page_header
from gmail_service import GmailError, disconnect_gmail
from spotify_service import SpotifyError, disconnect_spotify
from calendar_service import CalendarFeedError, disconnect_calendar_feeds
from theme import (
    BUILTIN_THEME_OPTIONS,
    COMMUNITY_COLOR_FIELDS,
    COMMUNITY_THEME_DIR,
    delete_community_theme,
    load_community_themes,
    read_community_theme,
    save_community_theme,
    theme_palette,
)
from update_service import (
    GITHUB_RELEASES_PAGE_URL,
    UpdateCheckError,
    get_latest_release,
)

class _ResetPersonalDataWorker(QThread):
    succeeded = Signal(str)
    failed = Signal(str)

    def run(self):
        try:
            gmail_message = disconnect_gmail()
            spotify_message = disconnect_spotify()
            disconnected_feeds = disconnect_calendar_feeds()
            reset_personal_data()
        except (
            CalendarFeedError,
            GmailError,
            SpotifyError,
            OSError,
            sqlite3.Error,
        ) as error:
            self.failed.emit(str(error))
            return
        feed_message = (
            f"Removed {disconnected_feeds} saved calendar feed address(es)."
        )
        self.succeeded.emit(
            f"{gmail_message} {spotify_message} {feed_message}"
        )


class _UpdateCheckWorker(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def run(self):
        try:
            self.succeeded.emit(get_latest_release())
        except (requests.RequestException, UpdateCheckError) as error:
            self.failed.emit(str(error))


class SettingsPage(QWidget):
    settings_changed = Signal()
    personal_data_reset = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("page")

        root = QVBoxLayout(self)
        root.setContentsMargins(32, 26, 32, 24)
        root.setSpacing(14)
        add_page_header(
            root,
            "Settings",
            "Make SecondBrain feel like yours and keep your data safe.",
            "settings",
        )

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        cards = QVBoxLayout(content)
        cards.setContentsMargins(0, 0, 8, 0)
        cards.setSpacing(12)
        cards.addWidget(self._build_profile_card())
        cards.addWidget(self._build_appearance_card())
        cards.addWidget(self._build_weather_card())
        cards.addWidget(self._build_contact_card())
        cards.addWidget(self._build_updates_card())
        cards.addWidget(self._build_data_card())
        cards.addStretch()
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        self.load_settings()
        self._reset_worker = None
        self._update_worker = None
        self.theme_box.currentIndexChanged.connect(self._apply_theme_selection)

    def _card(self, title: str, subtitle: str):
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        title_label = QLabel(title)
        title_label.setObjectName("section")
        subtitle_label = QLabel(subtitle)
        subtitle_label.setObjectName("muted")
        subtitle_label.setWordWrap(True)
        layout.addWidget(title_label)
        layout.addWidget(subtitle_label)
        return card, layout

    def _build_profile_card(self):
        card, layout = self._card(
            "Profile",
            "These details stay in your local SecondBrain profile.",
        )
        fields = QGridLayout()
        fields.setHorizontalSpacing(14)
        fields.setVerticalSpacing(8)

        name_label = QLabel("Display name")
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("Your name")
        wage_label = QLabel("Hourly wage")
        self.wage_input = QLineEdit()
        self.wage_input.setPlaceholderText("18.50")
        fields.addWidget(name_label, 0, 0)
        fields.addWidget(self.name_input, 0, 1)
        fields.addWidget(wage_label, 1, 0)
        fields.addWidget(self.wage_input, 1, 1)
        layout.addLayout(fields)

        buttons = QHBoxLayout()
        self.save_button = QPushButton("Save settings")
        self.revert_button = QPushButton("Revert")
        self.revert_button.setObjectName("ghost")
        self.status = QLabel("")
        self.status.setObjectName("settingsStatus")
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.revert_button)
        buttons.addWidget(self.status, 1)
        layout.addLayout(buttons)
        self.save_button.clicked.connect(self.save_settings)
        self.revert_button.clicked.connect(self.load_settings)
        return card

    def _build_appearance_card(self):
        card, layout = self._card(
            "Appearance & navigation",
            "Set your color theme, startup page, and sidebar behavior.",
        )
        fields = QGridLayout()
        fields.setHorizontalSpacing(14)
        fields.setVerticalSpacing(9)

        fields.addWidget(QLabel("Color theme"), 0, 0)
        self.theme_box = QComboBox()
        for label, theme_name in BUILTIN_THEME_OPTIONS:
            self.theme_box.addItem(label, theme_name)
        self.theme_box.setMinimumWidth(230)
        fields.addWidget(self.theme_box, 0, 1)
        theme_hint = QLabel("Theme changes are applied and saved immediately.")
        theme_hint.setObjectName("muted")
        fields.addWidget(theme_hint, 0, 2)

        fields.addWidget(QLabel("Startup page"), 1, 0)
        self.start_page_box = QComboBox()
        for label, page in (
            ("Dashboard", "dashboard"),
            ("Shifts", "shifts"),
            ("Calendar", "calendar"),
            ("Tasks", "tasks"),
            ("Notes", "notes"),
            ("Email", "email"),
            ("Music", "music"),
            ("Focus", "focus"),
        ):
            self.start_page_box.addItem(label, page)
        fields.addWidget(self.start_page_box, 1, 1)
        layout.addLayout(fields)

        self.compact_sidebar = QCheckBox("Start with the icon-only sidebar")
        self.show_email_preview = QCheckBox("Show new email preview on the dashboard")
        layout.addWidget(self.compact_sidebar)
        layout.addWidget(self.show_email_preview)
        self.community_theme_toggle = QPushButton("Show custom settings")
        self.community_theme_toggle.setObjectName("ghost")
        self.community_theme_toggle.setCheckable(True)
        self.community_theme_editor = QWidget()
        community_layout = QVBoxLayout(self.community_theme_editor)
        community_layout.setContentsMargins(0, 0, 0, 0)
        community_layout.setSpacing(10)
        self._build_community_theme_editor(community_layout)
        self.community_theme_editor.hide()
        self.community_theme_toggle.toggled.connect(
            self._toggle_community_theme_editor
        )
        layout.addWidget(
            self.community_theme_toggle,
            alignment=Qt.AlignmentFlag.AlignLeft,
        )
        layout.addWidget(self.community_theme_editor)
        return card

    def _toggle_community_theme_editor(self, visible):
        self.community_theme_editor.setVisible(visible)
        self.community_theme_toggle.setText(
            "Hide custom settings" if visible else "Show custom settings"
        )

    def _build_community_theme_editor(self, layout):
        heading = QLabel("Community themes")
        heading.setObjectName("section")
        layout.addWidget(heading)
        hint = QLabel(
            "Create shareable color themes as JSON files. Import one, or copy a "
            "file into the community themes folder."
        )
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        saved_row = QHBoxLayout()
        self.community_theme_box = QComboBox()
        self.community_theme_box.setMinimumWidth(220)
        self.apply_community_theme_button = QPushButton("Apply selected")
        self.apply_community_theme_button.setObjectName("ghost")
        self.import_community_theme_button = QPushButton("Import file")
        self.import_community_theme_button.setObjectName("ghost")
        self.open_community_folder_button = QPushButton("Open folder")
        self.open_community_folder_button.setObjectName("ghost")
        saved_row.addWidget(self.community_theme_box, 1)
        saved_row.addWidget(self.apply_community_theme_button)
        saved_row.addWidget(self.import_community_theme_button)
        saved_row.addWidget(self.open_community_folder_button)
        layout.addLayout(saved_row)

        self.community_theme_name = QLineEdit()
        self.community_theme_name.setPlaceholderText("Name your theme")
        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("Theme name"))
        name_row.addWidget(self.community_theme_name, 1)
        layout.addLayout(name_row)

        self.community_color_inputs = {}
        self.community_color_swatches = {}
        color_grid = QGridLayout()
        color_grid.setHorizontalSpacing(14)
        color_grid.setVerticalSpacing(7)
        for index, (key, label, _token) in enumerate(COMMUNITY_COLOR_FIELDS):
            row, pair = divmod(index, 2)
            column = pair * 3
            color_label = QLabel(label)
            color_input = QLineEdit()
            color_input.setPlaceholderText("#RRGGBB")
            color_input.setMaximumWidth(110)
            swatch = QPushButton()
            swatch.setFixedSize(34, 32)
            swatch.setToolTip(f"Choose {label.lower()}")
            swatch.clicked.connect(
                lambda _checked=False, color_key=key:
                self._choose_community_color(color_key)
            )
            color_input.editingFinished.connect(
                lambda color_key=key: self._update_community_swatch(color_key)
            )
            color_grid.addWidget(color_label, row, column)
            color_grid.addWidget(color_input, row, column + 1)
            color_grid.addWidget(swatch, row, column + 2)
            color_grid.setColumnStretch(column + 1, 1)
            self.community_color_inputs[key] = color_input
            self.community_color_swatches[key] = swatch
        layout.addLayout(color_grid)

        actions = QHBoxLayout()
        self.save_community_theme_button = QPushButton("Save as new theme")
        self.update_community_theme_button = QPushButton("Update selected")
        self.update_community_theme_button.setObjectName("ghost")
        self.delete_community_theme_button = QPushButton("Delete selected")
        self.delete_community_theme_button.setObjectName("danger")
        self.refresh_community_themes_button = QPushButton("Refresh list")
        self.refresh_community_themes_button.setObjectName("ghost")
        actions.addWidget(self.save_community_theme_button)
        actions.addWidget(self.update_community_theme_button)
        actions.addWidget(self.delete_community_theme_button)
        actions.addWidget(self.refresh_community_themes_button)
        layout.addLayout(actions)
        self.community_theme_status = QLabel("")
        self.community_theme_status.setObjectName("settingsStatus")
        self.community_theme_status.setWordWrap(True)
        layout.addWidget(self.community_theme_status)

        self.community_theme_box.currentIndexChanged.connect(
            self._load_selected_community_theme
        )
        self.apply_community_theme_button.clicked.connect(
            self._apply_selected_community_theme
        )
        self.import_community_theme_button.clicked.connect(
            self._import_community_theme
        )
        self.open_community_folder_button.clicked.connect(
            self._open_community_theme_folder
        )
        self.save_community_theme_button.clicked.connect(
            self._save_new_community_theme
        )
        self.update_community_theme_button.clicked.connect(
            self._update_selected_community_theme
        )
        self.delete_community_theme_button.clicked.connect(
            self._delete_selected_community_theme
        )
        self.refresh_community_themes_button.clicked.connect(
            self._refresh_community_theme_lists
        )

    def _build_data_card(self):
        card, layout = self._card(
            "Local data & backups",
            "Your notes, tasks, calendar events, shifts, imported calendars, schedule images, "
            "preferences, and cached email previews are saved here. "
            "Google and Spotify tokens and private calendar feed addresses remain "
            "protected in Windows Credential "
            "Manager and are never included in a backup.",
        )
        self.data_path = QLabel(str(DATA_DIR))
        self.data_path.setObjectName("pathLabel")
        self.data_path.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.data_path.setWordWrap(True)
        layout.addWidget(self.data_path)

        buttons = QHBoxLayout()
        self.backup_button = QPushButton("Create backup")
        self.backup_button.setObjectName("ghost")
        self.restore_button = QPushButton("Restore backup")
        self.restore_button.setObjectName("ghost")
        self.data_status = QLabel("")
        self.data_status.setObjectName("dataStatus")
        buttons.addWidget(self.backup_button)
        buttons.addWidget(self.restore_button)
        buttons.addWidget(self.data_status, 1)
        layout.addLayout(buttons)
        self.backup_button.clicked.connect(self._create_backup)
        self.restore_button.clicked.connect(self._restore_backup)

        reset_description = QLabel(
            "Permanently clear this profile, including saved Google and Spotify sign-in "
            "and private calendar feed addresses. Existing backup files are not deleted."
        )
        reset_description.setObjectName("muted")
        reset_description.setWordWrap(True)
        layout.addWidget(reset_description)
        self.reset_button = QPushButton("Reset all personal data")
        self.reset_button.setObjectName("danger")
        self.reset_button.clicked.connect(self._confirm_reset)
        layout.addWidget(self.reset_button, alignment=Qt.AlignmentFlag.AlignLeft)
        return card

    def _build_weather_card(self):
        card, layout = self._card(
            "Weather",
            "Use a city or postal code for your dashboard forecast. Location is "
            "sent to Open-Meteo to find local conditions; no device location is used.",
        )
        row = QHBoxLayout()
        self.weather_location_input = QLineEdit()
        self.weather_location_input.setPlaceholderText("City, state or postal code")
        self.weather_unit_box = QComboBox()
        self.weather_unit_box.addItem("Fahrenheit (°F)", "fahrenheit")
        self.weather_unit_box.addItem("Celsius (°C)", "celsius")
        self.weather_unit_box.setMinimumWidth(150)
        self.weather_save_button = QPushButton("Save weather settings")
        self.weather_save_button.setObjectName("ghost")
        self.weather_status = QLabel("")
        self.weather_status.setObjectName("settingsStatus")
        row.addWidget(self.weather_location_input, 1)
        row.addWidget(self.weather_unit_box)
        row.addWidget(self.weather_save_button)
        layout.addLayout(row)
        layout.addWidget(self.weather_status)
        self.weather_save_button.clicked.connect(self._save_weather_settings)
        return card

    def _build_contact_card(self):
        card, layout = self._card(
            "Contact & ideas",
            "Write a message and choose Open email draft. This opens your default "
            "email app with no recipient set. Add an address before sending; "
            "SecondBrain does not send or store the message.",
        )
        self.contact_message = QPlainTextEdit()
        self.contact_message.setPlaceholderText(
            "Share a suggestion, report a problem, or send a note."
        )
        self.contact_message.setMaximumHeight(140)
        layout.addWidget(self.contact_message)

        row = QHBoxLayout()
        self.contact_button = QPushButton("Open email draft")
        self.contact_status = QLabel("")
        self.contact_status.setObjectName("settingsStatus")
        row.addWidget(self.contact_button)
        row.addWidget(self.contact_status, 1)
        layout.addLayout(row)
        self.contact_button.clicked.connect(self._open_contact_email)
        return card

    def _open_contact_email(self):
        body = self.contact_message.toPlainText().strip()
        if not body:
            self._set_contact_status("Write a message or idea first.", error=True)
            return
        query = urlencode(
            {"subject": "SecondBrain feedback", "body": body}
        )
        url = QUrl(f"mailto:?{query}")
        if not QDesktopServices.openUrl(url):
            self._set_contact_status(
                "Could not open your default email app.", error=True
            )
            return
        self._set_contact_status(
            "Email draft opened. Add a recipient, then review and send it."
        )

    def _set_contact_status(self, text, error=False):
        self.contact_status.setText(text)
        self.contact_status.setProperty("error", error)
        self.contact_status.style().unpolish(self.contact_status)
        self.contact_status.style().polish(self.contact_status)
        self.contact_status.update()

    def _build_updates_card(self):
        card, layout = self._card(
            "Software updates",
            "Check GitHub for the latest published release. This source build "
            "only reports release information and opens GitHub; it does not "
            "download or install unsigned installers.",
        )
        row = QHBoxLayout()
        self.check_updates_button = QPushButton("Check for updates")
        self.open_release_button = QPushButton("Open latest release")
        self.open_release_button.setObjectName("ghost")
        self.open_release_button.setEnabled(False)
        self.open_release_button.hide()
        row.addWidget(self.check_updates_button)
        row.addWidget(self.open_release_button)
        layout.addLayout(row)
        self.update_status = QLabel("")
        self.update_status.setObjectName("settingsStatus")
        self.update_status.setWordWrap(True)
        self.update_status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.update_status)
        self.check_updates_button.clicked.connect(self._check_for_updates)
        self.open_release_button.clicked.connect(self._open_latest_release)
        return card

    def _check_for_updates(self):
        if self._update_worker and self._update_worker.isRunning():
            return
        self.check_updates_button.setEnabled(False)
        self.open_release_button.setEnabled(False)
        self.open_release_button.hide()
        self._set_update_status("Checking GitHub Releases…")
        worker = _UpdateCheckWorker(self)
        self._update_worker = worker
        worker.succeeded.connect(self._update_check_succeeded)
        worker.failed.connect(self._update_check_failed)
        worker.finished.connect(self._update_check_finished)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _update_check_succeeded(self, release):
        if release is None:
            self._set_update_status(
                "No published GitHub release is available yet."
            )
            return
        self._set_update_status(
            f"Latest published release: {release['tag_name']} — "
            f"{release['name']}. Review the release page before updating; "
            "this source build has no installed-version marker."
        )
        self.open_release_button.setEnabled(True)
        self.open_release_button.show()

    def _update_check_failed(self, message):
        self._set_update_status(
            f"Could not check GitHub Releases: {message}",
            error=True,
        )

    def _update_check_finished(self):
        self._update_worker = None
        self.check_updates_button.setEnabled(True)

    def _open_latest_release(self):
        if not QDesktopServices.openUrl(QUrl(GITHUB_RELEASES_PAGE_URL)):
            self._set_update_status(
                "Could not open the GitHub Releases page.", error=True
            )

    def _set_update_status(self, text, error=False):
        self.update_status.setText(text)
        self.update_status.setProperty("error", error)
        self.update_status.style().unpolish(self.update_status)
        self.update_status.style().polish(self.update_status)
        self.update_status.update()

    def load_settings(self):
        self.name_input.setText(get_display_name())
        self.wage_input.setText(f"{get_hourly_wage():.2f}")
        active_theme = get_pref("theme", "dark")
        self._refresh_theme_options(active_theme)
        self._refresh_community_theme_options(
            active_theme if active_theme.startswith("community:") else None
        )
        signals_blocked = self.theme_box.blockSignals(True)
        self._select_data(self.theme_box, active_theme)
        self.theme_box.blockSignals(signals_blocked)
        if not active_theme.startswith("community:") and not self.community_theme_box.currentData():
            self.community_theme_name.clear()
            self._set_community_color_values(
                self._color_values_for_theme(active_theme)
            )
        self._select_data(self.start_page_box, get_pref("start_page", "dashboard"))
        self.compact_sidebar.setChecked(get_pref("sidebar_collapsed", "0") == "1")
        self.show_email_preview.setChecked(
            get_pref("dashboard_email_preview", "1") == "1"
        )
        self.weather_location_input.setText(get_pref("weather_location", ""))
        self._select_data(
            self.weather_unit_box, get_pref("weather_unit", "fahrenheit")
        )
        self._set_status("")

    def _refresh_theme_options(self, selected_key=None):
        issues = []
        themes = load_community_themes(issues)
        blocked = self.theme_box.blockSignals(True)
        self.theme_box.clear()
        for label, key in BUILTIN_THEME_OPTIONS:
            self.theme_box.addItem(label, key)
        for key, theme in sorted(
            themes.items(), key=lambda item: item[1]["name"].casefold()
        ):
            self.theme_box.addItem(f"Community — {theme['name']}", key)
        self._select_data(
            self.theme_box,
            selected_key or get_pref("theme", "dark"),
        )
        self.theme_box.blockSignals(blocked)
        if issues:
            self._set_community_theme_status(
                f"Skipped {len(issues)} invalid theme file(s); see the app log for details.",
                error=True,
            )

    def _refresh_community_theme_options(self, selected_key=None):
        issues = []
        themes = load_community_themes(issues)
        blocked = self.community_theme_box.blockSignals(True)
        previous_key = self.community_theme_box.currentData()
        self.community_theme_box.clear()
        for key, theme in sorted(
            themes.items(), key=lambda item: item[1]["name"].casefold()
        ):
            self.community_theme_box.addItem(theme["name"], key)
        preferred = selected_key or previous_key
        if preferred:
            self._select_data(self.community_theme_box, preferred)
        elif self.community_theme_box.count():
            self.community_theme_box.setCurrentIndex(0)
        self.community_theme_box.blockSignals(blocked)
        self._load_selected_community_theme(self.community_theme_box.currentIndex())
        self.update_community_theme_button.setEnabled(
            self.community_theme_box.currentIndex() >= 0
        )
        self.delete_community_theme_button.setEnabled(
            self.community_theme_box.currentIndex() >= 0
        )
        if issues:
            self._set_community_theme_status(
                f"Skipped {len(issues)} invalid theme file(s); see the app log for details.",
                error=True,
            )

    def _refresh_community_theme_lists(self):
        active_theme = self.theme_box.currentData()
        selected_theme = self.community_theme_box.currentData()
        self._refresh_theme_options(active_theme)
        self._refresh_community_theme_options(selected_theme)
        self._set_community_theme_status("Community theme list refreshed.")

    def _load_selected_community_theme(self, _index):
        theme_key = self.community_theme_box.currentData()
        theme = load_community_themes().get(theme_key)
        if theme:
            self.community_theme_name.setText(theme["name"])
            self._set_community_color_values(theme["colors"])
        else:
            self.community_theme_name.clear()
            self._set_community_color_values(
                self._color_values_for_theme(
                    self.theme_box.currentData() or "dark"
                )
            )

    @staticmethod
    def _color_values_for_theme(theme_name):
        palette = theme_palette(theme_name)
        return {
            key: palette[token]
            for key, _label, token in COMMUNITY_COLOR_FIELDS
        }

    def _set_community_color_values(self, colors):
        for key, _label, _token in COMMUNITY_COLOR_FIELDS:
            self.community_color_inputs[key].setText(colors.get(key, ""))
            self._update_community_swatch(key)

    def _current_community_colors(self):
        return {
            key: color_input.text().strip()
            for key, color_input in self.community_color_inputs.items()
        }

    def _choose_community_color(self, key):
        current = QColor(self.community_color_inputs[key].text())
        selected = QColorDialog.getColor(
            current if current.isValid() else QColor("#FFFFFF"),
            self,
            f"Choose {key.replace('_', ' ')}",
        )
        if selected.isValid():
            self.community_color_inputs[key].setText(selected.name().upper())
            self._update_community_swatch(key)

    def _update_community_swatch(self, key):
        color_input = self.community_color_inputs[key]
        color = QColor(color_input.text().strip())
        swatch = self.community_color_swatches[key]
        swatch.setStyleSheet(
            f"background-color: {color.name()}; border: 1px solid #808080;"
            if color.isValid()
            else ""
        )

    def _apply_selected_community_theme(self):
        theme_key = self.community_theme_box.currentData()
        if not theme_key:
            self._set_community_theme_status("Create or import a theme first.", error=True)
            return
        index = self.theme_box.findData(theme_key)
        if index < 0:
            self._set_community_theme_status("That theme is no longer available.", error=True)
            return
        if index == self.theme_box.currentIndex():
            self._apply_theme_selection(index)
        else:
            self.theme_box.setCurrentIndex(index)

    def _save_new_community_theme(self):
        try:
            path = save_community_theme(
                self.community_theme_name.text(),
                self._current_community_colors(),
            )
        except (FileExistsError, OSError, ValueError) as error:
            self._set_community_theme_status(str(error), error=True)
            return
        theme_key = f"community:{path.stem}"
        self._refresh_theme_options(theme_key)
        self._refresh_community_theme_options(theme_key)
        self._apply_selected_community_theme()
        self._set_community_theme_status(
            f"Saved {path.name}. Share this JSON file with others."
        )

    def _update_selected_community_theme(self):
        theme_key = self.community_theme_box.currentData()
        theme = load_community_themes().get(theme_key)
        if not theme:
            self._set_community_theme_status("Select a saved community theme first.", error=True)
            return
        if self.community_theme_name.text().strip() != theme["name"]:
            self._set_community_theme_status(
                "To rename a theme, save it as a new theme and delete the old one.",
                error=True,
            )
            return
        try:
            path = save_community_theme(
                theme["name"],
                self._current_community_colors(),
                overwrite=True,
            )
        except (OSError, ValueError) as error:
            self._set_community_theme_status(str(error), error=True)
            return
        self._refresh_theme_options(theme_key)
        self._refresh_community_theme_options(theme_key)
        if self.theme_box.currentData() == theme_key:
            self._apply_theme_selection(self.theme_box.currentIndex())
        self._set_community_theme_status(f"Updated {path.name}.")

    def _import_community_theme(self):
        source, _filter = QFileDialog.getOpenFileName(
            self,
            "Import community theme",
            str(Path.home()),
            "SecondBrain theme (*.json);;All files (*)",
        )
        if not source:
            return
        try:
            theme = read_community_theme(source)
            try:
                path = save_community_theme(theme["name"], theme["colors"])
            except FileExistsError:
                answer = QMessageBox.question(
                    self,
                    "Replace community theme?",
                    f"A theme named “{theme['name']}” already exists. Replace it?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
                path = save_community_theme(
                    theme["name"], theme["colors"], overwrite=True
                )
        except (OSError, ValueError) as error:
            self._set_community_theme_status(str(error), error=True)
            return
        theme_key = f"community:{path.stem}"
        self._refresh_theme_options(get_pref("theme", "dark"))
        self._refresh_community_theme_options(theme_key)
        self._apply_selected_community_theme()
        self._set_community_theme_status(f"Imported and applied {path.name}.")

    def _delete_selected_community_theme(self):
        theme_key = self.community_theme_box.currentData()
        theme = load_community_themes().get(theme_key)
        if not theme:
            self._set_community_theme_status("Select a saved community theme first.", error=True)
            return
        answer = QMessageBox.question(
            self,
            "Delete community theme?",
            f"Delete “{theme['name']}”? This removes its local JSON file.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self.theme_box.currentData() == theme_key:
            self._select_data(self.theme_box, "dark")
        try:
            delete_community_theme(theme_key)
        except (FileNotFoundError, OSError, ValueError) as error:
            self._set_community_theme_status(str(error), error=True)
            return
        self._refresh_theme_options()
        self._refresh_community_theme_options()
        self._set_community_theme_status(f"Deleted {theme['name']}.")

    def _open_community_theme_folder(self):
        try:
            COMMUNITY_THEME_DIR.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self._set_community_theme_status(str(error), error=True)
            return
        if not QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(COMMUNITY_THEME_DIR))
        ):
            self._set_community_theme_status(
                f"Could not open {COMMUNITY_THEME_DIR}.", error=True
            )

    def _set_community_theme_status(self, text, error=False):
        self.community_theme_status.setText(text)
        self.community_theme_status.setProperty("error", error)
        self.community_theme_status.style().unpolish(self.community_theme_status)
        self.community_theme_status.style().polish(self.community_theme_status)
        self.community_theme_status.update()

    def save_settings(self):
        raw = self.wage_input.text().replace("$", "").replace(",", "").strip()
        if not raw:
            self._set_status("Enter an hourly wage, like 18.50.", error=True)
            return
        try:
            wage = float(raw)
        except ValueError:
            self._set_status("Wage has to be a number, like 18.50.", error=True)
            return
        if wage < 0 or wage > 10000:
            self._set_status("Enter a wage between 0 and 10,000.", error=True)
            return

        set_display_name(self.name_input.text())
        set_hourly_wage(wage)
        set_pref("theme", str(self.theme_box.currentData()))
        set_pref("start_page", str(self.start_page_box.currentData()))
        set_pref("sidebar_collapsed", "1" if self.compact_sidebar.isChecked() else "0")
        set_pref(
            "dashboard_email_preview",
            "1" if self.show_email_preview.isChecked() else "0",
        )
        self.wage_input.setText(f"{wage:.2f}")
        self._set_status("Saved.")
        self.settings_changed.emit()

    def _apply_theme_selection(self, _index: int):
        theme_name = self.theme_box.currentData()
        if not theme_name:
            return
        set_pref("theme", str(theme_name))
        self._set_status("Theme applied.")
        self.settings_changed.emit()

    def _save_weather_settings(self):
        location = self.weather_location_input.text().strip()
        if location and len(location) < 2:
            self._set_weather_status("Enter at least two characters.", error=True)
            return
        set_pref("weather_location", location)
        set_pref("weather_unit", str(self.weather_unit_box.currentData()))
        self._set_weather_status(
            "Location saved." if location else "Weather location cleared."
        )
        self.settings_changed.emit()

    def _create_backup(self):
        destination, _filter = QFileDialog.getSaveFileName(
            self,
            "Create SecondBrain backup",
            str(Path.home() / "secondbrain-backup.db"),
            "SQLite database (*.db)",
        )
        if not destination:
            return
        try:
            path = backup_database(destination)
        except (OSError, sqlite3.Error, ValueError) as error:
            self._set_data_status(f"Backup failed: {error}", error=True)
            return
        self._set_data_status(f"Backup created: {path.name}")

    def _restore_backup(self):
        source, _filter = QFileDialog.getOpenFileName(
            self,
            "Restore SecondBrain backup",
            str(Path.home()),
            "SQLite database (*.db);;All files (*)",
        )
        if not source:
            return
        answer = QMessageBox.question(
            self,
            "Restore backup",
            "Replace the current notes, tasks, calendar events, imported calendars, "
            "shifts, and settings with this backup? "
            "This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            restore_database(source)
            init_db()
        except (OSError, sqlite3.Error, ValueError) as error:
            self._set_data_status(f"Restore failed: {error}", error=True)
            return
        self.load_settings()
        self._set_data_status("Backup restored.")
        self.settings_changed.emit()

    def _confirm_reset(self):
        answer = QMessageBox.question(
            self,
            "Reset all personal data?",
            "This permanently deletes your local profile, notes, tasks, shifts, "
            "calendar events, subscriptions, imported calendars, schedule images, "
            "cached email data, app settings, saved Google and Spotify sign-in, and "
            "private calendar feed addresses. This cannot be undone. Existing backup "
            "files will remain.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.setEnabled(False)
        self._set_data_status("Resetting local data and Google sign-in…")
        worker = _ResetPersonalDataWorker(self)
        self._reset_worker = worker
        worker.succeeded.connect(self._reset_complete)
        worker.failed.connect(self._reset_failed)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _reset_complete(self, gmail_message: str):
        self._reset_worker = None
        self.setEnabled(True)
        self.load_settings()
        self._set_data_status(f"Local profile reset. {gmail_message}")
        self.personal_data_reset.emit(gmail_message)

    def _reset_failed(self, message: str):
        self._reset_worker = None
        self.setEnabled(True)
        self._set_data_status(f"Reset failed: {message}", error=True)

    @staticmethod
    def _select_data(combo: QComboBox, value: str):
        index = combo.findData(value)
        combo.setCurrentIndex(index if index >= 0 else 0)

    def _set_status(self, text: str, error: bool = False):
        self.status.setText(text)
        self.status.setProperty("error", error)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.update()

    def _set_data_status(self, text: str, error: bool = False):
        self.data_status.setText(text)
        self.data_status.setProperty("error", error)
        self.data_status.style().unpolish(self.data_status)
        self.data_status.style().polish(self.data_status)
        self.data_status.update()

    def _set_weather_status(self, text: str, error: bool = False):
        self.weather_status.setText(text)
        self.weather_status.setProperty("error", error)
        self.weather_status.style().unpolish(self.weather_status)
        self.weather_status.style().polish(self.weather_status)
        self.weather_status.update()
