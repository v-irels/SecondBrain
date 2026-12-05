"""Gmail page with OAuth credentials stored in Windows Credential Manager."""

from datetime import datetime
from email.utils import parseaddr
import logging
import re

from PySide6.QtCore import QSize, QThread, Qt, Signal, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontMetrics, QPainter, QPalette
from PySide6.QtWidgets import (
    QFrame,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QLineEdit,
    QPushButton,
    QSplitter,
    QStyledItemDelegate,
    QStyle,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from database import (
    cache_emails,
    clear_cached_emails,
    get_pref,
    list_cached_emails,
    set_pref,
)
from gmail_service import (
    GmailError,
    connect_gmail,
    disconnect_gmail,
    fetch_message_body,
    has_google_client_secret,
    has_gmail_credentials,
    save_google_client_secret,
    sync_new_messages,
    sync_inbox,
)
from pages.common import add_page_header


class _InboxItemDelegate(QStyledItemDelegate):
    def sizeHint(self, option, _index):
        return QSize(option.rect.width(), 78)

    def paint(self, painter, option, index):
        email = index.data(Qt.ItemDataRole.UserRole) or {}
        sender = email.get("sender", "Unknown sender")
        display_name, address = parseaddr(sender)
        sender_label = display_name or address or sender
        subject = email.get("subject", "(no subject)")
        important = bool(email.get("important", False))
        date_text = self._date_text(email.get("received_at", ""))

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = option.palette
        row = option.rect.adjusted(3, 3, -3, -3)
        fill = palette.color(QPalette.ColorRole.AlternateBase)
        border = palette.color(QPalette.ColorRole.Mid)
        if option.state & QStyle.StateFlag.State_Selected:
            fill = palette.color(QPalette.ColorRole.Highlight)
            fill.setAlpha(70)
        elif option.state & QStyle.StateFlag.State_MouseOver:
            fill = palette.color(QPalette.ColorRole.Highlight)
            fill.setAlpha(32)
        painter.setPen(border)
        painter.setBrush(fill)
        painter.drawRoundedRect(row, 9, 9)

        avatar_label = self._initials(display_name or address or sender)
        seed = sum(ord(char) for char in sender.casefold())
        accent = palette.color(QPalette.ColorRole.Highlight)
        hue, saturation, value, _alpha = accent.getHsv()
        avatar = QColor.fromHsv(
            (hue + (seed % 7 - 3) * 18) % 360,
            max(100, saturation),
            max(145, value),
        )
        avatar_rect = row.adjusted(12, 0, 0, 0)
        avatar_rect.setWidth(38)
        avatar_rect.setHeight(38)
        avatar_rect.moveTop(row.top() + (row.height() - avatar_rect.height()) // 2)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(avatar)
        painter.drawEllipse(avatar_rect)
        painter.setPen(palette.color(QPalette.ColorRole.HighlightedText))
        avatar_font = QFont(option.font)
        avatar_font.setBold(True)
        painter.setFont(avatar_font)
        painter.drawText(avatar_rect, Qt.AlignmentFlag.AlignCenter, avatar_label)

        content_left = avatar_rect.right() + 13
        content_right = row.right() - 12
        content_width = max(0, content_right - content_left)
        top_rect = row.adjusted(content_left - row.left(), 9, -12, 0)
        top_rect.setHeight(19)
        sender_font = QFont(option.font)
        sender_font.setBold(True)
        painter.setFont(sender_font)
        painter.setPen(palette.color(QPalette.ColorRole.Text))
        sender_metrics = QFontMetrics(sender_font)
        sender_text = sender_metrics.elidedText(
            sender_label, Qt.TextElideMode.ElideRight, max(0, content_width - 120)
        )
        painter.drawText(
            top_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            sender_text,
        )
        date_font = QFont(option.font)
        base_pixel_size = option.font.pixelSize()
        if base_pixel_size < 0:
            base_pixel_size = 14
        date_font.setPixelSize(max(11, base_pixel_size - 1))
        painter.setFont(date_font)
        painter.setPen(palette.color(QPalette.ColorRole.PlaceholderText))
        date_rect = top_rect
        date_rect.setLeft(max(date_rect.left(), date_rect.right() - 116))
        painter.drawText(
            date_rect,
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            date_text,
        )

        subject_font = QFont(option.font)
        subject_font.setBold(True)
        subject_font.setPixelSize(base_pixel_size + 1)
        subject_metrics = QFontMetrics(subject_font)
        subject_y = row.top() + 39
        subject_text = subject_metrics.elidedText(
            subject, Qt.TextElideMode.ElideRight, content_width - 8
        )
        if important:
            subject_width = min(
                content_width,
                subject_metrics.horizontalAdvance(subject_text) + 16,
            )
            light_mode = palette.color(QPalette.ColorRole.Window).lightness() > 128
            important_fill = QColor("#fde3e4" if light_mode else "#542a31")
            important_text = QColor("#9c202a" if light_mode else "#ffb5b8")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(important_fill)
            painter.drawRoundedRect(
                content_left - 5, subject_y - 1, subject_width, 23, 5, 5
            )
            painter.setPen(important_text)
        else:
            painter.setPen(palette.color(QPalette.ColorRole.Text))
        painter.setFont(subject_font)
        painter.drawText(
            content_left,
            subject_y + subject_metrics.ascent(),
            subject_text,
        )
        painter.restore()

    @staticmethod
    def _initials(value: str) -> str:
        words = [word for word in re.split(r"[\s._-]+", value.strip()) if word]
        if not words:
            return "?"
        if len(words) > 1:
            return (words[0][0] + words[1][0]).upper()
        return words[0][:2].upper()

    @staticmethod
    def _date_text(value: str) -> str:
        try:
            date_value = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return date_value.astimezone().strftime("%b %d")
        except ValueError:
            return value[:10]


class _GmailWorker(QThread):
    result = Signal(object)
    failed = Signal(str)
    progress = Signal(str)

    def __init__(self, operation, *args, report_progress=False, parent=None):
        super().__init__(parent)
        self.operation = operation
        self.args = args
        self.report_progress = report_progress

    def run(self):
        try:
            if self.report_progress:
                result = self.operation(
                    *self.args, progress_callback=self.progress.emit
                )
            else:
                result = self.operation(*self.args)
            self.result.emit(result)
        except GmailError as error:
            self.failed.emit(str(error))
        except Exception as error:
            logging.getLogger(__name__).exception("Gmail background operation failed")
            self.failed.emit(
                f"Gmail could not finish: {type(error).__name__}: {error}"
            )


class EmailPage(QWidget):
    emails_changed = Signal()

    def __init__(self, parent=None, new_email_since: str = ""):
        super().__init__(parent)
        self.setObjectName("page")
        self._connect_worker = None
        self._sync_worker = None
        self._disconnect_worker = None
        self._new_mail_worker = None
        self._new_mail_check_started = False
        self._new_email_since = new_email_since
        self._body_workers = []
        self._connected = False
        self._next_page_token = get_pref("gmail_next_page_token")

        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(10)

        header = add_page_header(
            root,
            "Email",
            "Your inbox, connected securely with read-only access.",
            "email",
        )
        self.account_label = QLabel("Connect Gmail to load your inbox.")
        self.account_label.setObjectName("muted")

        self.connect_button = QPushButton("Connect Google")
        self.connect_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sync_button = QPushButton("Sync")
        self.sync_button.setObjectName("ghost")
        self.sync_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.disconnect_button = QPushButton("Disconnect")
        self.disconnect_button.setObjectName("ghost")
        self.disconnect_button.setCursor(Qt.CursorShape.PointingHandCursor)
        header.addWidget(self.connect_button, alignment=Qt.AlignmentFlag.AlignTop)
        header.addWidget(self.sync_button, alignment=Qt.AlignmentFlag.AlignTop)
        header.addWidget(self.disconnect_button, alignment=Qt.AlignmentFlag.AlignTop)
        root.addWidget(self.account_label)

        self.status = QLabel("")
        self.status.setObjectName("statusBanner")
        self.status.setWordWrap(True)
        self.status.setVisible(False)
        root.addWidget(self.status)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        inbox_card = QFrame()
        inbox_card.setObjectName("card")
        inbox_layout = QVBoxLayout(inbox_card)
        inbox_layout.setContentsMargins(14, 14, 14, 14)
        inbox_layout.setSpacing(8)
        inbox_title = QLabel("Inbox")
        inbox_title.setObjectName("section")
        self.email_count = QLabel("")
        self.email_count.setObjectName("muted")
        self.email_list = QListWidget()
        self.email_list.setObjectName("inset")
        self.email_list.setItemDelegate(_InboxItemDelegate(self.email_list))
        self.email_list.setSpacing(4)
        inbox_layout.addWidget(inbox_title)
        inbox_layout.addWidget(self.email_count)
        inbox_layout.addWidget(self.email_list, 1)
        self.load_older_button = QPushButton("Load older messages")
        self.load_older_button.setObjectName("ghost")
        self.load_older_button.setVisible(False)
        inbox_layout.addWidget(self.load_older_button)

        detail_card = QFrame()
        detail_card.setObjectName("card")
        detail_layout = QVBoxLayout(detail_card)
        detail_layout.setContentsMargins(16, 14, 16, 14)
        detail_layout.setSpacing(8)
        self.sender_label = QLabel("Select an email")
        self.sender_label.setObjectName("muted")
        self.subject_label = QLabel("")
        self.subject_label.setObjectName("section")
        self.date_label = QLabel("")
        self.date_label.setObjectName("muted")
        self.open_gmail_button = QPushButton("Open email in Gmail")
        self.open_gmail_button.setObjectName("ghost")
        self.open_gmail_button.setEnabled(False)
        self.preview_label = QLabel("")
        self.preview_label.setObjectName("muted")
        self.preview_label.setWordWrap(True)
        self.body_view = QTextEdit()
        self.body_view.setObjectName("conversation")
        self.body_view.setReadOnly(True)
        self.body_view.setPlaceholderText("Email text will appear here.")
        detail_layout.addWidget(self.sender_label)
        detail_layout.addWidget(self.subject_label)
        detail_layout.addWidget(self.date_label)
        detail_layout.addWidget(self.open_gmail_button)
        detail_layout.addWidget(self.preview_label)
        detail_layout.addWidget(self.body_view, 1)

        splitter.addWidget(inbox_card)
        splitter.addWidget(detail_card)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        root.addWidget(splitter, 1)

        self.connect_button.clicked.connect(self._connect_account)
        self.sync_button.clicked.connect(self._sync_inbox)
        self.disconnect_button.clicked.connect(self._disconnect_account)
        self.load_older_button.clicked.connect(
            lambda _checked=False: self._sync_inbox(load_older=True)
        )
        self.open_gmail_button.clicked.connect(self._open_email_in_gmail)
        self.email_list.currentItemChanged.connect(self._show_email)
        self.refresh()

    def refresh(self):
        try:
            self._connected = has_gmail_credentials()
        except GmailError as error:
            self._set_status(str(error), error=True)
            self._connected = False
            self._update_controls()
            self._reload_email_list()
            return
        if self._connected:
            address = get_pref("gmail_account")
            self._next_page_token = get_pref("gmail_next_page_token")
            self.account_label.setText(f"Connected: {address}" if address else "Google account connected")
        else:
            self.account_label.setText("Connect Gmail to load your inbox.")
            self._next_page_token = ""
            set_pref("gmail_next_page_token", "")
            if list_cached_emails():
                clear_cached_emails()
                set_pref("gmail_account", "")
                self.emails_changed.emit()
        self._update_controls()
        self._reload_email_list()
        if self._connected and not self._new_mail_check_started:
            self._new_mail_check_started = True
            self._check_new_messages()

    def select_email(self, message_id: str = ""):
        if not message_id:
            return
        for index in range(self.email_list.count()):
            item = self.email_list.item(index)
            email = item.data(Qt.ItemDataRole.UserRole)
            if email and email["uid"] == message_id:
                self.email_list.setCurrentItem(item)
                return

    def set_new_email_since(self, timestamp: str):
        self._new_email_since = timestamp
        self._new_mail_check_started = True

    def _connect_account(self):
        if self._connect_worker is not None and self._connect_worker.isRunning():
            return
        try:
            if not has_google_client_secret():
                secret, accepted = QInputDialog.getText(
                    self,
                    "Google OAuth client secret",
                    "Enter the client_secret from your Desktop OAuth credentials. "
                    "It will be saved for this Windows user in Windows Credential "
                    "Manager; it is not added to the project or database.",
                    QLineEdit.EchoMode.Password,
                )
                if not accepted:
                    return
                save_google_client_secret(secret)
        except GmailError as error:
            self._set_status(str(error), error=True)
            return
        self._set_status("Opening Google sign-in in your browser…")
        self.connect_button.setEnabled(False)
        self.sync_button.setEnabled(False)
        self.disconnect_button.setEnabled(False)
        worker = _GmailWorker(connect_gmail, report_progress=True, parent=self)
        self._connect_worker = worker
        worker.result.connect(self._connection_complete)
        worker.failed.connect(self._connection_failed)
        worker.progress.connect(self._set_status)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _connection_complete(self, address: str):
        self._connect_worker = None
        self._new_mail_check_started = True
        previous_address = get_pref("gmail_account")
        if previous_address != address:
            if list_cached_emails():
                clear_cached_emails()
                self.emails_changed.emit()
            self._next_page_token = ""
            set_pref("gmail_next_page_token", "")
        set_pref("gmail_account", address)
        self._connected = True
        self.account_label.setText(f"Connected: {address}")
        self._update_controls()
        self._set_status("Google account connected. Syncing inbox…")
        self._reload_email_list()
        self._sync_inbox()

    def _connection_failed(self, message: str):
        self._connect_worker = None
        error = self._refresh_connection_state()
        if error:
            message = f"{message} {error}"
        self._update_controls()
        self._set_status(message, error=True)

    def _sync_inbox(self, load_older=False):
        if self._sync_worker is not None and self._sync_worker.isRunning():
            return
        if self._new_mail_worker is not None and self._new_mail_worker.isRunning():
            return
        if not self._connected:
            self._set_status("Connect your Google account before syncing Gmail.", error=True)
            return
        if load_older and not self._next_page_token:
            self._set_status("There are no older messages to load.", error=True)
            return
        self.connect_button.setEnabled(False)
        self.sync_button.setEnabled(False)
        self.disconnect_button.setEnabled(False)
        self.load_older_button.setEnabled(False)
        self._set_status(
            "Loading older messages…" if load_older else "Syncing recent messages…"
        )
        page_token = self._next_page_token if load_older else None
        worker = _GmailWorker(sync_inbox, page_token, parent=self)
        self._sync_worker = worker
        worker.result.connect(
            lambda result: self._sync_complete(result, load_older=load_older)
        )
        worker.failed.connect(self._sync_failed)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _sync_complete(self, result: dict, load_older=False):
        self._sync_worker = None
        emails = result.get("emails", [])
        self._next_page_token = result.get("next_page_token") or ""
        set_pref("gmail_next_page_token", self._next_page_token)
        cache_emails(emails)
        self._update_controls()
        self._reload_email_list()
        action = "Loaded" if load_older else "Synced"
        message = f"{action} {len(emails)} inbox messages."
        if self._next_page_token:
            message += " Load older messages for the next page."
        self._set_status(message)
        self.emails_changed.emit()

    def _check_new_messages(self):
        if not self._connected or not self._new_email_since:
            return
        self.sync_button.setEnabled(False)
        self._set_status("Checking for new email since your last visit…")
        worker = _GmailWorker(
            sync_new_messages, self._new_email_since, parent=self
        )
        self._new_mail_worker = worker
        worker.result.connect(self._new_messages_complete)
        worker.failed.connect(self._new_messages_failed)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _new_messages_complete(self, result: dict):
        self._new_mail_worker = None
        emails = result.get("emails", [])
        cache_emails(emails)
        self._update_controls()
        self._reload_email_list()
        count = len(emails)
        noun = "email" if count == 1 else "emails"
        self._set_status(f"Found {count} new {noun} since your last visit.")
        self.emails_changed.emit()

    def _new_messages_failed(self, message: str):
        self._new_mail_worker = None
        error = self._refresh_connection_state()
        if error:
            message = f"{message} {error}"
        self._update_controls()
        self._set_status(message, error=True)

    def _sync_failed(self, message: str):
        self._sync_worker = None
        error = self._refresh_connection_state()
        if error:
            message = f"{message} {error}"
        self._update_controls()
        self._set_status(message, error=True)

    def _disconnect_account(self):
        if not self._connected:
            return
        self.connect_button.setEnabled(False)
        self.sync_button.setEnabled(False)
        self.disconnect_button.setEnabled(False)
        self._set_status("Disconnecting Google account…")
        worker = _GmailWorker(disconnect_gmail, parent=self)
        self._disconnect_worker = worker
        worker.result.connect(self._disconnect_complete)
        worker.failed.connect(self._disconnect_failed)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _disconnect_complete(self, message: str):
        self._disconnect_worker = None
        clear_cached_emails()
        set_pref("gmail_account", "")
        self._connected = False
        self._next_page_token = ""
        set_pref("gmail_next_page_token", "")
        self.account_label.setText("Connect Gmail to load your inbox.")
        self._update_controls()
        self._reload_email_list()
        self.body_view.clear()
        self.sender_label.setText("Select an email")
        self.subject_label.clear()
        self.date_label.clear()
        self.preview_label.clear()
        self._set_status(message)
        self.emails_changed.emit()

    def _disconnect_failed(self, message: str):
        self._disconnect_worker = None
        error = self._refresh_connection_state()
        if error:
            message = f"{message} {error}"
        self._update_controls()
        self._set_status(message, error=True)

    def _update_controls(self):
        self.connect_button.setEnabled(True)
        checking_new = (
            self._new_mail_worker is not None
            and self._new_mail_worker.isRunning()
        )
        self.sync_button.setEnabled(self._connected and not checking_new)
        self.disconnect_button.setEnabled(self._connected)
        syncing = self._sync_worker is not None and self._sync_worker.isRunning()
        can_load_older = self._connected and bool(self._next_page_token)
        self.load_older_button.setVisible(can_load_older)
        self.load_older_button.setEnabled(can_load_older and not syncing)

    def _refresh_connection_state(self) -> str:
        try:
            connected = has_gmail_credentials()
        except GmailError as error:
            self._connected = False
            self._update_controls()
            return str(error)
        if self._connected and not connected:
            clear_cached_emails()
            set_pref("gmail_account", "")
            set_pref("gmail_next_page_token", "")
            self._next_page_token = ""
            self.account_label.setText("Google authorization expired. Connect again.")
            self._reload_email_list()
            self.emails_changed.emit()
        self._connected = connected
        self._update_controls()
        return ""

    def _reload_email_list(self):
        self.email_list.clear()
        emails = list_cached_emails()
        self.email_count.setText(f"{len(emails)} messages cached")
        self.load_older_button.setVisible(
            self._connected and bool(self._next_page_token)
        )
        if not emails:
            label = (
                "No messages loaded yet. Click Sync to fetch your inbox."
                if self._connected
                else "Connect Google to see your inbox."
            )
            item = QListWidgetItem(label)
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.email_list.addItem(item)
            return
        for email in emails:
            text = f"{email['sender']} — {email['subject']}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, email)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, text)
            item.setToolTip(email["subject"])
            self.email_list.addItem(item)

    def _show_email(self, current: QListWidgetItem, _previous: QListWidgetItem):
        if current is None:
            self.open_gmail_button.setEnabled(False)
            return
        email = current.data(Qt.ItemDataRole.UserRole)
        if not email:
            self.open_gmail_button.setEnabled(False)
            return
        self.open_gmail_button.setEnabled(
            self._connected
            and bool(re.fullmatch(r"[A-Za-z0-9_-]+", email.get("uid", "")))
        )
        self.sender_label.setText(email["sender"])
        self.subject_label.setText(email["subject"])
        self.date_label.setText(self._display_date(email["received_at"]))
        self.preview_label.setText(email.get("preview", ""))
        self.body_view.setPlainText("Loading email…")
        worker = _GmailWorker(fetch_message_body, email["uid"], parent=self)
        self._body_workers.append(worker)
        worker.result.connect(
            lambda body, message_id=email["uid"]: self._body_loaded(message_id, body)
        )
        worker.failed.connect(
            lambda message, message_id=email["uid"]: self._body_failed(message_id, message)
        )
        worker.finished.connect(
            lambda finished=worker: self._body_workers.remove(finished)
        )
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _open_email_in_gmail(self):
        item = self.email_list.currentItem()
        email = item.data(Qt.ItemDataRole.UserRole) if item else None
        message_id = email.get("uid", "") if email else ""
        if not self._connected or not re.fullmatch(r"[A-Za-z0-9_-]+", message_id):
            self.open_gmail_button.setEnabled(False)
            self._set_status("Select a connected Gmail message first.", error=True)
            return
        url = QUrl(f"https://mail.google.com/mail/u/0/#all/{message_id}")
        if not QDesktopServices.openUrl(url):
            self._set_status("Could not open this message in your browser.", error=True)

    def _body_loaded(self, message_id: str, body: str):
        item = self.email_list.currentItem()
        email = item.data(Qt.ItemDataRole.UserRole) if item else None
        if email and email["uid"] == message_id:
            self.body_view.setPlainText(body)

    def _body_failed(self, message_id: str, message: str):
        item = self.email_list.currentItem()
        email = item.data(Qt.ItemDataRole.UserRole) if item else None
        if email and email["uid"] == message_id:
            self.body_view.setPlainText(f"Could not load this email: {message}")
        error = self._refresh_connection_state()
        if error:
            self._set_status(error, error=True)

    @staticmethod
    def _display_date(value: str) -> str:
        try:
            date = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if date.tzinfo is not None:
                date = date.astimezone()
            return date.strftime("%b %d, %Y at %I:%M %p")
        except ValueError:
            return value

    def _set_status(self, text: str, error: bool = False):
        self.status.setText(text)
        self.status.setProperty("error", error)
        self.status.setVisible(bool(text))
        style = self.status.style()
        style.unpolish(self.status)
        style.polish(self.status)
        self.status.update()
