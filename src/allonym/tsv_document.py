"""Bounded TSV grammar and canonical serialization without quoting or escaping."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator

from allonym.json_document import DocumentError, JsonValue
from allonym.tabular_document import (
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


def _check_unquoted_cell(value: str) -> None:
    if any(char in value for char in '"\t\r\n\u2028\u2029'):
        raise DocumentError("Unsupported delimiter, quote or line break in TSV cell.")


def _records(text: str) -> Iterator[str]:
    """Recognize only LF or CRLF and require one style per document."""
    start = 0
    previous_crlf: bool | None = None
    while start < len(text):
        lf = text.find("\n", start)
        if lf == -1:
            yield text[start:]
            return

        crlf = lf > start and text[lf - 1] == "\r"
        if previous_crlf is not None and crlf != previous_crlf:
            raise DocumentError("TSV document has mixed record separators.")
        previous_crlf = crlf
        yield text[start : lf - int(crlf)]
        start = lf + 1


def parse_tsv_document(text: str) -> JsonValue:
    """Parse literal tab-separated strings while enforcing the table limits."""
    check_table_input(text, "TSV")
    table: list[JsonValue] = []
    width: int | None = None
    cells = 0
    for record in _records(text):
        if len(table) >= MAX_TABLE_RECORDS:
            raise DocumentError("TSV document exceeds the record limit.")
        # One extra field is enough to detect an over-wide row.
        row = record.split("\t", MAX_TABLE_COLUMNS)
        check_width(len(row), width, "TSV")
        cells += len(row)
        if cells > MAX_TABLE_CELLS:
            raise DocumentError("TSV document exceeds the cell limit.")
        for value in row:
            check_cell(value, "TSV")
            _check_unquoted_cell(value)
        if width is None:
            check_headers(row, "TSV")
            width = len(row)
        table.append(list(row))

    if len(table) < 2:
        raise DocumentError("TSV document requires headers and a data record.")
    return table


def serialize_tsv_document(
    document: JsonValue,
    string_parts: Callable[[str], Iterable[str]],
) -> str:
    """Emit literal tabs and CRLF without altering decoded cell values."""
    output = BoundedTableOutput("TSV")
    for values in checked_output_rows(document, string_parts, "TSV"):
        for value in values:
            _check_unquoted_cell(value)
        output.write("\t".join(values) + "\r\n")
    return output.buffer.getvalue()
