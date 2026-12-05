"""Entry point for SecondBrain."""

import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from database import get_pref, init_db
from main_window import MainWindow
from theme import apply_theme


def main():
    init_db()

    app = QApplication(sys.argv)
    app.setApplicationName("SecondBrain")
    app.setWindowIcon(QIcon(str(ROOT / "assets" / "logo.png")))
    apply_theme(app, get_pref("theme", "dark"))

    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
