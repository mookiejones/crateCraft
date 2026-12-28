"""Synthetic silent FLAC files for seek-table tests.

The encoder writes STREAMINFO, optional padding, and constant-zero frames.
It does not import the application. The files are fixtures, not a person's
library audio.
"""

from __future__ import annotations

from pathlib import Path


def crc8(data: bytes) -> int:
    """FLAC CRC-8."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def crc16(data: bytes) -> int:
    """FLAC CRC-16."""
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x8005) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def utf8_num(value: int) -> bytes:
    """Encode a small frame number the way a FLAC header stores it."""
    if value < 0x80:
        return bytes([value])
    if value < 0x800:
        return bytes([0xC0 | (value >> 6), 0x80 | (value & 0x3F)])
    raise ValueError(value)


def flac_block(block_type: int, data: bytes, last: bool) -> bytes:
    """Encode one metadata block."""
    header = (0x80 if last else 0) | block_type
    return bytes([header]) + len(data).to_bytes(3, "big") + data


def streaminfo(rate: int, total: int, block: int) -> bytes:
    """Build a 34-byte STREAMINFO body for 16-bit mono."""
    body = bytearray(34)
    body[0:2] = block.to_bytes(2, "big")
    body[2:4] = block.to_bytes(2, "big")
    packed = (rate << 44) | (0 << 41) | (15 << 36) | total
    body[10:18] = packed.to_bytes(8, "big")
    return bytes(body)


def silent_frame(frame_no: int, samples: int) -> bytes:
    """Encode one constant-zero frame at 44.1 kHz, 16-bit mono."""
    if samples == 4096:
        block_code = 0b1100
        extra = b""
    else:
        block_code = 0b0111
        extra = (samples - 1).to_bytes(2, "big")
    header = bytearray([0xFF, 0xF8, (block_code << 4) | 0b1001, 0b00001000])
    header.extend(utf8_num(frame_no))
    header.extend(extra)
    header.append(crc8(bytes(header)))
    frame = bytes(header) + bytes([0x00, 0x00, 0x00])
    return frame + crc16(frame).to_bytes(2, "big")


def write_silent_flac(
    path: Path,
    *,
    seconds: int = 12,
    padding: int = 4096,
    seektable: bytes | None = None,
    rate: int = 44100,
    block: int = 4096,
) -> None:
    """Write a silent FLAC with optional padding and an optional seek table.

    Args:
        path: File to create.
        seconds: Length in seconds.
        padding: Padding body size. 0 omits the padding block.
        seektable: SEEKTABLE body, or None to omit that block.
        rate: Sample rate.
        block: Frame size, except the last frame.
    """
    total = rate * seconds
    frames = (total + block - 1) // block
    audio = b"".join(
        silent_frame(index, min(block, total - index * block))
        for index in range(frames)
    )
    blocks: list[tuple[int, bytes]] = [(0, streaminfo(rate, total, block))]
    if seektable is not None:
        blocks.append((3, seektable))
    if padding > 0:
        blocks.append((1, bytes(padding)))
    encoded = bytearray(b"fLaC")
    last = len(blocks) - 1
    for index, (block_type, data) in enumerate(blocks):
        encoded.extend(flac_block(block_type, data, index == last))
    path.write_bytes(bytes(encoded) + audio)
