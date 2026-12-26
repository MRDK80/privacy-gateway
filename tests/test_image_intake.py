"""Regression cases for the private image intake boundary."""

from __future__ import annotations

import os
import struct
import zlib
from pathlib import Path

import pytest

from allonym import image_intake
from allonym.image_intake import ImageFormat, ImageInputError, read_image_input


def _png_chunk(kind: bytes, data: bytes = b"") -> bytes:
    payload = kind + data
    checksum = struct.pack(">I", zlib.crc32(payload))
    return struct.pack(">I", len(data)) + payload + checksum


def _png(width: int = 1, height: int = 1, extra: bytes = b"") -> bytes:
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", header)
        + extra
        + _png_chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
        + _png_chunk(b"IEND")
    )


def _jpeg_header_fixture(width: int = 1, height: int = 1, extra: bytes = b"") -> bytes:
    # Header-only fixture: the entropy stream is deliberately not used in intake.
    frame = struct.pack(">BHHBBBB", 8, height, width, 1, 1, 0x11, 0)
    return (
        b"\xff\xd8" + extra + b"\xff\xc0\x00\x0b" + frame
        + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x00\xff\xd9"
    )


@pytest.mark.parametrize(
    ("name", "payload", "expected_format"),
    [
        ("picture.PNG", _png(), ImageFormat.PNG),
        ("picture.JPG", _jpeg_header_fixture(), ImageFormat.JPEG),
        ("picture.jpeg", _jpeg_header_fixture(), ImageFormat.JPEG),
        ("picture", _png(), ImageFormat.PNG),
    ],
)
def test_intake_pins_the_file_bytes_and_detects_container(
    tmp_path: Path, name: str, payload: bytes, expected_format: ImageFormat
) -> None:
    path = tmp_path / name
    path.write_bytes(payload)
    candidate = read_image_input(path)
    path.write_bytes(b"replaced after intake")
    assert candidate.data == payload
    assert (candidate.format, candidate.width, candidate.height) == (
        expected_format, 1, 1,
    )
    assert repr(payload) not in repr(candidate)


@pytest.mark.parametrize("name", ["synthetic-local-reference.jpg", "picture.txt"])
def test_conflicting_suffix_is_refused_without_printing_path(
    tmp_path: Path, name: str
) -> None:
    path = tmp_path / name
    path.write_bytes(_png())
    with pytest.raises(ImageInputError, match="does not match") as error:
        read_image_input(path)
    assert name not in str(error.value)
    assert str(tmp_path) not in str(error.value)


def test_declared_format_must_match_even_without_an_extension(tmp_path: Path) -> None:
    path = tmp_path / "source"
    path.write_bytes(_png())
    assert read_image_input(path, declared_format=ImageFormat.PNG).format == "png"
    with pytest.raises(ImageInputError, match="does not match"):
        read_image_input(path, declared_format=ImageFormat.JPEG)


def test_access_failure_has_no_path_in_visible_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "source.png"
    path.write_bytes(_png())

    def unavailable(*_args: object) -> int:
        raise PermissionError(13, "Cannot open", str(path))

    monkeypatch.setattr(os, "open", unavailable)
    with pytest.raises(ImageInputError, match="Could not read image input") as error:
        read_image_input(path)
    assert str(error.value) == "Could not read image input."
    assert error.value.__suppress_context__
    assert str(tmp_path) not in str(error.value)


def test_encoded_length_at_and_over_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "source.png"
    payload = _png()
    monkeypatch.setattr(image_intake, "MAX_IMAGE_BYTES", len(payload))
    path.write_bytes(payload)
    assert read_image_input(path).data == payload
    path.write_bytes(payload + b"\0")
    with pytest.raises(ImageInputError, match="encoded byte limit"):
        read_image_input(path)


def test_byte_limit_is_rechecked_after_stat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "source.png"
    path.write_bytes(_png())
    actual = os.fstat

    def stale_smaller_stat(fd: int) -> os.stat_result:
        values = list(actual(fd))
        values[6] = 8  # st_size
        return os.stat_result(values)

    monkeypatch.setattr(image_intake, "MAX_IMAGE_BYTES", 8)
    monkeypatch.setattr(os, "fstat", stale_smaller_stat)
    with pytest.raises(ImageInputError, match="encoded byte limit"):
        read_image_input(path)


@pytest.mark.parametrize(
    ("name", "payload", "dimensions"),
    [
        ("side.png", _png(4096, 1), (4096, 1)),
        ("pixels.png", _png(4000, 3000), (4000, 3000)),
        ("side.jpg", _jpeg_header_fixture(4096, 1), (4096, 1)),
        ("pixels.jpg", _jpeg_header_fixture(4000, 3000), (4000, 3000)),
    ],
)
def test_dimension_limits_are_inclusive_at_header_stage(
    tmp_path: Path, name: str, payload: bytes, dimensions: tuple[int, int]
) -> None:
    path = tmp_path / name
    path.write_bytes(payload)
    candidate = read_image_input(path)
    assert (candidate.width, candidate.height) == dimensions


@pytest.mark.parametrize(
    ("name", "payload", "message"),
    [
        ("plain.png", b"not an image", "Unsupported image container"),
        ("large.png", _png(4097, 1), "dimension limits"),
        ("large.png", _png(4000, 3001), "dimension limits"),
        ("large.jpg", _jpeg_header_fixture(1, 4097), "dimension limits"),
        ("large.jpg", _jpeg_header_fixture(4000, 3001), "dimension limits"),
        ("zero.jpg", _jpeg_header_fixture(0, 20), "invalid dimensions"),
        ("cut.png", _png()[:-1], "Malformed PNG container"),
        ("cut.jpg", _jpeg_header_fixture()[:-1], "Missing JPEG end marker"),
        ("cut.jpg", b"\xff\xd8\xff\xc0\xff\xff\xff\xd9", "Malformed JPEG header"),
        ("tail.png", _png() + b"not part of PNG", "Malformed PNG container"),
        ("animated.png", _png(extra=_png_chunk(b"acTL", b"\0" * 8)), "Animated PNG"),
        (
            "multi.jpeg",
            _jpeg_header_fixture(extra=b"\xff\xe2\x00\x06MPF\x00"),
            "Multi-picture JPEG",
        ),
    ],
)
def test_invalid_or_unsupported_header_is_refused(
    tmp_path: Path, name: str, payload: bytes, message: str
) -> None:
    path = tmp_path / name
    path.write_bytes(payload)
    with pytest.raises(ImageInputError, match=message):
        read_image_input(path)


def test_directory_is_refused_before_reading(tmp_path: Path) -> None:
    with pytest.raises(ImageInputError, match="local regular file"):
        read_image_input(tmp_path)


def test_jpeg_rejects_concatenated_streams_despite_a_final_end_marker(
    tmp_path: Path,
) -> None:
    path = tmp_path / "multiple.jpg"
    path.write_bytes(_jpeg_header_fixture() * 2)
    with pytest.raises(ImageInputError, match="header or scan framing"):
        read_image_input(path)
