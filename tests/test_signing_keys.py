"""Exercise the trusted registry with a synthetic in-memory keyring."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from keyring.backends.Windows import DecodingCredential, WinVaultKeyring

from privacy_gateway import signing_keys
from privacy_gateway.keystore import KeystoreError
from privacy_gateway.signing_keys import (
    SignatureVerificationError,
    SigningKeys,
    SigningRegistryError,
)

_MESSAGE = b"synthetic signing-key test"


class _Keyring:
    __module__ = "keyring.backends.SecretService"
    __qualname__ = "Keyring"

    def __init__(self) -> None:
        self.entries: dict[tuple[str, str], str] = {}
        self.fail: str | None = None

    def get_password(self, service: str, name: str) -> str | None:
        if self.fail == "get":
            raise RuntimeError("sensitive backend diagnostic")
        return self.entries.get((service, name))

    def set_password(self, service: str, name: str, value: str) -> None:
        if self.fail == "set":
            raise RuntimeError("sensitive backend diagnostic")
        self.entries[service, name] = value

    def delete_password(self, service: str, name: str) -> None:
        if self.fail == "delete":
            raise RuntimeError("sensitive backend diagnostic")
        self.entries.pop((service, name), None)


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch) -> _Keyring:
    fake = _Keyring()
    monkeypatch.setattr("keyring.get_keyring", lambda: fake)
    return fake


def test_rotation_retains_public_history_and_revocation(
    tmp_path: Path, backend: _Keyring
) -> None:
    profile = SigningKeys(tmp_path)
    first = profile.stage_rotation()
    profile.activate(first)
    kid, signature = profile.sign(lambda kid: _MESSAGE + kid)
    assert kid == first
    profile.verify(first, _MESSAGE + first, signature)
    with pytest.raises(SignatureVerificationError):
        profile.verify(first, _MESSAGE, signature)

    second = SigningKeys(tmp_path).stage_rotation()
    assert second != first
    assert profile.sign(lambda _: _MESSAGE)[0] == first
    with pytest.raises(SignatureVerificationError):
        profile.verify(second, _MESSAGE + first, signature)
    profile.activate(second)
    assert profile.sign(lambda _: _MESSAGE)[0] == second
    assert len(backend.entries) == 1
    [(service, name)] = backend.entries
    assert service.startswith("privacy_gateway.ed25519:")
    assert service.endswith(second.hex())
    assert name == "seed"

    backend.fail = "get"
    profile.verify(first, _MESSAGE + first, signature)
    profile.revoke(first)
    with pytest.raises(SignatureVerificationError):
        profile.verify(first, _MESSAGE + first, signature)


def test_missing_or_unavailable_keyring_leaves_old_signer_active(
    tmp_path: Path, backend: _Keyring
) -> None:
    profile = SigningKeys(tmp_path)
    first = profile.stage_rotation()
    profile.activate(first)
    backend.fail = "set"
    with pytest.raises(KeystoreError, match="could not be stored") as error:
        profile.stage_rotation()
    assert "sensitive backend diagnostic" not in str(error.value)
    assert error.value.__suppress_context__
    assert profile.sign(lambda _: _MESSAGE)[0] == first
    backend.fail = "get"
    with pytest.raises(KeystoreError, match="invalid or unavailable"):
        profile.sign(lambda _: _MESSAGE)
    backend.fail = None
    pending = profile.stage_rotation()
    assert pending != first
    profile.activate(pending)
    backend.entries.clear()
    with pytest.raises(KeystoreError, match="Active signing key is missing"):
        profile.sign(lambda _: _MESSAGE)


def test_interrupted_rotation_resumes_before_and_after_publish(
    tmp_path: Path, backend: _Keyring, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = SigningKeys(tmp_path)
    first = profile.stage_rotation()
    profile.activate(first)
    kid, signature = profile.sign(lambda _: _MESSAGE)
    assert kid == first
    pending = profile.stage_rotation()

    def publication_failed(*args: object, **kwargs: object) -> None:
        raise OSError("sensitive filesystem diagnostic")

    with monkeypatch.context() as patch:
        patch.setattr(signing_keys, "publish_temp", publication_failed)
        with pytest.raises(SigningRegistryError, match="could not be published"):
            profile.activate(pending)
    reopened = SigningKeys(tmp_path)
    assert reopened.stage_rotation() == pending
    assert reopened.sign(lambda _: _MESSAGE)[0] == first

    backend.fail = "delete"
    with pytest.raises(KeystoreError, match="could not be removed"):
        reopened.activate(pending)
    assert reopened.sign(lambda _: _MESSAGE)[0] == pending
    reopened.verify(first, _MESSAGE, signature)
    assert len(backend.entries) == 2

    backend.fail = None
    SigningKeys(tmp_path).activate(pending)
    assert len(backend.entries) == 1
    reopened.verify(first, _MESSAGE, signature)


def test_corrupt_pending_seed_never_changes_active_key(
    tmp_path: Path, backend: _Keyring
) -> None:
    profile = SigningKeys(tmp_path)
    first = profile.stage_rotation()
    profile.activate(first)
    pending = profile.stage_rotation()
    first_entry = next(
        entry for entry in backend.entries if entry[0].endswith(first.hex())
    )
    pending_entry = next(
        entry for entry in backend.entries if entry[0].endswith(pending.hex())
    )
    backend.entries[pending_entry] = backend.entries[first_entry]
    with pytest.raises(KeystoreError, match="invalid or unavailable"):
        profile.activate(pending)
    assert profile.sign(lambda _: _MESSAGE)[0] == first


def test_import_requires_fingerprint_and_is_profile_scoped(
    tmp_path: Path, backend: _Keyring
) -> None:
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes_raw()
    kid = hashlib.sha256(public).digest()
    signature = key.sign(_MESSAGE)
    profile = SigningKeys(tmp_path)
    backend.fail = "get"
    with pytest.raises(SigningRegistryError, match="fingerprint"):
        profile.import_verification_key(public, fingerprint=kid[:-1])
    assert profile.import_verification_key(public, fingerprint=kid) == kid
    profile.verify(kid, _MESSAGE, signature)
    with pytest.raises(KeystoreError, match="Active signing key is missing"):
        profile.sign(lambda _: _MESSAGE)

    other = tmp_path / "other-owner-profile"
    other.mkdir(mode=0o700)
    with pytest.raises(SigningRegistryError, match="registry is missing"):
        SigningKeys(other).verify(kid, _MESSAGE, signature)
    profile.revoke(kid)
    with pytest.raises(SigningRegistryError, match="revoked"):
        profile.import_verification_key(public, fingerprint=kid)


def test_registry_rejects_wrong_kid(tmp_path: Path, backend: _Keyring) -> None:
    profile = SigningKeys(tmp_path)
    kid = profile.stage_rotation()
    profile.activate(kid)
    registry_path = tmp_path / "ed25519-keys.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    registry["keys"][kid.hex()]["public"] = "00" * 32
    registry_path.write_text(json.dumps(registry), encoding="utf-8")
    with pytest.raises(SigningRegistryError, match="invalid or unavailable"):
        profile.sign(lambda _: _MESSAGE)


def test_signing_snapshot_excludes_concurrent_rotation(
    tmp_path: Path, backend: _Keyring
) -> None:
    profile = SigningKeys(tmp_path)
    first = profile.stage_rotation()
    profile.activate(first)
    other = SigningKeys(tmp_path)
    pending = other.stage_rotation()

    def message(kid: bytes) -> bytes:
        with pytest.raises(SigningRegistryError, match="lock is busy"):
            other.activate(pending)
        return _MESSAGE + kid

    kid, signature = profile.sign(message)
    assert kid == first
    other.activate(pending)
    other.verify(first, _MESSAGE + first, signature)
    assert profile.sign(lambda _: _MESSAGE)[0] == pending


def test_revoking_active_key_disables_verification_before_seed_cleanup(
    tmp_path: Path, backend: _Keyring
) -> None:
    profile = SigningKeys(tmp_path)
    first = profile.stage_rotation()
    profile.activate(first)
    kid, signature = profile.sign(lambda _: _MESSAGE)

    backend.fail = "delete"
    with pytest.raises(KeystoreError, match="could not be removed"):
        profile.revoke(kid)
    reopened = SigningKeys(tmp_path)
    with pytest.raises(SignatureVerificationError, match="not trusted"):
        reopened.verify(kid, _MESSAGE, signature)
    with pytest.raises(KeystoreError, match="Active signing key is missing"):
        reopened.sign(lambda _: _MESSAGE)
    assert len(backend.entries) == 1

    backend.fail = None
    reopened.revoke(kid)
    assert not backend.entries
    replacement = reopened.stage_rotation()
    reopened.activate(replacement)
    assert reopened.sign(lambda _: _MESSAGE)[0] == replacement


def test_winvault_isolates_slots_during_overlapping_rotations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Exercise WinVault's actual service/username logic with in-memory native I/O.
    vault = object.__new__(WinVaultKeyring)
    targets: dict[str, DecodingCredential] = {}
    after_read: Callable[[], None] | None = None

    def read(_vault: WinVaultKeyring, target: str) -> DecodingCredential | None:
        nonlocal after_read
        result = targets.get(target)
        if after_read is not None:
            interleave, after_read = after_read, None
            interleave()
        return result

    def write(_vault: WinVaultKeyring, target: str, name: str, value: str) -> None:
        targets[target] = DecodingCredential(
            UserName=name, CredentialBlob=value.encode("utf-16")
        )

    def delete(_vault: WinVaultKeyring, target: str) -> None:
        del targets[target]

    monkeypatch.setattr(WinVaultKeyring, "_read_credential", read)
    monkeypatch.setattr(WinVaultKeyring, "_set_password", write)
    monkeypatch.setattr(WinVaultKeyring, "_delete_password", delete)
    monkeypatch.setattr("keyring.get_keyring", lambda: vault)
    left_directory = tmp_path / "left"
    right_directory = tmp_path / "right"
    left_directory.mkdir(mode=0o700)
    right_directory.mkdir(mode=0o700)
    left, right = SigningKeys(left_directory), SigningKeys(right_directory)

    retired = left.stage_rotation()
    left.activate(retired)
    right_active = right.stage_rotation()
    right.activate(right_active)
    right_pending: list[bytes] = []

    # Pause the left write after reading the physical service target, then let
    # the other profile finish its write before the left profile resumes.
    def stage_right() -> None:
        right_pending.append(right.stage_rotation())

    after_read = stage_right
    left_pending = left.stage_rotation()
    [right_next] = right_pending
    left.activate(left_pending)
    right.activate(right_next)

    assert left.sign(lambda _: _MESSAGE)[0] == left_pending
    assert right.sign(lambda _: _MESSAGE)[0] == right_next
    assert len(targets) == 2
    left.revoke(left_pending)
    assert len(targets) == 1
    assert right.sign(lambda _: _MESSAGE)[0] == right_next
