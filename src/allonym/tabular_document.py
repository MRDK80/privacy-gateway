"""Shared bounds and decoded cell policy for CSV and TSV."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from io import StringIO

from allonym.json_document import DocumentError, JsonValue

MAX_TABLE_BYTES = 524_288
MAX_TABLE_RECORDS = 2_001
MAX_TABLE_COLUMNS = 64
MAX_TABLE_CELLS = 32_768
MAX_TABLE_CELL_LENGTH = 16_384

_BARE_CR = re.compile(r"\r(?!\n)")
_FORMULA_PREFIXES = frozenset("=+-@＝＋－＠")


def _utf8_size(text: str, limit: int, label: str) -> int:
    if len(text) > limit:
        raise DocumentError(f"{label} document exceeds the byte limit.")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeError:
        raise DocumentError(f"Invalid Unicode in {label} document.") from None
    if size > limit:
        raise DocumentError(f"{label} document exceeds the byte limit.")
    return size


def check_table_input(text: str, label: str) -> None:
    _utf8_size(text, MAX_TABLE_BYTES, label)
    if text.startswith("\ufeff"):
        raise DocumentError(f"{label} input has a UTF-8 byte order mark.")


def check_cell(value: str, label: str) -> None:
    if len(value) > MAX_TABLE_CELL_LENGTH:
        raise DocumentError(f"{label} cell exceeds the length limit.")
    if _BARE_CR.search(value) or any(
        char not in "\r\n" and unicodedata.category(char) in {"Cc", "Cf"}
        for char in value
    ):
        raise DocumentError(f"Unsupported control character in {label} cell.")

    significant = value.lstrip()
    leading_space = value[: len(value) - len(significant)]
    if "\n" in leading_space or significant[:1] in _FORMULA_PREFIXES:
        raise DocumentError(f"{label} cell has an unsupported leading character.")


def check_headers(headers: list[str], label: str) -> None:
    names: set[str] = set()
    for header in headers:
        if not header or header.strip() != header:
            raise DocumentError(f"{label} header is empty or externally padded.")
        name = unicodedata.normalize("NFKC", header).casefold()
        if name in names:
            raise DocumentError(f"{label} document has duplicate headers.")
        names.add(name)


def check_width(width: int, expected: int | None, label: str) -> None:
    if not 2 <= width <= MAX_TABLE_COLUMNS or (
        expected is not None and width != expected
    ):
        raise DocumentError(f"{label} document has an unsupported record width.")


class BoundedTableOutput:
    def __init__(self, label: str) -> None:
        self.buffer = StringIO()
        self.remaining = MAX_TABLE_BYTES
        self.label = label

    def write(self, text: str) -> int:
        self.remaining -= _utf8_size(text, self.remaining, self.label)
        return self.buffer.write(text)


def _transform_cell(
    value: str, string_parts: Callable[[str], Iterable[str]], label: str
) -> str:
    remaining = MAX_TABLE_CELL_LENGTH
    buffer = StringIO()
    for part in string_parts(value):
        if len(part) > remaining:
            raise DocumentError(f"{label} cell exceeds the length limit.")
        buffer.write(part)
        remaining -= len(part)
    result = buffer.getvalue()
    check_cell(result, label)
    return result


def checked_output_rows(
    document: JsonValue,
    string_parts: Callable[[str], Iterable[str]],
    label: str,
) -> Iterator[list[str]]:
    """Check transformed decoded cells before a format-specific writer."""
    if not isinstance(document, list) or not 2 <= len(document) <= MAX_TABLE_RECORDS:
        raise DocumentError(f"{label} document has an unsupported record count.")

    width: int | None = None
    cells = 0
    for row in document:
        if not isinstance(row, list):
            raise DocumentError(f"{label} document contains an invalid record.")
        check_width(len(row), width, label)
        cells += len(row)
        if cells > MAX_TABLE_CELLS:
            raise DocumentError(f"{label} document exceeds the cell limit.")

        values = []
        for value in row:
            if not isinstance(value, str):
                raise DocumentError(f"{label} document contains a non-string cell.")
            values.append(_transform_cell(value, string_parts, label))
        if width is None:
            check_headers(values, label)
            width = len(values)
        yield values
