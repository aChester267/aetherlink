from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import socket
import struct
from typing import Any, Dict, Optional, Tuple

FRAME_JSON = 0x01
FRAME_BINARY = 0x02

MAX_FRAME_SIZE = 32 * 1024 * 1024  # 32 MiB hard cap per frame
FILE_CHUNK_SIZE = 64 * 1024        # 64 KiB chunks for file transfers

_LEN_STRUCT = struct.Struct("!IB")
_HDR_LEN_STRUCT = struct.Struct("!I")


class ProtocolError(Exception):
    """Raised when wire framing or protocol payloads are invalid."""


def make_nonce(nbytes: int = 24) -> str:
    return secrets.token_hex(nbytes)


def compute_auth_digest(password: str, nonce: str) -> str:
    key = password.encode("utf-8")
    msg = nonce.encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def verify_auth_digest(password: str, nonce: str, client_digest: str) -> bool:
    expected = compute_auth_digest(password, nonce)
    return hmac.compare_digest(expected, str(client_digest or ""))


def encode_json_frame(payload: Dict[str, Any]) -> bytes:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) > MAX_FRAME_SIZE:
        raise ProtocolError(f"JSON frame exceeds maximum size: {len(body)}")
    return _LEN_STRUCT.pack(len(body), FRAME_JSON) + body


def encode_binary_frame(header: Dict[str, Any], raw_bytes: bytes) -> bytes:
    hdr_bytes = json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    total_len = _HDR_LEN_STRUCT.size + len(hdr_bytes) + len(raw_bytes)
    if total_len > MAX_FRAME_SIZE:
        raise ProtocolError(f"Binary frame exceeds maximum size: {total_len}")
    return (
        _LEN_STRUCT.pack(total_len, FRAME_BINARY)
        + _HDR_LEN_STRUCT.pack(len(hdr_bytes))
        + hdr_bytes
        + raw_bytes
    )


def decode_binary_payload(payload: bytes) -> Tuple[Dict[str, Any], bytes]:
    if len(payload) < _HDR_LEN_STRUCT.size:
        raise ProtocolError("Truncated binary frame header length")
    (hdr_len,) = _HDR_LEN_STRUCT.unpack_from(payload, 0)
    hdr_end = _HDR_LEN_STRUCT.size + hdr_len
    if hdr_end > len(payload):
        raise ProtocolError("Truncated binary frame header")
    try:
        header = json.loads(payload[_HDR_LEN_STRUCT.size:hdr_end].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError(f"Invalid binary frame header JSON: {exc}") from exc
    if not isinstance(header, dict):
        raise ProtocolError("Binary frame header must be a JSON object")
    return header, payload[hdr_end:]


def recv_exact(sock: socket.socket, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        part = sock.recv(size - len(chunks))
        if not part:
            raise EOFError("Connection closed while reading frame")
        chunks.extend(part)
    return bytes(chunks)


def recv_frame(sock: socket.socket) -> Tuple[int, Any, Optional[bytes]]:
    """Read one framed message.

    Returns:
        (FRAME_JSON, dict_payload, None)
        or
        (FRAME_BINARY, dict_header, raw_bytes)
    """
    prefix = recv_exact(sock, _LEN_STRUCT.size)
    length, frame_type = _LEN_STRUCT.unpack(prefix)
    if length == 0 or length > MAX_FRAME_SIZE:
        raise ProtocolError(f"Invalid frame length: {length}")
    body = recv_exact(sock, length)
    if frame_type == FRAME_JSON:
        try:
            obj = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProtocolError(f"Invalid JSON payload: {exc}") from exc
        if not isinstance(obj, dict):
            raise ProtocolError("JSON payload must be an object")
        return FRAME_JSON, obj, None
    if frame_type == FRAME_BINARY:
        header, raw = decode_binary_payload(body)
        return FRAME_BINARY, header, raw
    raise ProtocolError(f"Unknown frame type: {frame_type}")


def send_json_frame(sock: socket.socket, payload: Dict[str, Any]) -> None:
    sock.sendall(encode_json_frame(payload))


def send_binary_frame(sock: socket.socket, header: Dict[str, Any], raw_bytes: bytes) -> None:
    sock.sendall(encode_binary_frame(header, raw_bytes))
