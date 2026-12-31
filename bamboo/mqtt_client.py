"""Minimal pure-Python MQTT 3.1.1 client over TLS (zero external dependencies)."""

from __future__ import annotations

import socket
import ssl
import struct
import threading
import time
from typing import Callable


class MQTTError(Exception):
    pass


class MQTTAuthError(MQTTError):
    """Broker rejected credentials (CONNACK rc 4 or 5)."""


def encode_remaining_length(n: int) -> bytes:
    out = bytearray()
    while True:
        byte = n % 128
        n //= 128
        if n > 0:
            byte |= 0x80
        out.append(byte)
        if n == 0:
            break
    return bytes(out)


def decode_remaining_length(read_byte: Callable[[], int]) -> int:
    multiplier = 1
    value = 0
    for _ in range(4):
        b = read_byte()
        value += (b & 0x7F) * multiplier
        if (b & 0x80) == 0:
            return value
        multiplier *= 128
    raise MQTTError("Malformed remaining length")


def _enc_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("!H", len(b)) + b


def build_connect_packet(client_id: str, username: str, password: str, keepalive: int = 30) -> bytes:
    var_hdr = _enc_str("MQTT") + bytes([0x04, 0xC2]) + struct.pack("!H", keepalive)
    payload = _enc_str(client_id) + _enc_str(username) + _enc_str(password)
    body = var_hdr + payload
    return bytes([0x10]) + encode_remaining_length(len(body)) + body


def build_subscribe_packet(packet_id: int, topic: str, qos: int = 0) -> bytes:
    body = struct.pack("!H", packet_id) + _enc_str(topic) + bytes([qos & 0x03])
    return bytes([0x82]) + encode_remaining_length(len(body)) + body


def build_publish_packet(topic: str, payload: bytes) -> bytes:
    body = _enc_str(topic) + payload
    return bytes([0x30]) + encode_remaining_length(len(body)) + body


def build_puback_packet(packet_id: int) -> bytes:
    return bytes([0x40, 0x02]) + struct.pack("!H", packet_id)


def parse_publish_body(flags: int, body: bytes) -> tuple[str, bytes, int | None]:
    if len(body) < 2:
        raise MQTTError("Short PUBLISH")
    tlen = struct.unpack("!H", body[:2])[0]
    if len(body) < 2 + tlen:
        raise MQTTError("Truncated PUBLISH topic")
    topic = body[2:2 + tlen].decode("utf-8", errors="replace")
    pos = 2 + tlen
    qos = (flags >> 1) & 0x03
    pkt_id = None
    if qos > 0:
        if len(body) < pos + 2:
            raise MQTTError("Truncated PUBLISH packet id")
        pkt_id = struct.unpack("!H", body[pos:pos + 2])[0]
        pos += 2
    return topic, body[pos:], pkt_id


class SimpleTLSClient:
    """Single-connection MQTT 3.1.1 over TLS client."""

    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        client_id: str,
        *,
        verify_tls: bool = True,
        keepalive: int = 30,
        timeout: float = 8.0,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.client_id = client_id
        self.verify_tls = verify_tls
        self.keepalive = keepalive
        self.timeout = timeout
        self._sock: ssl.SSLSocket | None = None
        self._send_lock = threading.Lock()
        self._next_pkt_id = 1
        self._last_tx = 0.0
        self._closed = False

    def connect(self) -> None:
        raw = socket.create_connection((self.host, self.port), timeout=self.timeout)
        if self.verify_tls:
            ctx = ssl.create_default_context()
            tls = ctx.wrap_socket(raw, server_hostname=self.host)
        else:
            # LAN Bambu printers use self-signed certificates
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            tls = ctx.wrap_socket(raw)
        tls.settimeout(self.timeout)
        self._sock = tls
        self._closed = False
        self._send(build_connect_packet(self.client_id, self.username, self.password, self.keepalive))
        pkt_type, _, body = self._read_packet()
        if pkt_type != 2 or len(body) < 2:
            raise MQTTError(f"Expected CONNACK, got type={pkt_type}")
        rc = body[1]
        if rc in (4, 5):
            raise MQTTAuthError(f"MQTT auth rejected (rc={rc})")
        if rc != 0:
            raise MQTTError(f"MQTT connect failed (rc={rc})")
        tls.settimeout(1.0)

    def subscribe(self, topic: str, qos: int = 0) -> None:
        pid = self._alloc_id()
        self._send(build_subscribe_packet(pid, topic, qos))

    def publish(self, topic: str, payload: bytes) -> None:
        self._send(build_publish_packet(topic, payload))

    def ping_if_needed(self) -> None:
        if time.monotonic() - self._last_tx >= max(10.0, self.keepalive * 0.7):
            self._send(bytes([0xC0, 0x00]))

    def read_once(self) -> tuple[str, bytes] | None:
        """Read one packet; returns (topic, payload) for PUBLISH or None on timeout/control."""
        try:
            pkt_type, flags, body = self._read_packet()
        except socket.timeout:
            self.ping_if_needed()
            return None
        if pkt_type == 3:  # PUBLISH
            topic, payload, pkt_id = parse_publish_body(flags, body)
            if pkt_id is not None:
                self._send(build_puback_packet(pkt_id))
            return topic, payload
        if pkt_type == 13:  # PINGRESP
            return None
        return None

    def close(self) -> None:
        self._closed = True
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.sendall(bytes([0xE0, 0x00]))
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def _alloc_id(self) -> int:
        pid = self._next_pkt_id
        self._next_pkt_id = (pid % 65535) + 1
        return pid

    def _send(self, data: bytes) -> None:
        with self._send_lock:
            if not self._sock or self._closed:
                raise MQTTError("Socket closed")
            self._sock.sendall(data)
            self._last_tx = time.monotonic()

    def _recv_exact(self, n: int) -> bytes:
        if not self._sock:
            raise MQTTError("Socket closed")
        buf = bytearray()
        while len(buf) < n:
            chunk = self._sock.recv(n - len(buf))
            if not chunk:
                raise MQTTError("EOF from broker")
            buf.extend(chunk)
        return bytes(buf)

    def _read_packet(self) -> tuple[int, int, bytes]:
        b0 = self._recv_exact(1)[0]
        pkt_type = (b0 >> 4) & 0x0F
        flags = b0 & 0x0F
        rem = decode_remaining_length(lambda: self._recv_exact(1)[0])
        body = self._recv_exact(rem) if rem > 0 else b""
        return pkt_type, flags, body
