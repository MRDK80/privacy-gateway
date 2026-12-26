"""Bounded CSV grammar and canonical serialization for strict round trips."""

from __future__ import annotations

import csv
import re
import unicodedata
from collections.abc import Callable, Iterable
from io import StringIO

from allonym.json_document import DocumentError, JsonValue

MAX_CSV_BYTES = 524_288
_MAX_CSV_RECORDS = 2_001
_MAX_CSV_COLUMNS = 64
_MAX_CSV_CELLS = 32_768
_MAX_CSV_CELL_LENGTH = 16_384

# A field match is followed by a delimiter, record break or end of input.
_FIELD = re.compile(r'"((?:[^"]|"")*)"|([^",\r\n]*)')
_RECORD_BREAK = re.compile(r"\r\n|\n")
_BARE_CR = re.compile(r"\r(?!\n)")
_FORMULA_PREFIXES = frozenset("=+-@＝＋－＠")


def _utf8_size(text: str, limit: int) -> int:
    if len(text) > limit:
        raise DocumentError("CSV document exceeds the byte limit.")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeError:
        raise DocumentError("Invalid Unicode in CSV document.") from None
    if size > limit:
        raise DocumentError("CSV document exceeds the byte limit.")
    return size


def _check_cell(value: str) -> None:
    if len(value) > _MAX_CSV_CELL_LENGTH:
        raise DocumentError("CSV cell exceeds the length limit.")
    if _BARE_CR.search(value) or any(
        char not in "\r\n" and unicodedata.category(char) in {"Cc", "Cf"}
        for char in value
    ):
        raise DocumentError("Unsupported control character in CSV cell.")

    significant = value.lstrip()
    leading_space = value[: len(value) - len(significant)]
    if "\n" in leading_space or significant[:1] in _FORMULA_PREFIXES:
        raise DocumentError("CSV cell has an unsupported leading character.")


def _check_headers(headers: list[str]) -> None:
    names: set[str] = set()
    for header in headers:
        if not header or header.strip() != header:
            raise DocumentError("CSV header is empty or externally padded.")
        name = unicodedata.normalize("NFKC", header).casefold()
        if name in names:
            raise DocumentError("CSV document has duplicate headers.")
        names.add(name)


def _check_width(width: int, expected: int | None) -> None:
    if not 2 <= width <= _MAX_CSV_COLUMNS or (
        expected is not None and width != expected
    ):
        raise DocumentError("CSV document has an unsupported record width.")


def parse_csv_document(text: str) -> JsonValue:
    """Parse the approved CSV dialect without inferring any cell types."""
    _utf8_size(text, MAX_CSV_BYTES)
    if text.startswith("\ufeff"):
        raise DocumentError("CSV input has a UTF-8 byte order mark.")

    table: list[JsonValue] = []
    record_break: str | None = None
    width: int | None = None
    cells = position = 0
    while position < len(text):
        if len(table) >= _MAX_CSV_RECORDS:
            raise DocumentError("CSV document exceeds the record limit.")

        row: list[str] = []
        while True:
            if len(row) >= _MAX_CSV_COLUMNS or cells >= _MAX_CSV_CELLS:
                raise DocumentError("CSV document exceeds the column or cell limit.")
            # At most two input characters per decoded character, plus quotes.
            end = min(len(text), position + 2 * _MAX_CSV_CELL_LENGTH + 2)
            match = _FIELD.match(text, position, end)
            assert match is not None  # The unquoted alternative can be empty.
            quoted, unquoted = match.groups()
            value = unquoted if quoted is None else quoted.replace('""', '"')
            _check_cell(value)
            row.append(value)
            cells += 1
            position = match.end()
            if position == len(text) or text[position] != ",":
                break
            position += 1

        _check_width(len(row), width)
        if width is None:
            _check_headers(row)
            width = len(row)
        table.append(list(row))

        if position == len(text):
            break
        separator = _RECORD_BREAK.match(text, position)
        if separator is None:
            raise DocumentError("Invalid CSV quoting or record separator.")
        if record_break is not None and separator.group() != record_break:
            raise DocumentError("CSV document has mixed record separators.")
        record_break = separator.group()
        position = separator.end()

    if len(table) < 2:
        raise DocumentError("CSV document requires headers and a data record.")
    return table


class _BoundedCsvOutput:
    def __init__(self) -> None:
        self.buffer = StringIO()
        self.remaining = MAX_CSV_BYTES

    def write(self, text: str) -> int:
        self.remaining -= _utf8_size(text, self.remaining)
        return self.buffer.write(text)


def _transform_cell(value: str, string_parts: Callable[[str], Iterable[str]]) -> str:
    remaining = _MAX_CSV_CELL_LENGTH
    buffer = StringIO()
    for part in string_parts(value):
        if len(part) > remaining:
            raise DocumentError("CSV cell exceeds the length limit.")
        buffer.write(part)
        remaining -= len(part)
    result = buffer.getvalue()
    _check_cell(result)
    return result


def serialize_csv_document(
    document: JsonValue,
    string_parts: Callable[[str], Iterable[str]],
) -> str:
    """Emit deterministic quoting and CRLF records while checking export limits."""
    if not isinstance(document, list) or not 2 <= len(document) <= _MAX_CSV_RECORDS:
        raise DocumentError("CSV document has an unsupported record count.")

    output = _BoundedCsvOutput()
    writer = csv.writer(output, delimiter=",", quotechar='"', lineterminator="\r\n")
    width: int | None = None
    cells = 0
    for row in document:
        if not isinstance(row, list):
            raise DocumentError("CSV document contains an invalid record.")
        _check_width(len(row), width)
        cells += len(row)
        if cells > _MAX_CSV_CELLS:
            raise DocumentError("CSV document exceeds the cell limit.")

        values = []
        for value in row:
            if not isinstance(value, str):
                raise DocumentError("CSV document contains a non-string cell.")
            values.append(_transform_cell(value, string_parts))
        if width is None:
            _check_headers(values)
            width = len(values)
        writer.writerow(values)

    return output.buffer.getvalue()
