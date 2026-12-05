"""Shared page header helpers."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QVBoxLayout


def page_icon_pixmap(name: str, size: int = 26):
    app = QApplication.instance()
    color = (
        app.palette().color(QPalette.ColorRole.Highlight)
        if app
        else QColor("#7468ed")
    )
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(color, max(1.6, size / 15))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if name == "dashboard":
        painter.drawRoundedRect(size * 0.13, size * 0.16, size * 0.74, size * 0.68, 3, 3)
        painter.drawLine(size * 0.13, size * 0.39, size * 0.87, size * 0.39)
        painter.drawLine(size * 0.50, size * 0.39, size * 0.50, size * 0.84)
        painter.drawLine(size * 0.13, size * 0.61, size * 0.50, size * 0.61)
    elif name == "tasks":
        for y in (0.25, 0.50, 0.75):
            painter.drawRoundedRect(size * 0.14, size * (y - 0.08), size * 0.16, size * 0.16, 2, 2)
            painter.drawLine(size * 0.43, size * y, size * 0.86, size * y)
    elif name == "notes":
        page = QPainterPath()
        page.moveTo(size * 0.25, size * 0.12)
        page.lineTo(size * 0.60, size * 0.12)
        page.lineTo(size * 0.80, size * 0.33)
        page.lineTo(size * 0.80, size * 0.88)
        page.lineTo(size * 0.25, size * 0.88)
        page.closeSubpath()
        painter.drawPath(page)
        painter.drawLine(size * 0.60, size * 0.12, size * 0.60, size * 0.33)
        painter.drawLine(size * 0.60, size * 0.33, size * 0.80, size * 0.33)
        painter.drawLine(size * 0.36, size * 0.52, size * 0.69, size * 0.52)
        painter.drawLine(size * 0.36, size * 0.68, size * 0.69, size * 0.68)
    elif name == "email":
        painter.drawRoundedRect(size * 0.12, size * 0.23, size * 0.76, size * 0.55, 3, 3)
        painter.drawLine(size * 0.14, size * 0.29, size * 0.50, size * 0.55)
        painter.drawLine(size * 0.86, size * 0.29, size * 0.50, size * 0.55)
    elif name == "shifts":
        painter.drawRoundedRect(size * 0.14, size * 0.20, size * 0.72, size * 0.68, 3, 3)
        painter.drawLine(size * 0.14, size * 0.40, size * 0.86, size * 0.40)
        painter.drawLine(size * 0.32, size * 0.12, size * 0.32, size * 0.29)
        painter.drawLine(size * 0.68, size * 0.12, size * 0.68, size * 0.29)
        painter.drawLine(size * 0.30, size * 0.56, size * 0.45, size * 0.56)
        painter.drawLine(size * 0.55, size * 0.70, size * 0.70, size * 0.70)
    elif name == "calendar":
        painter.drawRoundedRect(size * 0.14, size * 0.20, size * 0.72, size * 0.68, 3, 3)
        painter.drawLine(size * 0.14, size * 0.40, size * 0.86, size * 0.40)
        painter.drawLine(size * 0.32, size * 0.12, size * 0.32, size * 0.29)
        painter.drawLine(size * 0.68, size * 0.12, size * 0.68, size * 0.29)
        painter.drawEllipse(size * 0.30, size * 0.53, size * 0.12, size * 0.12)
        painter.drawEllipse(size * 0.58, size * 0.67, size * 0.12, size * 0.12)
    elif name == "music":
        painter.drawLine(size * 0.43, size * 0.68, size * 0.43, size * 0.20)
        painter.drawLine(size * 0.43, size * 0.20, size * 0.78, size * 0.11)
        painter.drawLine(size * 0.78, size * 0.11, size * 0.78, size * 0.56)
        painter.drawEllipse(size * 0.23, size * 0.62, size * 0.23, size * 0.17)
        painter.drawEllipse(size * 0.58, size * 0.51, size * 0.23, size * 0.17)
    elif name == "focus":
        painter.drawEllipse(size * 0.19, size * 0.22, size * 0.62, size * 0.62)
        painter.drawLine(size * 0.50, size * 0.34, size * 0.50, size * 0.52)
        painter.drawLine(size * 0.50, size * 0.52, size * 0.65, size * 0.61)
        painter.drawLine(size * 0.42, size * 0.12, size * 0.58, size * 0.12)
        painter.drawLine(size * 0.50, size * 0.12, size * 0.50, size * 0.22)
    elif name == "settings":
        for y, x in ((0.27, 0.38), (0.50, 0.65), (0.73, 0.46)):
            painter.drawLine(size * 0.15, size * y, size * 0.85, size * y)
            painter.drawEllipse(
                size * (x - 0.08), size * (y - 0.08), size * 0.16, size * 0.16
            )

    painter.end()
    return pixmap


class PageIconLabel(QLabel):
    def __init__(self, name: str, size: int = 34, parent=None):
        super().__init__(parent)
        self.setObjectName("pageIcon")
        self.icon_name = name
        self.icon_size = size - 6
        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.refresh_icon()

    def refresh_icon(self):
        self.setPixmap(page_icon_pixmap(self.icon_name, self.icon_size))


def add_page_header(layout, title: str, subtitle: str, icon_name: str):
    header_frame = QFrame()
    header_frame.setObjectName("pageHeader")
    header = QHBoxLayout(header_frame)
    header.setContentsMargins(15, 11, 15, 11)
    header.setSpacing(12)

    icon_label = PageIconLabel(icon_name, 42)
    header.addWidget(icon_label, alignment=Qt.AlignmentFlag.AlignTop)

    titles = QVBoxLayout()
    titles.setSpacing(3)
    title_label = QLabel(title)
    title_label.setObjectName("pageTitle")
    subtitle_label = QLabel(subtitle)
    subtitle_label.setObjectName("muted")
    subtitle_label.setWordWrap(True)
    titles.addWidget(title_label)
    titles.addWidget(subtitle_label)
    header.addLayout(titles, 1)
    layout.addWidget(header_frame)
    return header
