from __future__ import annotations

import sys

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPixmap, QIcon
from PyQt6.QtWidgets import QWidget

# Color tokens: calm muted dark navy glass with restrained cyan/indigo accents
BG_BASE = "#070C16"
BG_ELEVATED = "#0B1324"
BG_SURFACE = "#101A2E"
ACCENT_CYAN = "#38BDF8"
ACCENT_INDIGO = "#6366F1"
ACCENT_VIOLET = "#8B5CF6"
TEXT_PRIMARY = "#E2E8F0"
TEXT_SECONDARY = "#94A3B8"
TEXT_MUTED = "#64748B"
STATUS_READY = "#34D399"
STATUS_WARN = "#FBBF24"
STATUS_DANGER = "#F87171"


APP_QSS = """
QMainWindow, QDialog, QWidget#WindowRoot {
    background-color: #070C16;
    color: #E2E8F0;
    font-family: "Segoe UI", "Ubuntu", "Inter", sans-serif;
    font-size: 13px;
}

QWidget {
    color: #E2E8F0;
}

QFrame#TopBar {
    background-color: rgba(11, 19, 36, 0.88);
    border: 1px solid rgba(148, 163, 184, 0.14);
    border-radius: 14px;
}

QFrame#GlassCard {
    background-color: rgba(11, 19, 36, 0.82);
    border: 1px solid rgba(148, 163, 184, 0.15);
    border-radius: 16px;
}

QFrame#SubPanel, QFrame#SavedHostCard {
    background-color: rgba(16, 26, 46, 0.72);
    border: 1px solid rgba(148, 163, 184, 0.14);
    border-radius: 12px;
}

QFrame#SavedHostCard:hover {
    border: 1px solid rgba(56, 189, 248, 0.34);
    background-color: rgba(20, 33, 58, 0.85);
}

QFrame#ToolBarHeader {
    background-color: rgba(11, 19, 36, 0.94);
    border-bottom: 1px solid rgba(148, 163, 184, 0.15);
}

QFrame#ToolDrawer {
    background-color: rgba(16, 26, 46, 0.90);
    border-bottom: 1px solid rgba(56, 189, 248, 0.22);
}

QLabel#AppTitle {
    font-size: 17px;
    font-weight: 600;
    color: #F1F5F9;
    letter-spacing: 0.4px;
}

QLabel#CardTitle {
    font-size: 15px;
    font-weight: 600;
    color: #E2E8F0;
}

QLabel#SectionLabel {
    font-size: 12px;
    font-weight: 600;
    color: #94A3B8;
}

QLabel#MutedLabel {
    font-size: 12px;
    color: #64748B;
}

QLabel#AddressValue {
    font-family: "Cascadia Mono", "JetBrains Mono", "Ubuntu Mono", monospace;
    font-size: 22px;
    font-weight: 600;
    color: #38BDF8;
    padding: 6px 0px;
}

QLabel#UnregisteredValue {
    font-size: 20px;
    font-weight: 600;
    color: #FBBF24;
    padding: 6px 0px;
}

QLabel#ErrorBanner {
    background-color: rgba(248, 113, 113, 0.12);
    border: 1px solid rgba(248, 113, 113, 0.32);
    border-radius: 10px;
    color: #FCA5A5;
    padding: 8px 12px;
    font-size: 12px;
}

QLabel#InfoBanner {
    background-color: rgba(56, 189, 248, 0.10);
    border: 1px solid rgba(56, 189, 248, 0.25);
    border-radius: 10px;
    color: #BAE6FD;
    padding: 8px 12px;
    font-size: 12px;
}

QLineEdit, QPlainTextEdit, QTextEdit {
    background-color: rgba(7, 12, 22, 0.78);
    border: 1px solid rgba(148, 163, 184, 0.20);
    border-radius: 10px;
    padding: 8px 12px;
    color: #E2E8F0;
    selection-background-color: rgba(99, 102, 241, 0.45);
}

QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {
    border: 1px solid rgba(56, 189, 248, 0.55);
    background-color: rgba(11, 19, 36, 0.92);
}

QPushButton {
    background-color: rgba(16, 26, 46, 0.85);
    border: 1px solid rgba(148, 163, 184, 0.20);
    border-radius: 10px;
    padding: 8px 14px;
    color: #E2E8F0;
    font-weight: 500;
}

QPushButton:hover {
    background-color: rgba(26, 41, 70, 0.92);
    border: 1px solid rgba(56, 189, 248, 0.38);
}

QPushButton:pressed {
    background-color: rgba(14, 23, 40, 0.96);
}

QPushButton:disabled {
    color: #64748B;
    border-color: rgba(148, 163, 184, 0.10);
    background-color: rgba(11, 19, 36, 0.50);
}

QPushButton#PrimaryBtn {
    background: qlineargradient(
        x1: 0, y1: 0, x2: 1, y2: 0,
        stop: 0 rgba(56, 189, 248, 0.28),
        stop: 1 rgba(99, 102, 241, 0.36)
    );
    border: 1px solid rgba(99, 102, 241, 0.55);
    color: #F8FAFC;
    font-weight: 600;
    padding: 10px 18px;
}

QPushButton#PrimaryBtn:hover {
    background: qlineargradient(
        x1: 0, y1: 0, x2: 1, y2: 0,
        stop: 0 rgba(56, 189, 248, 0.38),
        stop: 1 rgba(99, 102, 241, 0.48)
    );
    border: 1px solid rgba(56, 189, 248, 0.65);
}

QPushButton#AccentOutlineBtn {
    background-color: rgba(56, 189, 248, 0.10);
    border: 1px solid rgba(56, 189, 248, 0.32);
    color: #BAE6FD;
}

QPushButton#AccentOutlineBtn:hover {
    background-color: rgba(56, 189, 248, 0.18);
    border: 1px solid rgba(56, 189, 248, 0.55);
}

QPushButton#DangerBtn {
    background-color: rgba(248, 113, 113, 0.10);
    border: 1px solid rgba(248, 113, 113, 0.28);
    color: #FCA5A5;
}

QPushButton#DangerBtn:hover {
    background-color: rgba(248, 113, 113, 0.22);
    border: 1px solid rgba(248, 113, 113, 0.52);
}

QCheckBox {
    spacing: 8px;
    color: #CBD5E1;
}

QCheckBox::indicator {
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: 1px solid rgba(148, 163, 184, 0.32);
    background-color: rgba(7, 12, 22, 0.85);
}

QCheckBox::indicator:checked {
    border: 1px solid rgba(56, 189, 248, 0.75);
    background-color: rgba(56, 189, 248, 0.38);
}

QTableWidget, QTreeWidget {
    background-color: rgba(7, 12, 22, 0.75);
    alternate-background-color: rgba(16, 26, 46, 0.45);
    border: 1px solid rgba(148, 163, 184, 0.16);
    border-radius: 12px;
    gridline-color: rgba(148, 163, 184, 0.08);
    color: #E2E8F0;
    selection-background-color: rgba(56, 189, 248, 0.20);
    selection-color: #F8FAFC;
    outline: 0;
}

QHeaderView::section {
    background-color: rgba(16, 26, 46, 0.95);
    color: #94A3B8;
    border: none;
    border-bottom: 1px solid rgba(148, 163, 184, 0.16);
    padding: 7px 10px;
    font-weight: 600;
    font-size: 12px;
}

QScrollArea {
    border: none;
    background: transparent;
}

QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px;
}

QScrollBar::handle:vertical {
    background: rgba(148, 163, 184, 0.25);
    border-radius: 4px;
    min-height: 28px;
}

QScrollBar::handle:vertical:hover {
    background: rgba(56, 189, 248, 0.40);
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}

QScrollBar:horizontal {
    background: transparent;
    height: 8px;
    margin: 2px;
}

QScrollBar::handle:horizontal {
    background: rgba(148, 163, 184, 0.25);
    border-radius: 4px;
    min-width: 28px;
}

QProgressBar {
    background-color: rgba(7, 12, 22, 0.85);
    border: 1px solid rgba(148, 163, 184, 0.18);
    border-radius: 7px;
    text-align: center;
    color: #E2E8F0;
    height: 16px;
}

QProgressBar::chunk {
    border-radius: 6px;
    background: qlineargradient(
        x1: 0, y1: 0, x2: 1, y2: 0,
        stop: 0 #38BDF8,
        stop: 1 #6366F1
    );
}

QMenu {
    background-color: #0B1324;
    border: 1px solid rgba(148, 163, 184, 0.22);
    border-radius: 10px;
    padding: 6px;
}

QMenu::item {
    padding: 7px 18px;
    border-radius: 6px;
    color: #E2E8F0;
}

QMenu::item:selected {
    background-color: rgba(56, 189, 248, 0.18);
}
"""


