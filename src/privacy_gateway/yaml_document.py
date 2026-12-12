"""Parse the data-only YAML subset in ADR-440 without constructing YAML objects."""

from __future__ import annotations

import re
from collections.abc import Iterator

import yaml
from yaml.error import Mark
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
from yaml.tokens import FlowMappingStartToken, FlowSequenceStartToken, ScalarToken

from privacy_gateway.json_document import (
    MAX_JSON_BYTES,
    DocumentError,
    JsonNumber,
    JsonValue,
)

_YAML_11_LINE_SEPARATORS = "\x85\u2028\u2029"
# JSON emits these unescaped, while raw YAML forbids the controls and
# noncharacters and YAML 1.1 folds the three Unicode line separators.
YAML_EXTRA_ESCAPES = "".join(map(chr, range(0x7F, 0xA0))) + "\u2028\u2029\ufffe\uffff"
_UNICODE_ESCAPE = re.compile(r"\\(?:u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8}))")
_PRIVATE_RANGES = (
    range(0xE000, 0xF900),
    range(0xF0000, 0xFFFFE),
    range(0x100000, 0x10FFFE),
)

_SEPARATION = "\0 \t\r\n"
_FLOW_END = _SEPARATION + ",[]{}"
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


class _StructuredLoader(yaml.BaseLoader):
    _after_quoted_scalar = False

    def fetch_more_tokens(self) -> None:
        super().fetch_more_tokens()
        last = self.tokens[-1]
        self._after_quoted_scalar = isinstance(last, ScalarToken) and not last.plain

    def check_key(self) -> bool:
        return self.peek(1) in _SEPARATION

    def check_value(self) -> bool:
        if not self.flow_level:
            return self.peek(1) in _SEPARATION
        # Quoted flow keys can be followed by a value with no spaces.
        if self._after_quoted_scalar:
            return True
        following = self.peek(1)
        if following in "[{":
            raise DocumentError("A plain YAML key requires separation before a value.")
        return following in _FLOW_END

    def check_plain(self) -> bool:
        if self.flow_level and self.peek() in "-?:":
            return self.peek(1) not in _FLOW_END
        return bool(super().check_plain())

    def scan_plain(self) -> ScalarToken:
        if not self.flow_level:
            return super().scan_plain()

        start = end = self.get_mark()
        pieces: list[str] = []
        separation: list[str] = []
        while self.peek() != "#":
            length = 0
            while (character := self.peek(length)) not in _FLOW_END:
                if character == ":" and self.peek(length + 1) in _FLOW_END:
                    break
                length += 1
            if not length:
                break
            self.allow_simple_key = False
            pieces.extend(separation)
            pieces.append(self.prefix(length))
            self.forward(length)
            end = self.get_mark()
            separation = self.scan_plain_spaces(0, start)
            if not separation:
                break
        return ScalarToken("".join(pieces), True, start, end)

    def _consume_line_break(self) -> bool:
        character = self.peek()
        if character not in "\r\n":
            return False
        self.forward(2 if character == "\r" and self.peek(1) == "\n" else 1)
        return True

    def scan_plain_spaces(self, indent: int, start_mark: Mark) -> list[str]:
        length = 0
        while self.peek(length) in " \t":
            length += 1
        separation = self.prefix(length)
        self.forward(length)
        if not self._consume_line_break():
            return [separation] if separation else []

        self.allow_simple_key = True
        breaks: list[str] = []
        while True:
            while self.peek() == " ":
                self.forward()
            if self.flow_level or self.column >= indent:
                while self.peek() in " \t":
                    self.forward()
            if (
                self.column == 0
                and self.prefix(3) in ("---", "...")
                and self.peek(3) in _SEPARATION
            ):
                return []
            if not self._consume_line_break():
                return breaks or [" "]
            breaks.append("\n")

    def scan_to_next_token(self) -> None:
        if (
            self.peek() == "#"
            and self.pointer > 0
            and self.buffer[self.pointer - 1] not in _SEPARATION
        ):
            raise DocumentError("A YAML comment requires separation.")
        super().scan_to_next_token()
        while self.peek() == "\t":
            line_start = self.pointer - self.column
            indented = not self.buffer[line_start:self.pointer].strip(" ")
            length = 1
            while self.peek(length) in " \t":
                length += 1
            if not self.flow_level and indented and self.peek(length) not in "#\0\r\n":
                raise DocumentError("YAML indentation must use spaces.")
            self.forward(length)
            super().scan_to_next_token()

    def fetch_directive(self) -> None:
        # The parser can otherwise discard reserved directives before exposing
        # document events. Reject them as the scanner encounters them.
        raise DocumentError("YAML directives are not supported.")

    def fetch_flow_collection_start(
        self, token_type: type[FlowMappingStartToken] | type[FlowSequenceStartToken]
    ) -> None:
        # The scanner itself can look ahead while resolving possible keys.
        if self.flow_level >= _MAX_DEPTH:
            raise DocumentError("YAML document exceeds the nesting limit.")
        super().fetch_flow_collection_start(token_type)


def _yaml_12_source(text: str) -> tuple[str, dict[int, str]]:
    # PyYAML's scanner treats these characters as YAML 1.1 line breaks.
    # Shield them with ordinary private-use scalars absent from both the
    # source and its explicit Unicode escapes, then undo the substitution
    # on every decoded scalar, including keys.
    present = [character for character in _YAML_11_LINE_SEPARATORS if character in text]
    if not present:
        return text, {}
    occupied = {ord(character) for character in text}
    occupied.update(
        int(match.group(1) or match.group(2), 16)
        for match in _UNICODE_ESCAPE.finditer(text)
    )
    available = (
        codepoint
        for interval in _PRIVATE_RANGES
        for codepoint in interval
        if codepoint not in occupied
    )
    escapes: dict[int, str] = {}
    original: dict[int, str] = {}
    for character in present:
        placeholder = next(available, None)
        if placeholder is None:
            raise DocumentError("YAML Unicode separators could not be decoded safely.")
        escapes[ord(character)] = chr(placeholder)
        original[placeholder] = character
    return text.translate(escapes), original


def _scalar(event: ScalarEvent, original: dict[int, str]) -> JsonValue:
    value = event.value.translate(original)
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
    def __init__(self, events: Iterator[Event], original: dict[int, str]) -> None:
        self.events = events
        self.original = original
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
            return _scalar(event, self.original)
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
        scanner_text, original = _yaml_12_source(text)
        return _DocumentBuilder(
            yaml.parse(scanner_text, Loader=_StructuredLoader), original
        ).parse()
    except DocumentError:
        raise
    except (ValueError, OverflowError, yaml.YAMLError, RecursionError):
        raise DocumentError("Invalid YAML document.") from None
