from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from remote_suite.client_conn import ClientConnection
from remote_suite.ui_styles import apply_dark_titlebar


class _NumericItem(QTableWidgetItem):
    """Table item sorting numerically rather than lexicographically."""

    def __init__(self, text: str, sort_value: float) -> None:
        super().__init__(text)
        self._sort_value = sort_value

    def __lt__(self, other: QTableWidgetItem) -> bool:
        if isinstance(other, _NumericItem):
            return self._sort_value < other._sort_value
        return super().__lt__(other)


class _TaskWorker(QThread):
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, fn: Callable[[], Any]) -> None:
        super().__init__()
        self._fn = fn

    def run(self) -> None:
        try:
            self.done.emit(self._fn())
        except Exception as exc:
            self.failed.emit(str(exc))


class TaskManagerWindow(QWidget):
    """Dedicated Remote Task Manager window."""

    def __init__(
        self, conn: ClientConnection, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self._conn = conn
        self._all_procs: List[Dict[str, Any]] = []
        self._workers: List[_TaskWorker] = []

        self.setWindowTitle(
            f"Диспетчер задач — {conn.remote_hostname} ({conn.host})"
        )
        self.resize(840, 580)
        self.setObjectName("WindowRoot")
        apply_dark_titlebar(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        # Header & Summary Card
        top_card = QFrame()
        top_card.setObjectName("GlassCard")
        top_lay = QHBoxLayout(top_card)
        top_lay.setContentsMargins(14, 10, 14, 10)
        top_lay.setSpacing(10)

        self._summary_lbl = QLabel("Загрузка списка процессов...")
        self._summary_lbl.setObjectName("SectionLabel")
        top_lay.addWidget(self._summary_lbl, 1)

        self._auto_chk = QCheckBox("Автообновление (3 с)")
        self._auto_chk.toggled.connect(self._on_auto_toggled)
        top_lay.addWidget(self._auto_chk)

        refresh_btn = QPushButton("Обновить")
        refresh_btn.setObjectName("AccentOutlineBtn")
        refresh_btn.clicked.connect(self.refresh_processes)
        top_lay.addWidget(refresh_btn)

        self._kill_btn = QPushButton("Завершить процесс")
        self._kill_btn.setObjectName("DangerBtn")
        self._kill_btn.clicked.connect(self._on_kill_clicked)
        top_lay.addWidget(self._kill_btn)
        root.addWidget(top_card)

        # Search Filter
        self._search_edit = QLineEdit()
        self._search_edit.setPlaceholderText("Поиск по имени процесса или PID...")
        self._search_edit.textChanged.connect(self._apply_filter)
        root.addWidget(self._search_edit)

        # Process Table
        self._table = QTableWidget(0, 5)
        self._table.setHorizontalHeaderLabels(
            ["PID", "Имя процесса", "CPU %", "Память (МБ)", "Статус"]
        )
        self._table.setAlternatingRowColors(True)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSortingEnabled(True)
        self._table.verticalHeader().setVisible(False)
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self._table, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(3000)
        self._timer.timeout.connect(self.refresh_processes)

        self.refresh_processes()

    def _run_task(
        self, fn: Callable[[], Any], on_ok: Callable[[Any], None]
    ) -> None:
        worker = _TaskWorker(fn)
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)

        worker.done.connect(lambda res: (_cleanup(), on_ok(res)))
        worker.failed.connect(
            lambda err: (_cleanup(), self._summary_lbl.setText(f"Ошибка: {err}"))
        )
        worker.start()

    def _on_auto_toggled(self, checked: bool) -> None:
        if checked:
            self._timer.start()
        else:
            self._timer.stop()

    def refresh_processes(self) -> None:
        self._run_task(self._conn.proc_list, self._on_procs_loaded)

    def _on_procs_loaded(self, data: Dict[str, Any]) -> None:
        self._all_procs = list(data.get("processes") or [])
        cpu = data.get("cpu_percent", 0.0)
        mem_pct = data.get("mem_percent", 0.0)
        mem_used = data.get("mem_used_gb", 0.0)
        mem_total = data.get("mem_total_gb", 0.0)
        self._summary_lbl.setText(
            f"Процессов: {len(self._all_procs)}  •  CPU: {cpu}%  •  RAM: {mem_used} / {mem_total} ГБ ({mem_pct}%)"
        )
        self._apply_filter()

    def _apply_filter(self) -> None:
        query = self._search_edit.text().strip().lower()
        filtered = [
            p
            for p in self._all_procs
            if not query
            or query in str(p.get("name", "")).lower()
            or query in str(p.get("pid", ""))
        ]

        selected_pid = self._selected_pid()
        was_sorting = self._table.isSortingEnabled()
        self._table.setSortingEnabled(False)
        self._table.setRowCount(len(filtered))

        for row_idx, proc in enumerate(filtered):
            pid = int(proc.get("pid") or 0)
            cpu = float(proc.get("cpu") or 0.0)
            mem = float(proc.get("memory_mb") or 0.0)

            pid_item = _NumericItem(str(pid), float(pid))
            pid_item.setData(Qt.ItemDataRole.UserRole, pid)
            name_item = QTableWidgetItem(str(proc.get("name") or ""))
            cpu_item = _NumericItem(f"{cpu:.1f}", cpu)
            cpu_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            mem_item = _NumericItem(f"{mem:.1f}", mem)
            mem_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            status_item = QTableWidgetItem(str(proc.get("status") or ""))

            self._table.setItem(row_idx, 0, pid_item)
            self._table.setItem(row_idx, 1, name_item)
            self._table.setItem(row_idx, 2, cpu_item)
            self._table.setItem(row_idx, 3, mem_item)
            self._table.setItem(row_idx, 4, status_item)

            if selected_pid is not None and pid == selected_pid:
                self._table.selectRow(row_idx)

        self._table.setSortingEnabled(was_sorting)

    def _selected_pid(self) -> Optional[int]:
        row = self._table.currentRow()
        if row < 0:
            return None
        item = self._table.item(row, 0)
        if item is None:
            return None
        val = item.data(Qt.ItemDataRole.UserRole)
        return int(val) if val is not None else None

    def _on_kill_clicked(self) -> None:
        row = self._table.currentRow()
        if row < 0:
            QMessageBox.information(
                self, "Диспетчер задач", "Выберите процесс в таблице."
            )
            return
        pid = self._selected_pid()
        name_item = self._table.item(row, 1)
        proc_name = name_item.text() if name_item else str(pid)
        if pid is None:
            return
        ans = QMessageBox.question(
            self,
            "Завершение процесса",
            f"Завершить процесс «{proc_name}» (PID {pid})?",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self._run_task(
            lambda: self._conn.proc_kill(pid),
            lambda _r: self.refresh_processes(),
        )
