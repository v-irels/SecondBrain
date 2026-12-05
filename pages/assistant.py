"""On-device assistant. It reads local notes, tasks, and wage — no network calls."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from database import (
    add_message,
    add_note,
    add_task,
    clear_messages,
    complete_task_by_title,
    get_hourly_wage,
    list_messages,
    list_notes,
    list_tasks,
)
from views.chat_ui import ChatWidget

HELP = (
    "I stay on this computer. I can:\n"
    "• remember buy coffee\n"
    "• add task review the budget\n"
    "• show notes\n"
    "• show tasks\n"
    "• done review the budget\n"
    "• what's my wage?"
)


def local_reply(text: str) -> str:
    raw = text.strip()
    low = raw.lower()

    if low in {"help", "?", "what can you do"}:
        return HELP

    if any(phrase in low for phrase in ("wage", "pay rate", "hourly")):
        wage = get_hourly_wage()
        if wage > 0:
            return f"Your hourly wage is ${wage:.2f}."
        return "You haven't set an hourly wage yet. Add one in Settings."

    if low.startswith("remember "):
        return _save_note(raw[9:])
    if low.startswith("note "):
        return _save_note(raw[5:])

    if low.startswith("add task "):
        return _save_task(raw[9:])
    if low.startswith("todo "):
        return _save_task(raw[5:])

    if low.startswith("done "):
        title = raw[5:].strip()
        if not title:
            return "Say which task is done, like “done review the budget”."
        found = complete_task_by_title(title)
        if found:
            return f"Marked “{found}” done."
        return f"I couldn't find an open task matching “{title}”."

    if low in {"notes", "my notes", "show notes", "list notes"}:
        notes = list_notes()
        if not notes:
            return "You don't have any notes yet. Say “remember …” to add one."
        preview = notes[:8]
        lines = "\n".join(f"• {note['body']}" for note in preview)
        if len(notes) > len(preview):
            lines += f"\n…and {len(notes) - len(preview)} more."
        return "Latest notes:\n" + lines

    if low in {"tasks", "my tasks", "show tasks", "list tasks", "todos", "todo list"}:
        open_tasks = [task for task in list_tasks() if not task["done"]]
        if not open_tasks:
            return "No open tasks. Say “add task …” to create one."
        lines = "\n".join(f"• {task['title']}" for task in open_tasks[:12])
        return "Open tasks:\n" + lines

    return (
        "I can keep notes, tasks, and your wage on this computer. "
        "Try “remember call the dentist”, “add task review budget”, or “what's my wage?”."
    )


def _save_note(body: str) -> str:
    if add_note(body) is None:
        return "Add the note after “remember”."
    return "Saved to your notes."


def _save_task(title: str) -> str:
    if add_task(title) is None:
        return "Add the task after “add task”."
    return "Added to your tasks."


class AssistantPage(QWidget):
    data_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("page")

        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(8)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(4)
        title = QLabel("Assistant")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Answers from your notes, tasks, and wage. Nothing is sent online.")
        subtitle.setObjectName("muted")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        header.addLayout(titles, 1)

        clear_btn = QPushButton("Clear history")
        clear_btn.setObjectName("ghost")
        clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_btn.clicked.connect(self._clear_history)
        header.addWidget(clear_btn, alignment=Qt.AlignmentFlag.AlignTop)
        root.addLayout(header)
        root.addSpacing(10)

        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 16, 16, 16)

        self.chat = ChatWidget()
        self.chat.send_message.connect(self._on_send)
        card_layout.addWidget(self.chat)
        root.addWidget(card, 1)

        self._load_history()

    def _load_history(self):
        messages = list_messages()
        if not messages:
            self.chat.show_intro()
            return
        self.chat.clear_transcript()
        for message in messages:
            self.chat.append_message(message["body"], is_user=message["role"] == "user")

    def _on_send(self, text: str):
        add_message("user", text)
        reply = local_reply(text)
        add_message("assistant", reply)
        self.chat.append_message(reply, is_user=False)
        self.data_changed.emit()

    def _clear_history(self):
        answer = QMessageBox.question(
            self,
            "Clear chat",
            "Delete this conversation from this computer?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        clear_messages()
        self.chat.show_intro()
