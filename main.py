from __future__ import annotations

import argparse
import sys
from typing import List

from PyQt6.QtWidgets import QApplication, QSystemTrayIcon

from remote_suite import APP_NAME
from remote_suite.client_conn import ClientConnection
from remote_suite.config import ConfigManager
from remote_suite.host_agent import HostAgent
from remote_suite.tray import AppTrayManager
from remote_suite.ui_main import MainWindow
from remote_suite.ui_session import SessionWindow
from remote_suite.ui_styles import APP_QSS, create_app_icon


def _enable_platform_tweaks() -> None:
    if sys.platform.startswith("win"):
        from remote_suite.sys_windows import enable_dpi_awareness

        enable_dpi_awareness()


def main() -> int:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument(
        "--minimized",
        "--tray",
        action="store_true",
        dest="start_minimized",
        help="Start silently in the system tray",
    )
    args, qt_args = parser.parse_known_args()

    _enable_platform_tweaks()

    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(APP_QSS)

    icon = create_app_icon()
    app.setWindowIcon(icon)

    config_mgr = ConfigManager()
    host_agent = HostAgent(config_mgr)
    try:
        host_agent.start()
    except OSError as exc:
        host_agent.last_error = f"Не удалось открыть порт {config_mgr.config.host_port}: {exc}"

    main_win = MainWindow(config_mgr, host_agent)
    active_sessions: List[SessionWindow] = []

    def show_main() -> None:
        main_win.refresh_state()
        main_win.showNormal()
        main_win.raise_()
        main_win.activateWindow()

    def open_settings() -> None:
        show_main()
        main_win.open_settings()

    def open_session(conn: ClientConnection) -> None:
        session_win = SessionWindow(conn)
        active_sessions.append(session_win)
        session_win.session_closed.connect(
            lambda win: active_sessions.remove(win) if win in active_sessions else None
        )
        session_win.show()
        session_win.raise_()
        session_win.activateWindow()

    main_win.open_session_requested.connect(open_session)

    def shutdown_app() -> None:
        for sw in list(active_sessions):
            try:
                sw.close()
            except Exception:
                pass
        active_sessions.clear()
        main_win.prepare_for_exit()
        main_win.close()
        host_agent.stop()
        tray_mgr.hide()
        app.quit()

    tray_mgr = AppTrayManager(
        app=app,
        icon=icon,
        on_show_main=show_main,
        on_open_settings=open_settings,
        on_exit=shutdown_app,
        port=host_agent.port,
    )

    main_win.minimized_to_tray.connect(tray_mgr.notify_minimized_to_tray)
    main_win.set_on_settings_updated(lambda: tray_mgr.update_port(host_agent.port))

    if args.start_minimized and QSystemTrayIcon.isSystemTrayAvailable():
        pass
    else:
        main_win.show()

    exit_code = app.exec()
    host_agent.stop()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
