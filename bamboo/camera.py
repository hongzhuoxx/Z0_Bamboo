"""On-demand camera snapshot capture for Bambu Lab printers (LAN only)."""

from __future__ import annotations

import io
import shutil
import socket
import ssl
import struct
import subprocess
from typing import Tuple

from PIL import Image


def is_jpeg_model(model: str) -> bool:
    m = (model or "").upper()
    return m.startswith("P1") or m.startswith("A1")


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def _recv_exact(sock: ssl.SSLSocket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(min(4096, n - len(buf)))
        if not chunk:
            raise RuntimeError("EOF from camera")
        buf.extend(chunk)
    return bytes(buf)


def capture_p1_a1_jpeg(ip: str, access_code: str, timeout: float = 6.0) -> Image.Image:
    """Capture a single JPEG frame from P1/A1 TLS port 6000."""
    raw = socket.create_connection((ip, 6000), timeout=timeout)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    sock = ctx.wrap_socket(raw)
    sock.settimeout(timeout)
    try:
        user_b = b"bblp".ljust(32, b"\x00")[:32]
        pass_b = access_code.encode("ascii", errors="ignore").ljust(32, b"\x00")[:32]
        auth = struct.pack("<IIII", 0x40, 0x3000, 0, 0) + user_b + pass_b
        sock.sendall(auth)
        hdr = _recv_exact(sock, 16)
        payload_size = struct.unpack("<I", hdr[:4])[0]
        if payload_size <= 0 or payload_size > 4_000_000:
            raise RuntimeError(f"Invalid JPEG frame size: {payload_size}")
        jpg = _recv_exact(sock, payload_size)
        if not (jpg.startswith(b"\xff\xd8") and jpg.endswith(b"\xff\xd9")):
            raise RuntimeError("Corrupt JPEG frame")
        img = Image.open(io.BytesIO(jpg))
        img.load()
        return img.convert("RGB")
    finally:
        try:
            sock.close()
        except OSError:
            pass


def capture_rtsp_frame(ip: str, access_code: str, timeout: float = 8.0) -> Image.Image:
    """Capture a single frame from X1/H2/P2S RTSPS port 322 via ffmpeg."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise FileNotFoundError("ffmpeg not installed")
    url = f"rtsps://bblp:{access_code}@{ip}:322/streaming/live/1"
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel", "error",
        "-rtsp_transport", "tcp",
        "-i", url,
        "-frames:v", "1",
        "-vf", "scale=208:125:force_original_aspect_ratio=decrease",
        "-f", "image2pipe",
        "-vcodec", "png",
        "-",
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError("RTSPS capture failed (check LAN Only Liveview)")
    img = Image.open(io.BytesIO(proc.stdout))
    img.load()
    return img.convert("RGB")


def capture_snapshot(
    model: str,
    ip: str,
    access_code: str,
    target_size: Tuple[int, int] = (208, 125),
) -> Image.Image:
    """Capture and resize a single camera frame for the 320x170 LCD."""
    if not ip or not access_code:
        raise ValueError("LAN IP and access code required")
    if is_jpeg_model(model):
        img = capture_p1_a1_jpeg(ip, access_code)
    else:
        img = capture_rtsp_frame(ip, access_code)
    img.thumbnail(target_size, Image.LANCZOS)
    return img
