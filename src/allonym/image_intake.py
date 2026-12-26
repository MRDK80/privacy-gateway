"""Private, bounded image intake before a strictly bounded full decode.

Header evidence is not proof of a valid image, a complete decode, or an export
decision. A later decoder must check the full container and refuse partial input.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from allonym.models import InputError

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_SIDE = 4096
MAX_IMAGE_PIXELS = 12_000_000

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_JPEG_SIGNATURE = b"\xff\xd8"


class ImageFormat(StrEnum):
    PNG = "png"
    JPEG = "jpeg"


class ImageInputError(InputError):
    """Image intake refused with a fixed, path-free explanation."""


@dataclass(frozen=True)
class ImageIntake:
    """One bounded snapshot plus the dimensions declared by its container."""

    format: ImageFormat
    width: int
    height: int
    data: bytes = field(repr=False)


_EXTENSIONS = {
    ".png": ImageFormat.PNG,
    ".jpg": ImageFormat.JPEG,
    ".jpeg": ImageFormat.JPEG,
}


def read_image_input(
    path: Path, *, declared_format: ImageFormat | None = None
) -> ImageIntake:
    """Read one local image candidate without reopening the source for inspection."""
    data = _read_bounded_file(path)
    if data.startswith(_PNG_SIGNATURE):
        image_format = ImageFormat.PNG
    elif data.startswith(_JPEG_SIGNATURE):
        image_format = ImageFormat.JPEG
    else:
        raise ImageInputError("Unsupported image container.")

    suffix = path.suffix.lower()
    if (suffix and _EXTENSIONS.get(suffix) != image_format) or (
        declared_format is not None and declared_format != image_format
    ):
        raise ImageInputError("Image format does not match the declared format.")

    if image_format == ImageFormat.PNG:
        width, height = _png_dimensions(data)
    else:
        width, height = _jpeg_dimensions(data)
    return ImageIntake(image_format, width, height, data)


def _read_bounded_file(path: Path) -> bytes:
    if path.as_posix().startswith("//"):
        raise ImageInputError("Image input must be a local regular file.")
    try:
        # The pre-check handles non-file names on platforms without O_NONBLOCK.
        if not path.is_file():
            raise ImageInputError("Image input must be a local regular file.")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        flags |= getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags)
        try:
            file = os.fstat(fd)
            if not stat.S_ISREG(file.st_mode):
                raise ImageInputError("Image input must be a local regular file.")
            if file.st_size > MAX_IMAGE_BYTES:
                raise ImageInputError("Image input exceeds the encoded byte limit.")
            with os.fdopen(fd, "rb", closefd=False) as stream:
                data = stream.read(MAX_IMAGE_BYTES + 1)
        finally:
            os.close(fd)
    except (OSError, ValueError):
        raise ImageInputError("Could not read image input.") from None
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageInputError("Image input exceeds the encoded byte limit.")
    return data


def _check_dimensions(width: int, height: int) -> None:
    if width == 0 or height == 0:
        raise ImageInputError("Image header has invalid dimensions.")
    if max(width, height) > MAX_IMAGE_SIDE or width * height > MAX_IMAGE_PIXELS:
        raise ImageInputError("Image input exceeds the dimension limits.")


def _png_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 33 or data[8:16] != b"\x00\x00\x00\x0dIHDR":
        raise ImageInputError("Malformed PNG header.")
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    _check_dimensions(width, height)

    position = 33
    found_image_data = False
    found_exif = False
    while position + 12 <= len(data):
        length = int.from_bytes(data[position : position + 4], "big")
        kind = data[position + 4 : position + 8]
        position += length + 12
        if position > len(data):
            break
        if kind in (b"acTL", b"fcTL", b"fdAT"):
            raise ImageInputError("Animated PNG is unsupported.")
        if kind == b"IHDR":
            break
        if kind == b"eXIf":
            if found_exif:
                raise ImageInputError("Conflicting image orientation metadata.")
            found_exif = True
        if kind == b"IDAT":
            found_image_data = True
        if kind == b"IEND" and length == 0 and found_image_data:
            if position == len(data):
                return width, height
            break
    raise ImageInputError("Malformed PNG container.")


_JPEG_FRAME_MARKERS = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


def _jpeg_dimensions(data: bytes) -> tuple[int, int]:
    if not data.endswith(b"\xff\xd9"):
        raise ImageInputError("Missing JPEG end marker.")
    position = len(_JPEG_SIGNATURE)
    dimensions = None
    scan = False
    found_scan = False
    found_exif = False
    while position < len(data):
        if scan:
            position = data.find(b"\xff", position)
            if position < 0:
                break
        if data[position] != 0xFF:
            break
        while position < len(data) and data[position] == 0xFF:
            position += 1
        if position == len(data):
            break

        marker = data[position]
        position += 1
        if scan and (marker == 0x00 or 0xD0 <= marker <= 0xD7):
            continue
        if marker == 0xD9:
            if found_scan and dimensions is not None and position == len(data):
                return dimensions
            break
        if marker in (0x00, 0x01) or 0xD0 <= marker <= 0xD8:
            break
        if position + 2 > len(data):
            break
        length = int.from_bytes(data[position : position + 2], "big")
        start = position + 2
        end = position + length
        if length < 2 or end > len(data) - 2:
            break

        if marker == 0xE2 and data.startswith(b"MPF\x00", start, end):
            raise ImageInputError("Multi-picture JPEG is unsupported.")
        if marker == 0xE1 and data.startswith(b"Exif\x00\x00", start, end):
            if found_exif:
                raise ImageInputError("Conflicting image orientation metadata.")
            found_exif = True
        if marker in _JPEG_FRAME_MARKERS:
            if dimensions is not None or length < 11:
                raise ImageInputError("Malformed JPEG frame header.")
            height = int.from_bytes(data[start + 1 : start + 3], "big")
            width = int.from_bytes(data[start + 3 : start + 5], "big")
            _check_dimensions(width, height)
            dimensions = (width, height)
        scan = marker == 0xDA
        if scan:
            if dimensions is None or length < 6:
                break
            found_scan = True
        position = end
    raise ImageInputError("Malformed JPEG header or scan framing.")
