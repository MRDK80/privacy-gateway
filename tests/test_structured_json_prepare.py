"""Public CLI and Library API coverage for the ADR-438 JSON lifecycle."""

from __future__ import annotations

import hashlib
import io
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from privacy_gateway import DetectionError, GatewayConfig, PrivacyGateway
from tests.conftest import run_cli

_SOURCE = (
    r'{"ru":{"тема":"Папка \"А\"\\Вход","почта":"sam\u0040example.test"},'
    r'"en":[{"email":"sam@example.test","amount":9007199254740993.25},null,true]}'
)
_EMAIL = "sam@example.test"
_SYNTHETIC_SECRET = '{"пароль":"sample-only"}'  # pragma: allowlist secret


@pytest.fixture()
def synthetic_keys(
    monkeypatch: pytest.MonkeyPatch, fernet_key: bytes
) -> None:
    monkeypatch.setattr("privacy_gateway.cli.get_key", lambda: fernet_key)
    monkeypatch.setattr("privacy_gateway.keystore.get_key", lambda: fernet_key)
    monkeypatch.setattr("privacy_gateway.restore.get_all_keys", lambda: [fernet_key])


@pytest.fixture()
def gateway(
    signing_profile: Path, tmp_path: Path, synthetic_keys: None
) -> PrivacyGateway:
    return PrivacyGateway(
        GatewayConfig(signing_profile_dir=signing_profile, workspace_dir=tmp_path)
    )


def test_library_round_trip_preserves_decoded_ru_en_values_and_types(
    gateway: PrivacyGateway,
) -> None:
    prepared = gateway.prepare(_SOURCE, input_format="json")
    try:
        protected = json.loads(prepared.text, parse_float=Decimal)
        assert _EMAIL not in prepared.text
        assert protected["ru"]["почта"] == protected["en"][0]["email"] == "[EMAIL_1]"
        assert protected["ru"]["тема"] == 'Папка "А"\\Вход'
        assert protected["en"][0]["amount"] == Decimal("9007199254740993.25")
        assert protected["en"][1] is None
        assert protected["en"][2] is True

        restored = gateway.restore(prepared.text, context=prepared.context)
        assert json.loads(restored.text, parse_float=Decimal) == json.loads(
            _SOURCE, parse_float=Decimal
        )
        assert "9007199254740993.25" in restored.text
        assert restored.tokens_restored == 1
        assert restored.tokens_missing == 0
    finally:
        gateway.discard(prepared.context)


