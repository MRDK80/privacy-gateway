"""Synthetic regression coverage for explicitly marked private people."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import pytest

from allonym import DetectionError, GatewayConfig, PrivacyGateway
from allonym.detector import DetectorConfig, detect_entities
from allonym.json_prepare import ProtectionError, protect_document
from allonym.models import EntityType, ProcessingStatus
from allonym.pipeline import PipelineResult, _protect_text
from allonym.routing import RoutingConfig
from allonym.structured_document import parse_structured
from tests.conftest import run_cli


@pytest.mark.parametrize(
    ("label", "value", "public"),
    (
        ("Private internal person", "Fictional Arden", "Story Character"),
        ("Секретный internal person", "Вымышленная Соколова", "Героиня Рассказа"),
    ),
)
def test_private_person_text_keeps_public_neighbor_and_punctuation(
    label: str, value: str, public: str
) -> None:
    source = f"{label}: {value}.\r\nPublic example: {public}.\n"

    findings = detect_entities(source, DetectorConfig())
    assert [(item.entity_type, source[item.start:item.end]) for item in findings] == [
        (EntityType.PERSON, value)
    ]
    protected = _protect_text(source, DetectorConfig(), RoutingConfig())

    assert not isinstance(protected, PipelineResult)
    assert protected.text == f"{label}: [PERSON_1].\r\nPublic example: {public}.\n"
    assert protected.originals == [value]


@pytest.mark.parametrize("document_format", ("json", "yaml"))
@pytest.mark.parametrize(
    ("field", "value", "public"),
    (
        ("private_person", "Fictional Arden", "Story Character"),
        ("секретное_лицо", "Вымышленная Соколова", "Героиня Рассказа"),
    ),
)
def test_private_person_structured_preserves_public_neighbor(
    document_format: Literal["json", "yaml"], field: str, value: str, public: str
) -> None:
    fields = {field: value, "public_person": public}
    if document_format == "json":
        source = json.dumps({"people": fields}, ensure_ascii=False)
    else:
        source = f"people:\n  {field}: {value}\n  public_person: {public}\n"

    protected = protect_document(
        parse_structured(source, document_format),
        DetectorConfig(),
        RoutingConfig(),
        document_format,
    )

    assert parse_structured(protected.text, document_format) == {
        "people": {field: "[PERSON_1]", "public_person": public}
    }
    assert protected.originals == [value]


@pytest.mark.parametrize("document_format", ("json", "yaml"))
@pytest.mark.parametrize("value", ("0", "false", "null", "[]", "{}"))
def test_private_person_structured_rejects_nonstring_values(
    document_format: Literal["json", "yaml"], value: str
) -> None:
    source = f'{{"private_person":{value}}}'  # These JSON scalars are valid YAML.
    parsed = parse_structured(source, document_format)

    with pytest.raises(ProtectionError):
        protect_document(parsed, DetectorConfig(), RoutingConfig(), document_format)


@pytest.mark.parametrize("value", ("Fictional Arden", "Вымышленная Соколова"))
def test_public_person_text_does_not_infer_privacy(value: str) -> None:
    source = f"Public example: {value}.\n"

    protected = _protect_text(source, DetectorConfig(), RoutingConfig())

    assert not isinstance(protected, PipelineResult)
    assert protected.text == source
    assert protected.originals == []


def test_private_person_label_uses_ascii_case_for_english() -> None:
    source = "PRIVATE INTERNAL PERſON: Fictional Arden."
    assert detect_entities(source, DetectorConfig()) == []


@pytest.mark.parametrize("document_format", ("text", "json", "yaml"))
@pytest.mark.parametrize(
    ("value", "routing", "reason"),
    (
        ("public example: Fictional Arden", RoutingConfig(), "conflicting"),
        ("private metric: 12%", RoutingConfig(), "conflicting"),
        ("Fictional Arden", RoutingConfig(tokenize_types=["EMAIL"]), "routing"),
        (
            "reviewer@example.test",
            RoutingConfig(block_unconditionally=["EMAIL"]),
            "blocked",
        ),
        (
            "password=synthetic-secret",  # pragma: allowlist secret
            RoutingConfig(),
            "secret",
        ),
        ("2001:db8::1", RoutingConfig(), "validation"),
    ),
)
def test_private_person_preserves_refusals(
    document_format: Literal["text", "json", "yaml"],
    value: str, routing: RoutingConfig, reason: str,
) -> None:
    if document_format == "text":
        source = f"Private internal person: {value}"
        result = _protect_text(source, DetectorConfig(), routing)
        assert isinstance(result, PipelineResult)
        assert result.status == ProcessingStatus.BLOCKED
        assert reason in result.message.lower()
        assert result.prompt_path is None
        return

    source = json.dumps({"private_person": value})
    with pytest.raises(ProtectionError, match=f"(?i){reason}"):
        protect_document(
            parse_structured(source, document_format),
            DetectorConfig(),
            routing,
            document_format,
        )


def test_private_person_cannot_overlap_a_private_document() -> None:
    source = (
        "Private document: Synthetic note\n"
        "  Private internal person: Fictional Arden."
    )
    result = _protect_text(source, DetectorConfig(), RoutingConfig())
    assert isinstance(result, PipelineResult)
    assert result.status == ProcessingStatus.BLOCKED
    assert result.prompt_path is None


def test_private_person_label_does_not_override_independent_validation() -> None:
    source = "Конфиденциальное лицо: Вымышленная Соколова."
    findings = detect_entities(source, DetectorConfig())
    assert any(item.entity_type == EntityType.PERSON for item in findings)
    result = _protect_text(source, DetectorConfig(), RoutingConfig())
    assert isinstance(result, PipelineResult)
    assert result.status == ProcessingStatus.BLOCKED
    assert "high_entropy" in result.message


@pytest.mark.parametrize("person_first", (False, True))
def test_private_person_text_keeps_its_type_when_value_is_also_an_org(
    person_first: bool,
) -> None:
    config = DetectorConfig(dictionary={"ORG": ["Fictional Arden"]})
    lines = ["Private internal person: Fictional Arden.", "Club: Fictional Arden."]
    expected = ["Private internal person: [PERSON_1].", "Club: [ORG_1]."]
    if not person_first:
        lines.reverse()
        expected.reverse()

    protected = _protect_text("\n".join(lines), config, RoutingConfig())

    assert not isinstance(protected, PipelineResult)
    assert protected.text == "\n".join(expected)


@pytest.mark.parametrize("person_first", (False, True))
@pytest.mark.parametrize("document_format", ("json", "yaml"))
def test_private_person_field_keeps_its_type_when_value_is_also_an_org(
    document_format: Literal["json", "yaml"], person_first: bool,
) -> None:
    config = DetectorConfig(dictionary={"ORG": ["Fictional Arden"]})
    fields = [("private_person", "Fictional Arden"), ("club", "Fictional Arden")]
    if not person_first:
        fields.reverse()
    parsed = parse_structured(json.dumps(dict(fields)), document_format)

    protected = protect_document(parsed, config, RoutingConfig(), document_format)

    assert parse_structured(protected.text, document_format) == {
        "private_person": "[PERSON_1]",
        "club": "[ORG_1]",
    }


@pytest.mark.parametrize("document_format", ("json", "yaml"))
def test_generic_structured_field_keeps_its_existing_behavior(
    document_format: Literal["json", "yaml"],
) -> None:
    source = '{"note":"Private internal person: Fictional Arden","private_person":""}'
    parsed = parse_structured(source, document_format)
    protected = protect_document(
        parsed, DetectorConfig(), RoutingConfig(), document_format
    )
    assert parse_structured(protected.text, document_format) == parsed
    assert protected.records == []


@pytest.mark.parametrize("document_format", ("text", "json", "yaml"))
@pytest.mark.parametrize(
    ("label", "key", "private_first", "private_last", "public"),
    (
        (
            "Private internal person",
            "private_person",
            "Fictional",
            "Arden",
            "Story Character",
        ),
        ("Частное лицо", "внутр_лицо", "Вымышленная", "Соколова", "Героиня Рассказа"),
    ),
)
def test_private_person_library_and_cli_round_trip(
    document_format: Literal["text", "json", "yaml"],
    label: str,
    key: str,
    private_first: str,
    private_last: str,
    public: str,
    signing_profile: Path,
    tmp_path: Path,
    fernet_key: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value = f"{private_first} {private_last}"
    if document_format == "text":
        source = f"{label}: {value}.\r\nPublic example: {public}.\n"
    elif document_format == "json":
        source = json.dumps(
            {key: f"{private_first}\n{private_last}", "public_person": public},
            ensure_ascii=False,
        )
    else:
        source = f'{key}: "{private_first}\\n{private_last}"\npublic_person: {public}\n'

    monkeypatch.setattr("allonym.keystore.get_key", lambda: fernet_key)
    monkeypatch.setattr("allonym.restore.get_all_keys", lambda: [fernet_key])
    monkeypatch.setattr("allonym.cli.get_key", lambda: fernet_key)
    gateway = PrivacyGateway(
        GatewayConfig(
            workspace_dir=tmp_path / "workspace",
            signing_profile_dir=signing_profile,
        )
    )
    pair = gateway.prepare(source, input_format=document_format)
    try:
        assert private_first not in pair.text
        assert private_last not in pair.text
        assert public in pair.text
        assert pair.text.count("[PERSON_1]") == 1
        restored = gateway.restore(pair.text, context=pair.context).text
        if document_format == "text":
            assert restored == source
        else:
            assert parse_structured(restored, document_format) == parse_structured(
                source, document_format
            )
    finally:
        gateway.discard(pair.context)

    suffix = ".txt" if document_format == "text" else f".{document_format}"
    source_path = tmp_path / f"source{suffix}"
    source_path.write_bytes(source.encode("utf-8"))
    output = tmp_path / "cli"
    assert run_cli(
        "prepare", str(source_path), "--input-format", document_format,
        "--signing-profile", str(signing_profile), "--out", str(output),
    ) == 0
    protected = (output / "prompt.txt").read_bytes()
    assert private_first.encode() not in protected
    assert private_last.encode() not in protected
    assert public.encode() in protected
    assert protected.count(b"[PERSON_1]") == 1
    response = tmp_path / f"response{suffix}"
    response.write_bytes(protected)
    restored_path = tmp_path / f"restored{suffix}"
    assert run_cli(
        "restore", str(response), "--route", str(output / "route.json"),
        "--signing-profile", str(signing_profile), "--out", str(restored_path),
    ) == 0
    restored = restored_path.read_bytes().decode("utf-8")
    if document_format == "text":
        assert restored == source
    else:
        assert parse_structured(restored, document_format) == parse_structured(
            source, document_format
        )


@pytest.mark.parametrize(
    ("document_format", "source"),
    (
        ("text", "Private internal person: public example: Fictional Arden"),
        ("json", '{"private_person":false}'),
        ("yaml", "private_person: []\n"),
    ),
)
def test_private_person_refusal_has_no_cli_or_library_payload(
    document_format: Literal["text", "json", "yaml"],
    source: str,
    signing_profile: Path,
    tmp_path: Path,
    fernet_key: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("allonym.keystore.get_key", lambda: fernet_key)
    monkeypatch.setattr("allonym.cli.get_key", lambda: fernet_key)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    gateway = PrivacyGateway(
        GatewayConfig(workspace_dir=workspace, signing_profile_dir=signing_profile)
    )
    with pytest.raises(DetectionError) as failure:
        gateway.prepare(source, input_format=document_format)
    assert failure.value.status == "BLOCKED"
    assert list(workspace.iterdir()) == []

    suffix = ".txt" if document_format == "text" else f".{document_format}"
    source_path = tmp_path / f"source{suffix}"
    source_path.write_text(source, encoding="utf-8")
    output = tmp_path / "cli"
    assert run_cli(
        "prepare", str(source_path), "--input-format", document_format,
        "--signing-profile", str(signing_profile), "--out", str(output),
    ) == 3
    assert not output.exists()
