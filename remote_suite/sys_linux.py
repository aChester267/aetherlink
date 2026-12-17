from __future__ import annotations

import io
import os
import shutil
import signal
import subprocess
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import psutil
from PIL import Image


def enable_dpi_awareness() -> None:
    """No-op on Linux; Qt handles display scaling natively."""
    return None


class ScreenCapturer:
    """Linux screen capturer using mss (X11) with Wayland CLI fallbacks."""

    def __init__(self) -> None:
        self._sct = None
        self._use_cli_fallback = False
        self._monitor: Dict[str, int] = {"left": 0, "top": 0, "width": 1920, "height": 1080}

    def _ensure_init(self) -> None:
        if self._sct is not None or self._use_cli_fallback:
            return
        try:
            import mss

            self._sct = mss.mss()
            monitors = self._sct.monitors
            self._monitor = dict(monitors[1] if len(monitors) > 1 else monitors[0])
        except Exception:
            self._sct = None
            self._use_cli_fallback = True

    def get_geometry(self) -> Dict[str, int]:
        self._ensure_init()
        return dict(self._monitor)

    def _capture_fallback_image(self) -> Image.Image:
        tmp_fd, tmp_path = tempfile.mkstemp(suffix=".png")
        os.close(tmp_fd)
        try:
            for cmd in (
                ["grim", tmp_path],
                ["gnome-screenshot", "-f", tmp_path],
                ["scrot", "-o", tmp_path],
                ["import", "-window", "root", tmp_path],
            ):
                if shutil.which(cmd[0]):
                    res = subprocess.run(
                        cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3.0
                    )
                    if res.returncode == 0 and os.path.getsize(tmp_path) > 0:
                        with Image.open(tmp_path) as im:
                            return im.convert("RGB")
            raise RuntimeError(
                "Захват экрана недоступен: требуется X11 или Wayland-утилита (grim/gnome-screenshot)."
            )
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def capture_jpeg(self, quality: int = 68, max_width: int = 1920) -> Tuple[bytes, int, int]:
        self._ensure_init()
        if self._sct is not None:
            try:
                monitors = self._sct.monitors
                self._monitor = dict(monitors[1] if len(monitors) > 1 else monitors[0])
                shot = self._sct.grab(self._monitor)
                img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            except Exception:
                self.close()
                self._use_cli_fallback = True
                img = self._capture_fallback_image()
        else:
            img = self._capture_fallback_image()

        orig_w, orig_h = img.size
        self._monitor["width"] = orig_w
        self._monitor["height"] = orig_h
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
    """Linux mouse and keyboard injection via pynput (X11) with xdotool fallback."""

    def __init__(self) -> None:
        self._mouse = None
        self._kb = None
        self._button_map: Dict[str, Any] = {}
        self._special_map: Dict[str, Any] = {}
        self._xdotool = shutil.which("xdotool")
        self._init_controllers()

    def _init_controllers(self) -> None:
        if not os.environ.get("DISPLAY"):
            return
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
        if self._xdotool:
            subprocess.Popen(
                [self._xdotool, "mousemove", str(x), str(y)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    def mouse_button(
        self, norm_x: float, norm_y: float, button: str, pressed: bool, geom: Dict[str, int]
    ) -> None:
        self.move(norm_x, norm_y, geom)
        if self._mouse is not None:
            btn = self._button_map.get(button)
            if btn is not None:
                try:
                    if pressed:
                        self._mouse.press(btn)
                    else:
                        self._mouse.release(btn)
                    return
                except Exception:
                    pass
        if self._xdotool:
            btn_num = {"left": "1", "middle": "2", "right": "3"}.get(button)
            if btn_num:
                action = "mousedown" if pressed else "mouseup"
                subprocess.Popen(
                    [self._xdotool, action, btn_num],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )

    def scroll(
        self, norm_x: float, norm_y: float, dx: int, dy: int, geom: Dict[str, int]
    ) -> None:
        self.move(norm_x, norm_y, geom)
        if self._mouse is not None:
            try:
                step_x = 1 if dx > 0 else (-1 if dx < 0 else 0)
                step_y = 1 if dy > 0 else (-1 if dy < 0 else 0)
                self._mouse.scroll(step_x, step_y)
                return
            except Exception:
                pass
        if self._xdotool and dy != 0:
            btn_num = "4" if dy > 0 else "5"
            subprocess.Popen(
                [self._xdotool, "click", btn_num],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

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
    home = str(Path.home())
    roots = [
        {"name": "Домашняя папка", "path": home, "is_dir": True},
        {"name": "Корень (/)", "path": "/", "is_dir": True},
    ]
    for mount in ("/mnt", "/media"):
        if os.path.isdir(mount):
            roots.append({"name": mount, "path": mount, "is_dir": True})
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
    parent = os.path.dirname(target.rstrip("/")) or "/"
    if target == "/":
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
    """Interactive Linux PTY shell (/bin/bash)."""

    def __init__(
        self,
        on_output: Callable[[str], None],
        on_exit: Callable[[int], None],
        shell: Optional[str] = None,
    ) -> None:
        import fcntl
        import pty
        import struct
        import termios

        self._on_output = on_output
        self._on_exit = on_exit
        self._closed = False
        self._write_lock = threading.Lock()
        self._master_fd, slave_fd = pty.openpty()

        # Configure initial terminal dimensions
        try:
            winsize = struct.pack("HHHH", 32, 120, 0, 0)
            fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, winsize)
        except OSError:
            pass

        env = os.environ.copy()
        env["TERM"] = "xterm-256color"
        env.setdefault("LANG", "C.UTF-8")
        shell_bin = shell or ("/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh")

        def _preexec() -> None:
            os.setsid()
            fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)

        self._proc = subprocess.Popen(
            [shell_bin, "-i"],
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            cwd=str(Path.home()),
            env=env,
            preexec_fn=_preexec,
            close_fds=True,
        )
        os.close(slave_fd)
        self._reader_thread = threading.Thread(target=self._read_loop, daemon=True)
        self._reader_thread.start()

    def _read_loop(self) -> None:
        try:
            while not self._closed:
                try:
                    data = os.read(self._master_fd, 4096)
                except OSError:
                    break
                if not data:
                    break
                self._on_output(data.decode("utf-8", errors="replace"))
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
        if self._closed:
            return
        with self._write_lock:
            try:
                os.write(self._master_fd, data.encode("utf-8", errors="replace"))
            except OSError:
                pass

    def interrupt(self) -> None:
        self.write("\x03")

    def resize(self, cols: int, rows: int) -> None:
        if self._closed:
            return
        try:
            import fcntl
            import struct
            import termios

            winsize = struct.pack("HHHH", max(8, rows), max(20, cols), 0, 0)
            fcntl.ioctl(self._master_fd, termios.TIOCSWINSZ, winsize)
        except OSError:
            pass

    def close(self) -> None:
        self._closed = True
        try:
            os.close(self._master_fd)
        except OSError:
            pass
        try:
            if self._proc.poll() is None:
                os.killpg(os.getpgid(self._proc.pid), signal.SIGKILL)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass
