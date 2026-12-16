"""File headers built by hand, for the media tests.

Just enough of each format for the library to recognise it and read an image's size.
"""

import struct


def png(width: int, height: int) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + struct.pack(">II", width, height)
        + b"\x08\x02\x00\x00\x00"
        + b"\x00" * 4  # the CRC, not checked
    )


def gif(width: int, height: int) -> bytes:
    return b"GIF89a" + struct.pack("<HH", width, height) + b"\x00\x00\x00"


def webp(chunk: bytes, body: bytes) -> bytes:
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP" + chunk + body


def webp_lossy(width: int, height: int) -> bytes:
    body = struct.pack("<I", 10) + b"\x00\x00\x00" + b"\x9d\x01\x2a"
    return webp(b"VP8 ", body + struct.pack("<HH", width, height))


def webp_lossless(width: int, height: int) -> bytes:
    bits = (width - 1) | ((height - 1) << 14)
    return webp(b"VP8L", struct.pack("<I", 5) + b"\x2f" + struct.pack("<I", bits))


def webp_extended(width: int, height: int) -> bytes:
    body = (
        struct.pack("<I", 10)
        + b"\x00" * 4  # flags
        + (width - 1).to_bytes(3, "little")
        + (height - 1).to_bytes(3, "little")
    )
    return webp(b"VP8X", body)


def jpeg(width: int, height: int, *, padding: int = 14) -> bytes:
    app0 = b"\xff\xe0" + struct.pack(">H", 2 + padding) + b"\x00" * padding
    frame = (
        b"\xff\xc0"
        + struct.pack(">H", 17)
        + b"\x08"
        + struct.pack(">HH", height, width)
        + b"\x03"
    )
    return b"\xff\xd8" + app0 + frame
