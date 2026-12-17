from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import threading
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List, Optional

from remote_suite import APP_NAME, DEFAULT_PORT


def get_config_dir() -> Path:
    """Return platform-appropriate persistent config directory."""
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_NAME
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base_path = Path(xdg) if xdg else (Path.home() / ".config")
    return base_path / APP_NAME.lower()


@dataclass
class SavedHost:
    id: str
    name: str
    ip: str
    port: int = DEFAULT_PORT

    @classmethod
    def from_dict(cls, data: dict) -> "SavedHost":
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:12]),
            name=str(data.get("name") or data.get("ip") or ""),
            ip=str(data.get("ip") or "").strip(),
            port=int(data.get("port") or DEFAULT_PORT),
        )


@dataclass
class AppConfig:
    local_ip: str = ""
    host_port: int = DEFAULT_PORT
    host_password: str = "admin"
    autostart: bool = False
    start_in_tray: bool = True
    saved_hosts: List[SavedHost] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "local_ip": self.local_ip,
            "host_port": self.host_port,
            "host_password": self.host_password,
            "autostart": self.autostart,
            "start_in_tray": self.start_in_tray,
            "saved_hosts": [asdict(h) for h in self.saved_hosts],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "AppConfig":
        hosts_raw = data.get("saved_hosts") or []
        hosts: List[SavedHost] = []
        for item in hosts_raw:
            if isinstance(item, dict) and item.get("ip"):
                hosts.append(SavedHost.from_dict(item))
        password = data.get("host_password")
        if password is None or str(password) == "":
            password = "admin"
        port = DEFAULT_PORT
        try:
            parsed_port = int(data.get("host_port", DEFAULT_PORT))
            if 1 <= parsed_port <= 65535:
                port = parsed_port
        except (TypeError, ValueError):
            port = DEFAULT_PORT
        return cls(
            local_ip=str(data.get("local_ip") or "").strip(),
            host_port=port,
            host_password=str(password),
            autostart=bool(data.get("autostart", False)),
            start_in_tray=bool(data.get("start_in_tray", True)),
            saved_hosts=hosts,
        )


class ConfigManager:
    """Thread-safe JSON config manager with atomic disk writes."""

    def __init__(self, config_path: Optional[Path] = None) -> None:
        self._lock = threading.RLock()
        self.config_path = config_path or (get_config_dir() / "config.json")
        self._config = self._load()

    @property
    def config(self) -> AppConfig:
        with self._lock:
            return self._config

    def _load(self) -> AppConfig:
        with self._lock:
            if not self.config_path.exists():
                cfg = AppConfig()
                self._write_atomic(cfg)
                return cfg
            try:
                raw = self.config_path.read_text(encoding="utf-8")
                data = json.loads(raw)
                if isinstance(data, dict):
                    return AppConfig.from_dict(data)
            except (OSError, json.JSONDecodeError):
                pass
            cfg = AppConfig()
            self._write_atomic(cfg)
            return cfg

    def _write_atomic(self, cfg: AppConfig) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".config_", suffix=".tmp", dir=str(self.config_path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, self.config_path)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass

    def save(self) -> None:
        with self._lock:
            self._write_atomic(self._config)

    def update_settings(
        self,
        *,
        local_ip: Optional[str] = None,
        host_password: Optional[str] = None,
        autostart: Optional[bool] = None,
        start_in_tray: Optional[bool] = None,
        host_port: Optional[int] = None,
    ) -> AppConfig:
        with self._lock:
            if local_ip is not None:
                self._config.local_ip = local_ip.strip()
            if host_password is not None and host_password.strip():
                self._config.host_password = host_password.strip()
            if autostart is not None:
                self._config.autostart = bool(autostart)
            if start_in_tray is not None:
                self._config.start_in_tray = bool(start_in_tray)
            if host_port is not None and 1 <= int(host_port) <= 65535:
                self._config.host_port = int(host_port)
            self._write_atomic(self._config)
            return self._config

    def add_or_update_host(
        self, ip: str, name: str = "", port: int = DEFAULT_PORT
    ) -> SavedHost:
        clean_ip = ip.strip()
        clean_name = name.strip() or clean_ip
        with self._lock:
            for existing in self._config.saved_hosts:
                if existing.ip == clean_ip and existing.port == port:
                    if name.strip():
                        existing.name = clean_name
                    self._write_atomic(self._config)
                    return existing
            host = SavedHost(
                id=uuid.uuid4().hex[:12],
                name=clean_name,
                ip=clean_ip,
                port=port,
            )
            self._config.saved_hosts.insert(0, host)
            self._write_atomic(self._config)
            return host

    def delete_host(self, host_id: str) -> bool:
        with self._lock:
            before = len(self._config.saved_hosts)
            self._config.saved_hosts = [
                h for h in self._config.saved_hosts if h.id != host_id
            ]
            changed = len(self._config.saved_hosts) != before
            if changed:
                self._write_atomic(self._config)
            return changed


def detect_local_ipv4_candidates() -> List[str]:
    """Detect local non-loopback IPv4 addresses to assist initial configuration."""
    found: List[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.2)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                found.append(ip)
    except OSError:
        pass
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in found:
                found.append(ip)
    except OSError:
        pass
    return found
