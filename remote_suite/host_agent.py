from __future__ import annotations

import os
import socket
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from remote_suite.config import ConfigManager
from remote_suite.protocol import (
    FILE_CHUNK_SIZE,
    FRAME_BINARY,
    FRAME_JSON,
    ProtocolError,
    encode_binary_frame,
    encode_json_frame,
    make_nonce,
    recv_frame,
    send_json_frame,
    verify_auth_digest,
)

if sys.platform.startswith("win"):
    from remote_suite import sys_windows as sys_backend
else:
    from remote_suite import sys_linux as sys_backend


class _UploadState:
    def __init__(self, target_path: str) -> None:
        self.target_path = target_path
        self.tmp_path = f"{target_path}.part_{uuid.uuid4().hex[:8]}"
        self.fh = open(self.tmp_path, "wb")

    def write(self, data: bytes) -> None:
        self.fh.write(data)

    def finish(self) -> None:
        self.fh.flush()
        self.fh.close()
        os.replace(self.tmp_path, self.target_path)

    def abort(self) -> None:
        try:
            self.fh.close()
        except OSError:
            pass
        if os.path.exists(self.tmp_path):
            try:
                os.unlink(self.tmp_path)
            except OSError:
                pass


class _ClientHandler:
    """Handles one authenticated remote controller connection."""

    def __init__(
        self, sock: socket.socket, addr: tuple, config_mgr: ConfigManager
    ) -> None:
        self._sock = sock
        self._addr = addr
        self._config_mgr = config_mgr
        self._send_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._screen_active = False
        self._screen_quality = 68
        self._screen_fps = 16
        self._input = sys_backend.InputController()
        self._screen_geom: Dict[str, int] = {
            "left": 0,
            "top": 0,
            "width": 1920,
            "height": 1080,
        }
        self._terminals: Dict[str, sys_backend.TerminalSession] = {}
        self._uploads: Dict[str, _UploadState] = {}

    def _send_json(self, payload: Dict[str, Any]) -> None:
        raw = encode_json_frame(payload)
        with self._send_lock:
            self._sock.sendall(raw)

    def _send_binary(self, header: Dict[str, Any], raw_bytes: bytes) -> None:
        raw = encode_binary_frame(header, raw_bytes)
        with self._send_lock:
            self._sock.sendall(raw)

    def run(self) -> None:
        try:
            self._sock.settimeout(12.0)
            self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            nonce = make_nonce()
            send_json_frame(
                self._sock,
                {
                    "type": "auth_challenge",
                    "nonce": nonce,
                    "hostname": socket.gethostname(),
                },
            )
            ftype, payload, _ = recv_frame(self._sock)
            if ftype != FRAME_JSON or payload.get("type") != "auth_response":
                return
            password = self._config_mgr.config.host_password
            if not verify_auth_digest(password, nonce, payload.get("digest", "")):
                send_json_frame(
                    self._sock,
                    {"type": "auth_result", "ok": False, "error": "Неверный пароль доступа"},
                )
                return

            capturer = sys_backend.ScreenCapturer()
            try:
                self._screen_geom = capturer.get_geometry()
            except Exception:
                pass
            finally:
                capturer.close()

            send_json_frame(
                self._sock,
                {
                    "type": "auth_result",
                    "ok": True,
                    "hostname": socket.gethostname(),
                    "screen_w": self._screen_geom.get("width", 1920),
                    "screen_h": self._screen_geom.get("height", 1080),
                },
            )
            self._sock.settimeout(None)
            self._screen_active = True
            screen_thread = threading.Thread(target=self._screen_loop, daemon=True)
            screen_thread.start()

            while not self._stop_event.is_set():
                ftype, msg, raw = recv_frame(self._sock)
                if ftype == FRAME_JSON:
                    self._handle_json(msg)
                elif ftype == FRAME_BINARY and raw is not None:
                    self._handle_binary(msg, raw)
        except (EOFError, OSError, ProtocolError):
            pass
        finally:
            self.close()

    def _screen_loop(self) -> None:
        capturer = sys_backend.ScreenCapturer()
        seq = 0
        last_error_sent = 0.0
        try:
            while not self._stop_event.is_set():
                if not self._screen_active:
                    time.sleep(0.08)
                    continue
                t0 = time.monotonic()
                try:
                    jpeg, w, h = capturer.capture_jpeg(quality=self._screen_quality)
                    self._screen_geom = capturer.get_geometry()
                    seq += 1
                    self._send_binary(
                        {
                            "kind": "screen_frame",
                            "w": w,
                            "h": h,
                            "seq": seq,
                        },
                        jpeg,
                    )
                except OSError:
                    break
                except Exception as exc:
                    now = time.monotonic()
                    if now - last_error_sent > 5.0:
                        last_error_sent = now
                        try:
                            self._send_json(
                                {"type": "screen_error", "error": str(exc)}
                            )
                        except OSError:
                            break
                    time.sleep(0.5)
                interval = 1.0 / max(2, self._screen_fps)
                elapsed = time.monotonic() - t0
                if elapsed < interval:
                    time.sleep(interval - elapsed)
        finally:
            capturer.close()

    def _handle_binary(self, header: Dict[str, Any], raw: bytes) -> None:
        if header.get("kind") != "upload_chunk":
            return
        transfer_id = str(header.get("transfer_id") or "")
        state = self._uploads.get(transfer_id)
        if state is None:
            return
        try:
            if raw:
                state.write(raw)
            if header.get("eof"):
                state.finish()
                self._uploads.pop(transfer_id, None)
                self._send_json(
                    {
                        "type": "rpc_response",
                        "req_id": header.get("req_id"),
                        "ok": True,
                        "path": state.target_path,
                    }
                )
        except OSError as exc:
            state.abort()
            self._uploads.pop(transfer_id, None)
            self._send_json(
                {
                    "type": "rpc_response",
                    "req_id": header.get("req_id"),
                    "ok": False,
                    "error": str(exc),
                }
            )

    def _reply(self, req_id: Any, ok: bool, **extra: Any) -> None:
        payload = {"type": "rpc_response", "req_id": req_id, "ok": ok}
        payload.update(extra)
        self._send_json(payload)

    def _handle_json(self, msg: Dict[str, Any]) -> None:
        mtype = msg.get("type")
        req_id = msg.get("req_id")

        if mtype == "ping":
            self._send_json({"type": "pong", "ts": msg.get("ts")})
            return

        if mtype == "screen_control":
            if "active" in msg:
                self._screen_active = bool(msg["active"])
            if "quality" in msg:
                self._screen_quality = max(25, min(95, int(msg["quality"])))
            if "fps" in msg:
                self._screen_fps = max(2, min(30, int(msg["fps"])))
            return

        if mtype == "input_move":
            self._input.move(msg.get("x", 0.0), msg.get("y", 0.0), self._screen_geom)
            return

        if mtype == "input_mouse":
            self._input.mouse_button(
                msg.get("x", 0.0),
                msg.get("y", 0.0),
                str(msg.get("button", "left")),
                bool(msg.get("pressed", True)),
                self._screen_geom,
            )
            return

        if mtype == "input_scroll":
            self._input.scroll(
                msg.get("x", 0.0),
                msg.get("y", 0.0),
                int(msg.get("dx", 0)),
                int(msg.get("dy", 0)),
                self._screen_geom,
            )
            return

        if mtype == "input_key":
            self._input.key_event(
                str(msg.get("key", "")),
                str(msg.get("text", "")),
                bool(msg.get("pressed", True)),
            )
            return

        if mtype == "input_hotkey":
            keys = msg.get("keys") or []
            if isinstance(keys, list):
                self._input.send_hotkey([str(k) for k in keys])
            return

        # --- File Explorer RPCs ---
        if mtype == "fs_roots":
            try:
                self._reply(req_id, True, roots=sys_backend.list_roots())
            except Exception as exc:
                self._reply(req_id, False, error=str(exc))
            return

        if mtype == "fs_list":
            try:
                data = sys_backend.list_directory(str(msg.get("path") or Path.home()))
                self._reply(req_id, True, **data)
            except Exception as exc:
                self._reply(req_id, False, error=str(exc))
            return

        if mtype == "fs_mkdir":
            try:
                sys_backend.make_directory(str(msg.get("path") or ""))
                self._reply(req_id, True)
            except Exception as exc:
                self._reply(req_id, False, error=str(exc))
            return

        if mtype == "fs_rename":
            try:
                new_path = sys_backend.rename_path(
                    str(msg.get("old_path") or ""), str(msg.get("new_name") or "")
                )
                self._reply(req_id, True, new_path=new_path)
            except Exception as exc:
                self._reply(req_id, False, error=str(exc))
            return

        if mtype == "fs_delete":
            try:
                sys_backend.delete_path(str(msg.get("path") or ""))
                self._reply(req_id, True)
            except Exception as exc:
                self._reply(req_id, False, error=str(exc))
            return

        if mtype == "fs_download":
            file_path = str(msg.get("path") or "")
            threading.Thread(
                target=self._stream_download,
                args=(req_id, str(msg.get("transfer_id") or ""), file_path),
                daemon=True,
            ).start()
            return

        if mtype == "fs_upload_start":
            transfer_id = str(msg.get("transfer_id") or "")
            directory = str(msg.get("directory") or str(Path.home()))
            filename = os.path.basename(str(msg.get("filename") or "upload.bin"))
            target_path = os.path.join(directory, filename)
            try:
                self._uploads[transfer_id] = _UploadState(target_path)
                self._reply(req_id, True, target_path=target_path)
            except OSError as exc:
                self._reply(req_id, False, error=str(exc))
            return

        # --- Process / Task Manager RPCs ---
        if mtype == "proc_list":
            try:
                data = sys_backend.list_processes()
                self._reply(req_id, True, **data)
            except Exception as exc:
                self._reply(req_id, False, error=str(exc))
            return

        if mtype == "proc_kill":
            try:
                sys_backend.kill_process(int(msg.get("pid")))
                self._reply(req_id, True)
            except Exception as exc:
                self._reply(req_id, False, error=str(exc))
            return

        # --- Interactive Terminal ---
        if mtype == "term_open":
            sid = str(msg.get("session_id") or uuid.uuid4().hex[:8])
            if sid in self._terminals:
                self._terminals[sid].close()

            def _on_out(text: str, session_id: str = sid) -> None:
                try:
                    self._send_json(
                        {"type": "term_output", "session_id": session_id, "data": text}
                    )
                except OSError:
                    pass

            def _on_exit(code: int, session_id: str = sid) -> None:
                try:
                    self._send_json(
                        {"type": "term_exit", "session_id": session_id, "code": code}
                    )
                except OSError:
                    pass

            try:
                term = sys_backend.TerminalSession(
                    on_output=_on_out,
                    on_exit=_on_exit,
                    shell=msg.get("shell"),
                )
                self._terminals[sid] = term
                self._reply(req_id, True, session_id=sid)
            except Exception as exc:
                self._reply(req_id, False, error=str(exc))
            return

        if mtype == "term_input":
            sid = str(msg.get("session_id") or "")
            term = self._terminals.get(sid)
            if term is not None:
                term.write(str(msg.get("data") or ""))
            return

        if mtype == "term_interrupt":
            sid = str(msg.get("session_id") or "")
            term = self._terminals.get(sid)
            if term is not None:
                term.interrupt()
            return

        if mtype == "term_resize":
            sid = str(msg.get("session_id") or "")
            term = self._terminals.get(sid)
            if term is not None:
                term.resize(int(msg.get("cols", 120)), int(msg.get("rows", 32)))
            return

        if mtype == "term_close":
            sid = str(msg.get("session_id") or "")
            term = self._terminals.pop(sid, None)
            if term is not None:
                term.close()
            return

    def _stream_download(self, req_id: Any, transfer_id: str, file_path: str) -> None:
        try:
            if not os.path.isfile(file_path):
                self._reply(req_id, False, error="Файл не найден")
                return
            total_size = os.path.getsize(file_path)
            self._reply(req_id, True, size=total_size, name=os.path.basename(file_path))
            sent = 0
            with open(file_path, "rb") as fh:
                while not self._stop_event.is_set():
                    chunk = fh.read(FILE_CHUNK_SIZE)
                    if not chunk:
                        self._send_binary(
                            {
                                "kind": "download_chunk",
                                "transfer_id": transfer_id,
                                "offset": sent,
                                "total": total_size,
                                "eof": True,
                            },
                            b"",
                        )
                        break
                    sent += len(chunk)
                    self._send_binary(
                        {
                            "kind": "download_chunk",
                            "transfer_id": transfer_id,
                            "offset": sent,
                            "total": total_size,
                            "eof": False,
                        },
                        chunk,
                    )
        except OSError as exc:
            try:
                self._send_binary(
                    {
                        "kind": "download_chunk",
                        "transfer_id": transfer_id,
                        "error": str(exc),
                        "eof": True,
                    },
                    b"",
                )
            except OSError:
                pass

    def close(self) -> None:
        if self._stop_event.is_set():
            return
        self._stop_event.set()
        self._screen_active = False
        for term in list(self._terminals.values()):
            term.close()
        self._terminals.clear()
        for up in list(self._uploads.values()):
            up.abort()
        self._uploads.clear()
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass


