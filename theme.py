"""Curated color systems for SecondBrain."""

import json
import logging
import os
from pathlib import Path
import re
import tempfile

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from database import DATA_DIR


COMMUNITY_THEME_DIR = DATA_DIR.parent / "community themes"
COMMUNITY_COLOR_FIELDS = (
    ("text", "Text", "TEXT"),
    ("muted_text", "Muted text", "MUTED"),
    ("background", "Main background", "WINDOW"),
    ("sidebar", "Sidebar background", "SIDEBAR"),
    ("surface", "Card and surface", "CARD"),
    ("border", "Borders", "BORDER"),
    ("primary_button", "Primary button", "ACCENT"),
    ("secondary_button", "Secondary button / hover", "ACCENT_HOVER"),
    ("secondary_accent", "Secondary accent", "ACCENT_SOFT"),
)

BUILTIN_THEME_OPTIONS = (
    ("Dark — Midnight", "dark"),
    ("Light — Porcelain", "light"),
    ("Light — Sky blue", "sky"),
    ("Dark — Ocean blue", "ocean"),
    ("Dark — Ember orange", "ember"),
    ("Dark — Plum purple", "plum"),
    ("Light — Sage green", "sage"),
    ("Light — Rosewater", "rose"),
    ("Light — Lavender", "lavender"),
    ("Light — Sandstone", "sand"),
    ("Dark — Forest", "forest"),
    ("System — follows Windows (dark/light)", "system"),
)


_BASE = {
    "WINDOW": "#0b111e",
    "SIDEBAR": "#080e18",
    "SIDEBAR_BORDER": "#202a3f",
    "CARD": "#141e30",
    "CARD_HOVER": "#1a2840",
    "BORDER": "#27354c",
    "SURFACE": "#0f1726",
    "CONTROL_BORDER": "#2b3850",
    "TEXT": "#e6edf7",
    "HEADING": "#f7f9fd",
    "MUTED": "#98a6bc",
    "SIDEBAR_TEXT": "#b9c4d6",
    "SIDEBAR_HOVER": "#151f31",
    "SIDEBAR_ACTIVE": "#232a47",
    "ACCENT": "#7468ed",
    "ACCENT_HOVER": "#887df6",
    "ACCENT_HOVER_TEXT": "#ffffff",
    "ACCENT_PRESSED": "#5e53ce",
    "ACCENT_TEXT": "#ffffff",
    "ACCENT_LINK": "#b7adff",
    "ACCENT_SOFT": "#2b3152",
    "ACCENT_BORDER": "#8177f0",
    "SELECTION_TEXT": "#ffffff",
    "DISABLED": "#283349",
    "DISABLED_TEXT": "#8793a9",
    "SCROLLBAR": "#3b4a63",
    "ERROR_TEXT": "#ffb4ab",
    "ERROR_BACKGROUND": "#442328",
    "ERROR_BORDER": "#78444b",
    "SUCCESS_TEXT": "#a8e5be",
    "SUCCESS_BACKGROUND": "#15382e",
    "SUCCESS_BORDER": "#2e604a",
}


def _theme_slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-") or "theme"


def _validated_community_theme(name, colors):
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 50:
        raise ValueError("Theme name must contain 1 to 50 characters.")
    if not isinstance(colors, dict):
        raise ValueError("Theme colors must be an object.")
    normalized = {}
    for key, _label, _token in COMMUNITY_COLOR_FIELDS:
        value = colors.get(key)
        if not isinstance(value, str) or not re.fullmatch(
            r"#[0-9a-fA-F]{6}", value
        ):
            raise ValueError(
                f"{key.replace('_', ' ').capitalize()} must be a #RRGGBB color."
            )
        normalized[key] = value.upper()
    return {"name": name.strip(), "colors": normalized}


def read_community_theme(path: str | Path) -> dict:
    source = Path(path)
    try:
        document = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Could not read theme file: {error}") from error
    if not isinstance(document, dict):
        raise ValueError("Theme file must contain a JSON object.")
    return _validated_community_theme(
        document.get("name"), document.get("colors")
    )


