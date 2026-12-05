"""Main window structure, coordinating navigation and application pages."""

from datetime import datetime
import json
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QSize, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from database import get_display_name, get_pref, set_pref
from pages.common import PageIconLabel, page_icon_pixmap
from pages.calendar import CalendarPage
from pages.dashboard import DashboardPage
from pages.email import EmailPage
from pages.focus import FocusPage
from pages.music import MusicPage
from pages.notes import NotesPage
from pages.settings import SettingsPage
from pages.shifts import ShiftsPage
from pages.startup import StartupPage
from pages.tasks import TasksPage
from theme import apply_theme


class _NavigationOrderDialog(QDialog):
    def __init__(self, names, labels, order, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Arrange navigation tabs")
        self.setMinimumWidth(340)
        layout = QVBoxLayout(self)
        help_text = QLabel("Drag tabs into the order you want.")
        help_text.setObjectName("muted")
        layout.addWidget(help_text)
        self.items = QListWidget()
        self.items.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.items.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.items.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        labels_by_name = dict(zip(names, labels))
        for name in order:
            item = QListWidgetItem(labels_by_name[name])
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.items.addItem(item)
        layout.addWidget(self.items)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def ordered_names(self):
        return [
            self.items.item(index).data(Qt.ItemDataRole.UserRole)
            for index in range(self.items.count())
        ]


class MainWindow(QMainWindow):
    PAGE_NAMES = (
        "dashboard",
        "shifts",
        "calendar",
        "tasks",
        "notes",
        "email",
        "music",
        "settings",
        "focus",
    )
    PAGE_LABELS = (
        "Dashboard",
        "Shifts",
        "Calendar",
        "Tasks",
        "Notes",
        "Email",
        "Music",
        "Settings",
        "Focus",
    )
    PAGE_ICONS = (
        "dashboard",
        "shifts",
        "calendar",
        "tasks",
        "notes",
        "email",
        "music",
        "settings",
        "focus",
    )

    def __init__(self):
        super().__init__()
        self._page_animation = None
        self._animated_page = None
        self._sidebar_animation = None
        session_opened_at = datetime.now().astimezone().isoformat()
        self.new_email_since = (
            get_pref("last_app_opened_at", "") or session_opened_at
        )
        self.onboarding_active = get_pref("onboarding_complete", "0") != "1"
        set_pref("last_app_opened_at", session_opened_at)
        self.setWindowTitle("SecondBrain")
        self.setMinimumSize(900, 620)
        logo_path = Path(__file__).resolve().parent / "assets" / "logo.png"
        self.setWindowIcon(QIcon(str(logo_path)))
        area = QApplication.primaryScreen().availableGeometry()
        width = min(1260, max(960, area.width() - 80))
        height = min(820, max(640, area.height() - 80))
        self.setGeometry(
            area.x() + (area.width() - width) // 2,
            area.y() + (area.height() - height) // 2,
            width,
            height,
        )
        self.nav_order = self._read_navigation_order()

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_sidebar())
        outer.addWidget(self._build_content(), 1)

        self._apply_sidebar_state(get_pref("sidebar_collapsed", "0") == "1")
        self._apply_navigation_order()
        if self.onboarding_active:
            self._set_onboarding_navigation(True)
            self._apply_sidebar_state(False)
            self._show_onboarding()
        else:
            start_page = get_pref("start_page", "dashboard")
            self._show_page(
                self.PAGE_NAMES.index(start_page)
                if start_page in self.PAGE_NAMES
                else 0
            )

    def _build_sidebar(self):
        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")

        layout = QVBoxLayout(self.sidebar)
        layout.setContentsMargins(15, 20, 15, 16)
        layout.setSpacing(7)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(11)
        self.logo_label = QLabel()
        self.logo_label.setObjectName("appLogo")
        self.logo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo_label.setFixedSize(42, 42)
        logo = QPixmap(str(Path(__file__).resolve().parent / "assets" / "logo.png"))
        self.logo_label.setPixmap(
            logo.scaled(
                self.logo_label.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

        self.brand_titles = QWidget()
        titles = QVBoxLayout(self.brand_titles)
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(0)
        brand = QLabel("SecondBrain")
        brand.setObjectName("brand")
        tagline = QLabel("Your personal space")
        tagline.setObjectName("muted")
        titles.addWidget(brand)
        titles.addWidget(tagline)

        self.collapse_button = QPushButton()
        self.collapse_button.setObjectName("sideToggle")
        self.collapse_button.setFixedSize(34, 34)
        self.collapse_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.collapse_button.clicked.connect(self._toggle_sidebar)
        brand_row.addWidget(self.logo_label)
        brand_row.addWidget(self.brand_titles, 1)
        brand_row.addWidget(self.collapse_button)
        layout.addLayout(brand_row)
        layout.addSpacing(20)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons = []
        self.nav_buttons_by_name = {}
        self.nav_layout = QVBoxLayout()
        self.nav_layout.setContentsMargins(0, 0, 0, 0)
        self.nav_layout.setSpacing(7)
        layout.addLayout(self.nav_layout)
        for index, (name, label, icon_name) in enumerate(
            zip(self.PAGE_NAMES, self.PAGE_LABELS, self.PAGE_ICONS)
        ):
            button = QPushButton(label)
            button.setObjectName("nav")
            button.setCheckable(True)
            button.setIcon(QIcon(page_icon_pixmap(icon_name, 38)))
            button.setIconSize(QSize(21, 21))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.clicked.connect(
                lambda _checked=False, page=index: self._show_page(page)
            )
            self.nav_group.addButton(button, index)
            self.nav_buttons.append(button)
            self.nav_buttons_by_name[name] = button
            self.nav_layout.addWidget(button)

        self.startup_button = QPushButton("Getting started", self.sidebar)
        self.startup_button.setObjectName("nav")
        self.startup_button.setCheckable(True)
        self.startup_button.setIcon(QIcon(page_icon_pixmap("dashboard", 38)))
        self.startup_button.setIconSize(QSize(21, 21))
        self.startup_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.startup_button.setAccessibleName("Getting started")
        self.startup_button.clicked.connect(self._show_onboarding)
        if self.onboarding_active:
            self.nav_layout.addWidget(self.startup_button)
        self.startup_button.hide()

        layout.addStretch()
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(6)
        self.workspace_button = QPushButton()
        self.workspace_button.setObjectName("sidebarInfo")
        self.workspace_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.workspace_button.clicked.connect(
            lambda: self._show_page(self.PAGE_NAMES.index("settings"))
        )
        bottom_row.addWidget(self.workspace_button, 1)
        self.edit_tabs_button = QPushButton("Edit tabs")
        self.edit_tabs_button.setObjectName("sideToggle")
        self.edit_tabs_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_tabs_button.setToolTip("Arrange navigation tabs")
        self.edit_tabs_button.clicked.connect(self._edit_navigation)
        bottom_row.addWidget(self.edit_tabs_button)
        layout.addLayout(bottom_row)
        return self.sidebar

    def _read_navigation_order(self):
        stored = get_pref("navigation_order", "")
        try:
            order = json.loads(stored) if stored else []
        except json.JSONDecodeError:
            order = []
        if not isinstance(order, list):
            order = []
        valid = [name for name in order if name in self.PAGE_NAMES]
        valid = list(dict.fromkeys(valid))
        return valid + [name for name in self.PAGE_NAMES if name not in valid]

    def _build_content(self):
        content = QWidget()
        content.setObjectName("content")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)

        self.panel = QStackedWidget()
        self.dashboard = DashboardPage(new_email_since=self.new_email_since)
        self.shifts = ShiftsPage()
        self.calendar = CalendarPage(load_events=False)
        self.tasks = TasksPage()
        self.notes = NotesPage()
        self.email = EmailPage(new_email_since=self.new_email_since)
        self.music = MusicPage()
        self.settings = SettingsPage()
        self.focus = FocusPage()
        self.startup_page = StartupPage()
        self.pages = [
            self.dashboard,
            self.shifts,
            self.calendar,
            self.tasks,
            self.notes,
            self.email,
            self.music,
            self.settings,
            self.focus,
        ]
        self.page_by_name = dict(zip(self.PAGE_NAMES, self.pages))
        self.dashboard.open_page.connect(self._show_page_by_name)
        self.dashboard.open_email.connect(self._open_email)
        self.shifts.data_changed.connect(self.dashboard.refresh)
        self.tasks.data_changed.connect(self.dashboard.refresh)
        self.notes.data_changed.connect(self.dashboard.refresh)
        self.email.emails_changed.connect(self.dashboard.refresh)
        self.settings.settings_changed.connect(self._on_settings_changed)
        self.settings.personal_data_reset.connect(self._on_personal_data_reset)
        self.startup_page.setup_completed.connect(self._complete_onboarding)

        for page in self.pages:
            self.panel.addWidget(page)
        self.panel.addWidget(self.startup_page)
        layout.addWidget(self.panel)
        return content

    def _set_onboarding_navigation(self, active: bool):
        for button in self.nav_buttons:
            button.setVisible(not active)
        if active and self.nav_layout.indexOf(self.startup_button) < 0:
            self.nav_layout.addWidget(self.startup_button)
        elif not active:
            self.nav_layout.removeWidget(self.startup_button)
        self.startup_button.setVisible(active)
        if not active:
            self.startup_button.setChecked(False)
        self.workspace_button.setVisible(not active)
        self.edit_tabs_button.setVisible(not active)
        self.collapse_button.setVisible(not active)

    def _show_onboarding(self):
        if not self.onboarding_active:
            return
        self.panel.setCurrentWidget(self.startup_page)
        self.startup_button.setChecked(True)

    def _complete_onboarding(self):
        set_pref("onboarding_complete", "1")
        self.onboarding_active = False
        self._set_onboarding_navigation(False)
        self._on_settings_changed()
        self._show_page(self.PAGE_NAMES.index("dashboard"))

    def _open_email(self, message_id: str):
        self._show_page(self.PAGE_NAMES.index("email"))
        self.email.select_email(message_id)

    def _show_page_by_name(self, name: str):
        if name in self.PAGE_NAMES:
            self._show_page(self.PAGE_NAMES.index(name))

    def _show_page(self, index: int):
        if self.panel.currentIndex() != index:
            if self._page_animation:
                self._page_animation.stop()
                self._page_animation.deleteLater()
                if self._animated_page:
                    self._animated_page.setGraphicsEffect(None)
                self._page_animation = None
                self._animated_page = None

            next_page = self.panel.widget(index)
            effect = QGraphicsOpacityEffect(next_page)
            effect.setOpacity(0.0)
            next_page.setGraphicsEffect(effect)
            self.panel.setCurrentIndex(index)
            animation = QPropertyAnimation(effect, b"opacity", self)
            animation.setDuration(170)
            animation.setStartValue(0.0)
            animation.setEndValue(1.0)
            animation.setEasingCurve(QEasingCurve.Type.OutCubic)
            animation.finished.connect(
                lambda page=next_page, current_animation=animation:
                self._finish_page_transition(page, current_animation)
            )
            self._page_animation = animation
            self._animated_page = next_page
            animation.start()
        self.panel.setCurrentIndex(index)
        self.nav_buttons_by_name[self.PAGE_NAMES[index]].setChecked(True)
        page_name = self.PAGE_NAMES[index]
        if page_name == "dashboard":
            self.dashboard.refresh()
        elif page_name == "shifts":
            self.shifts.refresh()
        elif page_name == "calendar":
            self.calendar.refresh()
        elif page_name == "tasks":
            self.tasks.refresh()
        elif page_name == "notes":
            self.notes.refresh()
        elif page_name == "email":
            self.email.refresh()
        elif page_name == "music":
            self.music.refresh()
        elif page_name == "focus":
            self.focus.refresh()
        self.refresh_workspace_button()

    def _finish_page_transition(self, page, animation):
        if self._animated_page is page:
            page.setGraphicsEffect(None)
            self._animated_page = None
        if self._page_animation is animation:
            self._page_animation = None
        animation.deleteLater()

    def _toggle_sidebar(self):
        self._apply_sidebar_state(
            not self._sidebar_collapsed,
            save=True,
            animate=True,
        )

    def _apply_sidebar_state(
        self,
        collapsed: bool,
        save: bool = False,
        animate: bool = False,
    ):
        if self._sidebar_animation:
            self._sidebar_animation.stop()
            self._sidebar_animation.deleteLater()
            self._sidebar_animation = None

        self._sidebar_collapsed = collapsed
        target_width = 78 if collapsed else 260
        if animate:
            start_width = max(78, self.sidebar.width())
            if not collapsed:
                self._set_sidebar_contents(False)
            self.sidebar.setMinimumWidth(78)
            self.sidebar.setMaximumWidth(start_width)
            animation = QPropertyAnimation(self.sidebar, b"maximumWidth", self)
            animation.setDuration(160)
            animation.setStartValue(start_width)
            animation.setEndValue(target_width)
            animation.setEasingCurve(QEasingCurve.Type.OutCubic)
            animation.finished.connect(
                lambda state=collapsed, current=animation:
                self._finish_sidebar_transition(state, current)
            )
            self._sidebar_animation = animation
            animation.start()
        else:
            self.sidebar.setFixedWidth(target_width)
            self._set_sidebar_contents(collapsed)

        if save:
            set_pref("sidebar_collapsed", "1" if collapsed else "0")
            if hasattr(self, "settings"):
                self.settings.compact_sidebar.setChecked(collapsed)

    def _set_sidebar_contents(self, collapsed: bool):
        self.logo_label.setVisible(not collapsed)
        self.brand_titles.setVisible(not collapsed)
        self.workspace_button.setVisible(not collapsed)
        self.edit_tabs_button.setText("Edit" if collapsed else "Edit tabs")
        self.collapse_button.setIcon(
            QApplication.style().standardIcon(
                QStyle.StandardPixmap.SP_ArrowRight
                if collapsed
                else QStyle.StandardPixmap.SP_ArrowLeft
            )
        )
        self.collapse_button.setToolTip(
            "Expand navigation" if collapsed else "Collapse navigation"
        )
        labels_by_name = dict(zip(self.PAGE_NAMES, self.PAGE_LABELS))
        for name in self.nav_order:
            button = self.nav_buttons_by_name[name]
            label = labels_by_name[name]
            button.setText("" if collapsed else label)
            button.setToolTip(label)
            button.setProperty("collapsed", collapsed)
            button.style().unpolish(button)
            button.style().polish(button)

    def _finish_sidebar_transition(self, collapsed: bool, animation):
        if self._sidebar_animation is not animation:
            return
        self._sidebar_animation = None
        self._apply_sidebar_state(collapsed)
        animation.deleteLater()

    def _edit_navigation(self):
        dialog = _NavigationOrderDialog(
            self.PAGE_NAMES,
            self.PAGE_LABELS,
            self.nav_order,
            self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        order = dialog.ordered_names()
        if set(order) != set(self.PAGE_NAMES):
            return
        self.nav_order = order
        set_pref("navigation_order", json.dumps(order))
        self._apply_navigation_order()

    def _apply_navigation_order(self):
        for index, name in enumerate(self.nav_order):
            button = self.nav_buttons_by_name[name]
            self.nav_layout.removeWidget(button)
            self.nav_layout.insertWidget(index, button)
        self._apply_sidebar_state(self._sidebar_collapsed)

    def refresh_workspace_button(self):
        name = get_display_name()
        greeting = f"{name}'s workspace" if name else "Your workspace"
        self.workspace_button.setText(f"{greeting}\nManage your profile")

    def _on_settings_changed(self):
        app = QApplication.instance()
        apply_theme(app, get_pref("theme", "dark"))
        icons_by_name = dict(zip(self.PAGE_NAMES, self.PAGE_ICONS))
        for name, button in self.nav_buttons_by_name.items():
            button.setIcon(QIcon(page_icon_pixmap(icons_by_name[name], 38)))
        for page in self.pages:
            for icon in page.findChildren(PageIconLabel):
                icon.refresh_icon()
        self.calendar.refresh_theme()
        self._apply_sidebar_state(get_pref("sidebar_collapsed", "0") == "1")
        self.dashboard.refresh()
        self.refresh_workspace_button()

    def _on_personal_data_reset(self, _gmail_message: str):
        self.nav_order = self._read_navigation_order()
        self._apply_navigation_order()
        session_opened_at = datetime.now().astimezone().isoformat()
        self.new_email_since = session_opened_at
        set_pref("last_app_opened_at", session_opened_at)
        self.dashboard.set_new_email_since(session_opened_at)
        self.email.set_new_email_since(session_opened_at)
        self._on_settings_changed()
        self.shifts.refresh()
        self.tasks.refresh()
        self.notes.refresh()
        self.calendar.refresh()
        self.email.refresh()
        self.music.refresh()
        self.focus.reset()
