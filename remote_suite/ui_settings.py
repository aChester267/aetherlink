from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from remote_suite.autostart import is_autostart_enabled, set_autostart
from remote_suite.config import ConfigManager, detect_local_ipv4_candidates
from remote_suite.ui_styles import apply_dark_titlebar


SETUP_GUIDE_TEXT = (
    "Как настроить подключение между двумя компьютерами:\n\n"
    "1. Определите IP-адрес компьютера в вашей виртуальной или локальной сети:\n"
    "   • На Windows: откройте PowerShell или командную строку и выполните «ipconfig».\n"
    "     Найдите адрес IPv4 нужного сетевого адаптера (локальная или виртуальная сеть).\n"
    "   • На Ubuntu: откройте терминал и выполните «ip -4 addr» или «hostname -I».\n"
    "     Скопируйте адрес IPv4 активного интерфейса.\n\n"
    "2. Откройте TCP-порт 47832 в брандмауэре на принимающем компьютере:\n"
    "   • На Windows: разрешите входящие подключения для приложения при первом запуске\n"
    "     или в PowerShell от имени администратора:\n"
    "     New-NetFirewallRule -DisplayName \"AetherLink\" -Direction Inbound -Protocol TCP -LocalPort 47832 -Action Allow\n"
    "   • На Ubuntu (если включён ufw):\n"
    "     sudo ufw allow 47832/tcp\n\n"
    "3. Зарегистрируйте адрес:\n"
    "   • Укажите полученный IP-адрес в поле «Мой IP-адрес» выше и нажмите «Сохранить».\n"
    "   • На главном экране статус изменится с «Не зарегистрировано» на активный адрес.\n\n"
    "4. Подключение:\n"
    "   • На втором компьютере введите этот IP-адрес в поле подключения и пароль доступа\n"
    "     (по умолчанию используется пароль «admin», его можно изменить здесь в настройках)."
)


