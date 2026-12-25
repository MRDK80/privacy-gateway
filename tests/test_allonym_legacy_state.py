"""Synthetic legacy-state contract for the Allonym rename (#570).

These tests use the pre-rename keyring identifiers with only an in-memory
backend. The pinned old-package → new-package exercise is a separate local
demo; the test suite does not fetch or install another package.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Literal

import pytest
import yaml

from allonym import (
    DetectionError,
    GatewayConfig,
    IntegrityError,
    KeyStoreError,
    PrivacyGateway,
    RestoreContext,
    RestoreError,
    StrictTokenError,
    context_trust,
    keystore,
    signing_keys,
)
from allonym.crypto import generate_key
from allonym.models import ProcessingStatus
from allonym.signing_keys import SigningKeys
from allonym.validator import ValidationResult

SYNTH_EMAIL = "owner@example.test"  # pragma: allowlist secret
SOURCES = (
    ("text", "RU: письмо " + SYNTH_EMAIL + "\nEN: reply " + SYNTH_EMAIL + "\n"),
    ("json", '{"ru":"owner@example.test","en":["owner@example.test",7,true,null]}'),
    ("yaml", "ru: owner@example.test\nen:\n  - owner@example.test\n  - 7\n"),
)
ENTITIES = Path(__file__).resolve().parents[1] / "config.example" / "entities.yaml"


class _MemoryBackend:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, user: str) -> str | None:
        return self.values.get((service, user))

    def set_password(self, service: str, user: str, value: str) -> None:
        self.values[service, user] = value

    def delete_password(self, service: str, user: str) -> None:
        self.values.pop((service, user), None)


@pytest.fixture()
def legacy_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, _MemoryBackend]:
    backend = _MemoryBackend()
    monkeypatch.setattr(keystore, "_get_backend", lambda: backend)
    monkeypatch.setattr(signing_keys, "_get_backend", lambda: backend)
    profile = tmp_path / "legacy-profile"
    profile.mkdir(mode=0o700)
    workspace = tmp_path / "workspaces"
    workspace.mkdir(mode=0o700)

    # Populate the exact pre-rename service/account instead of calling create_key().
    key = generate_key()
    backend.values[("privacy_gateway", "fernet_key")] = json.dumps([key.decode()])
    keys = SigningKeys(profile)
    keys.activate(keys.stage_rotation())
    assert keystore.get_key() == key
    assert signing_keys._SERVICE_PREFIX == "privacy_gateway.ed25519"
    assert any(
        service.startswith("privacy_gateway.ed25519:") and user == "seed"
        for service, user in backend.values
    )
    assert context_trust.CONTEXT_MAC_LABEL == b"privacy-gateway/restore-context/v2"
    assert context_trust.OWNER_MARKER_NAME == ".pgw-owner"
    return profile, workspace, backend


def _gateway(profile: Path, workspace: Path) -> PrivacyGateway:
    return PrivacyGateway(
        GatewayConfig(
            entities_config_path=ENTITIES,
            signing_profile_dir=profile,
            workspace_dir=workspace,
        )
    )


def _assert_same_document(actual: Any, expected: Any) -> None:
    assert type(actual) is type(expected)
    if isinstance(expected, dict):
        assert actual.keys() == expected.keys()
        for key in expected:
            _assert_same_document(actual[key], expected[key])
    elif isinstance(expected, list):
        assert len(actual) == len(expected)
        for actual_item, expected_item in zip(actual, expected, strict=True):
            _assert_same_document(actual_item, expected_item)
    else:
        assert actual == expected


@pytest.mark.parametrize(("kind", "source"), SOURCES)
def test_legacy_identifiers_restore_after_new_gateway_instance(
    kind: Literal["text", "json", "yaml"],
    source: str,
    legacy_state: tuple[Path, Path, _MemoryBackend],
) -> None:
    profile, workspace, backend = legacy_state
    prepared = _gateway(profile, workspace).prepare(source, input_format=kind)
    token = prepared.context.to_token()
    assert SYNTH_EMAIL not in prepared.text
    assert SYNTH_EMAIL not in token
    assert (prepared.context._workspace_dir / ".pgw-owner").is_file()
    signature = prepared.context._route_path.with_name("route.json.sig")
    assert signature.read_bytes()[:4] == b"PGWS"
    before_keys = dict(backend.values)

    # A new facade and deserialized v2 context simulate an application restart.
    context = RestoreContext.from_token(token)
    gateway = _gateway(profile, workspace)
    restored = gateway.restore(prepared.text, context=context).text
    if kind == "text":
        assert restored == source
    elif kind == "json":
        _assert_same_document(json.loads(restored), json.loads(source))
    else:
        _assert_same_document(yaml.safe_load(restored), yaml.safe_load(source))
    assert backend.values == before_keys

    gateway.discard(context)
    assert not prepared.context._workspace_dir.exists()
    assert not list(workspace.iterdir())


def test_legacy_state_refuses_wrong_profile_key_and_tampering(
    legacy_state: tuple[Path, Path, _MemoryBackend],
    tmp_path: Path,
) -> None:
    profile, workspace, backend = legacy_state
    gateway = _gateway(profile, workspace)
    prepared = gateway.prepare("Contact " + SYNTH_EMAIL)
    context = RestoreContext.from_token(prepared.context.to_token())
    route = context._route_path
    manifest = route.with_name("manifest.json")
    original_manifest = manifest.read_bytes()
    try:
        other_profile = tmp_path / "other-profile"
        other_profile.mkdir(mode=0o700)
        other_keys = SigningKeys(other_profile)
        other_keys.activate(other_keys.stage_rotation())
        with pytest.raises(IntegrityError):
            _gateway(other_profile, workspace).restore(prepared.text, context=context)

        saved = backend.values[("privacy_gateway", "fernet_key")]
        backend.values[("privacy_gateway", "fernet_key")] = json.dumps(
            [generate_key().decode()]
        )
        try:
            with pytest.raises(IntegrityError):
                gateway.restore(prepared.text, context=context)
        finally:
            backend.values[("privacy_gateway", "fernet_key")] = saved

        with pytest.raises(StrictTokenError):
            gateway.restore("[EMAIL_99]", context=context)
        manifest.write_bytes(b"[]")
        with pytest.raises(IntegrityError):
            gateway.restore(prepared.text, context=context)
        manifest.write_bytes(original_manifest)
        restored = gateway.restore(prepared.text, context=context).text
        assert restored.endswith(SYNTH_EMAIL)

        malformed = token_without_signature(prepared.context.to_token())
        with pytest.raises(RestoreError):
            RestoreContext.from_token(malformed)
    finally:
        manifest.write_bytes(original_manifest)
        gateway.discard(context)
    assert not list(workspace.iterdir())


def token_without_signature(token: str) -> str:
    import base64

    payload: dict[str, Any] = json.loads(base64.urlsafe_b64decode(token))
    payload.pop("sig")
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()


def test_moved_profile_verifies_but_cannot_reuse_old_signing_seed(
    legacy_state: tuple[Path, Path, _MemoryBackend],
    tmp_path: Path,
) -> None:
    profile, workspace, _ = legacy_state
    gateway = _gateway(profile, workspace)
    prepared = gateway.prepare("Contact " + SYNTH_EMAIL)
    moved = tmp_path / "moved-profile"
    shutil.copytree(profile, moved)
    moved_gateway = _gateway(moved, workspace)
    try:
        context = RestoreContext.from_token(prepared.context.to_token())
        restored = moved_gateway.restore(prepared.text, context=context).text
        assert restored.endswith(SYNTH_EMAIL)
        with pytest.raises(KeyStoreError):
            moved_gateway.prepare("Contact " + SYNTH_EMAIL)
        assert len(list(workspace.iterdir())) == 1
    finally:
        gateway.discard(prepared.context)


def test_legacy_profile_blocked_and_pending_leave_no_workspace(
    legacy_state: tuple[Path, Path, _MemoryBackend],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile, workspace, _ = legacy_state
    gateway = _gateway(profile, workspace)
    with pytest.raises(DetectionError) as blocked:
        gateway.prepare("password = hunter2hunter2\n")  # pragma: allowlist secret
    assert blocked.value.status == "BLOCKED"
    assert not list(workspace.iterdir())

    pending = ValidationResult(
        status=ProcessingStatus.PENDING,
        negative_triggered=False,
        positive_triggered=True,
        findings=[],
    )
    monkeypatch.setattr("allonym.pipeline.validate", lambda *_, **__: pending)
    with pytest.raises(DetectionError) as held:
        gateway.prepare("Contact " + SYNTH_EMAIL)
    assert held.value.status == "PENDING"
    assert not list(workspace.iterdir())
