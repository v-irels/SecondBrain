"""Dedicated searchable notes page."""

from pathlib import Path
import re

from PySide6.QtCore import QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from database import add_note, delete_note, list_notes
from pages.common import add_page_header


class NotesPage(QWidget):
    data_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("page")

        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(16)
        add_page_header(
            root,
            "Notes",
            "A quiet place for ideas, reminders, and things to remember.",
            "notes",
        )

        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search your notes")
        layout.addWidget(self.search_input)

        self.note_list = QListWidget()
        self.note_list.setObjectName("inset")
        self.note_list.setWordWrap(True)
        self.note_list.setSpacing(3)
        layout.addWidget(self.note_list, 1)
        self._notes = []
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(120)
        self._search_timer.timeout.connect(self._apply_search)

        self.note_editor = QTextEdit()
        self.note_editor.setPlaceholderText("Write a new note…")
        self.note_editor.setMaximumHeight(110)
        layout.addWidget(self.note_editor)

        transfer_row = QHBoxLayout()
        transfer_hint = QLabel(
            "iCloud Notes opens in your browser. Notes transfer remains manual."
        )
        transfer_hint.setObjectName("muted")
        transfer_hint.setWordWrap(True)
        self.open_icloud_button = QPushButton("Open iCloud Notes")
        self.open_icloud_button.setObjectName("ghost")
        self.import_button = QPushButton("Import text notes")
        self.import_button.setObjectName("ghost")
        self.export_button = QPushButton("Export for iCloud")
        self.export_button.setObjectName("ghost")
        transfer_row.addWidget(transfer_hint, 1)
        transfer_row.addWidget(self.open_icloud_button)
        transfer_row.addWidget(self.import_button)
        transfer_row.addWidget(self.export_button)
        layout.addLayout(transfer_row)

        footer = QHBoxLayout()
        self.status = QLabel("")
        self.status.setObjectName("muted")
        self.remove_button = QPushButton("Remove selected")
        self.remove_button.setObjectName("ghost")
        self.save_button = QPushButton("Save note")
        footer.addWidget(self.status, 1)
        footer.addWidget(self.remove_button)
        footer.addWidget(self.save_button)
        layout.addLayout(footer)

        root.addWidget(card, 1)

        self.search_input.textChanged.connect(self._schedule_search)
        self.save_button.clicked.connect(self._save_note)
        self.remove_button.clicked.connect(self._remove_note)
        self.import_button.clicked.connect(self._import_notes)
        self.export_button.clicked.connect(self._export_notes)
        self.open_icloud_button.clicked.connect(self._open_icloud_notes)
        self.refresh()

    def refresh(self):
        self._search_timer.stop()
        self._notes = list_notes()
        self._apply_search()

    def _schedule_search(self, _text: str):
        self._search_timer.start()

    def _apply_search(self):
        query = self.search_input.text().strip().casefold()
        notes = self._notes
        if query:
            notes = [note for note in notes if query in note["body"].casefold()]

        self.note_list.clear()
        if not notes:
            message = "No notes match your search." if query else "No notes saved yet."
            item = QListWidgetItem(message)
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            app = QApplication.instance()
            if app:
                item.setForeground(
                    app.palette().color(QPalette.ColorRole.PlaceholderText)
                )
            self.note_list.addItem(item)
            return
        for note in notes:
            item = QListWidgetItem(note["body"])
            item.setData(Qt.ItemDataRole.UserRole, note["id"])
            item.setToolTip(note.get("created_at") or "")
            self.note_list.addItem(item)

    def _save_note(self):
        if add_note(self.note_editor.toPlainText()) is None:
            self.status.setText("Write something before saving.")
            return
        self.note_editor.clear()
        self.status.setText("Note saved.")
        self.refresh()
        self.data_changed.emit()

    def _remove_note(self):
        item = self.note_list.currentItem()
        note_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        if note_id is None:
            return
        delete_note(note_id)
        self.status.setText("Note removed.")
        self.refresh()
        self.data_changed.emit()

    def _export_notes(self):
        destination = QFileDialog.getExistingDirectory(
            self,
            "Choose a folder for the exported text notes",
            str(Path.home()),
        )
        if not destination:
            return
        folder = Path(destination)
        notes = list_notes()
        try:
            for note in notes:
                body = note["body"]
                label = re.sub(r"[^\w -]", "", body[:48], flags=re.UNICODE)
                label = re.sub(r"\s+", "-", label).strip("-") or "note"
                path = folder / f"secondbrain-note-{note['id']}-{label}.txt"
                path.write_text(body, encoding="utf-8")
        except OSError as error:
            self.status.setText(f"Could not export notes: {error}")
            return
        self.status.setText(
            f"Exported {len(notes)} text note(s). Copy/paste them into iCloud Notes."
        )

    def _open_icloud_notes(self):
        if not QDesktopServices.openUrl(QUrl("https://www.icloud.com/notes/")):
            self.status.setText("Could not open iCloud Notes in your browser.")

    def _import_notes(self):
        source = QFileDialog.getExistingDirectory(
            self,
            "Choose a folder containing .txt notes",
            str(Path.home()),
        )
        if not source:
            return
        paths = sorted(Path(source).glob("*.txt"))
        if not paths:
            self.status.setText("No .txt files were found in that folder.")
            return
        try:
            contents = [
                path.read_text(encoding="utf-8-sig").strip()
                for path in paths
            ]
        except (OSError, UnicodeError) as error:
            self.status.setText(f"Could not import notes: {error}")
            return
        existing = {note["body"] for note in list_notes()}
        imported = 0
        for body in contents:
            if not body or body in existing:
                continue
            if add_note(body) is not None:
                existing.add(body)
                imported += 1
        self.status.setText(f"Imported {imported} text note(s).")
        self.refresh()
        if imported:
            self.data_changed.emit()