def test_cli_prepare_and_restore_preserve_operational_json_envelope(
    signing_profile: Path,
    tmp_path: Path,
    synthetic_keys: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "source.json"
    source.write_text(_SOURCE, encoding="utf-8")
    out = tmp_path / "protected"
    assert run_cli(
        "--json", "prepare", str(source), "--input-format", "json",
        "--signing-profile", str(signing_profile), "--out", str(out),
    ) == 0
    operation = json.loads(capsys.readouterr().out)
    assert operation["ok"] is True
    assert operation["result"] == {"status": "ok"}

    route_path = out / "route.json"
    route = json.loads(route_path.read_bytes())
    assert route["format_version"] == "2.1"
    assert route["document_format"] == "json"
    manifest_bytes = (out / "manifest.json").read_bytes()
    assert route["manifest_sha256"] == hashlib.sha256(manifest_bytes).hexdigest()
    assert (out / "route.json.sig").is_file()
    assert _EMAIL.encode() not in manifest_bytes
    protected = (out / "prompt.txt").read_text(encoding="utf-8")
    parsed = json.loads(protected, parse_float=Decimal)
    assert parsed["ru"]["почта"] == parsed["en"][0]["email"] == "[EMAIL_1]"

    response = tmp_path / "response.json"
    response.write_text(protected, encoding="utf-8")
    restored_path = tmp_path / "restored.json"
    assert run_cli(
        "--json", "restore", str(response), "--route", str(route_path),
        "--signing-profile", str(signing_profile), "--out", str(restored_path),
    ) == 0
    operation = json.loads(capsys.readouterr().out)
    assert operation["ok"] is True
    assert operation["result"] == {"status": "ok", "output_path": str(restored_path)}
    assert json.loads(restored_path.read_bytes(), parse_float=Decimal) == json.loads(
        source.read_bytes(), parse_float=Decimal
    )


def test_cli_stdin_mode_accepts_a_scalar_and_reports_selector(
    signing_profile: Path,
    tmp_path: Path,
    synthetic_keys: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with io.TextIOWrapper(io.BytesIO(b'1e+4000'), encoding="utf-8") as stdin:
        monkeypatch.setattr(sys, "stdin", stdin)
        assert run_cli(
            "prepare", "-", "--input-format", "json",
            "--signing-profile", str(signing_profile), "--out", str(tmp_path),
        ) == 0
    assert (tmp_path / "prompt.txt").read_bytes() == b"1e+4000"
    capsys.readouterr()

    assert run_cli("--describe") == 0
    catalog = json.loads(capsys.readouterr().out)
    prepare = next(command for command in catalog["commands"]
                   if command["id"] == "prepare")
    selector = next(argument for argument in prepare["arguments"]
                    if argument["name"] == "input_format")
    assert selector["option_strings"] == ["--input-format"]
    assert set(selector["choices"]) == {"text", "json", "yaml"}
    assert selector["required"] is False


def test_default_mode_is_text_even_for_valid_json_input(
    signing_profile: Path, tmp_path: Path, synthetic_keys: None
) -> None:
    source = tmp_path / "source.txt"
    source.write_text(' { "status": true } ', encoding="utf-8")
    out = tmp_path / "protected"
    assert run_cli(
        "--json", "prepare", str(source),
        "--signing-profile", str(signing_profile), "--out", str(out),
    ) == 0
    route = json.loads((out / "route.json").read_bytes())
    assert route["format_version"] == "2.0"
    assert "document_format" not in route
    assert (out / "prompt.txt").read_bytes() == source.read_bytes()


@pytest.mark.parametrize(
    ("source", "error"),
    [
        (br'{"items":[{"x":0,"\u0078":1}]}', "input_error"),
        (b'\xef\xbb\xbf{}', "input_error"),
        (b'{"value":"\xff"}', "input_error"),
        (b"NaN", "input_error"),
        (b'"\\ud800"', "input_error"),
        (b"[" * 65 + b"0" + b"]" * 65, "input_error"),
        (b'{"sam@example.test":"value"}', "blocked"),
        (_SYNTHETIC_SECRET.encode("utf-8"), "blocked"),
        (b'{"status":"[EMAIL_1]"}', "blocked"),
        (b'{"[EMAIL_1]":"value"}', "blocked"),
    ],
)
def test_json_refusal_has_safe_error_and_no_artifacts(
    source: bytes,
    error: str,
    signing_profile: Path,
    tmp_path: Path,
    synthetic_keys: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source_path = tmp_path / "in.json"
    source_path.write_bytes(source)
    out = tmp_path / "out"
    assert run_cli(
        "--json", "prepare", str(source_path), "--input-format", "json",
        "--signing-profile", str(signing_profile), "--out", str(out),
    ) == 3
    captured = capsys.readouterr()
    assert captured.err == ""
    operation = json.loads(captured.out)
    assert operation["ok"] is False
    assert operation["error"]["code"] == error
    assert _EMAIL not in captured.out
    assert "sample-only" not in captured.out
    assert not out.exists()


def test_json_directory_is_rejected_without_opening_it(
    signing_profile: Path,
    tmp_path: Path,
    synthetic_keys: None,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "input.json"
    source.mkdir()
    out = tmp_path / "protected"

    def must_not_open(*args: object, **kwargs: object) -> None:
        pytest.fail("A non-regular JSON source must be rejected before opening")

    monkeypatch.setattr("privacy_gateway.input_parser.Path.open", must_not_open)
    assert run_cli(
        "--json", "prepare", str(source), "--input-format", "json",
        "--signing-profile", str(signing_profile), "--out", str(out),
    ) == 3
    captured = capsys.readouterr()
    assert captured.err == ""
    operation = json.loads(captured.out)
    assert operation["error"]["code"] == "input_error"
    assert source.name not in captured.out
    assert not out.exists()


def test_library_routing_denial_cleans_workspace(
    signing_profile: Path, tmp_path: Path, synthetic_keys: None
) -> None:
    workspace = tmp_path / "work"
    workspace.mkdir()
    routing = tmp_path / "routing.yaml"
    routing.write_text("rules:\n  tokenize: [PHONE]\n", encoding="utf-8")
    gateway = PrivacyGateway(GatewayConfig(
        signing_profile_dir=signing_profile,
        workspace_dir=workspace,
        routing_config_path=routing,
    ))
    with pytest.raises(DetectionError) as failure:
        gateway.prepare('{"email":"sam@example.test"}', input_format="json")
    assert failure.value.status == "BLOCKED"
    assert _EMAIL not in str(failure.value)
    assert list(workspace.iterdir()) == []


def test_independent_validation_blocks_a_detector_miss(
    gateway: PrivacyGateway, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "privacy_gateway.detector.detect_with_model_spans",
        lambda *args, **kwargs: ([], set()),
    )
    with pytest.raises(DetectionError) as failure:
        gateway.prepare('{"email":"sam@example.test"}', input_format="json")
    assert failure.value.status == "BLOCKED"
    assert _EMAIL not in str(failure.value)
    assert list(tmp_path.iterdir()) == []


def test_dictionary_span_follows_original_unicode_offsets(
    signing_profile: Path, tmp_path: Path, synthetic_keys: None
) -> None:
    config = tmp_path / "entities.yaml"
    config.write_text("dictionary: {PERSON: [Synthetic Person]}\n", encoding="utf-8")
    gateway = PrivacyGateway(GatewayConfig(
        signing_profile_dir=signing_profile,
        workspace_dir=tmp_path,
        entities_config_path=config,
    ))
    source = '{"text":"İ Synthetic Person!"}'
    prepared = gateway.prepare(source, input_format="json")
    try:
        assert json.loads(prepared.text) == {"text": "İ [PERSON_1]!"}
        restored = gateway.restore(prepared.text, context=prepared.context)
        assert json.loads(restored.text) == json.loads(source)
    finally:
        gateway.discard(prepared.context)


@pytest.fixture()
def financial_gateway(
    signing_profile: Path, tmp_path: Path, synthetic_keys: None
) -> PrivacyGateway:
    config = tmp_path / "entities.yaml"
    config.write_text("financial_identifiers: true\n", encoding="utf-8")
    return PrivacyGateway(GatewayConfig(
        signing_profile_dir=signing_profile,
        workspace_dir=tmp_path,
        entities_config_path=config,
    ))


def test_financial_sibling_evidence_is_local_and_round_trips(
    financial_gateway: PrivacyGateway,
) -> None:
    source = (
        '{"ru":{"ИНН":"0173123456","Номер заказа":"0173123456"},'
        '"en":[{"ABA routing number":"014301009","Account number":"0000 7812"},'
        '{"Sort code":"00-12-34","Account number":"00001234"}]}'
    )
    prepared = financial_gateway.prepare(source, input_format="json")
    try:
        protected = json.loads(prepared.text)
        assert protected["ru"] == {
            "ИНН": "[RUINN_1]",
            "Номер заказа": "0173123456",
        }
        us, uk = protected["en"]
        assert us == {
            "ABA routing number": "[USABA_1]",
            "Account number": "[USACCOUNT_1]",
        }
        assert uk == {"Sort code": "[UKSORT_1]", "Account number": "[UKACCOUNT_1]"}
        restored = financial_gateway.restore(prepared.text, context=prepared.context)
        assert json.loads(restored.text) == json.loads(source)
    finally:
        financial_gateway.discard(prepared.context)


@pytest.mark.parametrize(
    "source",
    [
        '{"БИК":"049999987","р/с":40702810100000123456}',
        '{"Bank country":"US","Sort code":"00-12-34","Account number":"00001234"}',
        '{"Bank country":"US","payment":{"US bank account number":{"id":1234}}}',
    ],
)
def test_financial_type_or_context_mismatch_blocks_document(
    financial_gateway: PrivacyGateway, source: str
) -> None:
    with pytest.raises(DetectionError) as failure:
        financial_gateway.prepare(source, input_format="json")
    assert failure.value.status == "BLOCKED"
    assert source not in str(failure.value)


def test_json_blocks_partially_overlapped_dictionary_span(
    signing_profile: Path, tmp_path: Path, synthetic_keys: None
) -> None:
    config = tmp_path / "entities.yaml"
    config.write_text("dictionary:\n  PERSON: [Synthetic sam]\n", encoding="utf-8")
    workspace = tmp_path / "work"
    workspace.mkdir()
    gateway = PrivacyGateway(GatewayConfig(
        signing_profile_dir=signing_profile,
        workspace_dir=workspace,
        entities_config_path=config,
    ))
    with pytest.raises(DetectionError) as failure:
        gateway.prepare('{"name":"Synthetic sam@example.test"}', input_format="json")
    assert failure.value.status == "BLOCKED"
    assert not list(workspace.iterdir())
