"""Strict, lossless JSON document parsing and bounded serialization."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from io import StringIO
from typing import TypeAlias

MAX_JSON_BYTES = 524_288
_MAX_JSON_DEPTH = 64
_ESCAPED_CHARACTER = re.compile(r'["\\\x00-\x1f]')
_SHORT_ESCAPE = frozenset('"\\\b\f\n\r\t')


class DocumentError(ValueError):
    """A structured document failed syntax, Unicode or resource validation."""


@dataclass(frozen=True)
class JsonNumber:
    lexeme: str = field(repr=False)


JsonValue: TypeAlias = (
    "dict[str, JsonValue] | list[JsonValue] | str | JsonNumber | bool | None"
)


def _check_nesting(text: str) -> None:
    depth = 0
    in_string = False
    escaped = False
    for character in text:
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
        elif character == '"':
            in_string = True
        elif character in "{[":
            depth += 1
            if depth > _MAX_JSON_DEPTH:
                raise DocumentError("JSON document exceeds the nesting limit.")
        elif character in "}]":
            depth -= 1


def _unique_names(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in result:
            raise DocumentError("JSON object has a duplicate member name.")
        result[key] = value
    return result


def _reject_constant(_text: str) -> JsonValue:
    raise DocumentError("JSON number is non-finite.")


def _check_decoded_strings(value: JsonValue) -> None:
    if isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, dict):
        for name, child in value.items():
            name.encode("utf-8")
            _check_decoded_strings(child)
    elif isinstance(value, list):
        for child in value:
            _check_decoded_strings(child)


def parse_document(text: str) -> JsonValue:
    """Parse one JSON value, keeping each number's original representation."""
    try:
        if len(text) > MAX_JSON_BYTES or len(text.encode("utf-8")) > MAX_JSON_BYTES:
            raise DocumentError("JSON input exceeds the byte limit.")
        _check_nesting(text)
        document: JsonValue = json.loads(
            text,
            parse_int=JsonNumber,
            parse_float=JsonNumber,
            parse_constant=_reject_constant,
            object_pairs_hook=_unique_names,
        )
        _check_decoded_strings(document)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise DocumentError("Invalid JSON document.") from None
    return document


def serialize_document(
    document: JsonValue,
    string_parts: Callable[[str], Iterable[str]],
    *,
    extra_escapes: str = "",
) -> str:
    """Encode compact JSON while applying a streaming transform to string values."""
    output = StringIO()
    _encode_document(document, string_parts, output.write, extra_escapes)
    return output.getvalue()


def check_serialized_size(document: JsonValue, *, extra_escapes: str) -> None:
    """Measure compact output without building a copy of the input document."""
    _encode_document(document, lambda text: (text,), None, extra_escapes)


def _encode_document(
    document: JsonValue,
    string_parts: Callable[[str], Iterable[str]],
    write: Callable[[str], int] | None,
    extra_escapes: str,
) -> None:
    remaining = MAX_JSON_BYTES
    escapes = {ord(char): f"\\u{ord(char):04x}" for char in extra_escapes}
    expansion = {char: 6 - len(char.encode("utf-8")) for char in extra_escapes}
    escape_pattern = _ESCAPED_CHARACTER
    if extra_escapes:
        escape_pattern = re.compile(
            f"{_ESCAPED_CHARACTER.pattern}|[{re.escape(extra_escapes)}]"
        )
    label = "YAML" if extra_escapes else "JSON"

    def reserve(size: int) -> None:
        nonlocal remaining
        if size > remaining:
            raise DocumentError(f"{label} output exceeds the byte limit.")
        remaining -= size

    def emit_ascii(text: str) -> None:
        reserve(len(text))
        if write is not None:
            write(text)

    def emit_string(parts: Iterable[str]) -> None:
        emit_ascii('"')
        for part in parts:
            if len(part) > remaining:
                raise DocumentError(f"{label} output exceeds the byte limit.")
            encoded_size = len(part.encode("utf-8")) + sum(
                1 if char in _SHORT_ESCAPE else expansion.get(char, 5)
                for char in (match.group() for match in escape_pattern.finditer(part))
            )
            reserve(encoded_size)
            if write is not None:
                encoded = json.encoder.encode_basestring(part)[1:-1]
                write(encoded.translate(escapes) if escapes else encoded)
        emit_ascii('"')

    def emit_value(value: JsonValue) -> None:
        if isinstance(value, dict):
            emit_ascii("{")
            for index, (name, child) in enumerate(value.items()):
                if index:
                    emit_ascii(",")
                if extra_escapes:
                    # An implicit YAML key may occupy at most 1,024
                    # characters in the source, including its quotes.
                    key_length = len(name) + 2 + sum(
                        1 if match.group() in _SHORT_ESCAPE else 5
                        for match in escape_pattern.finditer(name)
                    )
                    if key_length > 1024:
                        emit_ascii("? ")
                emit_string((name,))
                emit_ascii(":")
                emit_value(child)
            emit_ascii("}")
        elif isinstance(value, list):
            emit_ascii("[")
            for index, child in enumerate(value):
                if index:
                    emit_ascii(",")
                emit_value(child)
            emit_ascii("]")
        elif isinstance(value, str):
            emit_string(string_parts(value))
        elif isinstance(value, JsonNumber):
            emit_ascii(value.lexeme)
        elif value is None:
            emit_ascii("null")
        else:
            emit_ascii("true" if value else "false")

    try:
        emit_value(document)
    except UnicodeError:
        raise DocumentError(f"Invalid Unicode in {label} output.") from None


def member_names(document: JsonValue) -> Iterable[str]:
    """Visit decoded names, including names nested in objects and arrays."""
    if isinstance(document, dict):
        for name, child in document.items():
            yield name
            yield from member_names(child)
    elif isinstance(document, list):
        for child in document:
            yield from member_names(child)
