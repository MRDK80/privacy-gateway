"""Format selection for the shared structured document model."""

from collections.abc import Callable, Iterable
from typing import Literal

from allonym.csv_document import parse_csv_document, serialize_csv_document
from allonym.json_document import (
    JsonValue,
    check_serialized_size,
    parse_document,
    serialize_document,
)
from allonym.tsv_document import parse_tsv_document, serialize_tsv_document
from allonym.yaml_document import YAML_EXTRA_ESCAPES, parse_yaml_document

StructuredFormat = Literal["json", "yaml", "csv", "tsv"]
DocumentFormat = Literal["text"] | StructuredFormat
TABLE_FORMATS = frozenset({"csv", "tsv"})


def parse_structured(text: str, document_format: StructuredFormat) -> JsonValue:
    if document_format == "yaml":
        return parse_yaml_document(text)
    if document_format == "csv":
        return parse_csv_document(text)
    if document_format == "tsv":
        return parse_tsv_document(text)
    return parse_document(text)


def serialize_structured(
    document: JsonValue,
    string_parts: Callable[[str], Iterable[str]],
    document_format: StructuredFormat,
) -> str:
    if document_format == "csv":
        return serialize_csv_document(document, string_parts)
    if document_format == "tsv":
        return serialize_tsv_document(document, string_parts)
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
    elif document_format in TABLE_FORMATS:
        # Ensure the original fits the same canonical limits after restoration.
        serialize_structured(document, lambda text: (text,), document_format)
    return document