def apply_dark_titlebar(widget: QWidget) -> None:
    """Enable dark titlebar on Windows 10/11 when supported."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes

        hwnd = int(widget.winId())
        value = ctypes.c_int(1)
        for attr in (20, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)
            )
    except Exception:
        pass


def create_app_icon() -> QIcon:
    """Generate a crisp vector-painted application/tray icon in memory."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    grad = QLinearGradient(0, 0, 64, 64)
    grad.setColorAt(0.0, QColor("#0E1A33"))
    grad.setColorAt(1.0, QColor("#172548"))
    painter.setBrush(grad)
    painter.setPen(QPen(QColor(56, 189, 248, 140), 2.5))
    painter.drawRoundedRect(4, 4, 56, 56, 15, 15)

    # Stylized link/node emblem
    painter.setPen(QPen(QColor("#38BDF8"), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(22, 40, 32, 20)
    painter.drawLine(32, 20, 42, 40)
    painter.setPen(QPen(QColor("#818CF8"), 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(20, 34, 44, 34)

    for cx, cy, col in (
        (32, 20, "#38BDF8"),
        (22, 40, "#818CF8"),
        (42, 40, "#34D399"),
    ):
        painter.setBrush(QColor(col))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(cx - 4, cy - 4, 8, 8)

    painter.end()
    return QIcon(pixmap)
