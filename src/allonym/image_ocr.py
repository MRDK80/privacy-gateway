"""Local OCR preview and explicit review before text preparation."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import signal
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from time import monotonic, sleep
from typing import IO

from allonym.exceptions import ConfigurationError
from allonym.image_intake import (
    ImageFormat,
    ImageInputError,
    ImageIntake,
    read_image_input,
)

_MAX_PNG = 40 * 1024 * 1024
_MAX_TSV = 4 * 1024 * 1024
_MAX_TRANSCRIPT = 524_288
_MIN_CONFIDENCE = Decimal(70)
_SHA256 = re.compile(r"[0-9a-f]{64}")
_TSV_FIELDS = (
    "level",
    "page_num",
    "block_num",
    "par_num",
    "line_num",
    "word_num",
    "left",
    "top",
    "width",
    "height",
    "conf",
    "text",
)


@dataclass(frozen=True, repr=False)
class ImageOCRConfig:
    """Trusted local executable and language files, pinned for this installation."""

    executable: Path
    tessdata: Path
    executable_sha256: str
    eng_sha256: str
    rus_sha256: str

    def __post_init__(self) -> None:
        if (
            not all(path.is_absolute() for path in (self.executable, self.tessdata))
            or any(
                path.as_posix().startswith("//")
                for path in (self.executable, self.tessdata)
            )
            or not all(
                _SHA256.fullmatch(value)
                for value in (self.executable_sha256, self.eng_sha256, self.rus_sha256)
            )
            or (sys.platform == "win32" and self.executable.suffix.lower() != ".exe")
        ):
            raise ConfigurationError("Invalid local OCR configuration.")


@dataclass(frozen=True)
class ImageReview:
    """Sensitive in-memory material for the trusted local reviewer."""

    png: bytes = field(repr=False)
    transcript: str = field(repr=False)


def load_ocr_config(path: Path) -> ImageOCRConfig:
    """Read the CLI's explicit configuration without echoing parser errors."""
    try:
        if path.as_posix().startswith("//") or not path.is_file():
            raise ValueError
        with path.open("rb") as stream:
            data = stream.read(16_385)
        if len(data) > 16_384:
            raise ValueError
        fields = json.loads(data)
        expected = {
            "executable",
            "tessdata",
            "executable_sha256",
            "eng_sha256",
            "rus_sha256",
        }
        if (
            not isinstance(fields, dict)
            or set(fields) != expected
            or not all(isinstance(value, str) for value in fields.values())
        ):
            raise ValueError
        return ImageOCRConfig(
            Path(fields["executable"]),
            Path(fields["tessdata"]),
            fields["executable_sha256"],
            fields["eng_sha256"],
            fields["rus_sha256"],
        )
    except (OSError, ValueError, RecursionError, ConfigurationError):
        raise ImageInputError("Invalid local OCR configuration.") from None


if sys.platform == "win32":

    def _read_available(output: IO[bytes], limit: int) -> bytes | None:
        from ctypes import WinDLL, byref, get_last_error
        from ctypes.wintypes import BOOL, DWORD, HANDLE, LPDWORD, LPVOID
        from msvcrt import get_osfhandle

        peek = WinDLL("kernel32", use_last_error=True).PeekNamedPipe
        peek.argtypes = [HANDLE, LPVOID, DWORD, LPDWORD, LPDWORD, LPDWORD]
        peek.restype = BOOL
        ready = DWORD()
        if not peek(get_osfhandle(output.fileno()), None, 0, None, byref(ready), None):
            if get_last_error() in (109, 233):  # Broken or disconnected pipe.
                return b""
            raise OSError("Could not read the image worker pipe.")
        return output.read(min(limit, ready.value)) if ready.value else None

else:

    def _read_available(output: IO[bytes], limit: int) -> bytes | None:
        return os.read(output.fileno(), limit)


def _stop_worker(process: subprocess.Popen[bytes]) -> None:
    try:
        if sys.platform != "win32":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except ProcessLookupError:
        pass
    process.wait()


def _collect_output(
    output: IO[bytes], *, deadline: float, limit: int, failure: str
) -> bytes:
    if sys.platform != "win32":
        os.set_blocking(output.fileno(), False)
    result = bytearray()
    while monotonic() < deadline:
        length = min(65_536, limit + 1 - len(result))
        try:
            chunk = _read_available(output, length)
        except BlockingIOError:
            chunk = None
        if chunk is None:
            sleep(0.01)
            continue
        if not chunk:
            return bytes(result)
        result.extend(chunk)
        if len(result) > limit:
            break
    raise ImageInputError(failure)


