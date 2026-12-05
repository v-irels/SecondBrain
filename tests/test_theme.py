import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication

import theme
from theme import (
    COMMUNITY_COLOR_FIELDS,
    THEMES,
    apply_theme,
    load_community_themes,
    save_community_theme,
)


class ThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_every_theme_fills_stylesheet_and_sets_its_palette(self):
        for name, colors in THEMES.items():
            with self.subTest(theme=name):
                apply_theme(self.app, name)
                self.assertIn(colors["WINDOW"], self.app.styleSheet())
                self.assertIn(colors["ACCENT"], self.app.styleSheet())
                self.assertNotIn("@WINDOW@", self.app.styleSheet())
                self.assertNotIn("@ACCENT_HOVER_TEXT@", self.app.styleSheet())
                self.assertEqual(
                    self.app.palette().color(QPalette.ColorRole.Window).name(),
                    colors["WINDOW"],
                )

    def test_unknown_theme_falls_back_to_dark(self):
        apply_theme(self.app, "not-a-theme")
        self.assertEqual(
            self.app.palette().color(QPalette.ColorRole.Window).name(),
            THEMES["dark"]["WINDOW"],
        )

    def test_saved_community_theme_is_validated_and_applied(self):
        colors = {
            key: "#203040"
            for key, _label, _token in COMMUNITY_COLOR_FIELDS
        }
        colors.update(
            {
                "text": "#E8F0F8",
                "muted_text": "#A0B0C0",
                "background": "#101820",
                "sidebar": "#0A1018",
                "surface": "#182430",
                "border": "#304050",
                "primary_button": "#60A080",
                "secondary_button": "#408060",
                "secondary_accent": "#284838",
            }
        )
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(theme, "COMMUNITY_THEME_DIR", Path(folder)):
                path = save_community_theme("Quiet Green", colors)
                loaded = load_community_themes()
                apply_theme(self.app, "community:quiet-green")

                self.assertEqual(path.name, "quiet-green.json")
                self.assertEqual(loaded["community:quiet-green"]["name"], "Quiet Green")
                self.assertEqual(
                    self.app.palette().color(QPalette.ColorRole.Window).name(),
                    "#101820",
                )
                self.assertNotIn("@ACCENT@", self.app.styleSheet())
                self.assertNotIn("@ACCENT_HOVER_TEXT@", self.app.styleSheet())

    def test_invalid_community_theme_color_is_rejected(self):
        colors = {
            key: "#203040"
            for key, _label, _token in COMMUNITY_COLOR_FIELDS
        }
        colors["background"] = "not-a-color"

        with tempfile.TemporaryDirectory() as folder:
            with patch.object(theme, "COMMUNITY_THEME_DIR", Path(folder)):
                with self.assertRaisesRegex(ValueError, "[Bb]ackground"):
                    save_community_theme("Invalid", colors)


if __name__ == "__main__":
    unittest.main()
