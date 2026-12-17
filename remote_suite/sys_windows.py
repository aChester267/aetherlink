from __future__ import annotations

import ctypes
import io
import os
import shutil
import string
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import psutil
from PIL import Image


def enable_dpi_awareness() -> None:
    """Ensure accurate screen coordinates on high-DPI Windows displays."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class ScreenCapturer:
    """Thread-bound Windows screen capturer using mss + Pillow."""

    def __init__(self) -> None:
        self._sct = None
        self._monitor: Dict[str, int] = {"left": 0, "top": 0, "width": 1920, "height": 1080}

    def _ensure_init(self) -> None:
        if self._sct is None:
            import mss

            self._sct = mss.mss()
            monitors = self._sct.monitors
            self._monitor = dict(monitors[1] if len(monitors) > 1 else monitors[0])

    def get_geometry(self) -> Dict[str, int]:
        self._ensure_init()
        return dict(self._monitor)

    def capture_jpeg(self, quality: int = 68, max_width: int = 1920) -> Tuple[bytes, int, int]:
        self._ensure_init()
        assert self._sct is not None
        monitors = self._sct.monitors
        self._monitor = dict(monitors[1] if len(monitors) > 1 else monitors[0])
        shot = self._sct.grab(self._monitor)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        orig_w, orig_h = img.size
        if max_width > 0 and orig_w > max_width:
            ratio = max_width / float(orig_w)
            new_size = (max_width, max(1, int(orig_h * ratio)))
            img = img.resize(new_size, Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=max(25, min(95, quality)), optimize=False)
        return buf.getvalue(), orig_w, orig_h

    def close(self) -> None:
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:
                pass
            self._sct = None


class InputController:
    """Windows mouse and keyboard injection via pynput with ctypes fallback."""

    def __init__(self) -> None:
        self._mouse = None
        self._kb = None
        self._special_map: Dict[str, Any] = {}
        self._init_controllers()

    def _init_controllers(self) -> None:
        try:
            from pynput.keyboard import Controller as KbController, Key
            from pynput.mouse import Button, Controller as MouseController

            self._mouse = MouseController()
            self._kb = KbController()
            self._button_map = {
                "left": Button.left,
                "right": Button.right,
                "middle": Button.middle,
            }
            self._special_map = {
                "enter": Key.enter,
                "return": Key.enter,
                "backspace": Key.backspace,
                "tab": Key.tab,
                "escape": Key.esc,
                "esc": Key.esc,
                "space": Key.space,
                "delete": Key.delete,
                "insert": Key.insert,
                "home": Key.home,
                "end": Key.end,
                "page_up": Key.page_up,
                "page_down": Key.page_down,
                "up": Key.up,
                "down": Key.down,
                "left": Key.left,
                "right": Key.right,
                "ctrl": Key.ctrl,
                "alt": Key.alt,
                "shift": Key.shift,
                "meta": Key.cmd,
                "caps_lock": Key.caps_lock,
                "print_screen": Key.print_screen,
                "pause": Key.pause,
                "f1": Key.f1,
                "f2": Key.f2,
                "f3": Key.f3,
                "f4": Key.f4,
                "f5": Key.f5,
                "f6": Key.f6,
                "f7": Key.f7,
                "f8": Key.f8,
                "f9": Key.f9,
                "f10": Key.f10,
                "f11": Key.f11,
                "f12": Key.f12,
            }
        except Exception:
            self._mouse = None
            self._kb = None
            self._button_map = {}

    @staticmethod
    def _to_abs(norm_x: float, norm_y: float, geom: Dict[str, int]) -> Tuple[int, int]:
        nx = max(0.0, min(1.0, float(norm_x)))
        ny = max(0.0, min(1.0, float(norm_y)))
        x = int(geom["left"] + nx * max(1, geom["width"] - 1))
        y = int(geom["top"] + ny * max(1, geom["height"] - 1))
        return x, y

    def move(self, norm_x: float, norm_y: float, geom: Dict[str, int]) -> None:
        x, y = self._to_abs(norm_x, norm_y, geom)
        if self._mouse is not None:
            try:
                self._mouse.position = (x, y)
                return
            except Exception:
                pass
        try:
            ctypes.windll.user32.SetCursorPos(x, y)
        except Exception:
            pass

    def mouse_button(
        self, norm_x: float, norm_y: float, button: str, pressed: bool, geom: Dict[str, int]
    ) -> None:
        self.move(norm_x, norm_y, geom)
        if self._mouse is None:
            return
        btn = self._button_map.get(button)
        if btn is None:
            return
        try:
            if pressed:
                self._mouse.press(btn)
            else:
                self._mouse.release(btn)
        except Exception:
            pass

    def scroll(
        self, norm_x: float, norm_y: float, dx: int, dy: int, geom: Dict[str, int]
    ) -> None:
        self.move(norm_x, norm_y, geom)
        if self._mouse is None:
            return
        try:
            step_x = 1 if dx > 0 else (-1 if dx < 0 else 0)
            step_y = 1 if dy > 0 else (-1 if dy < 0 else 0)
            self._mouse.scroll(step_x, step_y)
        except Exception:
            pass

    def key_event(self, key_name: str, text: str, pressed: bool) -> None:
        if self._kb is None:
            return
        name = (key_name or "").lower()
        target = self._special_map.get(name)
        if target is None and len(name) == 1:
            target = name
        elif target is None and text and len(text) == 1 and ord(text) >= 32:
            target = text
        if target is None:
            return
        try:
            if pressed:
                self._kb.press(target)
            else:
                self._kb.release(target)
        except Exception:
            if pressed and text and len(text) == 1 and ord(text) >= 32:
                try:
                    self._kb.type(text)
                except Exception:
                    pass

    def send_hotkey(self, keys: List[str]) -> None:
        if self._kb is None or not keys:
            return
        resolved = [self._special_map.get(k.lower(), k.lower()) for k in keys]
        try:
            for k in resolved:
                self._kb.press(k)
            for k in reversed(resolved):
                self._kb.release(k)
        except Exception:
            pass


def list_roots() -> List[Dict[str, Any]]:
    roots: List[Dict[str, Any]] = []
    home = str(Path.home())
    roots.append({"name": "Домашняя папка", "path": home, "is_dir": True})
    try:
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for idx, letter in enumerate(string.ascii_uppercase):
            if bitmask & (1 << idx):
                drive = f"{letter}:\\"
                roots.append({"name": f"Диск ({letter}:)", "path": drive, "is_dir": True})
    except Exception:
        for letter in string.ascii_uppercase:
            drive = f"{letter}:\\"
            if os.path.exists(drive):
                roots.append({"name": f"Диск ({letter}:)", "path": drive, "is_dir": True})
    return roots


def list_directory(path: str) -> Dict[str, Any]:
    target = os.path.abspath(path or str(Path.home()))
    entries: List[Dict[str, Any]] = []
    with os.scandir(target) as it:
        for entry in it:
            try:
                stat = entry.stat(follow_symlinks=False)
                is_dir = entry.is_dir(follow_symlinks=False)
                entries.append(
                    {
                        "name": entry.name,
                        "path": entry.path,
                        "is_dir": is_dir,
                        "size": 0 if is_dir else int(stat.st_size),
                        "mtime": datetime.fromtimestamp(stat.st_mtime).strftime(
                            "%Y-%m-%d %H:%M"
                        ),
                    }
                )
            except OSError:
                continue
    entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
    parent = os.path.dirname(target.rstrip("\\/"))
    if len(parent) == 2 and parent.endswith(":"):
        parent += "\\"
    if parent == target:
        parent = ""
    return {"path": target, "parent": parent, "entries": entries}


def make_directory(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def rename_path(old_path: str, new_name: str) -> str:
    clean_name = os.path.basename(new_name.strip())
    if not clean_name:
        raise ValueError("Пустое имя файла или папки")
    parent = os.path.dirname(os.path.abspath(old_path))
    new_path = os.path.join(parent, clean_name)
    os.rename(old_path, new_path)
    return new_path


def delete_path(path: str) -> None:
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.unlink(path)


def list_processes() -> Dict[str, Any]:
    cpu = psutil.cpu_percent(interval=None)
    vm = psutil.virtual_memory()
    procs: List[Dict[str, Any]] = []
    for proc in psutil.process_iter(
        ["pid", "name", "cpu_percent", "memory_info", "status", "username"]
    ):
        try:
            info = proc.info
            mem_info = info.get("memory_info")
            mem_mb = round((mem_info.rss / (1024 * 1024)) if mem_info else 0.0, 1)
            procs.append(
                {
                    "pid": int(info["pid"]),
                    "name": str(info.get("name") or ""),
                    "cpu": round(float(info.get("cpu_percent") or 0.0), 1),
                    "memory_mb": mem_mb,
                    "status": str(info.get("status") or ""),
                    "user": str(info.get("username") or ""),
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    procs.sort(key=lambda p: (p["cpu"], p["memory_mb"]), reverse=True)
    return {
        "cpu_percent": round(float(cpu), 1),
        "mem_percent": round(float(vm.percent), 1),
        "mem_used_gb": round(vm.used / (1024**3), 2),
        "mem_total_gb": round(vm.total / (1024**3), 2),
        "processes": procs[:450],
    }


def kill_process(pid: int) -> None:
    proc = psutil.Process(int(pid))
    proc.terminate()
    try:
        proc.wait(timeout=2.0)
    except psutil.TimeoutExpired:
        proc.kill()


class TerminalSession:
    """Interactive Windows shell (cmd.exe) subprocess session."""

    def __init__(
        self,
        on_output: Callable[[str], None],
        on_exit: Callable[[int], None],
        shell: Optional[str] = None,
    ) -> None:
        self._on_output = on_output
        self._on_exit = on_exit
        self._closed = False
        self._write_lock = threading.Lock()
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        cmd = shell or os.environ.get("COMSPEC", "cmd.exe")
        self._proc = subprocess.Popen(
            [cmd, "/Q"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=str(Path.home()),
            creationflags=creation_flags,
            bufsize=0,
        )
        # Switch codepage to UTF-8 silently so Cyrillic and paths render cleanly
        if "cmd" in cmd.lower():
            self.write("chcp 65001 >nul\r\n")
        self._reader_thread = threading.Thread(target=self._read_loop, daemon=True)
        self._reader_thread.start()

    def _read_loop(self) -> None:
        assert self._proc.stdout is not None
        try:
            while not self._closed:
                chunk = self._proc.stdout.read(4096)
                if not chunk:
                    break
                text = chunk.decode("utf-8", errors="replace")
                self._on_output(text)
        except OSError:
            pass
        finally:
            code = self._proc.poll()
            if code is None:
                try:
                    code = self._proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    code = -1
            if not self._closed:
                self._on_exit(int(code))

    def write(self, data: str) -> None:
        if self._closed or self._proc.stdin is None:
            return
        normalized = data.replace("\r\n", "\n").replace("\n", "\r\n")
        with self._write_lock:
            try:
                self._proc.stdin.write(normalized.encode("utf-8", errors="replace"))
                self._proc.stdin.flush()
            except OSError:
                pass

    def interrupt(self) -> None:
        if self._closed:
            return
        try:
            for child in psutil.Process(self._proc.pid).children(recursive=True):
                try:
                    child.terminate()
                except psutil.Error:
                    pass
        except psutil.Error:
            pass

    def resize(self, cols: int, rows: int) -> None:
        _ = (cols, rows)

    def close(self) -> None:
        self._closed = True
        try:
            if self._proc.poll() is None:
                try:
                    parent = psutil.Process(self._proc.pid)
                    for child in parent.children(recursive=True):
                        child.kill()
                    parent.kill()
                except psutil.Error:
                    self._proc.kill()
        except Exception:
            pass
        for stream in (self._proc.stdin, self._proc.stdout):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        time.sleep(0.01)
