"""Parse the data-only YAML subset in ADR-440 without constructing YAML objects."""

from __future__ import annotations

import re
from collections.abc import Iterator

import yaml
from yaml.events import (
    DocumentEndEvent,
    DocumentStartEvent,
    Event,
    MappingEndEvent,
    MappingStartEvent,
    ScalarEvent,
    SequenceEndEvent,
    SequenceStartEvent,
    StreamEndEvent,
    StreamStartEvent,
)
from yaml.tokens import DirectiveToken

from privacy_gateway.json_document import (
    MAX_JSON_BYTES,
    DocumentError,
    JsonNumber,
    JsonValue,
)

_MAX_DEPTH = 64
_MAX_NODES = 50_000
_JSON_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
_YAML_NUMBER = re.compile(
    r"[+-]?(?:"
    r"0b[01_]+|0o[0-7_]+|0x[0-9a-fA-F_]+"
    r"|[0-9][0-9_]*(?::[0-5]?[0-9])+(?:\.[0-9_]*)?"
    r"|(?:[0-9][0-9_]*(?:\.[0-9_]*)?|\.[0-9][0-9_]*)(?:[eE][+-]?[0-9]+)?"
    r"|\.(?:inf|Inf|INF|nan|NaN|NAN)"
    r")"
)
_DATE_OR_TIMESTAMP = re.compile(
    r"[0-9]{4}-(?:[0-9]{2}-[0-9]{2}|"
    r"[0-9]{1,2}-[0-9]{1,2}(?:[Tt]|[ \t]+)[0-9]{1,2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]*)?(?:[ \t]*(?:[Zz]|[+-][0-9]{1,2}(?::?[0-9]{2})?))?)"
)
_ALTERNATE_WORDS = frozenset(
    {
        "~",
        "Null",
        "NULL",
        "True",
        "TRUE",
        "False",
        "FALSE",
        "y",
        "Y",
        "n",
        "N",
        "yes",
        "Yes",
        "YES",
        "no",
        "No",
        "NO",
        "on",
        "On",
        "ON",
        "off",
        "Off",
        "OFF",
    }
)


def _scalar(event: ScalarEvent) -> JsonValue:
    value = event.value
    # Some escaped sequences reach the event as non-scalar Python Unicode.
    value.encode("utf-8")
    if event.style is not None:
        return value
    if not value:
        raise DocumentError("YAML requires an explicit scalar value.")
    if value == "null":
        return None
    if value == "true":
        return True
    if value == "false":
        return False
    if _JSON_NUMBER.fullmatch(value):
        return JsonNumber(value)
    if (
        value in _ALTERNATE_WORDS
        or _YAML_NUMBER.fullmatch(value)
        or _DATE_OR_TIMESTAMP.fullmatch(value)
    ):
        raise DocumentError("Ambiguous unquoted YAML scalar. Quote string values.")
    return value


class _DocumentBuilder:
    def __init__(self, events: Iterator[Event]) -> None:
        self.events = events
        self.remaining_nodes = _MAX_NODES

    def parse(self) -> JsonValue:
        if not isinstance(next(self.events, None), StreamStartEvent):
            raise DocumentError("Invalid YAML stream.")
        if not isinstance(next(self.events, None), DocumentStartEvent):
            raise DocumentError("YAML input must contain one document.")
        root = self.node(next(self.events, None), 0)
        if not isinstance(next(self.events, None), DocumentEndEvent):
            raise DocumentError("Invalid YAML document boundary.")
        if not isinstance(next(self.events, None), StreamEndEvent):
            raise DocumentError("YAML input must contain one document.")
        return root

    def node(self, event: Event | None, depth: int) -> JsonValue:
        if self.remaining_nodes == 0:
            raise DocumentError("YAML document exceeds the node limit.")
        self.remaining_nodes -= 1
        if not isinstance(event, (ScalarEvent, SequenceStartEvent, MappingStartEvent)):
            raise DocumentError("Unsupported YAML node or alias.")
        if event.tag is not None or event.anchor is not None:
            raise DocumentError("YAML tags and anchors are not supported.")
        if isinstance(event, ScalarEvent):
            return _scalar(event)
        if depth == _MAX_DEPTH:
            raise DocumentError("YAML document exceeds the nesting limit.")
        if isinstance(event, MappingStartEvent):
            return self.mapping(depth + 1)

        items: list[JsonValue] = []
        while not isinstance(item := next(self.events, None), SequenceEndEvent):
            items.append(self.node(item, depth + 1))
        return items

    def mapping(self, depth: int) -> dict[str, JsonValue]:
        fields: dict[str, JsonValue] = {}
        while not isinstance(event := next(self.events, None), MappingEndEvent):
            if not isinstance(event, ScalarEvent):
                raise DocumentError("YAML mapping keys must be strings.")
            key = self.node(event, depth)
            if not isinstance(key, str):
                raise DocumentError("YAML mapping keys must be strings.")
            if key == "<<":
                raise DocumentError("YAML merge keys are not supported.")
            if key in fields:
                raise DocumentError("YAML mapping has a duplicate key.")
            fields[key] = self.node(next(self.events, None), depth)
        return fields


def parse_yaml_document(text: str) -> JsonValue:
    """Parse one bounded UTF-8 YAML document into the structured data model."""
    try:
        if len(text) > MAX_JSON_BYTES or len(text.encode("utf-8")) > MAX_JSON_BYTES:
            raise DocumentError("YAML input exceeds the byte limit.")
        if text.startswith("\ufeff"):
            raise DocumentError("YAML input must not start with a byte order mark.")
        # PyYAML scans these raw code points as YAML 1.1 line breaks.
        # Their escaped forms remain available as unambiguous scalar content.
        if any(separator in text for separator in ("\x85", "\u2028", "\u2029")):
            raise DocumentError("Quote and escape legacy YAML line separators.")
        # Reserved directives may disappear from document events. Inspect tokens
        # first and construct values only from the event stream.
        if any(
            isinstance(token, DirectiveToken)
            for token in yaml.scan(text, Loader=yaml.BaseLoader)
        ):
            raise DocumentError("YAML directives are not supported.")
        return _DocumentBuilder(yaml.parse(text, Loader=yaml.BaseLoader)).parse()
    except (UnicodeError, yaml.YAMLError, RecursionError):
        raise DocumentError("Invalid YAML document.") from None
