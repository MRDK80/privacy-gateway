"""Public YAML prepare/restore coverage for ADR-440."""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
from pathlib import Path

import pytest

from privacy_gateway import DetectionError, GatewayConfig, PrivacyGateway, RestoreError
from privacy_gateway.artifact_signing import (
    ArtifactIntegrityError,
    sign_route,
    signature_path,
)
from privacy_gateway.artifact_signing import signing_profile as signing_profile_for_test
from privacy_gateway.json_document import JsonNumber
from privacy_gateway.models import ConfigurationError
from privacy_gateway.restore import restore_text
from privacy_gateway.yaml_document import parse_yaml_document
from tests.conftest import run_cli

_EMAIL = "sam@example.com"
_INN = "0173123456"
_SECRET = "password: sample-only"  # pragma: allowlist secret


@pytest.fixture()
def source() -> str:
    root = Path(__file__).resolve().parents[1]
    adr = (root / "docs" / "ADR-440-structured-yaml.md").read_text(encoding="utf-8")
    match = re.search(r"```yaml\n(.*?)\n```", adr, re.S)
    assert match is not None
    return match.group(1) + '\nunicode: "А\x85B\u2028В\u2029C"\n'


@pytest.fixture()
def financial_config(tmp_path: Path) -> Path:
    config = tmp_path / "entities.yaml"
    config.write_text("financial_identifiers: true\n", encoding="utf-8")
    return config


@pytest.fixture(autouse=True)
def synthetic_keys(monkeypatch: pytest.MonkeyPatch, fernet_key: bytes) -> None:
    monkeypatch.setattr("privacy_gateway.cli.get_key", lambda: fernet_key)
    monkeypatch.setattr("privacy_gateway.keystore.get_key", lambda: fernet_key)
    monkeypatch.setattr("privacy_gateway.restore.get_all_keys", lambda: [fernet_key])


@pytest.fixture()
def gateway(
    tmp_path: Path, signing_profile: Path, financial_config: Path
) -> PrivacyGateway:
    return PrivacyGateway(
        GatewayConfig(
            workspace_dir=tmp_path / "workspace",
            signing_profile_dir=signing_profile,
            entities_config_path=financial_config,
        )
    )


def _assert_protected(text: str) -> None:
    assert _EMAIL not in text
    assert _INN not in text
    assert "\x85" not in text and "\u2028" not in text and "\u2029" not in text
    tree = parse_yaml_document(text)
    assert tree == {
        "ru": {
            "описание": 'Папка "А"\\Вход\nСвязь с командой',
            "почта": "[EMAIL_1]",
            "ИНН": "[RUINN_1]",
        },
        "en": [
            {
                "contact": "[EMAIL_1]",
                "amount": JsonNumber("9007199254740993.25"),
                "enabled": True,
                "note": None,
            }
        ],
        "unicode": "А\x85B\u2028В\u2029C",
    }


def test_library_ru_en_round_trip(gateway: PrivacyGateway, source: str) -> None:
    prepared = gateway.prepare(source, input_format="yaml")
    try:
        _assert_protected(prepared.text)
        restored = gateway.restore(prepared.text, context=prepared.context)
        assert parse_yaml_document(restored.text) == parse_yaml_document(source)
        assert restored.tokens_restored == 2
        assert restored.tokens_missing == 0
    finally:
        gateway.discard(prepared.context)


def test_escaped_yaml_values_remain_valid_wire_yaml(gateway: PrivacyGateway) -> None:
    source = r'field: "a\x7f\x80\x9f\ufffe\uffff"'
    wire = r'{"field":"a\u007f\u0080\u009f\ufffe\uffff"}'
    prepared = gateway.prepare(source, input_format="yaml")
    try:
        assert prepared.text == wire
        restored = gateway.restore(source, context=prepared.context)
        assert restored.text == wire
        assert parse_yaml_document(restored.text) == parse_yaml_document(source)
    finally:
        gateway.discard(prepared.context)


