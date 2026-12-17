from __future__ import annotations

import queue
import socket
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from PyQt6.QtCore import QObject, pyqtSignal

from remote_suite import DEFAULT_PORT
from remote_suite.protocol import (
    FILE_CHUNK_SIZE,
    FRAME_BINARY,
    FRAME_JSON,
    ProtocolError,
    compute_auth_digest,
    encode_binary_frame,
    encode_json_frame,
    recv_frame,
    send_json_frame,
)


class RpcError(Exception):
    """Raised when a remote RPC request fails or times out."""


def parse_target_address(address: str, default_port: int = DEFAULT_PORT) -> Tuple[str, int]:
    raw = address.strip()
    if not raw:
        raise ValueError("Введите IP-адрес компьютера")
    if ":" in raw and raw.count(":") == 1:
        host_part, port_part = raw.rsplit(":", 1)
        try:
            port = int(port_part)
            if not (1 <= port <= 65535):
                raise ValueError
            return host_part.strip(), port
        except ValueError as exc:
            raise ValueError("Некорректный номер порта") from exc
    return raw, default_port


class ClientConnection(QObject):
    """Thread-safe remote session client emitting PyQt6 signals for UI/tool windows."""

    screen_frame_received = pyqtSignal(bytes, int, int, int)
    screen_error_received = pyqtSignal(str)
    terminal_output_received = pyqtSignal(str, str)
    terminal_exited = pyqtSignal(str, int)
    disconnected = pyqtSignal(str)

    def __init__(
        self,
        host: str,
        port: int,
        password: str,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.host = host
        self.port = port
        self._password = password
        self.remote_hostname = host
        self.remote_screen_w = 1920
        self.remote_screen_h = 1080
        self._sock: Optional[socket.socket] = None
        self._send_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: Dict[str, queue.Queue] = {}
        self._downloads_lock = threading.Lock()
        self._downloads: Dict[str, queue.Queue] = {}
        self._closed = False
        self._reader_thread: Optional[threading.Thread] = None

    def connect_and_auth(self, timeout: float = 8.0) -> None:
        sock = socket.create_connection((self.host, self.port), timeout=timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            ftype, challenge, _ = recv_frame(sock)
            if ftype != FRAME_JSON or challenge.get("type") != "auth_challenge":
                raise ProtocolError("Некорректный ответ удалённого узла")
            nonce = str(challenge.get("nonce") or "")
            digest = compute_auth_digest(self._password, nonce)
            send_json_frame(sock, {"type": "auth_response", "digest": digest})

            ftype, result, _ = recv_frame(sock)
            if ftype != FRAME_JSON or result.get("type") != "auth_result":
                raise ProtocolError("Ошибка протокола авторизации")
            if not result.get("ok"):
                raise PermissionError(str(result.get("error") or "Доступ отклонён"))

            sock.settimeout(None)
            self._sock = sock
            self.remote_hostname = str(result.get("hostname") or self.host)
            self.remote_screen_w = int(result.get("screen_w") or 1920)
            self.remote_screen_h = int(result.get("screen_h") or 1080)
            self._reader_thread = threading.Thread(target=self._read_loop, daemon=True)
            self._reader_thread.start()
        except Exception:
            try:
                sock.close()
            except OSError:
                pass
            raise

    def _send_json(self, payload: Dict[str, Any]) -> None:
        if self._closed or self._sock is None:
            raise ConnectionError("Соединение закрыто")
        raw = encode_json_frame(payload)
        with self._send_lock:
            self._sock.sendall(raw)

    def _send_binary(self, header: Dict[str, Any], raw_bytes: bytes) -> None:
        if self._closed or self._sock is None:
            raise ConnectionError("Соединение закрыто")
        raw = encode_binary_frame(header, raw_bytes)
        with self._send_lock:
            self._sock.sendall(raw)

    def _read_loop(self) -> None:
        reason = ""
        assert self._sock is not None
        try:
            while not self._closed:
                ftype, msg, raw = recv_frame(self._sock)
                if ftype == FRAME_BINARY and raw is not None:
                    kind = msg.get("kind")
                    if kind == "screen_frame":
                        self.screen_frame_received.emit(
                            raw,
                            int(msg.get("w") or 0),
                            int(msg.get("h") or 0),
                            int(msg.get("seq") or 0),
                        )
                    elif kind == "download_chunk":
                        tid = str(msg.get("transfer_id") or "")
                        with self._downloads_lock:
                            q = self._downloads.get(tid)
                        if q is not None:
                            q.put((msg, raw))
                elif ftype == FRAME_JSON:
                    mtype = msg.get("type")
                    if mtype == "rpc_response":
                        rid = str(msg.get("req_id") or "")
                        with self._pending_lock:
                            q = self._pending.pop(rid, None)
                        if q is not None:
                            q.put(msg)
                    elif mtype == "term_output":
                        self.terminal_output_received.emit(
                            str(msg.get("session_id") or ""),
                            str(msg.get("data") or ""),
                        )
                    elif mtype == "term_exit":
                        self.terminal_exited.emit(
                            str(msg.get("session_id") or ""),
                            int(msg.get("code") or 0),
                        )
                    elif mtype == "screen_error":
                        self.screen_error_received.emit(str(msg.get("error") or ""))
        except EOFError:
            reason = "Удалённый узел закрыл соединение"
        except (OSError, ProtocolError) as exc:
            reason = f"Потеряно соединение: {exc}"
        finally:
            was_closed = self._closed
            self._fail_pending("Соединение закрыто")
            if not was_closed:
                self._closed = True
                self.disconnected.emit(reason or "Соединение разорвано")

    def _fail_pending(self, error_msg: str) -> None:
        with self._pending_lock:
            pending = list(self._pending.values())
            self._pending.clear()
        for q in pending:
            q.put({"ok": False, "error": error_msg})
        with self._downloads_lock:
            downloads = list(self._downloads.values())
            self._downloads.clear()
        for q in downloads:
            q.put(({"error": error_msg, "eof": True}, b""))

    def rpc_call(
        self, msg_type: str, timeout: float = 15.0, **params: Any
    ) -> Dict[str, Any]:
        req_id = uuid.uuid4().hex
        q: queue.Queue = queue.Queue(maxsize=1)
        with self._pending_lock:
            self._pending[req_id] = q
        payload = {"type": msg_type, "req_id": req_id}
        payload.update(params)
        try:
            self._send_json(payload)
            resp = q.get(timeout=timeout)
        except queue.Empty as exc:
            with self._pending_lock:
                self._pending.pop(req_id, None)
            raise RpcError("Превышено время ожидания ответа от удалённого ПК") from exc
        except Exception:
            with self._pending_lock:
                self._pending.pop(req_id, None)
            raise
        if not resp.get("ok"):
            raise RpcError(str(resp.get("error") or "Ошибка выполнения запроса"))
        return resp

    # --- Input & Screen ---
    def send_mouse_move(self, norm_x: float, norm_y: float) -> None:
        try:
            self._send_json({"type": "input_move", "x": norm_x, "y": norm_y})
        except OSError:
            pass

    def send_mouse_button(
        self, norm_x: float, norm_y: float, button: str, pressed: bool
    ) -> None:
        try:
            self._send_json(
                {
                    "type": "input_mouse",
                    "x": norm_x,
                    "y": norm_y,
                    "button": button,
                    "pressed": pressed,
                }
            )
        except OSError:
            pass

    def send_scroll(self, norm_x: float, norm_y: float, dx: int, dy: int) -> None:
        try:
            self._send_json(
                {"type": "input_scroll", "x": norm_x, "y": norm_y, "dx": dx, "dy": dy}
            )
        except OSError:
            pass

    def send_key(self, key_name: str, text: str, pressed: bool) -> None:
        try:
            self._send_json(
                {
                    "type": "input_key",
                    "key": key_name,
                    "text": text,
                    "pressed": pressed,
                }
            )
        except OSError:
            pass

    def send_hotkey(self, keys: List[str]) -> None:
        try:
            self._send_json({"type": "input_hotkey", "keys": keys})
        except OSError:
            pass

    def set_screen_options(
        self, *, active: Optional[bool] = None, quality: Optional[int] = None, fps: Optional[int] = None
    ) -> None:
        payload: Dict[str, Any] = {"type": "screen_control"}
        if active is not None:
            payload["active"] = active
        if quality is not None:
            payload["quality"] = quality
        if fps is not None:
            payload["fps"] = fps
        try:
            self._send_json(payload)
        except OSError:
            pass

    # --- File Explorer ---
    def fs_roots(self) -> List[Dict[str, Any]]:
        return self.rpc_call("fs_roots").get("roots", [])

    def fs_list(self, path: str = "") -> Dict[str, Any]:
        return self.rpc_call("fs_list", path=path)

    def fs_mkdir(self, path: str) -> None:
        self.rpc_call("fs_mkdir", path=path)

    def fs_rename(self, old_path: str, new_name: str) -> str:
        return str(self.rpc_call("fs_rename", old_path=old_path, new_name=new_name).get("new_path", ""))

    def fs_delete(self, path: str) -> None:
        self.rpc_call("fs_delete", path=path)

    def fs_download_file(
        self,
        remote_path: str,
        local_path: str,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> None:
        transfer_id = uuid.uuid4().hex
        q: queue.Queue = queue.Queue()
        with self._downloads_lock:
            self._downloads[transfer_id] = q
        try:
            meta = self.rpc_call(
                "fs_download", timeout=15.0, path=remote_path, transfer_id=transfer_id
            )
            total = int(meta.get("size") or 0)
            received = 0
            with open(local_path, "wb") as fh:
                while True:
                    hdr, chunk = q.get(timeout=30.0)
                    if hdr.get("error"):
                        raise RpcError(str(hdr["error"]))
                    if chunk:
                        fh.write(chunk)
                        received += len(chunk)
                    if progress_cb is not None:
                        progress_cb(received, total)
                    if hdr.get("eof"):
                        break
        finally:
            with self._downloads_lock:
                self._downloads.pop(transfer_id, None)

    def fs_upload_file(
        self,
        local_path: str,
        remote_dir: str,
        filename: str,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> str:
        import os

        transfer_id = uuid.uuid4().hex
        total = os.path.getsize(local_path)
        self.rpc_call(
            "fs_upload_start",
            transfer_id=transfer_id,
            directory=remote_dir,
            filename=filename,
        )
        sent = 0
        req_id = uuid.uuid4().hex
        q: queue.Queue = queue.Queue(maxsize=1)
        with self._pending_lock:
            self._pending[req_id] = q
        try:
            with open(local_path, "rb") as fh:
                while True:
                    chunk = fh.read(FILE_CHUNK_SIZE)
                    if not chunk:
                        self._send_binary(
                            {
                                "kind": "upload_chunk",
                                "transfer_id": transfer_id,
                                "req_id": req_id,
                                "eof": True,
                            },
                            b"",
                        )
                        break
                    sent += len(chunk)
                    self._send_binary(
                        {
                            "kind": "upload_chunk",
                            "transfer_id": transfer_id,
                            "req_id": req_id,
                            "eof": False,
                        },
                        chunk,
                    )
                    if progress_cb is not None:
                        progress_cb(sent, total)
            resp = q.get(timeout=30.0)
            if not resp.get("ok"):
                raise RpcError(str(resp.get("error") or "Ошибка загрузки файла"))
            return str(resp.get("path") or "")
        finally:
            with self._pending_lock:
                self._pending.pop(req_id, None)

    # --- Processes ---
    def proc_list(self) -> Dict[str, Any]:
        return self.rpc_call("proc_list")

    def proc_kill(self, pid: int) -> None:
        self.rpc_call("proc_kill", pid=pid)

    # --- Terminal ---
    def term_open(self, session_id: str) -> None:
        self.rpc_call("term_open", session_id=session_id)

    def term_input(self, session_id: str, data: str) -> None:
        self._send_json({"type": "term_input", "session_id": session_id, "data": data})

    def term_interrupt(self, session_id: str) -> None:
        self._send_json({"type": "term_interrupt", "session_id": session_id})

    def term_resize(self, session_id: str, cols: int, rows: int) -> None:
        try:
            self._send_json(
                {"type": "term_resize", "session_id": session_id, "cols": cols, "rows": rows}
            )
        except OSError:
            pass

    def term_close(self, session_id: str) -> None:
        try:
            self._send_json({"type": "term_close", "session_id": session_id})
        except OSError:
            pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._fail_pending("Соединение закрыто")
        if self._sock is not None:
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
