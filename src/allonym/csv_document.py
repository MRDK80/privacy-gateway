"""Bounded CSV grammar and canonical serialization for strict round trips."""

from __future__ import annotations

import csv
import re
from collections.abc import Callable, Iterable

from allonym.json_document import DocumentError, JsonValue
from allonym.tabular_document import (
    MAX_TABLE_CELL_LENGTH,
    MAX_TABLE_CELLS,
    MAX_TABLE_COLUMNS,
    MAX_TABLE_RECORDS,
    BoundedTableOutput,
    check_cell,
    check_headers,
    check_table_input,
    check_width,
    checked_output_rows,
)

# A field match is followed by a delimiter, record break or end of input.
_FIELD = re.compile(r'"((?:[^"]|"")*)"|([^",\r\n]*)')
_RECORD_BREAK = re.compile(r"\r\n|\n")


def parse_csv_document(text: str) -> JsonValue:
    """Parse the approved CSV dialect without inferring any cell types."""
    check_table_input(text, "CSV")

    table: list[JsonValue] = []
    record_break: str | None = None
    width: int | None = None
    cells = position = 0
    while position < len(text):
        if len(table) >= MAX_TABLE_RECORDS:
            raise DocumentError("CSV document exceeds the record limit.")

        row: list[str] = []
        while True:
            if len(row) >= MAX_TABLE_COLUMNS or cells >= MAX_TABLE_CELLS:
                raise DocumentError("CSV document exceeds the column or cell limit.")
            # At most two input characters per decoded character, plus quotes.
            end = min(len(text), position + 2 * MAX_TABLE_CELL_LENGTH + 2)
            match = _FIELD.match(text, position, end)
            assert match is not None  # The unquoted alternative can be empty.
            quoted, unquoted = match.groups()
            value = unquoted if quoted is None else quoted.replace('""', '"')
            check_cell(value, "CSV")
            row.append(value)
            cells += 1
            position = match.end()
            if position == len(text) or text[position] != ",":
                break
            position += 1

        check_width(len(row), width, "CSV")
        if width is None:
            check_headers(row, "CSV")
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


def serialize_csv_document(
    document: JsonValue,
    string_parts: Callable[[str], Iterable[str]],
) -> str:
    """Emit deterministic quoting and CRLF records while checking export limits."""
    output = BoundedTableOutput("CSV")
    writer = csv.writer(output, delimiter=",", quotechar='"', lineterminator="\r\n")
    for values in checked_output_rows(document, string_parts, "CSV"):
        writer.writerow(values)
    return output.buffer.getvalue()
