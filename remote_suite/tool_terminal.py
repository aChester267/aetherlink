from __future__ import annotations

import re
import uuid
from typing import List, Optional

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QCloseEvent, QKeyEvent, QTextCursor
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from remote_suite.client_conn import ClientConnection
from remote_suite.ui_styles import apply_dark_titlebar

_ANSI_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~]|\][^\x07]*\x07)")


def _strip_ansi(text: str) -> str:
    cleaned = _ANSI_RE.sub("", text)
    return cleaned.replace("\r\n", "\n").replace("\r", "\n")


class _CommandLineEdit(QLineEdit):
    """Line edit supporting Up/Down command history."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._history: List[str] = []
        self._hist_idx = 0

    def push_history(self, cmd: str) -> None:
        if cmd and (not self._history or self._history[-1] != cmd):
            self._history.append(cmd)
        self._hist_idx = len(self._history)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Up and self._history:
            self._hist_idx = max(0, self._hist_idx - 1)
            self.setText(self._history[self._hist_idx])
            return
        if event.key() == Qt.Key.Key_Down and self._history:
            self._hist_idx = min(len(self._history), self._hist_idx + 1)
            if self._hist_idx == len(self._history):
                self.clear()
            else:
                self.setText(self._history[self._hist_idx])
            return
        super().keyPressEvent(event)


class _TermOpenWorker(QThread):
    opened = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, conn: ClientConnection, session_id: str) -> None:
        super().__init__()
        self._conn = conn
        self._sid = session_id

    def run(self) -> None:
        try:
            self._conn.term_open(self._sid)
            self.opened.emit()
        except Exception as exc:
            self.failed.emit(str(exc))


class TerminalWindow(QWidget):
    """Dedicated interactive Remote Terminal window."""

    def __init__(
        self, conn: ClientConnection, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self._conn = conn
        self._session_id = uuid.uuid4().hex[:10]
        self._open_worker: Optional[_TermOpenWorker] = None

        self.setWindowTitle(f"Терминал — {conn.remote_hostname} ({conn.host})")
        self.resize(840, 540)
        self.setObjectName("WindowRoot")
        apply_dark_titlebar(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        # Toolbar
        top_card = QFrame()
        top_card.setObjectName("GlassCard")
        top_lay = QHBoxLayout(top_card)
        top_lay.setContentsMargins(14, 10, 14, 10)
        top_lay.setSpacing(8)

        self._status_lbl = QLabel("Подключение к оболочке...")
        self._status_lbl.setObjectName("SectionLabel")
        top_lay.addWidget(self._status_lbl, 1)

        ctrl_c_btn = QPushButton("Ctrl+C (Прервать)")
        ctrl_c_btn.setObjectName("DangerBtn")
        ctrl_c_btn.clicked.connect(self._on_interrupt)
        top_lay.addWidget(ctrl_c_btn)

        clear_btn = QPushButton("Очистить")
        clear_btn.clicked.connect(self._on_clear)
        top_lay.addWidget(clear_btn)

        restart_btn = QPushButton("Перезапустить")
        restart_btn.setObjectName("AccentOutlineBtn")
        restart_btn.clicked.connect(self._on_restart_shell)
        top_lay.addWidget(restart_btn)
        root.addWidget(top_card)

        # Output View
        self._output = QPlainTextEdit()
        self._output.setReadOnly(True)
        self._output.setMaximumBlockCount(4000)
        self._output.setStyleSheet(
            "QPlainTextEdit {"
            "  font-family: 'Cascadia Mono', 'JetBrains Mono', 'Ubuntu Mono', monospace;"
            "  font-size: 13px;"
            "  background-color: rgba(5, 9, 17, 0.92);"
            "  color: #E2E8F0;"
            "  border: 1px solid rgba(148, 163, 184, 0.16);"
            "  border-radius: 12px;"
            "  padding: 12px;"
            "}"
        )
        root.addWidget(self._output, 1)

        # Command Input
        input_row = QHBoxLayout()
        input_row.setSpacing(8)
        self._cmd_input = _CommandLineEdit()
        self._cmd_input.setPlaceholderText("Введите команду и нажмите Enter...")
        self._cmd_input.setStyleSheet(
            "font-family: 'Cascadia Mono', 'JetBrains Mono', 'Ubuntu Mono', monospace;"
        )
        self._cmd_input.returnPressed.connect(self._on_send_command)
        input_row.addWidget(self._cmd_input, 1)

        send_btn = QPushButton("Выполнить")
        send_btn.setObjectName("PrimaryBtn")
        send_btn.clicked.connect(self._on_send_command)
        input_row.addWidget(send_btn)
        root.addLayout(input_row)

        self._conn.terminal_output_received.connect(self._on_term_output)
        self._conn.terminal_exited.connect(self._on_term_exit)
        self._start_shell()

    def _start_shell(self) -> None:
        self._status_lbl.setText("Запуск удалённой оболочки...")
        self._open_worker = _TermOpenWorker(self._conn, self._session_id)
        self._open_worker.opened.connect(
            lambda: self._status_lbl.setText("Оболочка активна")
        )
        self._open_worker.failed.connect(self._on_open_failed)
        self._open_worker.start()

    def _on_open_failed(self, err: str) -> None:
        self._status_lbl.setText(f"Ошибка запуска: {err}")
        self._append_text(f"\n[Ошибка: {err}]\n")

    def _append_text(self, text: str) -> None:
        cursor = self._output.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)
        self._output.setTextCursor(cursor)
        self._output.ensureCursorVisible()

    def _on_term_output(self, sid: str, data: str) -> None:
        if sid != self._session_id:
            return
        self._append_text(_strip_ansi(data))

    def _on_term_exit(self, sid: str, code: int) -> None:
        if sid != self._session_id:
            return
        self._status_lbl.setText(f"Оболочка завершена (код {code})")
        self._append_text(f"\n[Процесс оболочки завершён с кодом {code}]\n")

    def _on_send_command(self) -> None:
        cmd = self._cmd_input.text()
        self._cmd_input.push_history(cmd)
        self._cmd_input.clear()
        try:
            self._conn.term_input(self._session_id, cmd + "\n")
        except Exception as exc:
            self._append_text(f"\n[Ошибка отправки: {exc}]\n")

    def _on_interrupt(self) -> None:
        try:
            self._conn.term_interrupt(self._session_id)
        except Exception:
            pass

    def _on_clear(self) -> None:
        self._output.clear()

    def _on_restart_shell(self) -> None:
        self._conn.term_close(self._session_id)
        self._session_id = uuid.uuid4().hex[:10]
        self._output.clear()
        self._start_shell()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._conn.term_close(self._session_id)
        super().closeEvent(event)