def test_cli_ru_en_round_trip_and_signed_route(
    signing_profile: Path,
    tmp_path: Path,
    financial_config: Path,
    source: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    document = tmp_path / "source.yaml"
    document.write_text(source, encoding="utf-8")
    protected_dir = tmp_path / "protected"
    auth = ("--signing-profile", str(signing_profile))
    assert (
        run_cli(
            "--json",
            "prepare",
            str(document),
            "--input-format",
            "yaml",
            "--config",
            str(financial_config),
            "--out",
            str(protected_dir),
            *auth,
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["result"] == {"status": "ok"}
    route = protected_dir / "route.json"
    manifest = (protected_dir / "manifest.json").read_bytes()
    signed = json.loads(route.read_bytes())
    assert signed["format_version"] == "2.2"
    assert signed["document_format"] == "yaml"
    assert signed["manifest_sha256"] == hashlib.sha256(manifest).hexdigest()
    assert _EMAIL.encode() not in manifest and _INN.encode() not in manifest

    protected = (protected_dir / "prompt.txt").read_text(encoding="utf-8")
    _assert_protected(protected)
    response = tmp_path / "response.yml"
    response.write_text(protected, encoding="utf-8")
    restored = tmp_path / "restored.yaml"
    assert (
        run_cli(
            "--json",
            "restore",
            str(response),
            "--route",
            str(route),
            "--out",
            str(restored),
            *auth,
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["result"]["status"] == "ok"
    assert parse_yaml_document(restored.read_text(encoding="utf-8")) == (
        parse_yaml_document(source)
    )

    # A transport convention cannot switch the authenticated handler to JSON.
    wrong_suffix = response.with_suffix(".json")
    wrong_suffix.write_text(protected, encoding="utf-8")
    unexpected = tmp_path / "unexpected.yaml"
    assert (
        run_cli(
            "--json",
            "restore",
            str(wrong_suffix),
            "--route",
            str(route),
            "--out",
            str(unexpected),
            *auth,
        )
        == 3
    )
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "input_error"
    assert not unexpected.exists()


def test_cli_yaml_from_stdin_and_scalar_root(
    signing_profile: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = b"1e+4000\n"
    with io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8") as stdin:
        monkeypatch.setattr(sys, "stdin", stdin)
        assert (
            run_cli(
                "prepare",
                "-",
                "--input-format",
                "yaml",
                "--signing-profile",
                str(signing_profile),
                "--out",
                str(tmp_path),
            )
            == 0
        )
    assert (tmp_path / "prompt.txt").read_bytes() == b"1e+4000"


@pytest.mark.parametrize(
    ("document", "error"),
    [
        ('a: one\n"\\x61": duplicate', "input_error"),
        ("a: &node once\nb: *node", "input_error"),
        ("value: !!str 7", "input_error"),
        ("%PGW reserved\n---\nvalue", "input_error"),
        ('"<<": value', "input_error"),
        ("first\n---\nsecond", "input_error"),
        ("value: ON", "input_error"),
        (r'"invalid\U00110000"', "input_error"),
        (r'"invalid\UFFFFFFFF"', "input_error"),
        ("\ufeffvalue: ok", "input_error"),
        ("value: " + "[" * 65 + "null" + "]" * 65, "input_error"),
        ('"sam@example.com": value', "blocked"),
        (_SECRET, "blocked"),
        ('БИК: "049999987"\nр/с: 40702810100000123456', "blocked"),
    ],
)
def test_yaml_refusals_do_not_publish(
    document: str,
    error: str,
    signing_profile: Path,
    tmp_path: Path,
    financial_config: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "in.yaml"
    path.write_text(document, encoding="utf-8")
    out = tmp_path / "out"
    assert (
        run_cli(
            "--json",
            "prepare",
            str(path),
            "--input-format",
            "yaml",
            "--config",
            str(financial_config),
            "--signing-profile",
            str(signing_profile),
            "--out",
            str(out),
        )
        == 3
    )
    captured = capsys.readouterr()
    assert not captured.err
    assert json.loads(captured.out)["error"]["code"] == error
    assert _EMAIL not in captured.out
    assert "sample-only" not in captured.out
    assert not out.exists()


def test_yaml_prepare_checks_restore_size_before_key_access(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from privacy_gateway import json_document

    monkeypatch.setattr(json_document, "MAX_JSON_BYTES", 128)
    gateway = PrivacyGateway(GatewayConfig(workspace_dir=tmp_path))
    # Raw UTF-8 fits (2 bytes per separator), but emitted escapes need six each.
    with pytest.raises(DetectionError, match="Invalid YAML input"):
        gateway.prepare('value: "' + "\x85" * 25 + '"', input_format="yaml")
    assert not list(tmp_path.iterdir())


def test_yaml_restore_rejects_untrusted_tags_and_malformed_tokens(
    gateway: PrivacyGateway,
) -> None:
    prepared = gateway.prepare(f"email: {_EMAIL}", input_format="yaml")
    try:
        for invalid in ("value: !!str 42", r'"\U00110000"', r'"\UFFFFFFFF"'):
            with pytest.raises(RestoreError):
                gateway.restore(invalid, context=prepared.context)
        with pytest.raises(RestoreError):
            gateway.restore('email: "[[EMAIL_1]]"', context=prepared.context)
        with pytest.raises(RestoreError):
            gateway.restore('"[EMAIL_1]": value', context=prepared.context)

        restored = gateway.restore('email: "[EMAIL_1]"', context=prepared.context)
        assert parse_yaml_document(restored.text) == {"email": _EMAIL}
    finally:
        gateway.discard(prepared.context)


def test_signed_yaml_route_rejects_mismatched_selector_and_legacy(
    signing_profile: Path,
    tmp_path: Path,
) -> None:
    document = tmp_path / "source.yaml"
    document.write_text("display: synthetic", encoding="utf-8")
    out = tmp_path / "protected"
    assert (
        run_cli(
            "prepare",
            str(document),
            "--input-format",
            "yaml",
            "--out",
            str(out),
            "--signing-profile",
            str(signing_profile),
        )
        == 0
    )
    route = out / "route.json"
    with pytest.raises(ConfigurationError):
        restore_text(
            "null", route, signing_profile_dir=signing_profile, legacy_unsigned=True
        )
    data = json.loads(route.read_bytes())
    data["document_format"] = "json"
    raw = json.dumps(data).encode("utf-8")
    route.write_bytes(raw)
    signature_path(route).write_bytes(
        sign_route(signing_profile_for_test(signing_profile, out), raw)
    )
    with pytest.raises(ArtifactIntegrityError):
        restore_text("null", route, signing_profile_dir=signing_profile)
