"""Dedicated task list and completion controls."""

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from database import add_task, delete_task, list_all_tasks, set_task_done
from pages.common import add_page_header


class TasksPage(QWidget):
    data_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("page")

        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(16)
        add_page_header(
            root,
            "Tasks",
            "Keep track of what needs your attention.",
            "tasks",
        )

        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        add_row = QHBoxLayout()
        self.task_input = QLineEdit()
        self.task_input.setPlaceholderText("Add a task")
        self.add_button = QPushButton("Add task")
        add_row.addWidget(self.task_input, 1)
        add_row.addWidget(self.add_button)
        layout.addLayout(add_row)

        controls = QHBoxLayout()
        self.count_label = QLabel()
        self.count_label.setObjectName("muted")
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Filter tasks")
        self.filter_box = QComboBox()
        self.filter_box.addItems(("All tasks", "Open", "Completed"))
        self.filter_box.setFixedWidth(150)
        controls.addWidget(self.count_label)
        controls.addWidget(self.search_input, 1)
        controls.addWidget(self.filter_box)
        layout.addLayout(controls)

        self.task_list = QListWidget()
        self.task_list.setObjectName("inset")
        self.task_list.setSpacing(3)
        layout.addWidget(self.task_list, 1)
        self._tasks = []
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(120)
        self._search_timer.timeout.connect(self._apply_filters)

        footer = QHBoxLayout()
        self.status = QLabel("")
        self.status.setObjectName("muted")
        self.remove_button = QPushButton("Remove selected")
        self.remove_button.setObjectName("ghost")
        footer.addWidget(self.status, 1)
        footer.addWidget(self.remove_button)
        layout.addLayout(footer)

        root.addWidget(card, 1)

        self.add_button.clicked.connect(self._add_task)
        self.task_input.returnPressed.connect(self._add_task)
        self.remove_button.clicked.connect(self._remove_task)
        self.filter_box.currentIndexChanged.connect(self._apply_filters)
        self.search_input.textChanged.connect(self._schedule_filter_update)
        self.task_list.itemChanged.connect(self._toggle_task)
        self.refresh()

    def refresh(self):
        self._search_timer.stop()
        self._tasks = list_all_tasks()
        self._apply_filters()

    def _schedule_filter_update(self, _text: str):
        self._search_timer.start()

    def _apply_filters(self, _index: int = 0):
        query = self.search_input.text().strip().casefold()
        filter_index = self.filter_box.currentIndex()
        tasks = self._tasks
        if filter_index == 1:
            tasks = [task for task in tasks if not task["done"]]
        elif filter_index == 2:
            tasks = [task for task in tasks if task["done"]]
        if query:
            tasks = [task for task in tasks if query in task["title"].casefold()]

        open_count = sum(not task["done"] for task in self._tasks)
        self.count_label.setText(
            f"{open_count} open task{'s' if open_count != 1 else ''}"
        )
        self.task_list.blockSignals(True)
        self.task_list.clear()
        if not tasks:
            message = "No tasks match this view." if query else "No tasks here yet."
            item = QListWidgetItem(message)
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            app = QApplication.instance()
            if app:
                item.setForeground(
                    app.palette().color(QPalette.ColorRole.PlaceholderText)
                )
            self.task_list.addItem(item)
        else:
            for task in tasks:
                due = task.get("due_date")
                label = task["title"]
                if due:
                    label += f"\nDue {due}"
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, task["id"])
                item.setData(Qt.ItemDataRole.UserRole + 1, task["title"])
                item.setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsUserCheckable
                )
                item.setCheckState(
                    Qt.CheckState.Checked if task["done"] else Qt.CheckState.Unchecked
                )
                font = item.font()
                font.setStrikeOut(bool(task["done"]))
                item.setFont(font)
                self.task_list.addItem(item)
        self.task_list.blockSignals(False)

    def _add_task(self):
        if add_task(self.task_input.text()) is None:
            self.status.setText("Enter a task before adding it.")
            return
        self.task_input.clear()
        self.status.setText("Task added.")
        self.refresh()
        self.data_changed.emit()

    def _toggle_task(self, item: QListWidgetItem):
        task_id = item.data(Qt.ItemDataRole.UserRole)
        if task_id is None:
            return
        done = item.checkState() == Qt.CheckState.Checked
        set_task_done(task_id, done)
        self.refresh()
        self.data_changed.emit()

    def _remove_task(self):
        item = self.task_list.currentItem()
        task_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        if task_id is None:
            return
        delete_task(task_id)
        self.status.setText("Task removed.")
        self.refresh()
        self.data_changed.emit()
