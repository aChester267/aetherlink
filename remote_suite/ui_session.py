from __future__ import annotations

import time
from typing import Optional, Set, Tuple

from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, QRect, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QCloseEvent,
    QFocusEvent,
    QImage,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPixmap,
    QWheelEvent,
)
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from remote_suite.client_conn import ClientConnection
from remote_suite.tool_explorer import ExplorerWindow
from remote_suite.tool_taskmgr import TaskManagerWindow
from remote_suite.tool_terminal import TerminalWindow
from remote_suite.ui_styles import apply_dark_titlebar

_QT_KEY_MAP = {
    Qt.Key.Key_Return: "return",
    Qt.Key.Key_Enter: "enter",
    Qt.Key.Key_Backspace: "backspace",
    Qt.Key.Key_Tab: "tab",
    Qt.Key.Key_Backtab: "tab",
    Qt.Key.Key_Escape: "escape",
    Qt.Key.Key_Space: "space",
    Qt.Key.Key_Delete: "delete",
    Qt.Key.Key_Insert: "insert",
    Qt.Key.Key_Home: "home",
    Qt.Key.Key_End: "end",
    Qt.Key.Key_PageUp: "page_up",
    Qt.Key.Key_PageDown: "page_down",
    Qt.Key.Key_Up: "up",
    Qt.Key.Key_Down: "down",
    Qt.Key.Key_Left: "left",
    Qt.Key.Key_Right: "right",
    Qt.Key.Key_Control: "ctrl",
    Qt.Key.Key_Alt: "alt",
    Qt.Key.Key_Shift: "shift",
    Qt.Key.Key_Meta: "meta",
    Qt.Key.Key_CapsLock: "caps_lock",
    Qt.Key.Key_Print: "print_screen",
    Qt.Key.Key_Pause: "pause",
    Qt.Key.Key_F1: "f1",
    Qt.Key.Key_F2: "f2",
    Qt.Key.Key_F3: "f3",
    Qt.Key.Key_F4: "f4",
    Qt.Key.Key_F5: "f5",
    Qt.Key.Key_F6: "f6",
    Qt.Key.Key_F7: "f7",
    Qt.Key.Key_F8: "f8",
    Qt.Key.Key_F9: "f9",
    Qt.Key.Key_F10: "f10",
    Qt.Key.Key_F11: "f11",
    Qt.Key.Key_F12: "f12",
}