class HostAgent:
    """Background TCP host listener serving remote desktop and admin tools."""

    def __init__(self, config_mgr: ConfigManager) -> None:
        self._config_mgr = config_mgr
        self._stop_event = threading.Event()
        self._server_sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._clients: list[_ClientHandler] = []
        self._clients_lock = threading.Lock()
        self.running = False
        self.last_error = ""

    @property
    def port(self) -> int:
        if self._server_sock is not None:
            try:
                return int(self._server_sock.getsockname()[1])
            except OSError:
                pass
        return self._config_mgr.config.host_port

    def start(self, host: str = "0.0.0.0") -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, self._config_mgr.config.host_port))
        sock.listen(16)
        sock.settimeout(0.6)
        self._server_sock = sock
        self.running = True
        self.last_error = ""
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def _accept_loop(self) -> None:
        assert self._server_sock is not None
        while not self._stop_event.is_set():
            try:
                client_sock, addr = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError as exc:
                if not self._stop_event.is_set():
                    self.last_error = str(exc)
                break
            handler = _ClientHandler(client_sock, addr, self._config_mgr)
            with self._clients_lock:
                self._clients.append(handler)
            threading.Thread(
                target=self._run_client, args=(handler,), daemon=True
            ).start()
        self.running = False

    def _run_client(self, handler: _ClientHandler) -> None:
        try:
            handler.run()
        finally:
            with self._clients_lock:
                if handler in self._clients:
                    self._clients.remove(handler)

    def stop(self) -> None:
        self._stop_event.set()
        self.running = False
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except OSError:
                pass
            self._server_sock = None
        with self._clients_lock:
            clients = list(self._clients)
            self._clients.clear()
        for handler in clients:
            handler.close()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
            self._thread = None
