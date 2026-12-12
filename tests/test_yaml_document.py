"""Synthetic parser coverage for the structured YAML subset."""

import re
from pathlib import Path

import pytest

from privacy_gateway import yaml_document
from privacy_gateway.json_document import MAX_JSON_BYTES, DocumentError, JsonNumber
from privacy_gateway.structured_document import serialize_structured
from privacy_gateway.yaml_document import parse_yaml_document


def test_owner_accepted_bilingual_example() -> None:
    root = Path(__file__).resolve().parents[1]
    adr = (root / "docs" / "ADR-440-structured-yaml.md").read_text(encoding="utf-8")
    fixture = re.findall(r"```yaml\n(.*?)\n```", adr, re.S)
    assert len(fixture) == 1
    assert parse_yaml_document(fixture[0]) == {
        "ru": {
            "описание": 'Папка "А"\\Вход\nСвязь с командой',
            "почта": "sam@example.com",
            "ИНН": "0173123456",
        },
        "en": [
            {
                "contact": "sam@example.com",
                "amount": JsonNumber("9007199254740993.25"),
                "enabled": True,
                "note": None,
            }
        ],
    }


@pytest.mark.parametrize(
    ("document", "value"),
    [
        (
            "---\n[true, false, null, '', 'ON', 1e+4000]\n...\n",
            [True, False, None, "", "ON", JsonNumber("1e+4000")],
        ),
        ("'0123'", "0123"),
        ("zero", "zero"),
        ("1.20", JsonNumber("1.20")),
        ("a: >-\n  Первая строка\n  second line\n", {"a": "Первая строка second line"}),
        ("[?key, :value, a?b:c, -value]", ["?key", ":value", "a?b:c", "-value"]),
        ('{"key" :value, :label: true}', {"key": "value", ":label": True}),
        (
            "a:\tfoo\tbar\nb:\n-\tfoo\n-\t[a,\tb]",
            {"a": "foo\tbar", "b": ["foo", ["a", "b"]]},
        ),
        ("a: foo \t\n  bar\n", {"a": "foo bar"}),
        ("\t# comment\na: value", {"a": "value"}),
        ("[a\n\tb]", ["a b"]),
        ("{p: hello\n\t world}", {"p": "hello world"}),
        ("a: a\n  \tb", {"a": "a b"}),
        ("{a: {}, b: []}", {"a": {}, "b": []}),
        ('"\\U0001F600"', "😀"),
        ('{é: first, "e\\u0301": second}', {"é": "first", "e\u0301": "second"}),
    ],
)
def test_accepted_scalar_types_and_styles(document: str, value: object) -> None:
    parsed = parse_yaml_document(document)
    assert type(parsed) is type(value)
    assert parsed == value


@pytest.mark.parametrize(
    "document",
    [
        "",
        "# comment\n",
        "---\n...\n",
        "a:",
        "a:\n\tb: value",
        "-",
        "safe\n---\nsecond",
        "%YAML 1.2\n---\nsafe\n",
        "%PGW reserved\n---\nsafe\n",
        "%TAG !p! tag:example.test,2026:\n---\n!p!data value\n",
        "field: &anchor safe",
        "{a: &anchor value, b: *anchor}",
        '{a: "foo"# comment\n}',
        "{a: [b]# comment\n}",
        "[?x:[abc]]",
        "*missing",
        "!!str safe",
        "!custom safe",
        "! safe",
        '{a: one, "\\x61": duplicate}',
        "a:\n  a: first\n  a: second\n",
        "{1: value}",
        "{true: value}",
        "{null: value}",
        "{[a, b]: value}",
        '{"<<": value}',
        "yes",
        "ON",
        "~",
        "0123",
        "0x10",
        "0o17",
        "0b11",
        "+12",
        ".5",
        "1.",
        "1_000.0",
        "12:30",
        "+.inf",
        ".NaN",
        "2026-12-05",
        "2026-12-05T00:00:00+03:00",
        "2001-12-14 21:59:43.10 -5",
        b"\\ufefftrue".decode("unicode_escape"),
        '"\\ud800"',
        '"unterminated',
    ],
)
def test_refuses_unsupported_documents(document: str) -> None:
    with pytest.raises(DocumentError):
        parse_yaml_document(document)


@pytest.mark.parametrize("separator", ["\x85", "\u2028", "\u2029"])
def test_raw_unicode_line_separators_remain_scalar_data(separator: str) -> None:
    expected = f"before{separator}after"
    assert parse_yaml_document(f'"{expected}"') == expected
    assert parse_yaml_document(expected) == expected
    assert parse_yaml_document(f'"{expected}": "\\uE000"') == {expected: "\ue000"}


def test_escaped_legacy_line_separators_preserve_scalar_content() -> None:
    assert parse_yaml_document(r'"a\Nb\Lc\Pd"') == "a\x85b\u2028c\u2029d"


def test_long_mapping_key_survives_flow_serialization() -> None:
    name = "long" * 250 + "\x7f" * 10
    tree = parse_yaml_document('? "' + "long" * 250 + r"\x7f" * 10 + '"\n: true')
    assert tree == {name: True}
    output = serialize_structured(tree, lambda text: (text,), "yaml")
    assert parse_yaml_document(output) == tree


def test_number_lexeme_does_not_depend_on_python_integer_conversion() -> None:
    integer = "9" * 5_000
    assert parse_yaml_document(integer) == JsonNumber(integer)


def test_refuses_oversized_utf8_before_parsing() -> None:
    with pytest.raises(DocumentError, match="byte limit"):
        parse_yaml_document('"' + "я" * (MAX_JSON_BYTES // 2) + '"')


def test_collection_limit_counts_root() -> None:
    parse_yaml_document("[" * 64 + "0" + "]" * 64)
    with pytest.raises(DocumentError, match="nesting limit"):
        parse_yaml_document("[" * 65 + "0" + "]" * 65)


def test_node_limit_counts_keys_and_collections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(yaml_document, "_MAX_NODES", 5)
    assert parse_yaml_document("{a: [], b: null}") == {"a": [], "b": None}
    with pytest.raises(DocumentError, match="node limit"):
        parse_yaml_document("{a: [0], b: null}")


def test_native_parser_errors_do_not_surface_source_fragments() -> None:
    with pytest.raises(DocumentError, match=r"^Invalid YAML document\.$") as error:
        parse_yaml_document('field: "synthetic-private-marker')
    assert error.value.__suppress_context__
    assert "synthetic-private-marker" not in str(error.value)
