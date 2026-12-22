"""Synthetic positive, negative and boundary cases for ADR-519."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import pytest

from privacy_gateway import GatewayConfig, PrivacyGateway
from privacy_gateway.detector import DetectorConfig, detect_entities
from privacy_gateway.json_prepare import ProtectionError, protect_document
from privacy_gateway.models import EntityType, ProcessingStatus
from privacy_gateway.pipeline import PipelineResult, _protect_text
from privacy_gateway.routing import RoutingConfig
from privacy_gateway.structured_document import parse_structured
from tests.conftest import run_cli


@pytest.mark.parametrize(
    "label",
    ("Private internal contract", "Секретный internal contract", "Внутренний документ"),
)
def test_text_document_value_is_one_complete_finding(label: str) -> None:
    value = "ДГ-А-\n  14"
    text = f"{label}: {value}\nPublic tutorial: ДГ-А-example"
    findings = detect_entities(text, DetectorConfig())
    documents = [item for item in findings if item.entity_type == EntityType.DOCUMENT]
    assert len(documents) == 1
    assert text[documents[0].start : documents[0].end] == value

    protected = _protect_text(text, DetectorConfig(), RoutingConfig())
    assert not isinstance(protected, PipelineResult)
    assert protected.text == f"{label}: [DOCUMENT_1]\nPublic tutorial: ДГ-А-example"


def test_text_document_stops_at_blank_line() -> None:
    text = "Private document: DOC-A-\n  14\n\n  Public note: DOC-A-example"
    findings = detect_entities(text, DetectorConfig())
    documents = [item for item in findings if item.entity_type == EntityType.DOCUMENT]
    assert len(documents) == 1
    assert text[documents[0].start : documents[0].end] == "DOC-A-\n  14"
    protected = _protect_text(text, DetectorConfig(), RoutingConfig())
    assert not isinstance(protected, PipelineResult)
    assert protected.text == (
        "Private document: [DOCUMENT_1]\n\n  Public note: DOC-A-example"
    )


@pytest.mark.parametrize(
    "label", ("Public tutorial", "Публичный пример", "Private metric")
)
def test_public_or_other_context_does_not_protect_document_shape(label: str) -> None:
    text = f"{label}: ДГ-А-14."
    protected = _protect_text(text, DetectorConfig(), RoutingConfig())
    assert not isinstance(protected, PipelineResult)
    assert protected.text == text


@pytest.mark.parametrize("document_format", ("json", "yaml"))
@pytest.mark.parametrize("field", ("private_doc", "внутр_док"))
def test_structured_document_field_protects_complete_scalar(
    document_format: Literal["json", "yaml"], field: str
) -> None:
    source = {field: "ДГ-А-\n14", "public_document": "ДГ-А-example", "count": 2}
    text = json.dumps(source, ensure_ascii=False)
    parsed = parse_structured(text, document_format)  # JSON syntax is valid YAML here.
    protected = protect_document(
        parsed, DetectorConfig(), RoutingConfig(), document_format
    )
    output = parse_structured(protected.text, document_format)
    assert isinstance(parsed, dict)
    assert isinstance(output, dict)
    assert output[field] == "[DOCUMENT_1]"
    assert output["public_document"] == "ДГ-А-example"
    assert output["count"] == parsed["count"]
    assert protected.originals == [source[field]]


@pytest.mark.parametrize("document_format", ("json", "yaml"))
def test_structured_document_nonstring_refused(
    document_format: Literal["json", "yaml"],
) -> None:
    parsed = parse_structured('{"private_doc":42}', document_format)
    with pytest.raises(ProtectionError):
        protect_document(parsed, DetectorConfig(), RoutingConfig(), document_format)


@pytest.mark.parametrize("document_format", ("json", "yaml"))
def test_structured_public_near_match_fields_stay_unchanged(
    document_format: Literal["json", "yaml"],
) -> None:
    source = {
        "public_doc": "DOC-A-14",
        "private_docs": "DOC-A-14",
        "document": "DOC-A-14",
    }
    parsed = parse_structured(json.dumps(source), document_format)
    protected = protect_document(
        parsed, DetectorConfig(), RoutingConfig(), document_format
    )
    assert parse_structured(protected.text, document_format) == parsed
    assert protected.records == []


def test_marked_document_cannot_hide_keyword_secret() -> None:
    text = "Private document: password=synthetic-secret"  # pragma: allowlist secret
    result = _protect_text(text, DetectorConfig(), RoutingConfig())
    assert isinstance(result, PipelineResult)
    assert result.status == ProcessingStatus.BLOCKED


def test_structured_marked_document_cannot_hide_keyword_secret() -> None:
    parsed = parse_structured(
        '{"private_doc":"password=synthetic-secret"}', "json"
    )
    with pytest.raises(ProtectionError):
        protect_document(parsed, DetectorConfig(), RoutingConfig())


def test_blocked_routing_inside_text_document_remains_blocked() -> None:
    text = "Private document: reviewer@example.test"
    routing = RoutingConfig(block_unconditionally=["EMAIL"])
    result = _protect_text(text, DetectorConfig(), routing)
    assert isinstance(result, PipelineResult)
    assert result.status == ProcessingStatus.BLOCKED


@pytest.mark.parametrize("document_format", ("json", "yaml"))
def test_blocked_routing_inside_structured_document_remains_blocked(
    document_format: Literal["json", "yaml"],
) -> None:
    parsed = parse_structured(
        '{"private_doc":"reviewer@example.test"}', document_format
    )
    routing = RoutingConfig(block_unconditionally=["EMAIL"])
    with pytest.raises(ProtectionError):
        protect_document(parsed, DetectorConfig(), routing, document_format)


@pytest.mark.parametrize("document_format", ("text", "json", "yaml"))
@pytest.mark.parametrize("language", ("RU", "EN"))
def test_library_and_cli_document_round_trip(
    document_format: Literal["text", "json", "yaml"],
    language: Literal["RU", "EN"],
    signing_profile: Path,
    tmp_path: Path,
    fernet_key: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = "ДГ-А-14" if language == "RU" else "DOC-A-14"
    public = "ДГ-А-example" if language == "RU" else "DOC-A-example"
    label = "Внутренний документ" if language == "RU" else "Private document"
    field = "внутр_док" if language == "RU" else "private_doc"
    if document_format == "text":
        source = f"{label}: {target}.\nPublic tutorial: {public}"
    elif document_format == "json":
        source = json.dumps(
            {field: target, "public_document": public}, ensure_ascii=False
        )
    else:
        source = f"{field}: {target}\npublic_document: {public}\n"
    monkeypatch.setattr("privacy_gateway.keystore.get_key", lambda: fernet_key)
    monkeypatch.setattr("privacy_gateway.restore.get_all_keys", lambda: [fernet_key])
    monkeypatch.setattr("privacy_gateway.cli.get_key", lambda: fernet_key)
    gateway = PrivacyGateway(
        GatewayConfig(
            workspace_dir=tmp_path / "workspace",
            signing_profile_dir=signing_profile,
        )
    )
    pair = gateway.prepare(source, input_format=document_format)
    try:
        assert target not in pair.text
        assert public in pair.text
        assert "[DOCUMENT_1]" in pair.text
        restored = gateway.restore(pair.text, context=pair.context).text
        if document_format == "text":
            assert restored == source
        else:
            assert parse_structured(restored, document_format) == parse_structured(
                source, document_format
            )
    finally:
        gateway.discard(pair.context)

    suffix = "." + ("txt" if document_format == "text" else document_format)
    source_path = tmp_path / f"source{suffix}"
    source_path.write_text(source, encoding="utf-8")
    output = tmp_path / "cli"
    assert run_cli(
        "prepare", str(source_path), "--input-format", document_format,
        "--signing-profile", str(signing_profile), "--out", str(output),
    ) == 0
    protected = (output / "prompt.txt").read_text(encoding="utf-8")
    assert target not in protected
    assert public in protected
    response = tmp_path / f"response{suffix}"
    response.write_text(protected, encoding="utf-8")
    restored_path = tmp_path / f"restored{suffix}"
    assert run_cli(
        "restore", str(response), "--route", str(output / "route.json"),
        "--signing-profile", str(signing_profile), "--out", str(restored_path),
    ) == 0
    restored = restored_path.read_text(encoding="utf-8")
    if document_format == "text":
        assert restored == source
    else:
        assert parse_structured(restored, document_format) == parse_structured(
            source, document_format
        )
