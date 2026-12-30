"""Interface themes, based on the Mixxx Deere and LateNight skins.

Only colors are taken from the skins: no images are copied.
This file is licensed under Creative Commons Attribution-ShareAlike 3.0
Unported. See assets/mixxx-themes-ATTRIBUTION.txt for attribution and the
license link.
"""

from string import Template
from typing import NamedTuple

from PySide6.QtGui import QColor, QPalette

SYSTEM = "system"


class Theme(NamedTuple):
    label: str
    window: str         # window background
    panel: str          # group background
    base: str           # list and table background
    alternate: str      # every other row
    field: str          # input fields
    header: str         # table headers
    border: str
    text: str
    muted: str          # secondary text
    disabled: str
    button: str
    button_hover: str
    selection: str
    selection_text: str
    accent: str         # pressed button, progress
    accent_text: str
    focus: str
    scroll: str
    scroll_hover: str
    broken: str         # breaks


THEMES = {
    "deere": Theme(
        label="Deere",
        window="#222222", panel="#333333", base="#1f1f1f", alternate="#1a1a1a",
        field="#1e1e1e", header="#1a1a1a", border="#141414",
        text="#d2d2d2", muted="#a9a9a9", disabled="#777777",
        button="#4b4b4b", button_hover="#5f5f5f",
        selection="#006596", selection_text="#fdfdfd",
        accent="#006596", accent_text="#fdfdfd", focus="#ff6600",
        scroll="#5f5f5f", scroll_hover="#b3b3b3", broken="#ff6b6b"),
    "latenight": Theme(
        label="LateNight",
        window="#151517", panel="#1e1e20", base="#0f0f0f", alternate="#0a0a0a",
        field="#0f0f0f", header="#151517", border="#000000",
        text="#c2b3a5", muted="#988f86", disabled="#666666",
        button="#2a2a2c", button_hover="#333338",
        selection="#2c454f", selection_text="#ffffff",
        accent="#b24c12", accent_text="#ffffff", focus="#257b82",
        scroll="#333338", scroll_hover="#585858", broken="#ff5f52"),
}

# Drop-down lists and spin boxes remain drawn by Fusion and the palette:
# styling them here would make their arrows disappear.
STYLESHEET = Template("""
QGroupBox {
    background-color: $panel;
    border: 1px solid $border;
    border-radius: 3px;
    margin-top: 1.5em;
    padding-top: 4px;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    padding: 2px 4px;
    color: $muted;
    font-weight: bold;
}
QPushButton {
    background-color: $button;
    color: $text;
    border: 1px solid $border;
    border-radius: 2px;
    padding: 5px 10px;
}
QPushButton:hover { background-color: $button_hover; }
QPushButton:focus { border-color: $focus; }
QPushButton:pressed { background-color: $accent; color: $accent_text; }
QPushButton:disabled { background-color: $panel; color: $disabled; }
QLineEdit {
    background-color: $field;
    border: 1px solid $button;
    border-radius: 2px;
    padding: 3px;
}
QLineEdit:focus { border-color: $focus; }
QLineEdit:disabled { color: $disabled; }
QListWidget, QTableWidget {
    border: 1px solid $border;
    gridline-color: $border;
}
QListWidget:focus, QTableWidget:focus { border-color: $focus; }
QHeaderView, QTableCornerButton::section { background-color: $header; }
QHeaderView::section {
    background-color: $header;
    color: $muted;
    font-weight: bold;
    padding: 3px;
    border: none;
    border-right: 1px solid $border;
    border-bottom: 1px solid $border;
}
QProgressBar {
    background-color: $field;
    border: 1px solid $border;
    border-radius: 2px;
}
QProgressBar::chunk { background-color: $accent; }
QScrollBar { background-color: $window; border: none; }
QScrollBar:vertical { width: 13px; }
QScrollBar:horizontal { height: 13px; }
QScrollBar::handle {
    background-color: $scroll;
    border-radius: 3px;
    margin: 3px;
}
QScrollBar::handle:vertical { min-height: 25px; }
QScrollBar::handle:horizontal { min-width: 25px; }
QScrollBar::handle:hover { background-color: $scroll_hover; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }
QToolTip {
    background-color: $panel;
    color: $text;
    border: 1px solid $border;
}
""")


def build_palette(theme):
    role = QPalette.ColorRole
    palette = QPalette()
    for target, color in (
            (role.Window, theme.window), (role.WindowText, theme.text),
            (role.Base, theme.base), (role.AlternateBase, theme.alternate),
            (role.Text, theme.text), (role.PlaceholderText, theme.muted),
            (role.Button, theme.button), (role.ButtonText, theme.text),
            (role.BrightText, theme.selection_text),
            (role.ToolTipBase, theme.panel), (role.ToolTipText, theme.text),
            (role.Highlight, theme.selection),
            (role.HighlightedText, theme.selection_text),
            (role.Link, theme.focus),
            (role.Light, theme.button_hover), (role.Midlight, theme.button_hover),
            (role.Mid, theme.border), (role.Dark, theme.border),
            (role.Shadow, theme.border)):
        palette.setColor(target, QColor(color))
    for target in (role.WindowText, role.Text, role.ButtonText):
        palette.setColor(
            QPalette.ColorGroup.Disabled, target, QColor(theme.disabled))
    return palette


def apply_theme(app, name):
    """Apply a theme to the application. Return the name actually applied."""
    theme = THEMES.get(name)
    system_style = app.property("systemStyle")
    if theme is None:
        if system_style:  # a theme was already applied: remove it
            app.setStyleSheet("")
            app.setStyle(system_style)
            app.setPalette(QPalette())
        return SYSTEM
    if not system_style:
        app.setProperty("systemStyle", app.style().objectName())
    app.setStyleSheet("")
    app.setStyle("Fusion")
    app.setPalette(build_palette(theme))
    app.setStyleSheet(STYLESHEET.substitute(theme._asdict()))
    return name
