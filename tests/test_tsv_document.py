"""Regressions for the strictly unquoted TSV grammar and writer."""

import pytest

from allonym.json_document import DocumentError, JsonValue
from allonym.tsv_document import parse_tsv_document, serialize_tsv_document


@pytest.mark.parametrize("separator", ["\n", "\r\n"])
@pytest.mark.parametrize("final_break", [False, True])
def test_tsv_canonicalization_preserves_decoded_strings(
    separator: str, final_break: bool
) -> None:
    records = [
        "id\tописание\tname",
        "001\tПапка\\t\\n\\r, данные\t",
        "02\t Public \tAlice",
        "\t\t",
    ]
    text = separator.join(records)
    if final_break:
        text += separator

    document = parse_tsv_document(text)
    assert document == [
        ["id", "описание", "name"],
        ["001", r"Папка\t\n\r, данные", ""],
        ["02", " Public ", "Alice"],
        ["", "", ""],
    ]
    canonical = serialize_tsv_document(document, lambda cell: (cell,))
    assert canonical == "\r\n".join(records) + "\r\n"
    assert parse_tsv_document(canonical) == document


@pytest.mark.parametrize(
    "text",
    [
        "",
        "id\tnote",
        "id\tnote\n\n1\tpublic",
        "id\tnote\n1\tpublic\n\n",
        "id,note\n1,public",
        "id\tnote\n1",
        "id\tnote\n1\ta\tb",
        "id\t\n1\tpublic",
        "id\t note\n1\tpublic",
        "id\tｉＤ\n1\tpublic",
        "\ufeffid\tnote\n1\tpublic",
        'id\tnote\n1\t"He said hello"',
        'id\tnote\n1\ta"b',
        'id\tnote\n1\t"a\tb\nc"',
        "id\tnote\r1\tpublic",
        "id\tnote\r\n1\tpublic\n2\tpublic",
        "id\tnote\n1\tpublic\r\n2\tpublic",
        "id\tnote\n1\tpublic\r",
        "id\tnote\n1\tone\u2028two",
        "id\tnote\n1\tone\u2029two",
        "id\tnote\n1\tone\x85two",
        "id\tnote\n1\t \u200b=restricted",
        "id\tnote\n1\t  ＋restricted",
        "id\t@header\n1\tpublic",
        "id\tnote\n1\t\ud800",
    ],
)
def test_tsv_rejects_unsupported_document(text: str) -> None:
    with pytest.raises(DocumentError):
        parse_tsv_document(text)


def test_tsv_decoded_field_length_boundary() -> None:
    value = "Я" * 16_384
    source = f"id\tnote\r\n001\t{value}\r\n"
    document = parse_tsv_document(source)
    assert serialize_tsv_document(document, lambda cell: (cell,)) == source
    with pytest.raises(DocumentError, match="length limit"):
        parse_tsv_document(source[:-2] + "Я\r\n")


@pytest.mark.parametrize(
    "text",
    [
        "id\tnote\n" + "1\tpublic\n" * 2_001,
        "\t".join(f"c{index}" for index in range(65)) + "\n" + "\t" * 64,
        ("\t".join(f"c{index}" for index in range(64)) + "\n")
        + ("\t" * 63 + "\n") * 512,
        "id\tnote\n" + ("1\t" + "Я" * 8_192 + "\n") * 32,
    ],
)
def test_tsv_aggregate_limits(text: str) -> None:
    with pytest.raises(DocumentError):
        parse_tsv_document(text)


@pytest.mark.parametrize(
    "value",
    [
        "field\tbreak",
        "line\nbreak",
        "line\r\nbreak",
        "line\u2028break",
        "line\u2029break",
        'literal"quote',
        "  -formula-like",
        "x" * 16_385,
        "\ud800",
    ],
)
def test_tsv_rejects_unsupported_transformed_values(value: str) -> None:
    document = parse_tsv_document("id\tnote\n001\tmarker")
    with pytest.raises(DocumentError):
        serialize_tsv_document(
            document, lambda cell: (value,) if cell == "marker" else (cell,)
        )


def test_tsv_rejects_transforms_that_exceed_the_utf8_output_budget() -> None:
    document = parse_tsv_document("id\tnote\n" + "1\tpublic\n" * 32)
    long_value = "Я" * 8_192
    with pytest.raises(DocumentError, match="byte limit"):
        serialize_tsv_document(
            document, lambda cell: (long_value,) if cell == "public" else (cell,)
        )


@pytest.mark.parametrize(
    "document", [None, [["id", "note"], ["1", True]], [["id"], ["1"]]]
)
def test_tsv_rejects_unsupported_serialization_shape(document: JsonValue) -> None:
    with pytest.raises(DocumentError):
        serialize_tsv_document(document, lambda cell: (cell,))
