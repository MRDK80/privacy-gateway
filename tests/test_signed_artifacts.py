"""ADR-434 fail-closed and snapshot tests at the prepare/restore boundary."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from privacy_gateway import pipeline
from privacy_gateway.artifact_signing import (
    ArtifactIntegrityError,
    sign_route,
    signature_path,
)
from privacy_gateway.crypto import generate_key
from privacy_gateway.pipeline import prepare_pipeline
from privacy_gateway.restore import restore_text
from privacy_gateway.routing import RoutingConfig
from privacy_gateway.signing_keys import SigningKeys

_TEXT = "Synthetic contact: person@example.test"


def _prepare(workspace: Path, profile: Path, key: bytes) -> tuple[Path, Path, str]:
    result = prepare_pipeline(
        _TEXT,
        "synthetic",
        RoutingConfig(),
        key,
        workspace,
        signing_profile_dir=profile,
    )
    assert result.route_path and result.manifest_path and result.prompt_path
    return result.route_path, result.manifest_path, result.prompt_path.read_text()


def test_restore_uses_snapshot_after_verification(
    signing_profile: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = generate_key()
    route, manifest, prompt = _prepare(tmp_path, signing_profile, key)

    def replace_paths() -> list[bytes]:
        # This callback is the first Fernet key access after verification.
        manifest.write_bytes(b"[]")
        route.write_bytes(b"{}")
        return [generate_key(), key]

    monkeypatch.setattr("privacy_gateway.restore.get_all_keys", replace_paths)
    restored = restore_text(prompt, route, signing_profile_dir=signing_profile)
    assert restored.restored_text == _TEXT


def test_prepare_signs_owned_manifest_bytes(
    signing_profile: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish = pipeline._write_atomic

    def replace_after_publication(
        path: Path, content: str | bytes, *, overwrite: bool
    ) -> None:
        publish(path, content, overwrite=overwrite)
        if path.name == "manifest.json":
            path.write_bytes(b"[]")

    monkeypatch.setattr(pipeline, "_write_atomic", replace_after_publication)
    route, _, prompt = _prepare(tmp_path, signing_profile, generate_key())
    with pytest.raises(ArtifactIntegrityError, match="checksum"):
        restore_text(prompt, route, signing_profile_dir=signing_profile)


@pytest.mark.parametrize(
    "change",
    [
        "truncated",
        "trailing",
        "unknown_version",
        "unknown_key",
        "revoked",
        "invalid_signature",
        "duplicate",
        "bom",
        "missing_field",
        "bad_digest",
        "signed_downgrade",
    ],
)
def test_invalid_signed_inputs_fail_before_fernet(
    change: str,
    signing_profile: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_fernet() -> list[bytes]:
        pytest.fail("A failed authentication must precede Fernet key access.")

    monkeypatch.setattr("privacy_gateway.restore.get_all_keys", no_fernet)
    route, _, prompt = _prepare(tmp_path, signing_profile, generate_key())
    sig_path = signature_path(route)
    sidecar = sig_path.read_bytes()
    keys = SigningKeys(signing_profile)
    if change == "truncated":
        sig_path.write_bytes(sidecar[:-1])
    elif change == "trailing":
        sig_path.write_bytes(sidecar + b"x")
    elif change == "unknown_version":
        sig_path.write_bytes(sidecar[:4] + b"\x02" + sidecar[5:])
    elif change == "unknown_key":
        sig_path.write_bytes(sidecar[:5] + bytes(32) + sidecar[37:])
    elif change == "revoked":
        keys.revoke(sidecar[5:37])
    elif change == "invalid_signature":
        sig_path.write_bytes(sidecar[:-1] + bytes([sidecar[-1] ^ 1]))
    else:
        raw = route.read_bytes()
        if change == "duplicate":
            raw = b'{"status":"OK",' + raw[1:]
        elif change == "bom":
            raw = b"\xef\xbb\xbf" + raw
        else:
            data = json.loads(raw)
            if change == "missing_field":
                del data["source_ref"]
            elif change == "bad_digest":
                data["manifest_sha256"] = hashlib.sha256(b"").hexdigest().upper()
            else:
                data["format_version"] = "1.1"
            raw = json.dumps(data).encode()
        route.write_bytes(raw)
        sig_path.write_bytes(sign_route(keys, raw))
    with pytest.raises(ArtifactIntegrityError):
        restore_text(prompt, route, signing_profile_dir=signing_profile, strict=False)
