from __future__ import annotations

import ntpath
import os
import posixpath
from typing import Any, Callable, Dict, List, Optional

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from remote_suite.client_conn import ClientConnection
from remote_suite.ui_styles import apply_dark_titlebar


def _format_size(size_bytes: int, is_dir: bool) -> str:
    if is_dir:
        return "—"
    if size_bytes < 1024:
        return f"{size_bytes} Б"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} КБ"
    if size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} МБ"
    return f"{size_bytes / (1024**3):.2f} ГБ"


def _remote_join(base: str, name: str) -> str:
    if "\\" in base or (len(base) >= 2 and base[1] == ":"):
        return ntpath.join(base, name)
    return posixpath.join(base, name)


class _ExplorerWorker(QThread):
    finished_ok = pyqtSignal(object)
    failed = pyqtSignal(str)
    progress = pyqtSignal(int, int)

    def __init__(self, fn: Callable[[Callable[[int, int], None]], Any]) -> None:
        super().__init__()
        self._fn = fn

    def run(self) -> None:
        try:
            res = self._fn(lambda done, total: self.progress.emit(done, total))
            self.finished_ok.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))


class ExplorerWindow(QWidget):
    """Dedicated Remote File Explorer window."""

    def __init__(
        self, conn: ClientConnection, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self._conn = conn
        self._current_path = ""
        self._parent_path = ""
        self._entries: List[Dict[str, Any]] = []
        self._workers: List[_ExplorerWorker] = []

        self.setWindowTitle(f"Проводник — {conn.remote_hostname} ({conn.host})")
        self.resize(860, 580)
        self.setObjectName("WindowRoot")
        apply_dark_titlebar(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        # Navigation Bar
        nav_card = QFrame()
        nav_card.setObjectName("GlassCard")
        nav_lay = QHBoxLayout(nav_card)
        nav_lay.setContentsMargins(12, 10, 12, 10)
        nav_lay.setSpacing(8)

        self._roots_combo = QComboBox()
        self._roots_combo.setMinimumWidth(160)
        self._roots_combo.setStyleSheet(
            "QComboBox { background-color: rgba(7, 12, 22, 0.82); border: 1px solid rgba(148, 163, 184, 0.22);"
            "border-radius: 9px; padding: 7px 10px; color: #E2E8F0; }"
        )
        self._roots_combo.activated.connect(self._on_root_selected)
        nav_lay.addWidget(self._roots_combo)

        self._up_btn = QPushButton("Вверх")
        self._up_btn.clicked.connect(self._on_up_clicked)
        nav_lay.addWidget(self._up_btn)

        self._path_edit = QLineEdit()
        self._path_edit.returnPressed.connect(
            lambda: self.navigate_to(self._path_edit.text().strip())
        )
        nav_lay.addWidget(self._path_edit, 1)

        go_btn = QPushButton("Перейти")
        go_btn.clicked.connect(
            lambda: self.navigate_to(self._path_edit.text().strip())
        )
        nav_lay.addWidget(go_btn)

        refresh_btn = QPushButton("Обновить")
        refresh_btn.clicked.connect(lambda: self.navigate_to(self._current_path))
        nav_lay.addWidget(refresh_btn)
        root.addWidget(nav_card)

        # File Actions Bar
        act_row = QHBoxLayout()
        act_row.setSpacing(8)

        upload_btn = QPushButton("Загрузить файл")
        upload_btn.setObjectName("AccentOutlineBtn")
        upload_btn.clicked.connect(self._on_upload)
        act_row.addWidget(upload_btn)

        download_btn = QPushButton("Скачать")
        download_btn.setObjectName("AccentOutlineBtn")
        download_btn.clicked.connect(self._on_download)
        act_row.addWidget(download_btn)

        mkdir_btn = QPushButton("Создать папку")
        mkdir_btn.clicked.connect(self._on_mkdir)
        act_row.addWidget(mkdir_btn)

        rename_btn = QPushButton("Переименовать")
        rename_btn.clicked.connect(self._on_rename)
        act_row.addWidget(rename_btn)

        delete_btn = QPushButton("Удалить")
        delete_btn.setObjectName("DangerBtn")
        delete_btn.clicked.connect(self._on_delete)
        act_row.addWidget(delete_btn)
        act_row.addStretch(1)
        root.addLayout(act_row)

        # File Table
        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels(["Имя", "Тип", "Размер", "Изменён"])
        self._table.setAlternatingRowColors(True)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._table.itemDoubleClicked.connect(self._on_item_double_clicked)
        root.addWidget(self._table, 1)

        # Progress & Status
        bottom_row = QHBoxLayout()
        self._status_lbl = QLabel("Готово")
        self._status_lbl.setObjectName("MutedLabel")
        bottom_row.addWidget(self._status_lbl, 1)

        self._progress = QProgressBar()
        self._progress.setFixedWidth(220)
        self._progress.hide()
        bottom_row.addWidget(self._progress)
        root.addLayout(bottom_row)

        self._load_roots_and_home()

    def _run_task(
        self,
        fn: Callable[[Callable[[int, int], None]], Any],
        on_ok: Callable[[Any], None],
        status_text: str = "",
        show_progress: bool = False,
    ) -> None:
        if status_text:
            self._status_lbl.setText(status_text)
        if show_progress:
            self._progress.setValue(0)
            self._progress.show()

        worker = _ExplorerWorker(fn)
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            if show_progress:
                self._progress.hide()

        def _on_ok(res: Any) -> None:
            _cleanup()
            on_ok(res)

        def _on_fail(err: str) -> None:
            _cleanup()
            self._status_lbl.setText(f"Ошибка: {err}")
            QMessageBox.warning(self, "Проводник", err)

        def _on_prog(done: int, total: int) -> None:
            if total > 0:
                self._progress.setValue(min(100, int(done * 100 / total)))

        worker.finished_ok.connect(_on_ok)
        worker.failed.connect(_on_fail)
        if show_progress:
            worker.progress.connect(_on_prog)
        worker.start()

    def _load_roots_and_home(self) -> None:
        def _task(_prog: Callable[[int, int], None]) -> Dict[str, Any]:
            roots = self._conn.fs_roots()
            listing = self._conn.fs_list("")
            return {"roots": roots, "listing": listing}

        def _ok(data: Dict[str, Any]) -> None:
            self._roots_combo.clear()
            for r in data["roots"]:
                self._roots_combo.addItem(r["name"], r["path"])
            self._apply_listing(data["listing"])

        self._run_task(_task, _ok, "Загрузка файловой системы...")

    def navigate_to(self, path: str) -> None:
        self._run_task(
            lambda _p: self._conn.fs_list(path),
            self._apply_listing,
            f"Открытие {path}...",
        )

    def _apply_listing(self, data: Dict[str, Any]) -> None:
        self._current_path = str(data.get("path") or "")
        self._parent_path = str(data.get("parent") or "")
        self._entries = list(data.get("entries") or [])
        self._path_edit.setText(self._current_path)
        self._up_btn.setEnabled(bool(self._parent_path))

        self._table.setRowCount(len(self._entries))
        for row_idx, entry in enumerate(self._entries):
            is_dir = bool(entry.get("is_dir"))
            prefix = "📁 " if is_dir else "📄 "
            name_item = QTableWidgetItem(prefix + str(entry.get("name") or ""))
            name_item.setData(Qt.ItemDataRole.UserRole, entry)
            type_item = QTableWidgetItem("Папка" if is_dir else "Файл")
            size_item = QTableWidgetItem(
                _format_size(int(entry.get("size") or 0), is_dir)
            )
            size_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            mtime_item = QTableWidgetItem(str(entry.get("mtime") or ""))

            self._table.setItem(row_idx, 0, name_item)
            self._table.setItem(row_idx, 1, type_item)
            self._table.setItem(row_idx, 2, size_item)
            self._table.setItem(row_idx, 3, mtime_item)

        self._status_lbl.setText(f"Элементов: {len(self._entries)}")

    def _selected_entry(self) -> Optional[Dict[str, Any]]:
        row = self._table.currentRow()
        if row < 0:
            return None
        item = self._table.item(row, 0)
        if item is None:
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    def _on_root_selected(self, idx: int) -> None:
        path = self._roots_combo.itemData(idx)
        if path:
            self.navigate_to(str(path))

    def _on_up_clicked(self) -> None:
        if self._parent_path:
            self.navigate_to(self._parent_path)

    def _on_item_double_clicked(self, item: QTableWidgetItem) -> None:
        entry = self._table.item(item.row(), 0).data(Qt.ItemDataRole.UserRole)
        if not entry:
            return
        if entry.get("is_dir"):
            self.navigate_to(str(entry["path"]))
        else:
            self._download_entry(entry)

    def _on_download(self) -> None:
        entry = self._selected_entry()
        if not entry or entry.get("is_dir"):
            QMessageBox.information(
                self, "Проводник", "Выберите файл для скачивания."
            )
            return
        self._download_entry(entry)

    def _download_entry(self, entry: Dict[str, Any]) -> None:
        local_path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить файл как", str(entry["name"])
        )
        if not local_path:
            return
        remote_path = str(entry["path"])
        self._run_task(
            lambda prog: self._conn.fs_download_file(remote_path, local_path, prog),
            lambda _r: self._status_lbl.setText(f"Скачано: {local_path}"),
            f"Скачивание {entry['name']}...",
            show_progress=True,
        )

    def _on_upload(self) -> None:
        if not self._current_path:
            return
        local_path, _ = QFileDialog.getOpenFileName(
            self, "Выберите файл для загрузки"
        )
        if not local_path:
            return
        filename = os.path.basename(local_path)
        target_dir = self._current_path

        def _ok(_res: Any) -> None:
            self._status_lbl.setText(f"Загружено: {filename}")
            self.navigate_to(target_dir)

        self._run_task(
            lambda prog: self._conn.fs_upload_file(
                local_path, target_dir, filename, prog
            ),
            _ok,
            f"Загрузка {filename}...",
            show_progress=True,
        )

    def _on_mkdir(self) -> None:
        if not self._current_path:
            return
        name, ok = QInputDialog.getText(
            self, "Создать папку", "Имя новой папки:"
        )
        if not ok or not name.strip():
            return
        new_path = _remote_join(self._current_path, name.strip())
        self._run_task(
            lambda _p: self._conn.fs_mkdir(new_path),
            lambda _r: self.navigate_to(self._current_path),
            "Создание папки...",
        )

    def _on_rename(self) -> None:
        entry = self._selected_entry()
        if not entry:
            return
        new_name, ok = QInputDialog.getText(
            self, "Переименовать", "Новое имя:", text=str(entry["name"])
        )
        if not ok or not new_name.strip():
            return
        old_path = str(entry["path"])
        self._run_task(
            lambda _p: self._conn.fs_rename(old_path, new_name.strip()),
            lambda _r: self.navigate_to(self._current_path),
            "Переименование...",
        )

    def _on_delete(self) -> None:
        entry = self._selected_entry()
        if not entry:
            return
        ans = QMessageBox.question(
            self,
            "Подтверждение удаления",
            f"Удалить «{entry['name']}» на удалённом компьютере?",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        target = str(entry["path"])
        self._run_task(
            lambda _p: self._conn.fs_delete(target),
            lambda _r: self.navigate_to(self._current_path),
            "Удаление...",
        )