def save_community_theme(name: str, colors: dict, *, overwrite=False) -> Path:
    theme = _validated_community_theme(name, colors)
    COMMUNITY_THEME_DIR.mkdir(parents=True, exist_ok=True)
    destination = COMMUNITY_THEME_DIR / f"{_theme_slug(theme['name'])}.json"
    if destination.exists() and not overwrite:
        raise FileExistsError(f"A theme named “{theme['name']}” already exists.")

    document = {"version": 1, **theme}
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=COMMUNITY_THEME_DIR,
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(document, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
        temporary_path.replace(destination)
    except OSError:
        if temporary_path and temporary_path.exists():
            try:
                temporary_path.unlink()
            except OSError:
                logging.getLogger(__name__).exception(
                    "Could not remove incomplete community theme file: %s",
                    temporary_path,
                )
        raise
    return destination


def load_community_themes(issues: list[str] | None = None) -> dict[str, dict]:
    themes = {}
    if not COMMUNITY_THEME_DIR.is_dir():
        return themes
    for path in sorted(COMMUNITY_THEME_DIR.glob("*.json")):
        try:
            themes[f"community:{path.stem}"] = read_community_theme(path)
        except ValueError as error:
            message = f"{path.name}: {error}"
            logging.getLogger(__name__).warning("Ignoring invalid community theme: %s", message)
            if issues is not None:
                issues.append(message)
    return themes


def delete_community_theme(theme_key: str) -> None:
    prefix = "community:"
    if not theme_key.startswith(prefix):
        raise ValueError("Only community themes can be deleted here.")
    slug = theme_key[len(prefix):]
    if not re.fullmatch(r"[a-z0-9-]+", slug):
        raise ValueError("Invalid community theme identifier.")
    (COMMUNITY_THEME_DIR / f"{slug}.json").unlink()


def community_theme_colors(theme_key: str) -> dict[str, str] | None:
    theme = load_community_themes().get(theme_key)
    return dict(theme["colors"]) if theme else None


def theme_palette(theme_name: str) -> dict[str, str]:
    if theme_name in THEMES:
        return THEMES[theme_name]
    theme = load_community_themes().get(theme_name)
    if not theme:
        return THEMES["dark"]
    colors = _palette()
    selected = theme["colors"]
    colors.update(
        {
            "TEXT": selected["text"],
            "HEADING": selected["text"],
            "MUTED": selected["muted_text"],
            "WINDOW": selected["background"],
            "SIDEBAR": selected["sidebar"],
            "SIDEBAR_BORDER": selected["border"],
            "CARD": selected["surface"],
            "CARD_HOVER": selected["surface"],
            "SURFACE": selected["background"],
            "BORDER": selected["border"],
            "CONTROL_BORDER": selected["border"],
            "SIDEBAR_TEXT": selected["text"],
            "SIDEBAR_HOVER": selected["surface"],
            "SIDEBAR_ACTIVE": selected["secondary_accent"],
            "ACCENT": selected["primary_button"],
            "ACCENT_HOVER": selected["secondary_button"],
            "ACCENT_HOVER_TEXT": _contrast_text(selected["secondary_button"]),
            "ACCENT_PRESSED": selected["secondary_button"],
            "ACCENT_SOFT": selected["secondary_accent"],
            "ACCENT_LINK": selected["secondary_accent"],
            "ACCENT_BORDER": selected["primary_button"],
            "ACCENT_TEXT": _contrast_text(selected["primary_button"]),
            "SELECTION_TEXT": _contrast_text(selected["secondary_accent"]),
            "DISABLED": selected["border"],
            "DISABLED_TEXT": selected["muted_text"],
            "SCROLLBAR": selected["border"],
        }
    )
    return colors


def _contrast_text(color: str) -> str:
    channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [
        channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in channels
    ]
    luminance = 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    return "#202020" if luminance > 0.42 else "#FFFFFF"


def _palette(**overrides):
    colors = dict(_BASE)
    colors.update(overrides)
    return colors


THEMES = {
    "dark": _palette(),
    "light": _palette(
        WINDOW="#e8edf7",
        SIDEBAR="#dde5f1",
        SIDEBAR_BORDER="#cad5e5",
        CARD="#f8faff",
        CARD_HOVER="#ffffff",
        BORDER="#d0dbea",
        SURFACE="#edf2fa",
        CONTROL_BORDER="#cbd6e7",
        TEXT="#39465b",
        HEADING="#202b3d",
        MUTED="#69778b",
        SIDEBAR_TEXT="#46546a",
        SIDEBAR_HOVER="#dce4ef",
        SIDEBAR_ACTIVE="#dedaff",
        ACCENT="#6558cf",
        ACCENT_HOVER="#5548bc",
        ACCENT_PRESSED="#493ca8",
        ACCENT_LINK="#5144b3",
        ACCENT_SOFT="#e7e3ff",
        ACCENT_BORDER="#7569d7",
        SELECTION_TEXT="#322879",
        DISABLED="#e2e7ef",
        DISABLED_TEXT="#8a95a6",
        SCROLLBAR="#aeb9ca",
        ERROR_TEXT="#8d2932",
        ERROR_BACKGROUND="#fff0ef",
        ERROR_BORDER="#eac1c2",
        SUCCESS_TEXT="#17613e",
        SUCCESS_BACKGROUND="#e9f7ef",
        SUCCESS_BORDER="#b9ddc9",
    ),
    "sky": _palette(
        WINDOW="#e1f1fb",
        SIDEBAR="#d2e7f4",
        SIDEBAR_BORDER="#bdd8e8",
        CARD="#f5fbff",
        CARD_HOVER="#ffffff",
        BORDER="#c5dcea",
        SURFACE="#ecf7fd",
        CONTROL_BORDER="#bed7e7",
        TEXT="#37516a",
        HEADING="#1c3c56",
        MUTED="#668198",
        SIDEBAR_TEXT="#3e5a72",
        SIDEBAR_HOVER="#d4e6f4",
        SIDEBAR_ACTIVE="#cce9f8",
        ACCENT="#287aa5",
        ACCENT_HOVER="#1d6b95",
        ACCENT_PRESSED="#185a7e",
        ACCENT_LINK="#216a91",
        ACCENT_SOFT="#d8effa",
        ACCENT_BORDER="#388eb8",
        SELECTION_TEXT="#143d56",
        DISABLED="#dfe9f1",
        DISABLED_TEXT="#8194a4",
        SCROLLBAR="#9cb5c7",
        ERROR_TEXT="#8d2932",
        ERROR_BACKGROUND="#fff0ef",
        ERROR_BORDER="#eac1c2",
        SUCCESS_TEXT="#17613e",
        SUCCESS_BACKGROUND="#e9f7ef",
        SUCCESS_BORDER="#b9ddc9",
    ),
    "ocean": _palette(
        WINDOW="#091724",
        SIDEBAR="#06111c",
        SIDEBAR_BORDER="#1a3448",
        CARD="#10263a",
        CARD_HOVER="#153249",
        BORDER="#1d3b52",
        SURFACE="#0b1d2c",
        CONTROL_BORDER="#23445b",
        TEXT="#d8eaf4",
        HEADING="#f1f8fc",
        MUTED="#91adbf",
        SIDEBAR_TEXT="#a9c5d5",
        SIDEBAR_HOVER="#10283b",
        SIDEBAR_ACTIVE="#17364c",
        ACCENT="#3ea2bc",
        ACCENT_HOVER="#52b5ce",
        ACCENT_PRESSED="#2b819a",
        ACCENT_LINK="#75d0df",
        ACCENT_SOFT="#183f53",
        ACCENT_BORDER="#52b8cf",
        SELECTION_TEXT="#effcff",
        DISABLED="#203849",
        DISABLED_TEXT="#7893a4",
        SCROLLBAR="#34576a",
    ),
    "ember": _palette(
        WINDOW="#1a1412",
        SIDEBAR="#120d0b",
        SIDEBAR_BORDER="#3d2c23",
        CARD="#2a201b",
        CARD_HOVER="#35271f",
        BORDER="#49352a",
        SURFACE="#201815",
        CONTROL_BORDER="#523b2e",
        TEXT="#f0e5dc",
        HEADING="#fff7ef",
        MUTED="#bca797",
        SIDEBAR_TEXT="#d6c1b0",
        SIDEBAR_HOVER="#2a1e18",
        SIDEBAR_ACTIVE="#402a1e",
        ACCENT="#df8248",
        ACCENT_HOVER="#ed965d",
        ACCENT_PRESSED="#bb6633",
        ACCENT_LINK="#f2ad78",
        ACCENT_SOFT="#452d20",
        ACCENT_BORDER="#e3925c",
        SELECTION_TEXT="#fff8f1",
        DISABLED="#43342b",
        DISABLED_TEXT="#a08b7b",
        SCROLLBAR="#654a38",
    ),
    "plum": _palette(
        WINDOW="#171020",
        SIDEBAR="#100a18",
        SIDEBAR_BORDER="#352642",
        CARD="#24182f",
        CARD_HOVER="#30203e",
        BORDER="#42304f",
        SURFACE="#1c1327",
        CONTROL_BORDER="#4a3659",
        TEXT="#eee5f5",
        HEADING="#fff9ff",
        MUTED="#b5a2c2",
        SIDEBAR_TEXT="#d1bfdc",
        SIDEBAR_HOVER="#271b33",
        SIDEBAR_ACTIVE="#38244a",
        ACCENT="#ac7cda",
        ACCENT_HOVER="#bd90e7",
        ACCENT_PRESSED="#8d5fba",
        ACCENT_LINK="#d1a7f0",
        ACCENT_SOFT="#3b2850",
        ACCENT_BORDER="#bb8ce4",
        SELECTION_TEXT="#fffaff",
        DISABLED="#3b3045",
        DISABLED_TEXT="#a291ad",
        SCROLLBAR="#59436b",
    ),
    "sage": _palette(
        WINDOW="#e5efe8",
        SIDEBAR="#d8e6dc",
        SIDEBAR_BORDER="#c5d7ca",
        CARD="#f7fbf8",
        CARD_HOVER="#ffffff",
        BORDER="#c9dbce",
        SURFACE="#edf5ef",
        CONTROL_BORDER="#c5d7ca",
        TEXT="#3c5143",
        HEADING="#20372a",
        MUTED="#6d8374",
        SIDEBAR_TEXT="#43594a",
        SIDEBAR_HOVER="#dce8df",
        SIDEBAR_ACTIVE="#d5e8dc",
        ACCENT="#477c60",
        ACCENT_HOVER="#38694f",
        ACCENT_PRESSED="#2e593f",
        ACCENT_LINK="#35684c",
        ACCENT_SOFT="#dfefe4",
        ACCENT_BORDER="#52886a",
        SELECTION_TEXT="#234a34",
        DISABLED="#e2e9e3",
        DISABLED_TEXT="#8b9b8e",
        SCROLLBAR="#adbdaf",
        ERROR_TEXT="#8d2932",
        ERROR_BACKGROUND="#fff0ef",
        ERROR_BORDER="#eac1c2",
        SUCCESS_TEXT="#17613e",
        SUCCESS_BACKGROUND="#e9f7ef",
        SUCCESS_BORDER="#b9ddc9",
    ),
    "rose": _palette(
        WINDOW="#f3e5ec",
        SIDEBAR="#ead6e1",
        SIDEBAR_BORDER="#dbc1d0",
        CARD="#fff7fb",
        CARD_HOVER="#fff5f9",
        BORDER="#e1cbd8",
        SURFACE="#f9edf3",
        CONTROL_BORDER="#ddc4d2",
        TEXT="#594552",
        HEADING="#342632",
        MUTED="#846e7d",
        SIDEBAR_TEXT="#654e5f",
        SIDEBAR_HOVER="#ead9e2",
        SIDEBAR_ACTIVE="#f2d8e5",
        ACCENT="#ad4f78",
        ACCENT_HOVER="#9b4168",
        ACCENT_PRESSED="#813655",
        ACCENT_LINK="#954062",
        ACCENT_SOFT="#f4dce7",
        ACCENT_BORDER="#c46b90",
        SELECTION_TEXT="#54233a",
        DISABLED="#e9dfe5",
        DISABLED_TEXT="#9c8a95",
        SCROLLBAR="#c9b3c0",
        ERROR_TEXT="#8d2932",
        ERROR_BACKGROUND="#fff0ef",
        ERROR_BORDER="#eac1c2",
        SUCCESS_TEXT="#17613e",
        SUCCESS_BACKGROUND="#e9f7ef",
        SUCCESS_BORDER="#b9ddc9",
    ),
    "lavender": _palette(
        WINDOW="#ece9f8",
        SIDEBAR="#e2def1",
        SIDEBAR_BORDER="#d1cbe6",
        CARD="#faf9ff",
        CARD_HOVER="#f8f6ff",
        BORDER="#d5cfea",
        SURFACE="#f4f1fb",
        CONTROL_BORDER="#d0cbe5",
        TEXT="#4a4660",
        HEADING="#2c2840",
        MUTED="#77728e",
        SIDEBAR_TEXT="#524d6d",
        SIDEBAR_HOVER="#e2def1",
        SIDEBAR_ACTIVE="#e1dcf8",
        ACCENT="#6e5bb6",
        ACCENT_HOVER="#5f4da4",
        ACCENT_PRESSED="#4f4089",
        ACCENT_LINK="#5d4ba1",
        ACCENT_SOFT="#e7e1fb",
        ACCENT_BORDER="#8877ca",
        SELECTION_TEXT="#352a68",
        DISABLED="#e5e2ed",
        DISABLED_TEXT="#938da4",
        SCROLLBAR="#b9b2cf",
        ERROR_TEXT="#8d2932",
        ERROR_BACKGROUND="#fff0ef",
        ERROR_BORDER="#eac1c2",
        SUCCESS_TEXT="#17613e",
        SUCCESS_BACKGROUND="#e9f7ef",
        SUCCESS_BORDER="#b9ddc9",
    ),
    "sand": _palette(
        WINDOW="#f1e8d8",
        SIDEBAR="#e6dbc8",
        SIDEBAR_BORDER="#d6c6ad",
        CARD="#fcf8f1",
        CARD_HOVER="#fff9ed",
        BORDER="#ded1bd",
        SURFACE="#f6f0e5",
        CONTROL_BORDER="#d4c6af",
        TEXT="#554d3f",
        HEADING="#332b20",
        MUTED="#817766",
        SIDEBAR_TEXT="#5e5444",
        SIDEBAR_HOVER="#e4dac9",
        SIDEBAR_ACTIVE="#f2e2c8",
        ACCENT="#a56a2b",
        ACCENT_HOVER="#925921",
        ACCENT_PRESSED="#784719",
        ACCENT_LINK="#8a5722",
        ACCENT_SOFT="#f3e5cd",
        ACCENT_BORDER="#bb8241",
        SELECTION_TEXT="#543710",
        DISABLED="#e9e3d8",
        DISABLED_TEXT="#999083",
        SCROLLBAR="#c5b8a1",
        ERROR_TEXT="#8d2932",
        ERROR_BACKGROUND="#fff0ef",
        ERROR_BORDER="#eac1c2",
        SUCCESS_TEXT="#17613e",
        SUCCESS_BACKGROUND="#e9f7ef",
        SUCCESS_BORDER="#b9ddc9",
    ),
    "forest": _palette(
        WINDOW="#101a17",
        SIDEBAR="#0b1411",
        SIDEBAR_BORDER="#263b32",
        CARD="#192720",
        CARD_HOVER="#203329",
        BORDER="#30463a",
        SURFACE="#131f19",
        CONTROL_BORDER="#385244",
        TEXT="#e0eee4",
        HEADING="#f4fbf5",
        MUTED="#9db4a4",
        SIDEBAR_TEXT="#bfd2c5",
        SIDEBAR_HOVER="#1d2c24",
        SIDEBAR_ACTIVE="#294334",
        ACCENT="#387a4c",
        ACCENT_HOVER="#47895b",
        ACCENT_PRESSED="#2d653e",
        ACCENT_LINK="#9ad0a5",
        ACCENT_SOFT="#263e30",
        ACCENT_BORDER="#78b388",
        SELECTION_TEXT="#f3fff5",
        DISABLED="#29392f",
        DISABLED_TEXT="#8ba192",
        SCROLLBAR="#496653",
    ),
}


def _resolve_theme(app: QApplication, theme_name: str) -> str:
    if theme_name == "system":
        scheme = app.styleHints().colorScheme()
        return "light" if scheme == Qt.ColorScheme.Light else "dark"
    if theme_name in THEMES:
        return theme_name
    return theme_name if theme_name in load_community_themes() else "dark"


def apply_theme(app: QApplication, theme_name: str = "dark"):
    """Applies one complete, named color palette and matching widget styles."""
    theme_name = _resolve_theme(app, theme_name)
    colors = theme_palette(theme_name)
    app.setStyle("Fusion")

    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(colors["WINDOW"]))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(colors["TEXT"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(colors["SURFACE"]))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(colors["CARD"]))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(colors["CARD"]))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(colors["TEXT"]))
    palette.setColor(QPalette.ColorRole.Text, QColor(colors["TEXT"]))
    palette.setColor(QPalette.ColorRole.Button, QColor(colors["ACCENT"]))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(colors["ACCENT_TEXT"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(colors["ACCENT"]))
    palette.setColor(
        QPalette.ColorRole.HighlightedText, QColor(colors["ACCENT_TEXT"])
    )
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(colors["MUTED"]))
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.Text,
        QColor(colors["DISABLED_TEXT"]),
    )
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.ButtonText,
        QColor(colors["DISABLED_TEXT"]),
    )
    app.setPalette(palette)

    stylesheet = (
        Path(__file__).resolve().parent / "style.qss"
    ).read_text(encoding="utf-8")
    for token, value in colors.items():
        stylesheet = stylesheet.replace(f"@{token}@", value)
    app.setStyleSheet(stylesheet)