def _run_worker(
    argv: list[str], data: bytes, *, timeout: float, limit: int, failure: str
) -> bytes:
    """Bound output and wall time, including a pipe left open after worker exit."""
    try:
        # A delete-on-close input file prevents producer/consumer pipe deadlock.
        with (
            TemporaryFile() as input_file,
            TemporaryDirectory(prefix="allonym-image-worker-") as cwd,
        ):
            input_file.write(data)
            input_file.seek(0)
            with subprocess.Popen(
                argv,
                stdin=input_file,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
                cwd=cwd,
                start_new_session=os.name == "posix",
                env={**os.environ, "OMP_THREAD_LIMIT": "1"},
            ) as process:
                output = process.stdout
                assert output is not None
                deadline = monotonic() + timeout
                try:
                    result = _collect_output(
                        output, deadline=deadline, limit=limit, failure=failure
                    )
                    code = process.wait(timeout=max(0, deadline - monotonic()))
                except subprocess.TimeoutExpired:
                    _stop_worker(process)
                    raise ImageInputError(failure) from None
                except BaseException:
                    _stop_worker(process)
                    raise
                if code or not result:
                    raise ImageInputError(failure)
    except OSError:
        raise ImageInputError(failure) from None
    return result


def _normalize(image: ImageIntake) -> bytes:
    worker = Path(__file__).with_name("_image_decode.py")
    return _run_worker(
        [
            sys.executable,
            "-I",
            "-B",
            str(worker),
            image.format.upper(),
            str(image.width),
            str(image.height),
        ],
        image.data,
        timeout=10,
        limit=_MAX_PNG,
        failure="Image decoding failed.",
    )


def _read_pinned(path: Path, expected: str, limit: int) -> bytes:
    try:
        if not path.is_file():
            raise OSError
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
    except OSError:
        raise ImageInputError("Pinned OCR component is unavailable.") from None
    if not data or len(data) > limit or hashlib.sha256(data).hexdigest() != expected:
        raise ImageInputError("Pinned OCR component could not be verified.")
    return data


def _tesseract(png: bytes, config: ImageOCRConfig) -> bytes:
    _read_pinned(config.executable, config.executable_sha256, 64 * 1024 * 1024)
    try:
        with TemporaryDirectory(prefix="allonym-models-") as work:
            for language, digest in (
                ("eng", config.eng_sha256),
                ("rus", config.rus_sha256),
            ):
                name = f"{language}.traineddata"
                data = _read_pinned(config.tessdata / name, digest, 32 * 1024 * 1024)
                (Path(work) / name).write_bytes(data)
            return _run_worker(
                [
                    str(config.executable),
                    "stdin",
                    "stdout",
                    "--tessdata-dir",
                    work,
                    "-l",
                    "eng+rus",
                    "--oem",
                    "1",
                    "--psm",
                    "6",
                    "-c",
                    "tessedit_create_tsv=1",
                    "-c",
                    "tessedit_create_txt=0",
                ],
                png,
                timeout=15,
                limit=_MAX_TSV,
                failure="Local OCR failed.",
            )
    except OSError:
        raise ImageInputError("Local OCR workspace is unavailable.") from None


def _transcript(tsv: bytes) -> str:
    lines: dict[tuple[int, ...], list[str]] = {}
    try:
        rows = csv.reader(
            io.StringIO(tsv.decode("utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE
        )
        if tuple(next(rows)) != _TSV_FIELDS:
            raise ValueError
        for row in rows:
            if len(row) != len(_TSV_FIELDS) or row[0] not in ("1", "2", "3", "4", "5"):
                raise ValueError
            if row[0] != "5":
                continue
            word = row[-1].strip()
            confidence = Decimal(row[-2])
            if not word or not confidence.is_finite() or not 0 <= confidence <= 100:
                raise ValueError
            if confidence < _MIN_CONFIDENCE:
                raise ImageInputError("OCR contains uncertain text.")
            if any(not char.isprintable() for char in word):
                raise ValueError
            line = tuple(int(value) for value in row[1:5])
            lines.setdefault(line, []).append(word)
    except (ValueError, StopIteration, InvalidOperation, csv.Error):
        raise ImageInputError("Local OCR returned invalid output.") from None

    text = "\n".join(" ".join(words) for words in lines.values())
    if not text or len(text.encode("utf-8")) > _MAX_TRANSCRIPT:
        raise ImageInputError("OCR transcript is empty or exceeds the text limit.")
    return text


def review_image(
    path: Path,
    config: ImageOCRConfig,
    review: Callable[[ImageReview], bool],
    *,
    declared_format: ImageFormat | None = None,
) -> str:
    snapshot = read_image_input(path, declared_format=declared_format)
    png = _normalize(snapshot)
    text = _transcript(_tesseract(png, config))
    try:
        confirmed = review(ImageReview(png, text))
    except Exception:
        raise ImageInputError("Local image review failed.") from None
    if confirmed is not True:
        raise ImageInputError("Local image review was not confirmed.")
    if read_image_input(path, declared_format=declared_format) != snapshot:
        raise ImageInputError("Image input changed during review.")
    return text