class SettingsDialog(QDialog):
    """Settings modal for local IP, access password, autostart, and setup guide."""

    settings_saved = pyqtSignal()

    def __init__(
        self, config_mgr: ConfigManager, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._config_mgr = config_mgr
        self.setWindowTitle("Настройки")
        self.setMinimumSize(620, 650)
        self.resize(650, 700)
        self.setModal(True)
        apply_dark_titlebar(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(14)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(2, 2, 6, 2)
        layout.setSpacing(14)

        # --- Section 1: My Address ---
        addr_card = QFrame()
        addr_card.setObjectName("GlassCard")
        addr_lay = QVBoxLayout(addr_card)
        addr_lay.setContentsMargins(16, 14, 16, 16)
        addr_lay.setSpacing(10)

        addr_title = QLabel("Мой адрес")
        addr_title.setObjectName("CardTitle")
        addr_lay.addWidget(addr_title)

        addr_hint = QLabel(
            "Укажите IP-адрес этого компьютера, чтобы он отображался на главном экране для быстрого копирования."
        )
        addr_hint.setWordWrap(True)
        addr_hint.setObjectName("MutedLabel")
        addr_lay.addWidget(addr_hint)

        ip_row = QHBoxLayout()
        ip_row.setSpacing(8)
        self._ip_edit = QLineEdit()
        self._ip_edit.setPlaceholderText("Например: 192.168.1.25 или 100.64.0.10")
        ip_row.addWidget(self._ip_edit, 1)

        detect_btn = QPushButton("Определить IP")
        detect_btn.setObjectName("AccentOutlineBtn")
        detect_btn.clicked.connect(self._on_detect_ip)
        ip_row.addWidget(detect_btn)
        addr_lay.addLayout(ip_row)

        self._detect_hint = QLabel("")
        self._detect_hint.setObjectName("MutedLabel")
        self._detect_hint.setWordWrap(True)
        self._detect_hint.hide()
        addr_lay.addWidget(self._detect_hint)
        layout.addWidget(addr_card)

        # --- Section 2: Access Password ---
        pwd_card = QFrame()
        pwd_card.setObjectName("GlassCard")
        pwd_lay = QVBoxLayout(pwd_card)
        pwd_lay.setContentsMargins(16, 14, 16, 16)
        pwd_lay.setSpacing(10)

        pwd_title = QLabel("Пароль доступа к этому компьютеру")
        pwd_title.setObjectName("CardTitle")
        pwd_lay.addWidget(pwd_title)

        pwd_desc = QLabel(
            "Используется для авторизации входящих подключений к этому устройству. По умолчанию: admin."
        )
        pwd_desc.setWordWrap(True)
        pwd_desc.setObjectName("MutedLabel")
        pwd_lay.addWidget(pwd_desc)

        pwd_row = QHBoxLayout()
        pwd_row.setSpacing(8)
        self._pwd_edit = QLineEdit()
        self._pwd_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._pwd_edit.setPlaceholderText("Введите пароль (по умолчанию admin)")
        pwd_row.addWidget(self._pwd_edit, 1)

        self._toggle_pwd_btn = QPushButton("Показать")
        self._toggle_pwd_btn.setCheckable(True)
        self._toggle_pwd_btn.toggled.connect(self._on_toggle_password)
        pwd_row.addWidget(self._toggle_pwd_btn)

        self._copy_pwd_btn = QPushButton("Копировать")
        self._copy_pwd_btn.clicked.connect(self._on_copy_password)
        pwd_row.addWidget(self._copy_pwd_btn)
        pwd_lay.addLayout(pwd_row)
        layout.addWidget(pwd_card)

        # --- Section 3: Autostart ---
        auto_card = QFrame()
        auto_card.setObjectName("GlassCard")
        auto_lay = QVBoxLayout(auto_card)
        auto_lay.setContentsMargins(16, 14, 16, 16)
        auto_lay.setSpacing(10)

        auto_title = QLabel("Автозапуск и фоновый режим")
        auto_title.setObjectName("CardTitle")
        auto_lay.addWidget(auto_title)

        self._autostart_chk = QCheckBox("Запускать автоматически при входе в систему")
        auto_lay.addWidget(self._autostart_chk)

        self._tray_start_chk = QCheckBox(
            "Сворачивать в системный трей при автозапуске"
        )
        auto_lay.addWidget(self._tray_start_chk)
        layout.addWidget(auto_card)

        # --- Section 4: Setup Guide ---
        guide_card = QFrame()
        guide_card.setObjectName("GlassCard")
        guide_lay = QVBoxLayout(guide_card)
        guide_lay.setContentsMargins(16, 14, 16, 16)
        guide_lay.setSpacing(8)

        guide_title = QLabel("Инструкция по настройке сети (Windows и Ubuntu)")
        guide_title.setObjectName("CardTitle")
        guide_lay.addWidget(guide_title)

        guide_body = QLabel(SETUP_GUIDE_TEXT)
        guide_body.setWordWrap(True)
        guide_body.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        guide_body.setStyleSheet(
            "color: #CBD5E1; line-height: 1.45; font-size: 12px;"
        )
        guide_lay.addWidget(guide_body)
        layout.addWidget(guide_card)

        layout.addStretch(1)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        self._status_label = QLabel("")
        self._status_label.setObjectName("ErrorBanner")
        self._status_label.hide()
        root.addWidget(self._status_label)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Отмена")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton("Сохранить")
        save_btn.setObjectName("PrimaryBtn")
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(save_btn)
        root.addLayout(btn_row)

        self._load_values()

    def _load_values(self) -> None:
        cfg = self._config_mgr.config
        self._ip_edit.setText(cfg.local_ip)
        self._pwd_edit.setText(cfg.host_password)
        self._autostart_chk.setChecked(cfg.autostart or is_autostart_enabled())
        self._tray_start_chk.setChecked(cfg.start_in_tray)

    def _on_detect_ip(self) -> None:
        candidates = detect_local_ipv4_candidates()
        if not candidates:
            self._detect_hint.setText(
                "Не удалось автоматически определить сетевой IPv4-адрес."
            )
            self._detect_hint.show()
            return
        self._ip_edit.setText(candidates[0])
        if len(candidates) > 1:
            self._detect_hint.setText(
                "Найдены адреса: " + ", ".join(candidates)
            )
            self._detect_hint.show()
        else:
            self._detect_hint.hide()

    def _on_toggle_password(self, checked: bool) -> None:
        self._pwd_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        )
        self._toggle_pwd_btn.setText("Скрыть" if checked else "Показать")

    def _on_copy_password(self) -> None:
        QApplication.clipboard().setText(self._pwd_edit.text())
        self._copy_pwd_btn.setText("Скопировано")

    def _on_save(self) -> None:
        password = self._pwd_edit.text().strip()
        if not password:
            self._status_label.setText("Пароль доступа не может быть пустым.")
            self._status_label.show()
            return

        autostart_enabled = self._autostart_chk.isChecked()
        minimized = self._tray_start_chk.isChecked()
        ok, msg = set_autostart(autostart_enabled, minimized=minimized)
        if not ok:
            self._status_label.setText(msg)
            self._status_label.show()
            return

        self._config_mgr.update_settings(
            local_ip=self._ip_edit.text().strip(),
            host_password=password,
            autostart=autostart_enabled,
            start_in_tray=minimized,
        )
        self.settings_saved.emit()
        self.accept()
