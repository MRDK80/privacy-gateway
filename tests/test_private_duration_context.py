"""Synthetic regression coverage for explicitly marked private durations."""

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
        ("Private internal response time", "17 days", "4 hours"),
        ("Секретный internal response time", "17 дней", "4 часа"),
    ),
)
def test_private_duration_text_keeps_public_neighbor_and_punctuation(
    label: str, value: str, public: str
) -> None:
    source = f"{label}: {value}.\r\nPublic tutorial: {public}.\n"

    findings = detect_entities(source, DetectorConfig())
    assert [(item.entity_type, source[item.start:item.end]) for item in findings] == [
        (EntityType.DURATION, value)
    ]
    protected = _protect_text(source, DetectorConfig(), RoutingConfig())

    assert not isinstance(protected, PipelineResult)
    assert protected.text == f"{label}: [DURATION_1].\r\nPublic tutorial: {public}.\n"
    assert protected.originals == [value]


@pytest.mark.parametrize("document_format", ("json", "yaml"))
@pytest.mark.parametrize(
    ("field", "value", "public"),
    (
        ("секретный_срок", "17 days", "4 hours"),
        ("внутр_срок", "17 дней", "4 часа"),
    ),
)
def test_private_duration_structured_preserves_public_neighbor(
    document_format: Literal["json", "yaml"], field: str, value: str, public: str,
) -> None:
    if document_format == "json":
        source = json.dumps({"report": {field: value, "public_duration": public}})
    else:
        source = f'report:\n  {field}: "{value}"\n  public_duration: "{public}"\n'

    protected = protect_document(
        parse_structured(source, document_format),
        DetectorConfig(),
        RoutingConfig(),
        document_format,
    )

    assert parse_structured(protected.text, document_format) == {
        "report": {field: "[DURATION_1]", "public_duration": public}
    }
    assert protected.originals == [value]


@pytest.mark.parametrize("document_format", ("json", "yaml"))
@pytest.mark.parametrize("value", ("0", "false", "null", "[]", "{}"))
def test_private_duration_structured_rejects_nonstring_values(
    document_format: Literal["json", "yaml"], value: str,
) -> None:
    parsed = parse_structured(f'{{"внутр_срок":{value}}}', document_format)

    with pytest.raises(ProtectionError):
        protect_document(parsed, DetectorConfig(), RoutingConfig(), document_format)


@pytest.mark.parametrize(
    "source", ("Public tutorial: 17 days.", "Публичный пример: 17 дней.")
)
def test_public_duration_does_not_infer_privacy(source: str) -> None:
    protected = _protect_text(source, DetectorConfig(), RoutingConfig())

    assert not isinstance(protected, PipelineResult)
    assert protected.text == source
    assert protected.originals == []


