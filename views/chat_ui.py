"""Conversation view used by the assistant page."""

import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

INTRO = (
    "This assistant stays on your machine. It can read your wage and save notes "
    "and tasks. Try “what's my wage?” or “remember buy coffee”."
)


class ChatWidget(QWidget):
    send_message = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("chat")
        self._intro = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.conversation = QTextEdit()
        self.conversation.setObjectName("conversation")
        self.conversation.setReadOnly(True)
        self.conversation.setAcceptRichText(False)
        layout.addWidget(self.conversation, stretch=1)

        input_row = QHBoxLayout()
        input_row.setSpacing(8)
        self.input_box = QLineEdit()
        self.input_box.setPlaceholderText("Ask about your wage, or say “remember …”")
        self.send_btn = QPushButton("Send")
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.setFixedWidth(88)
        self.send_btn.clicked.connect(self._on_send)
        self.input_box.returnPressed.connect(self._on_send)
        input_row.addWidget(self.input_box, 1)
        input_row.addWidget(self.send_btn)
        layout.addLayout(input_row)

    def show_intro(self):
        self._intro = True
        self.conversation.setHtml(
            f"<p style='color:#8b93a7'>{html.escape(INTRO)}</p>"
        )

    def clear_transcript(self):
        self._intro = False
        self.conversation.clear()

    def append_message(self, text: str, is_user: bool):
        safe = html.escape(text).replace("\n", "<br>")
        who = "You" if is_user else "Assistant"
        color = "#c4b8ff" if is_user else "#8fd0c6"
        block = (
            "<p style='margin-top:12px;margin-bottom:2px;'>"
            f"<span style='color:{color};font-weight:600'>{who}</span></p>"
            f"<p style='margin-top:0;margin-bottom:4px;color:#e8eaef'>{safe}</p>"
        )
        self.conversation.append(block)
        self.conversation.moveCursor(QTextCursor.MoveOperation.End)
        scrollbar = self.conversation.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def _on_send(self):
        text = self.input_box.text().strip()
        if not text:
            return
        if self._intro:
            self.conversation.clear()
            self._intro = False
        self.append_message(text, is_user=True)
        self.send_message.emit(text)
        self.input_box.clear()
