"""Synthetic signed-pair, replay, and strict restore matrix for #518."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from privacy_gateway import (
    GatewayConfig,
    IntegrityError,
    PrivacyGateway,
    StrictTokenError,
)
from privacy_gateway.artifact_signing import signature_path
from privacy_gateway.structured_document import DocumentFormat
from privacy_gateway.yaml_document import parse_yaml_document
from tests.conftest import run_cli


@pytest.mark.parametrize(
    ("document_format", "source", "suffix"),
    [
        ("text", "RU: owner@example.test\nEN: owner@example.test\n", ".txt"),
        (
            "json",
            '{"ru":"owner@example.test","en":["owner@example.test",7,true,null]}',
            ".json",
        ),
        (
            "yaml",
            "ru: owner@example.test\nen:\n  - owner@example.test\n  - 7\n",
            ".yaml",
        ),
    ],
)
def test_signed_pair_replay_and_refusal_per_format(
    document_format: DocumentFormat,
    source: str,
    suffix: str,
    signing_profile: Path,
    tmp_path: Path,
    fernet_key: bytes,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An intact pair replays; strict/tampered attempts reveal no source values."""
    monkeypatch.setattr("privacy_gateway.keystore.get_key", lambda: fernet_key)
    monkeypatch.setattr("privacy_gateway.restore.get_all_keys", lambda: [fernet_key])
    gateway = PrivacyGateway(
        GatewayConfig(
            workspace_dir=tmp_path / "workspace",
            signing_profile_dir=signing_profile,
        )
    )
    pair = gateway.prepare(source, input_format=document_format)
    try:
        assert "owner@example.test" not in pair.text
        route_path = pair.context._route_path
        manifest_path = route_path.with_name("manifest.json")
        assert b"owner@example.test" not in manifest_path.read_bytes()
        assert b"owner@example.test" not in route_path.read_bytes()
        route = json.loads(route_path.read_bytes())
        assert route["manifest_sha256"] == hashlib.sha256(
            manifest_path.read_bytes()
        ).hexdigest()
        assert len(signature_path(route_path).read_bytes()) == 101

        for _ in range(2):
            restored = gateway.restore(pair.text, context=pair.context).text
            if document_format == "text":
                assert restored == source
            elif document_format == "json":
                assert json.loads(restored) == json.loads(source)
            else:
                assert parse_yaml_document(restored) == parse_yaml_document(source)

        unknown = (
            "[EMAIL_99]"
            if document_format == "text"
            else '{"unknown":"[EMAIL_99]"}'
        )
        with pytest.raises(StrictTokenError) as strict_failure:
            gateway.restore(unknown, context=pair.context)
        assert "owner@example.test" not in str(strict_failure.value)
        replay = gateway.restore(pair.text, context=pair.context).text
        assert "owner@example.test" in replay

        manifest_path.write_bytes(b"[]")
        with pytest.raises(IntegrityError) as integrity_failure:
            gateway.restore(pair.text, context=pair.context)
        assert "owner@example.test" not in str(integrity_failure.value)

        response_path = tmp_path / f"response{suffix}"
        response_path.write_text(pair.text, encoding="utf-8")
        output_path = tmp_path / f"restored{suffix}"
        assert run_cli(
            "--json",
            "restore",
            str(response_path),
            "--route",
            str(route_path),
            "--out",
            str(output_path),
            "--signing-profile",
            str(signing_profile),
        ) == 3
        diagnostics = capsys.readouterr()
        assert "owner@example.test" not in diagnostics.out + diagnostics.err
        assert fernet_key.decode() not in diagnostics.out + diagnostics.err
        assert not output_path.exists()
    finally:
        gateway.discard(pair.context)