@pytest.mark.parametrize("fmt", ("text", "json", "yaml"))
@pytest.mark.parametrize(
    ("label", "key", "value", "public"),
    (
        ("Private duration", "секретный_срок", "17 days", "4 hours"),
        ("Внутренний срок реакции", "внутр_срок", "17 дней", "4 часа"),
    ),
)
def test_duration_cli_and_library_round_trip(
    fmt: Literal["text", "json", "yaml"], label: str, key: str, value: str, public: str,
    signing_profile: Path, tmp_path: Path, fernet_key: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if fmt == "text":
        source = f"{label}: {value}.\r\nPublic tutorial: {public}.\n"
    elif fmt == "json":
        source = json.dumps({key: value + "\nunits", "public_duration": public})
    else:
        source = f'{key}: "{value}\\nunits"\npublic_duration: "{public}"\n'
    monkeypatch.setattr("allonym.keystore.get_key", lambda: fernet_key)
    monkeypatch.setattr("allonym.restore.get_all_keys", lambda: [fernet_key])
    monkeypatch.setattr("allonym.cli.get_key", lambda: fernet_key)
    gateway = PrivacyGateway(GatewayConfig(
        workspace_dir=tmp_path / "workspace", signing_profile_dir=signing_profile,
    ))
    pair = gateway.prepare(source, input_format=fmt)
    try:
        assert "[DURATION_1]" in pair.text
        assert value not in pair.text and public in pair.text
        restored = gateway.restore(pair.text, context=pair.context).text
        if fmt == "text":
            assert restored == source
        else:
            assert parse_structured(restored, fmt) == parse_structured(source, fmt)
    finally:
        gateway.discard(pair.context)
    source_path = tmp_path / "input.txt"
    source_path.write_bytes(source.encode("utf-8"))
    out = tmp_path / "prepared"
    assert run_cli(
        "prepare", str(source_path), "--input-format", fmt,
        "--signing-profile", str(signing_profile), "--out", str(out),
    ) == 0
    protected = (out / "prompt.txt").read_bytes()
    assert b"[DURATION_1]" in protected
    assert value.encode() not in protected and public.encode() in protected
    response = tmp_path / "response.txt"
    response.write_bytes(protected)
    restored_path = tmp_path / "restored.txt"
    assert run_cli(
        "restore", str(response), "--route", str(out / "route.json"),
        "--signing-profile", str(signing_profile), "--out", str(restored_path),
    ) == 0
    restored = restored_path.read_bytes().decode("utf-8")
    if fmt == "text":
        assert restored == source
    else:
        assert parse_structured(restored, fmt) == parse_structured(source, fmt)


@pytest.mark.parametrize("fmt", ("text", "json", "yaml"))
@pytest.mark.parametrize(
    ("value", "routing"),
    (
        ("public tutorial: 17 days", RoutingConfig()),
        ("private internal person: Fictional Arden", RoutingConfig()),
        ("17 days", RoutingConfig(tokenize_types=["PERSON"])),
        ("2001:db8::1", RoutingConfig()),
    ),
)
def test_duration_refuses_conflicts_or_existing_blocks(
    fmt: Literal["text", "json", "yaml"], value: str, routing: RoutingConfig,
) -> None:
    if fmt == "text":
        result = _protect_text(f"Private duration: {value}", DetectorConfig(), routing)
        assert isinstance(result, PipelineResult)
        assert result.status == ProcessingStatus.BLOCKED
        assert result.prompt_path is None
    else:
        source = parse_structured(json.dumps({"внутр_срок": value}), fmt)
        with pytest.raises(ProtectionError):
            protect_document(source, DetectorConfig(), routing, fmt)


def test_duration_refusal_creates_no_cli_or_library_payload(
    signing_profile: Path, tmp_path: Path, fernet_key: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("allonym.keystore.get_key", lambda: fernet_key)
    monkeypatch.setattr("allonym.cli.get_key", lambda: fernet_key)
    source = '{"внутр_срок": 0}'
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    gateway = PrivacyGateway(GatewayConfig(
        workspace_dir=workspace, signing_profile_dir=signing_profile,
    ))
    with pytest.raises(DetectionError) as failure:
        gateway.prepare(source, input_format="json")
    assert failure.value.status == "BLOCKED"
    assert list(workspace.iterdir()) == []
    source_path = tmp_path / "input.json"
    source_path.write_text(source, encoding="utf-8")
    out = tmp_path / "prepared"
    assert run_cli(
        "prepare", str(source_path), "--input-format", "json",
        "--signing-profile", str(signing_profile), "--out", str(out),
    ) == 3
    assert not out.exists()


@pytest.mark.parametrize("field", ("private_duration", "internal_duration"))
def test_duration_english_fields_preserve_key_validation(field: str) -> None:
    from allonym.detector import private_field_type

    assert private_field_type(field) == EntityType.DURATION
    source = parse_structured(json.dumps({field: "17 days"}), "json")
    with pytest.raises(ProtectionError, match="Independent validation"):
        protect_document(source, DetectorConfig(), RoutingConfig())


def test_duration_ascii_activation_preserves_existing_metric_conflict_check() -> None:
    duration = "Private duratıon: 17 days"
    assert detect_entities(duration, DetectorConfig()) == []
    result = _protect_text(
        f"Private metric: {duration}", DetectorConfig(), RoutingConfig()
    )
    assert isinstance(result, PipelineResult)
    assert result.status == ProcessingStatus.BLOCKED


def test_duration_and_metric_keep_distinct_tokens_for_the_same_value() -> None:
    source = "Private metric: 17 days.\nPrivate duration: 17 days."
    protected = _protect_text(source, DetectorConfig(), RoutingConfig())
    assert not isinstance(protected, PipelineResult)
    assert protected.text == (
        "Private metric: [METRIC_1].\nPrivate duration: [DURATION_1]."
    )
