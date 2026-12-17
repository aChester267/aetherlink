from __future__ import annotations

from typing import Callable, Optional

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from remote_suite import APP_NAME
from remote_suite.client_conn import ClientConnection, parse_target_address
from remote_suite.config import ConfigManager, SavedHost
from remote_suite.host_agent import HostAgent
from remote_suite.ui_settings import SettingsDialog
from remote_suite.ui_styles import apply_dark_titlebar


class _ConnectWorker(QThread):
    connected = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, host: str, port: int, password: str) -> None:
        super().__init__()
        self._host = host
        self._port = port
        self._password = password

    def run(self) -> None:
        conn = ClientConnection(self._host, self._port, self._password)
        try:
            conn.connect_and_auth(timeout=8.0)
            self.connected.emit(conn)
        except Exception as exc:
            conn.close()
            self.failed.emit(str(exc))


class SavedHostCard(QFrame):
    connect_clicked = pyqtSignal(object)
    delete_clicked = pyqtSignal(str)

    def __init__(self, host: SavedHost, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.host = host
        self.setObjectName("SavedHostCard")

        row = QHBoxLayout(self)
        row.setContentsMargins(14, 10, 12, 10)
        row.setSpacing(10)

        info_col = QVBoxLayout()
        info_col.setSpacing(2)
        title = QLabel(host.name or host.ip)
        title.setStyleSheet("font-weight: 600; font-size: 13px; color: #F1F5F9;")
        info_col.addWidget(title)

        addr_text = host.ip if host.port == 47832 else f"{host.ip}:{host.port}"
        sub = QLabel(addr_text)
        sub.setObjectName("MutedLabel")
        sub.setStyleSheet(
            "font-family: 'Cascadia Mono', 'Ubuntu Mono', monospace; font-size: 12px; color: #94A3B8;"
        )
        info_col.addWidget(sub)
        row.addLayout(info_col, 1)

        conn_btn = QPushButton("Подключиться")
        conn_btn.setObjectName("AccentOutlineBtn")
        conn_btn.clicked.connect(lambda: self.connect_clicked.emit(self.host))
        row.addWidget(conn_btn)

        del_btn = QPushButton("Удалить")
        del_btn.setObjectName("DangerBtn")
        del_btn.clicked.connect(lambda: self.delete_clicked.emit(self.host.id))
        row.addWidget(del_btn)


class MainWindow(QMainWindow):
    """Window 1: Primary remote desktop control & host registration window."""

    open_session_requested = pyqtSignal(object)
    minimized_to_tray = pyqtSignal()

    def __init__(
        self,
        config_mgr: ConfigManager,
        host_agent: HostAgent,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._config_mgr = config_mgr
        self._host_agent = host_agent
        self._worker: Optional[_ConnectWorker] = None
        self._force_quit = False
        self._on_settings_updated_cb: Optional[Callable[[], None]] = None

        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(880, 560)
        self.resize(940, 610)
        apply_dark_titlebar(self)

        central = QWidget()
        central.setObjectName("WindowRoot")
        self.setCentralWidget(central)

        outer = QVBoxLayout(central)
        outer.setContentsMargins(20, 18, 20, 20)
        outer.setSpacing(16)

        # --- Top Bar ---
        top_bar = QFrame()
        top_bar.setObjectName("TopBar")
        top_lay = QHBoxLayout(top_bar)
        top_lay.setContentsMargins(18, 12, 14, 12)

        app_title = QLabel(APP_NAME)
        app_title.setObjectName("AppTitle")
        top_lay.addWidget(app_title)
        top_lay.addStretch(1)

        settings_btn = QPushButton("Настройки")
        settings_btn.setObjectName("AccentOutlineBtn")
        settings_btn.clicked.connect(self.open_settings)
        top_lay.addWidget(settings_btn)
        outer.addWidget(top_bar)

        # --- Two-Column Body ---
        columns = QHBoxLayout()
        columns.setSpacing(16)

        # Left Column: This PC / My Address
        left_card = QFrame()
        left_card.setObjectName("GlassCard")
        left_card.setMinimumWidth(330)
        left_lay = QVBoxLayout(left_card)
        left_lay.setContentsMargins(20, 20, 20, 20)
        left_lay.setSpacing(14)

        left_header = QLabel("Этот компьютер")
        left_header.setObjectName("CardTitle")
        left_lay.addWidget(left_header)

        addr_box = QFrame()
        addr_box.setObjectName("SubPanel")
        addr_box_lay = QVBoxLayout(addr_box)
        addr_box_lay.setContentsMargins(16, 16, 16, 16)
        addr_box_lay.setSpacing(10)

        addr_caption = QLabel("Адрес для подключения")
        addr_caption.setObjectName("SectionLabel")
        addr_box_lay.addWidget(addr_caption)

        self._my_addr_label = QLabel("Не зарегистрировано")
        self._my_addr_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        addr_box_lay.addWidget(self._my_addr_label)

        self._addr_actions_row = QHBoxLayout()
        self._addr_actions_row.setSpacing(8)
        self._copy_addr_btn = QPushButton("Копировать")
        self._copy_addr_btn.setObjectName("AccentOutlineBtn")
        self._copy_addr_btn.clicked.connect(self._on_copy_my_address)
        self._addr_actions_row.addWidget(self._copy_addr_btn)

        self._register_btn = QPushButton("Открыть настройки")
        self._register_btn.setObjectName("PrimaryBtn")
        self._register_btn.clicked.connect(self.open_settings)
        self._addr_actions_row.addWidget(self._register_btn)
        self._addr_actions_row.addStretch(1)
        addr_box_lay.addLayout(self._addr_actions_row)

        left_lay.addWidget(addr_box)

        # Ready status indicator
        status_box = QFrame()
        status_box.setObjectName("SubPanel")
        status_lay = QHBoxLayout(status_box)
        status_lay.setContentsMargins(14, 12, 14, 12)
        status_lay.setSpacing(10)

        self._status_dot = QLabel("●")
        status_lay.addWidget(self._status_dot)

        self._host_status_label = QLabel("")
        self._host_status_label.setWordWrap(True)
        status_lay.addWidget(self._host_status_label, 1)
        left_lay.addWidget(status_box)

        hint_lbl = QLabel(
            "Закрытие окна сворачивает программу в трей. Приём входящих подключений остаётся активным."
        )
        hint_lbl.setWordWrap(True)
        hint_lbl.setObjectName("MutedLabel")
        left_lay.addWidget(hint_lbl)
        left_lay.addStretch(1)

        columns.addWidget(left_card, 4)

        # Right Column: Connect + Saved Computers
        right_card = QFrame()
        right_card.setObjectName("GlassCard")
        right_lay = QVBoxLayout(right_card)
        right_lay.setContentsMargins(20, 20, 20, 20)
        right_lay.setSpacing(12)

        right_header = QLabel("Подключение к удалённому ПК")
        right_header.setObjectName("CardTitle")
        right_lay.addWidget(right_header)

        form_row = QHBoxLayout()
        form_row.setSpacing(10)

        self._target_ip_edit = QLineEdit()
        self._target_ip_edit.setPlaceholderText("IP-адрес удалённого компьютера")
        self._target_ip_edit.returnPressed.connect(self._on_connect_clicked)
        form_row.addWidget(self._target_ip_edit, 3)

        self._target_name_edit = QLineEdit()
        self._target_name_edit.setPlaceholderText("Имя (для сохранения)")
        form_row.addWidget(self._target_name_edit, 2)
        right_lay.addLayout(form_row)

        pwd_row = QHBoxLayout()
        pwd_row.setSpacing(10)
        self._session_pwd_edit = QLineEdit()
        self._session_pwd_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._session_pwd_edit.setPlaceholderText("Пароль сессии")
        self._session_pwd_edit.setText(self._config_mgr.config.host_password)
        self._session_pwd_edit.returnPressed.connect(self._on_connect_clicked)
        pwd_row.addWidget(self._session_pwd_edit, 1)

        self._save_host_btn = QPushButton("Сохранить")
        self._save_host_btn.clicked.connect(self._on_save_host_clicked)
        pwd_row.addWidget(self._save_host_btn)

        self._connect_btn = QPushButton("Подключиться")
        self._connect_btn.setObjectName("PrimaryBtn")
        self._connect_btn.clicked.connect(self._on_connect_clicked)
        pwd_row.addWidget(self._connect_btn)
        right_lay.addLayout(pwd_row)

        self._connect_error = QLabel("")
        self._connect_error.setObjectName("ErrorBanner")
        self._connect_error.setWordWrap(True)
        self._connect_error.hide()
        right_lay.addWidget(self._connect_error)

        saved_title = QLabel("Сохранённые компьютеры")
        saved_title.setObjectName("SectionLabel")
        right_lay.addWidget(saved_title)

        self._saved_scroll = QScrollArea()
        self._saved_scroll.setWidgetResizable(True)
        self._saved_container = QWidget()
        self._saved_layout = QVBoxLayout(self._saved_container)
        self._saved_layout.setContentsMargins(0, 0, 4, 0)
        self._saved_layout.setSpacing(8)
        self._saved_scroll.setWidget(self._saved_container)
        right_lay.addWidget(self._saved_scroll, 1)

        columns.addWidget(right_card, 6)
        outer.addLayout(columns, 1)

        self.refresh_state()

    def set_on_settings_updated(self, cb: Callable[[], None]) -> None:
        self._on_settings_updated_cb = cb

    def prepare_for_exit(self) -> None:
        self._force_quit = True

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._force_quit:
            event.accept()
            return
        event.ignore()
        self.hide()
        self.minimized_to_tray.emit()

    def open_settings(self) -> None:
        dlg = SettingsDialog(self._config_mgr, parent=self)
        dlg.settings_saved.connect(self._handle_settings_saved)
        dlg.exec()

    def _handle_settings_saved(self) -> None:
        self.refresh_state()
        if not self._session_pwd_edit.text().strip():
            self._session_pwd_edit.setText(self._config_mgr.config.host_password)
        if self._on_settings_updated_cb is not None:
            self._on_settings_updated_cb()

    def refresh_state(self) -> None:
        cfg = self._config_mgr.config
        if cfg.local_ip:
            self._my_addr_label.setText(cfg.local_ip)
            self._my_addr_label.setObjectName("AddressValue")
            self._copy_addr_btn.show()
            self._register_btn.hide()
        else:
            self._my_addr_label.setText("Не зарегистрировано")
            self._my_addr_label.setObjectName("UnregisteredValue")
            self._copy_addr_btn.hide()
            self._register_btn.show()
        self._my_addr_label.style().unpolish(self._my_addr_label)
        self._my_addr_label.style().polish(self._my_addr_label)

        if self._host_agent.running:
            if cfg.local_ip:
                self._status_dot.setStyleSheet("color: #34D399; font-size: 14px;")
                self._host_status_label.setText(
                    f"Готов к приёму подключений • порт {self._host_agent.port}"
                )
            else:
                self._status_dot.setStyleSheet("color: #FBBF24; font-size: 14px;")
                self._host_status_label.setText(
                    f"Служба активна на порту {self._host_agent.port}. Укажите IP в настройках."
                )
        else:
            self._status_dot.setStyleSheet("color: #F87171; font-size: 14px;")
            err = self._host_agent.last_error or "Служба не запущена"
            self._host_status_label.setText(err)

        self._rebuild_saved_hosts()

    def _rebuild_saved_hosts(self) -> None:
        while self._saved_layout.count():
            item = self._saved_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        hosts = self._config_mgr.config.saved_hosts
        if not hosts:
            empty = QLabel("Список сохранённых компьютеров пуст.")
            empty.setObjectName("MutedLabel")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setContentsMargins(0, 28, 0, 28)
            self._saved_layout.addWidget(empty)
        else:
            for host in hosts:
                card = SavedHostCard(host)
                card.connect_clicked.connect(self._on_connect_saved)
                card.delete_clicked.connect(self._on_delete_saved)
                self._saved_layout.addWidget(card)
        self._saved_layout.addStretch(1)

    def _on_copy_my_address(self) -> None:
        ip = self._config_mgr.config.local_ip
        if not ip:
            return
        QApplication.clipboard().setText(ip)
        self._copy_addr_btn.setText("Скопировано")
        QTimer.singleShot(1600, lambda: self._copy_addr_btn.setText("Копировать"))

    def _on_save_host_clicked(self) -> None:
        self._connect_error.hide()
        try:
            host, port = parse_target_address(
                self._target_ip_edit.text(), self._config_mgr.config.host_port
            )
        except ValueError as exc:
            self._connect_error.setText(str(exc))
            self._connect_error.show()
            return
        alias = self._target_name_edit.text().strip()
        self._config_mgr.add_or_update_host(host, alias, port)
        self._target_name_edit.clear()
        self._rebuild_saved_hosts()

    def _on_connect_saved(self, host: SavedHost) -> None:
        addr = host.ip if host.port == self._config_mgr.config.host_port else f"{host.ip}:{host.port}"
        self._target_ip_edit.setText(addr)
        self._start_connect(host.ip, host.port)

    def _on_delete_saved(self, host_id: str) -> None:
        self._config_mgr.delete_host(host_id)
        self._rebuild_saved_hosts()

    def _on_connect_clicked(self) -> None:
        try:
            host, port = parse_target_address(
                self._target_ip_edit.text(), self._config_mgr.config.host_port
            )
        except ValueError as exc:
            self._connect_error.setText(str(exc))
            self._connect_error.show()
            return
        self._start_connect(host, port)

    def _start_connect(self, host: str, port: int) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        password = self._session_pwd_edit.text().strip() or self._config_mgr.config.host_password
        self._connect_error.hide()
        self._connect_btn.setEnabled(False)
        self._connect_btn.setText("Подключение...")

        self._worker = _ConnectWorker(host, port, password)
        self._worker.connected.connect(self._on_connected)
        self._worker.failed.connect(self._on_connect_failed)
        self._worker.start()

    def _on_connected(self, conn: ClientConnection) -> None:
        self._connect_btn.setEnabled(True)
        self._connect_btn.setText("Подключиться")
        alias = self._target_name_edit.text().strip()
        if alias:
            self._config_mgr.add_or_update_host(conn.host, alias, conn.port)
            self._target_name_edit.clear()
            self._rebuild_saved_hosts()
        self.open_session_requested.emit(conn)

    def _on_connect_failed(self, error_msg: str) -> None:
        self._connect_btn.setEnabled(True)
        self._connect_btn.setText("Подключиться")
        self._connect_error.setText(f"Не удалось подключиться: {error_msg}")
        self._connect_error.show()
