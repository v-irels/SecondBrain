"""Local focus and break timer."""

import math
import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from database import get_pref, list_all_tasks, set_pref
from pages.common import add_page_header


_MODES = (
    ("Focus", "focus", 25),
    ("Short break", "short_break", 5),
    ("Long break", "long_break", 15),
)


class FocusPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("page")
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._deadline = None
        self._remaining_seconds = 25 * 60

        root = QVBoxLayout(self)
        root.setContentsMargins(32, 26, 32, 24)
        root.setSpacing(14)
        add_page_header(
            root,
            "Focus",
            "A quiet local timer for focused work and restorative breaks.",
            "focus",
        )

        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(16)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("Timer"))
        self.mode_box = QComboBox()
        for label, mode, minutes in _MODES:
            self.mode_box.addItem(f"{label} · {minutes} min", (mode, minutes))
        self.mode_box.setMinimumWidth(210)
        controls.addWidget(self.mode_box)
        controls.addStretch()
        controls.addWidget(QLabel("Focus on"))
        self.task_box = QComboBox()
        self.task_box.setMinimumWidth(260)
        controls.addWidget(self.task_box, 1)
        layout.addLayout(controls)

        self.timer_label = QLabel("25:00")
        self.timer_label.setObjectName("focusTimer")
        self.timer_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.timer_label)

        self.status_label = QLabel("Ready when you are.")
        self.status_label.setObjectName("muted")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.status_label)

        actions = QHBoxLayout()
        actions.addStretch()
        self.start_button = QPushButton("Start focus")
        self.start_button.setMinimumWidth(130)
        self.start_button.clicked.connect(self._toggle_timer)
        self.reset_button = QPushButton("Reset")
        self.reset_button.setObjectName("ghost")
        self.reset_button.clicked.connect(self._reset_timer)
        actions.addWidget(self.start_button)
        actions.addWidget(self.reset_button)
        actions.addStretch()
        layout.addLayout(actions)

        self.sessions_label = QLabel()
        self.sessions_label.setObjectName("muted")
        self.sessions_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.sessions_label)
        root.addWidget(card)
        root.addStretch()

        self.mode_box.currentIndexChanged.connect(self._mode_changed)
        self.refresh()
        self._update_timer_label()

    def refresh(self):
        selected_task = self.task_box.currentData()
        self.task_box.clear()
        open_tasks = [task for task in list_all_tasks() if not task["done"]]
        if not open_tasks:
            self.task_box.addItem("No open tasks", None)
        else:
            for task in open_tasks:
                self.task_box.addItem(task["title"], task["id"])
        if selected_task is not None:
            index = self.task_box.findData(selected_task)
            if index >= 0:
                self.task_box.setCurrentIndex(index)
        self.sessions_label.setText(
            f"Completed focus sessions: {self._completed_sessions()}"
        )

    def reset(self):
        self.mode_box.setCurrentIndex(0)
        self._reset_timer()
        self.refresh()

    def _mode_changed(self, index):
        if index < 0:
            return
        self._timer.stop()
        self._deadline = None
        minutes = self.mode_box.itemData(index)[1]
        self._remaining_seconds = minutes * 60
        self.start_button.setText(self._start_button_text())
        self.status_label.setText("Ready when you are.")
        self._update_timer_label()

    def _toggle_timer(self):
        if self._timer.isActive():
            self._remaining_seconds = max(
                0, math.ceil(self._deadline - time.monotonic())
            )
            self._deadline = None
            self._timer.stop()
            self.start_button.setText("Resume")
            self.status_label.setText("Paused.")
            self._update_timer_label()
            return
        self._deadline = time.monotonic() + self._remaining_seconds
        self._timer.start()
        self.start_button.setText("Pause")
        self.status_label.setText("Stay with one thing at a time.")
        self._tick()

    def _reset_timer(self):
        self._timer.stop()
        self._deadline = None
        minutes = self.mode_box.currentData()[1]
        self._remaining_seconds = minutes * 60
        self.start_button.setText(self._start_button_text())
        self.status_label.setText("Timer reset.")
        self._update_timer_label()

    def _tick(self):
        if self._deadline is None:
            return
        self._remaining_seconds = max(
            0, math.ceil(self._deadline - time.monotonic())
        )
        self._update_timer_label()
        if self._remaining_seconds:
            return

        self._timer.stop()
        self._deadline = None
        mode = self.mode_box.currentData()[0]
        if mode == "focus":
            completed = self._completed_sessions() + 1
            set_pref("focus_sessions", str(completed))
            self.sessions_label.setText(
                f"Completed focus sessions: {completed}"
            )
            self.status_label.setText(
                "Focus session complete. Take a short break."
            )
        else:
            self.status_label.setText("Break complete. Ready to focus?")
        self._remaining_seconds = self.mode_box.currentData()[1] * 60
        self._update_timer_label()
        self.start_button.setText(self._start_button_text())

    def _update_timer_label(self):
        minutes, seconds = divmod(self._remaining_seconds, 60)
        self.timer_label.setText(f"{minutes:02d}:{seconds:02d}")

    def _start_button_text(self):
        return (
            "Start focus"
            if self.mode_box.currentData()[0] == "focus"
            else "Start break"
        )

    @staticmethod
    def _completed_sessions():
        try:
            return max(0, int(get_pref("focus_sessions", "0")))
        except ValueError:
            return 0