class RemoteScreenWidget(QWidget):
    """Live remote display surface translating pointer and keyboard events."""

    def __init__(
        self, conn: ClientConnection, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._conn = conn
        self._pixmap: Optional[QPixmap] = None
        self._draw_rect = QRect()
        self._input_enabled = True
        self._last_move_ts = 0.0
        self._held_modifiers: Set[str] = set()
        self._status_overlay = "Ожидание изображения от удалённого компьютера..."

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setStyleSheet("background-color: #050912;")

    def set_input_enabled(self, enabled: bool) -> None:
        self._input_enabled = enabled
        if not enabled:
            self.release_modifiers()

    def set_status_overlay(self, text: str) -> None:
        self._status_overlay = text
        self.update()

    def update_frame(self, jpeg_bytes: bytes) -> None:
        img = QImage.fromData(jpeg_bytes, "JPEG")
        if img.isNull():
            return
        self._pixmap = QPixmap.fromImage(img)
        self._status_overlay = ""
        self.update()

    def _compute_draw_rect(self) -> QRect:
        if self._pixmap is None or self._pixmap.isNull():
            return QRect()
        scaled = self._pixmap.size().scaled(
            self.size(), Qt.AspectRatioMode.KeepAspectRatio
        )
        x = (self.width() - scaled.width()) // 2
        y = (self.height() - scaled.height()) // 2
        return QRect(x, y, scaled.width(), scaled.height())

    def _to_normalized(self, pos_x: float, pos_y: float) -> Optional[Tuple[float, float]]:
        rect = self._compute_draw_rect()
        if rect.width() <= 1 or rect.height() <= 1:
            return None
        nx = max(0.0, min(1.0, (pos_x - rect.x()) / float(rect.width() - 1)))
        ny = max(0.0, min(1.0, (pos_y - rect.y()) / float(rect.height() - 1)))
        return nx, ny

    def paintEvent(self, event) -> None:
        _ = event
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        if self._pixmap is not None and not self._pixmap.isNull():
            self._draw_rect = self._compute_draw_rect()
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.drawPixmap(self._draw_rect, self._pixmap)
        if self._status_overlay:
            painter.setPen(Qt.GlobalColor.lightGray)
            painter.drawText(
                self.rect(), Qt.AlignmentFlag.AlignCenter, self._status_overlay
            )
        painter.end()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self._input_enabled:
            return
        now = time.monotonic()
        if now - self._last_move_ts < 0.025:
            return
        self._last_move_ts = now
        coords = self._to_normalized(event.position().x(), event.position().y())
        if coords is not None:
            self._conn.send_mouse_move(*coords)

    def _qt_button_name(self, btn: Qt.MouseButton) -> Optional[str]:
        if btn == Qt.MouseButton.LeftButton:
            return "left"
        if btn == Qt.MouseButton.RightButton:
            return "right"
        if btn == Qt.MouseButton.MiddleButton:
            return "middle"
        return None

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.setFocus()
        if not self._input_enabled:
            return
        bname = self._qt_button_name(event.button())
        coords = self._to_normalized(event.position().x(), event.position().y())
        if bname and coords is not None:
            self._conn.send_mouse_button(coords[0], coords[1], bname, True)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if not self._input_enabled:
            return
        bname = self._qt_button_name(event.button())
        coords = self._to_normalized(event.position().x(), event.position().y())
        if bname and coords is not None:
            self._conn.send_mouse_button(coords[0], coords[1], bname, False)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self._input_enabled:
            return
        coords = self._to_normalized(event.position().x(), event.position().y())
        if coords is None:
            return
        delta = event.angleDelta()
        dx = int(delta.x() / 120) if delta.x() else 0
        dy = int(delta.y() / 120) if delta.y() else 0
        if dx or dy:
            self._conn.send_scroll(coords[0], coords[1], dx, dy)

    def _extract_key(self, event: QKeyEvent) -> Tuple[str, str]:
        qt_key = Qt.Key(event.key())
        mapped = _QT_KEY_MAP.get(qt_key, "")
        text = event.text() or ""
        if mapped:
            return mapped, ""
        # When Ctrl/Alt is held, Qt sets control ASCII in event.text(); resolve base letter
        if (
            event.modifiers()
            & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
        ) or (text and ord(text[0]) < 32):
            seq_str = QKeySequence(event.key()).toString().lower()
            if len(seq_str) == 1:
                return seq_str, ""
        if len(text) == 1 and ord(text) >= 32:
            return "", text
        seq_str = QKeySequence(event.key()).toString().lower()
        return seq_str, ""

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self._input_enabled:
            return
        key_name, text = self._extract_key(event)
        if key_name in ("ctrl", "alt", "shift", "meta"):
            self._held_modifiers.add(key_name)
        if key_name or text:
            self._conn.send_key(key_name, text, True)
        event.accept()

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if not self._input_enabled:
            return
        key_name, text = self._extract_key(event)
        if key_name in self._held_modifiers:
            self._held_modifiers.discard(key_name)
        if key_name or text:
            self._conn.send_key(key_name, text, False)
        event.accept()

    def release_modifiers(self) -> None:
        for mod in list(self._held_modifiers):
            self._conn.send_key(mod, "", False)
        self._held_modifiers.clear()

    def focusOutEvent(self, event: QFocusEvent) -> None:
        self.release_modifiers()
        super().focusOutEvent(event)


class SessionWindow(QMainWindow):
    """Window 2: Dedicated remote desktop session window with collapsible Tools bar."""

    session_closed = pyqtSignal(object)

    def __init__(
        self, conn: ClientConnection, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._conn = conn
        self._drawer_expanded = False
        self._frame_count = 0
        self._last_fps_ts = time.monotonic()
        self._current_fps = 0
        self._last_res = f"{conn.remote_screen_w}×{conn.remote_screen_h}"

        self._explorer_win: Optional[ExplorerWindow] = None
        self._terminal_win: Optional[TerminalWindow] = None
        self._taskmgr_win: Optional[TaskManagerWindow] = None

        self.setWindowTitle(f"Сеанс — {conn.remote_hostname} ({conn.host})")
        self.resize(1160, 740)
        self.setMinimumSize(780, 520)
        apply_dark_titlebar(self)

        central = QWidget()
        central.setObjectName("WindowRoot")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # --- Compact Top Bar ---
        header = QFrame()
        header.setObjectName("ToolBarHeader")
        hdr_lay = QHBoxLayout(header)
        hdr_lay.setContentsMargins(14, 8, 14, 8)
        hdr_lay.setSpacing(10)

        self._tools_toggle_btn = QPushButton("Инструменты ▸")
        self._tools_toggle_btn.setObjectName("AccentOutlineBtn")
        self._tools_toggle_btn.clicked.connect(self._toggle_tools_drawer)
        hdr_lay.addWidget(self._tools_toggle_btn)

        self._session_info_lbl = QLabel(
            f"{conn.remote_hostname} ({conn.host}) • {self._last_res}"
        )
        self._session_info_lbl.setObjectName("SectionLabel")
        hdr_lay.addWidget(self._session_info_lbl)
        hdr_lay.addStretch(1)

        self._input_toggle_btn = QPushButton("Управление: Вкл")
        self._input_toggle_btn.setCheckable(True)
        self._input_toggle_btn.setChecked(True)
        self._input_toggle_btn.toggled.connect(self._on_input_toggled)
        hdr_lay.addWidget(self._input_toggle_btn)

        disconnect_btn = QPushButton("Отключиться")
        disconnect_btn.setObjectName("DangerBtn")
        disconnect_btn.clicked.connect(self.close)
        hdr_lay.addWidget(disconnect_btn)
        root.addWidget(header)

        # --- Collapsible Tools Drawer ---
        self._drawer = QFrame()
        self._drawer.setObjectName("ToolDrawer")
        self._drawer.setMaximumHeight(0)
        drawer_lay = QHBoxLayout(self._drawer)
        drawer_lay.setContentsMargins(14, 8, 14, 8)
        drawer_lay.setSpacing(10)

        explorer_btn = QPushButton("Проводник")
        explorer_btn.setObjectName("AccentOutlineBtn")
        explorer_btn.clicked.connect(self._open_explorer)
        drawer_lay.addWidget(explorer_btn)

        terminal_btn = QPushButton("Терминал")
        terminal_btn.setObjectName("AccentOutlineBtn")
        terminal_btn.clicked.connect(self._open_terminal)
        drawer_lay.addWidget(terminal_btn)

        taskmgr_btn = QPushButton("Диспетчер задач")
        taskmgr_btn.setObjectName("AccentOutlineBtn")
        taskmgr_btn.clicked.connect(self._open_taskmgr)
        drawer_lay.addWidget(taskmgr_btn)

        drawer_lay.addStretch(1)
        root.addWidget(self._drawer)

        self._drawer_anim = QPropertyAnimation(self._drawer, b"maximumHeight", self)
        self._drawer_anim.setDuration(190)
        self._drawer_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        # --- Remote Display Canvas ---
        self._screen = RemoteScreenWidget(conn)
        root.addWidget(self._screen, 1)

        # Wire signals
        self._conn.screen_frame_received.connect(self._on_frame)
        self._conn.screen_error_received.connect(self._on_screen_error)
        self._conn.disconnected.connect(self._on_remote_disconnected)

        self._fps_timer = QTimer(self)
        self._fps_timer.setInterval(1000)
        self._fps_timer.timeout.connect(self._update_metrics)
        self._fps_timer.start()

    def _toggle_tools_drawer(self) -> None:
        self._drawer_expanded = not self._drawer_expanded
        self._drawer_anim.stop()
        if self._drawer_expanded:
            self._tools_toggle_btn.setText("Инструменты ▾")
            self._drawer_anim.setStartValue(self._drawer.maximumHeight())
            self._drawer_anim.setEndValue(52)
        else:
            self._tools_toggle_btn.setText("Инструменты ▸")
            self._drawer_anim.setStartValue(self._drawer.maximumHeight())
            self._drawer_anim.setEndValue(0)
        self._drawer_anim.start()

    def _on_input_toggled(self, checked: bool) -> None:
        self._screen.set_input_enabled(checked)
        self._input_toggle_btn.setText(
            "Управление: Вкл" if checked else "Управление: Пауза"
        )

    def _on_frame(self, jpeg_bytes: bytes, w: int, h: int, _seq: int) -> None:
        self._frame_count += 1
        if w > 0 and h > 0:
            self._last_res = f"{w}×{h}"
        self._screen.update_frame(jpeg_bytes)

    def _on_screen_error(self, err: str) -> None:
        self._screen.set_status_overlay(f"Трансляция экрана недоступна: {err}")

    def _update_metrics(self) -> None:
        now = time.monotonic()
        dt = max(0.1, now - self._last_fps_ts)
        self._current_fps = int(round(self._frame_count / dt))
        self._frame_count = 0
        self._last_fps_ts = now
        self._session_info_lbl.setText(
            f"{self._conn.remote_hostname} ({self._conn.host}) • {self._last_res} • {self._current_fps} кадр/с"
        )

    def _open_explorer(self) -> None:
        if self._explorer_win is None:
            self._explorer_win = ExplorerWindow(self._conn)
        self._explorer_win.show()
        self._explorer_win.raise_()
        self._explorer_win.activateWindow()

    def _open_terminal(self) -> None:
        if self._terminal_win is None:
            self._terminal_win = TerminalWindow(self._conn)
        self._terminal_win.show()
        self._terminal_win.raise_()
        self._terminal_win.activateWindow()

    def _open_taskmgr(self) -> None:
        if self._taskmgr_win is None:
            self._taskmgr_win = TaskManagerWindow(self._conn)
        self._taskmgr_win.show()
        self._taskmgr_win.raise_()
        self._taskmgr_win.activateWindow()

    def _on_remote_disconnected(self, reason: str) -> None:
        QMessageBox.warning(self, "Сеанс завершён", reason)
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._fps_timer.stop()
        for tool in (self._explorer_win, self._terminal_win, self._taskmgr_win):
            if tool is not None:
                try:
                    tool.close()
                except Exception:
                    pass
        self._conn.close()
        self.session_closed.emit(self)
        super().closeEvent(event)
