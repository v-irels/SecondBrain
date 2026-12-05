"""First-run setup for a new local SecondBrain profile."""

import math

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from database import (
    set_display_name,
    set_hourly_wage,
    set_pref,
)
from pages.common import add_page_header
from theme import BUILTIN_THEME_OPTIONS


class StartupPage(QWidget):
    setup_completed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("page")

        root = QVBoxLayout(self)
        root.setContentsMargins(32, 26, 32, 24)
        root.setSpacing(14)
        add_page_header(
            root,
            "Welcome to SecondBrain",
            "Set up the basics now, or skip any step and change it later.",
            "dashboard",
        )

        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        fields = QGridLayout()
        fields.setHorizontalSpacing(14)
        fields.setVerticalSpacing(10)

        fields.addWidget(QLabel("Display name (optional)"), 0, 0)
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("Your name")
        fields.addWidget(self.name_input, 0, 1)

        fields.addWidget(QLabel("Hourly wage (optional)"), 1, 0)
        self.wage_input = QLineEdit()
        self.wage_input.setPlaceholderText("18.50")
        fields.addWidget(self.wage_input, 1, 1)

        fields.addWidget(QLabel("Weather location (optional)"), 2, 0)
        self.weather_location_input = QLineEdit()
        self.weather_location_input.setPlaceholderText("City, state or postal code")
        fields.addWidget(self.weather_location_input, 2, 1)

        fields.addWidget(QLabel("Color theme"), 3, 0)
        self.theme_box = QComboBox()
        for label, theme_name in BUILTIN_THEME_OPTIONS:
            self.theme_box.addItem(label, theme_name)
        fields.addWidget(self.theme_box, 3, 1)
        layout.addLayout(fields)

        integrations = QLabel(
            "Gmail, calendar feeds, and Spotify are optional. You can connect "
            "them later from their tabs; SecondBrain will not connect accounts "
            "without your action."
        )
        integrations.setObjectName("muted")
        integrations.setWordWrap(True)
        layout.addWidget(integrations)

        self.status = QLabel("")
        self.status.setObjectName("settingsStatus")
        layout.addWidget(self.status)

        buttons = QHBoxLayout()
        self.finish_button = QPushButton("Finish setup")
        self.skip_button = QPushButton("Skip for now")
        self.skip_button.setObjectName("ghost")
        buttons.addWidget(self.finish_button)
        buttons.addWidget(self.skip_button)
        buttons.addStretch()
        layout.addLayout(buttons)
        root.addWidget(card)
        root.addStretch()

        self.finish_button.clicked.connect(self._finish_setup)
        self.skip_button.clicked.connect(self.setup_completed.emit)

    def _finish_setup(self):
        raw_wage = self.wage_input.text().replace("$", "").replace(",", "").strip()
        wage = None
        if raw_wage:
            try:
                wage = float(raw_wage)
            except ValueError:
                self._set_status("Enter a valid hourly wage, like 18.50.", error=True)
                return
            if not math.isfinite(wage) or wage < 0:
                self._set_status("Hourly wage must be a non-negative number.", error=True)
                return

        set_display_name(self.name_input.text())
        if wage is not None:
            set_hourly_wage(wage)
        set_pref("weather_location", self.weather_location_input.text().strip())
        set_pref("theme", str(self.theme_box.currentData()))
        self.setup_completed.emit()

    def _set_status(self, text: str, error: bool = False):
        self.status.setText(text)
        self.status.setProperty("error", error)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
