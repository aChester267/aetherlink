from __future__ import annotations

from typing import Callable, Optional

from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from remote_suite import APP_NAME


class AppTrayManager:
    """Manages OS system tray icon, menu actions, and background lifecycle."""

    def __init__(
        self,
        app: QApplication,
        icon: QIcon,
        on_show_main: Callable[[], None],
        on_open_settings: Callable[[], None],
        on_exit: Callable[[], None],
        port: int,
    ) -> None:
        self._app = app
        self._on_show_main = on_show_main
        self._on_open_settings = on_open_settings
        self._on_exit = on_exit
        self._notified_hide = False

        self.tray_icon = QSystemTrayIcon(icon, app)
        self.tray_icon.setToolTip(f"{APP_NAME} • порт {port}")

        menu = QMenu()
        self._status_action = QAction(f"Служба активна • порт {port}", menu)
        self._status_action.setEnabled(False)
        menu.addAction(self._status_action)
        menu.addSeparator()

        show_action = QAction("Открыть окно управления", menu)
        show_action.triggered.connect(self._on_show_main)
        menu.addAction(show_action)

        settings_action = QAction("Настройки", menu)
        settings_action.triggered.connect(self._on_open_settings)
        menu.addAction(settings_action)

        menu.addSeparator()
        exit_action = QAction("Выход", menu)
        exit_action.triggered.connect(self._on_exit)
        menu.addAction(exit_action)

        self.tray_icon.setContextMenu(menu)
        self.tray_icon.activated.connect(self._handle_activated)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray_icon.show()

    def _handle_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._on_show_main()

    def update_port(self, port: int) -> None:
        self._status_action.setText(f"Служба активна • порт {port}")
        self.tray_icon.setToolTip(f"{APP_NAME} • порт {port}")

    def notify_minimized_to_tray(self) -> None:
        if self._notified_hide:
            return
        self._notified_hide = True
        if QSystemTrayIcon.isSystemTrayAvailable() and QSystemTrayIcon.supportsMessages():
            self.tray_icon.showMessage(
                APP_NAME,
                "Приложение свернуто в системный трей и продолжает принимать подключения.",
                QSystemTrayIcon.MessageIcon.Information,
                2500,
            )

    def hide(self) -> None:
        self.tray_icon.hide()
