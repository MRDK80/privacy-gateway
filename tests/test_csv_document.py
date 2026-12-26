"""Regressions for the bounded CSV grammar and canonical writer."""

import pytest

from allonym.csv_document import parse_csv_document, serialize_csv_document
from allonym.json_document import DocumentError, JsonValue


def canonical_csv(source: str) -> str:
    return serialize_csv_document(parse_csv_document(source), lambda cell: (cell,))


def test_csv_canonicalization_preserves_decoded_multiline_strings() -> None:
    source = (
        '"id","note","extra"\n'
        '"001","Привет, ""world""\r\nsecond\nthird",\n'
        '002,Public,'
    )
    expected = (
        'id,note,extra\r\n'
        '001,"Привет, ""world""\r\nsecond\nthird",\r\n'
        '002,Public,\r\n'
    )
    assert canonical_csv(source) == expected
    assert parse_csv_document(expected) == [
        ["id", "note", "extra"],
        ["001", 'Привет, "world"\r\nsecond\nthird', ""],
        ["002", "Public", ""],
    ]


@pytest.mark.parametrize(
    "source",
    [
        "",
        "id,note",
        "id,note\n\n1,public",
        "id,note\n1",
        "id;note\n1;public",
        "id,note\n1,a,b",
        "id,\n1,public",
        "id, note\n1,public",
        "id,ｉＤ\n1,public",
        '\ufeffid,note\n1,public',
        'id,note\n1,a"b',
        'id,note\n1,"a"x',
        'id,note\n1,"unterminated',
        'id,note\n1,"a\rb"',
        'id,note\r1,public',
        'id,note\r\n1,public\n2,public',
        'id,note\n1,"a\tb"',
        'id,note\n1,"\na"',
        'id,note\n1," \r\na"',
        "id,note\n1, \u200b=restricted",
        "id,note\n1,  ＋restricted",
        "id,@header\n1,public",
        'id,note\n1,"-42"',
        "id,note\n1,\ud800",
    ],
)
def test_csv_rejects_unsupported_document(source: str) -> None:
    with pytest.raises(DocumentError):
        parse_csv_document(source)


def test_csv_quoted_field_length_boundary() -> None:
    value = '"' * 16_384
    source = 'id,note\r\n001,"' + value.replace('"', '""') + '"\r\n'
    assert canonical_csv(source) == source
    with pytest.raises(DocumentError):
        parse_csv_document(source[:-3] + '"""\r\n')


@pytest.mark.parametrize(
    "source",
    [
        "id,note\n" + "1,public\n" * 2_001,
        ",".join(f"c{index}" for index in range(65)) + "\n" + "," * 64,
        (",".join(f"c{index}" for index in range(64)) + "\n")
        + ("," * 63 + "\n") * 512,
        "id,note\n" + ("1," + "Я" * 8_192 + "\n") * 32,
    ],
)
def test_csv_aggregate_limits(source: str) -> None:
    with pytest.raises(DocumentError):
        parse_csv_document(source)


def test_csv_serializes_transformed_values_with_newlines() -> None:
    source = parse_csv_document("id,note\n001,marker")
    result = serialize_csv_document(
        source,
        lambda cell: ("safe", "\r\n continuation") if cell == "marker" else (cell,),
    )
    assert parse_csv_document(result) == [
        ["id", "note"],
        ["001", "safe\r\n continuation"],
    ]


@pytest.mark.parametrize(
    "value",
    [
        "+formula-like",
        "x\r",
        "x" * 16_385,
        "\ud800",
    ],
)
def test_csv_rejects_unsupported_transformed_values(value: str) -> None:
    document = parse_csv_document("id,note\n001,marker")
    with pytest.raises(DocumentError):
        serialize_csv_document(
            document, lambda cell: (value,) if cell == "marker" else (cell,)
        )


def test_csv_rejects_transforms_that_exceed_the_utf8_output_budget() -> None:
    document = parse_csv_document("id,note\n" + "1,public\n" * 32)
    long_value = "Я" * 8_192
    with pytest.raises(DocumentError, match="byte limit"):
        serialize_csv_document(
            document, lambda cell: (long_value,) if cell == "public" else (cell,)
        )


@pytest.mark.parametrize(
    "document", [None, [["id", "note"], ["1", True]], [["id"], ["1"]]]
)
def test_csv_rejects_unsupported_serialization_shape(document: JsonValue) -> None:
    with pytest.raises(DocumentError):
        serialize_csv_document(document, lambda cell: (cell,))
