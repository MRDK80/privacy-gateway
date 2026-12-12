"""Format selection for the shared structured document model."""

from collections.abc import Callable, Iterable
from typing import Literal

from privacy_gateway.json_document import (
    JsonValue,
    check_serialized_size,
    parse_document,
    serialize_document,
)
from privacy_gateway.yaml_document import YAML_EXTRA_ESCAPES, parse_yaml_document

StructuredFormat = Literal["json", "yaml"]
DocumentFormat = Literal["text"] | StructuredFormat


def parse_structured(text: str, document_format: StructuredFormat) -> JsonValue:
    if document_format == "yaml":
        return parse_yaml_document(text)
    return parse_document(text)


def serialize_structured(
    document: JsonValue,
    string_parts: Callable[[str], Iterable[str]],
    document_format: StructuredFormat,
) -> str:
    # Emit compact YAML flow syntax with quoted string keys and values.
    return serialize_document(
        document,
        string_parts,
        extra_escapes=YAML_EXTRA_ESCAPES if document_format == "yaml" else "",
    )


def parse_structured_source(text: str, document_format: StructuredFormat) -> JsonValue:
    document = parse_structured(text, document_format)
    if document_format == "yaml":
        check_serialized_size(document, extra_escapes=YAML_EXTRA_ESCAPES)
    return document
