"""Kolory, fonty i arkusz stylów (docs/ux-spec.md, p. 8)."""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont

BG = "#1E1914"
BUBBLE = "#2B241C"
FRAME = "#8A6D3B"
DIVIDER = "#3A2F22"
GOLD = "#C9A24A"
GOLD_HOVER = "#D9B460"
GOLD_PRESS = "#A9852F"
ON_GOLD = "#1E150C"
TEXT = "#EDE3CC"
TEXT2 = "#A89A7E"
LINK = "#D9B76A"
STOP = "#A8352B"
STOP_HOVER = "#BC4335"
STOP_TEXT = "#F6EBD9"
DONE = "#7E9B5A"
AMBER = "#D08C2E"
ERROR = "#C0473A"
WORKING = "#6FA3C8"
NOGAME = "#7C7568"
FLASH = "#F2D27A"

SANS = "Segoe UI"
SERIF = "Georgia"

SEAL_COLORS = {
    "gold": GOLD,
    "working": WORKING,
    "error": ERROR,
    "grey": NOGAME,
    "amber": AMBER,
}


def font(px: int, weight: QFont.Weight = QFont.Weight.Normal, family: str = SANS) -> QFont:
    f = QFont(family)
    f.setPixelSize(px)
    f.setWeight(weight)
    return f


def color(hex_: str, alpha: float = 1.0) -> QColor:
    c = QColor(hex_)
    c.setAlphaF(alpha)
    return c


STYLESHEET = f"""
QWidget {{ color: {TEXT}; font-family: "{SANS}"; font-size: 14px; }}
QLabel {{ background: transparent; }}
QLabel#muted, QLabel#hint {{ color: {TEXT2}; font-size: 13px; }}
QLabel#hint[warn="true"] {{ color: {AMBER}; }}
QLabel#title {{ font-family: "{SERIF}"; font-weight: bold; font-size: 15px; }}
QLabel#keyTitle {{ font-family: "{SERIF}"; font-weight: bold; font-size: 16px; }}
QLabel#section {{ color: {TEXT2}; font-size: 13px; font-weight: 600; }}
QLabel#verdict {{ color: {GOLD}; font-size: 16px; font-weight: 600; }}

QPushButton#gold {{
    background: {GOLD}; color: {ON_GOLD}; border: none; border-radius: 3px;
    font-size: 14px; font-weight: 600; padding: 0 10px;
}}
QPushButton#gold:hover {{ background: {GOLD_HOVER}; }}
QPushButton#gold:pressed {{ background: {GOLD_PRESS}; }}
QPushButton#gold[outlined="true"] {{
    background: transparent; color: {GOLD}; border: 1px solid {GOLD};
}}
QPushButton#gold[outlined="true"]:hover {{ background: rgba(201,162,74,40); }}

QPushButton#outline {{
    background: transparent; color: {TEXT}; border: 1px solid {FRAME}; border-radius: 3px;
    font-size: 14px; font-weight: 600; padding: 0 10px; min-height: 30px;
}}
QPushButton#outline:hover {{ border-color: {GOLD}; color: {GOLD_HOVER}; }}
QPushButton#outline[chosen="true"] {{ background: {GOLD}; color: {ON_GOLD}; border-color: {GOLD}; }}
QPushButton#outline:pressed {{ background: {BUBBLE}; }}

QPushButton#stop {{
    background: transparent; color: {STOP_TEXT}; border: 1px solid {STOP}; border-radius: 3px;
    font-size: 14px; font-weight: 600; padding: 0 8px;
}}
QPushButton#stop:hover {{ background: {STOP_HOVER}; border-color: {STOP_HOVER}; }}

QPushButton#link {{
    background: transparent; color: {LINK}; border: none; padding: 0 6px;
    font-size: 13px; text-align: left; min-height: 28px; min-width: 44px;
}}
QPushButton#link:hover {{ text-decoration: underline; }}
QPushButton#fold {{
    background: transparent; color: {TEXT}; border: none; padding: 0;
    font-size: 14px; text-align: left; min-height: 28px;
}}
QPushButton#fold:hover {{ color: {GOLD_HOVER}; }}
QPushButton#link[danger="true"] {{ color: {ERROR}; font-weight: 600; }}

QPushButton#quick {{
    background: transparent; color: {TEXT}; border: 1px solid {FRAME}; border-radius: 3px;
    font-size: 14px; padding: 0 10px; min-height: 30px; max-height: 32px;
}}
QPushButton#quick:hover {{ border-color: {GOLD}; color: {GOLD_HOVER}; }}

QPlainTextEdit#ask, QPlainTextEdit#noteField, QLineEdit#keyField, QLineEdit#nameField {{
    background: {BUBBLE}; color: {TEXT}; border: 1px solid {DIVIDER}; border-radius: 3px;
    font-size: 15px; padding: 6px 8px; selection-background-color: {GOLD_PRESS};
}}
QLineEdit#keyField, QLineEdit#nameField {{ font-size: 14px; padding: 4px 8px; }}
QPushButton#link:disabled {{ color: {DIVIDER}; }}
QPlainTextEdit#noteField {{ font-size: 14px; }}
QPlainTextEdit#ask:focus, QPlainTextEdit#noteField:focus, QLineEdit#keyField:focus, QLineEdit#nameField:focus {{ border-color: {FRAME}; }}
QPlainTextEdit#ask[flash="true"] {{ border: 2px solid {GOLD}; }}

QCheckBox {{ spacing: 8px; font-size: 14px; min-height: 28px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border: 1px solid {FRAME}; border-radius: 3px;
    background: {BUBBLE}; }}
QCheckBox::indicator:checked {{ background: {GOLD}; border-color: {GOLD}; }}

QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {DIVIDER}; border-radius: 3px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: {FRAME}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}

QTextBrowser {{ background: transparent; border: none; color: {TEXT}; font-size: 15px; }}
QToolTip {{ background: {BG}; color: {TEXT}; border: 1px solid {FRAME}; padding: 4px; font-size: 13px; }}
QMenu {{ background: {BG}; color: {TEXT}; border: 1px solid {FRAME}; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; min-height: 22px; }}
QMenu::item:selected {{ background: {BUBBLE}; color: {GOLD_HOVER}; }}
"""
