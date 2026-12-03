"""Internal Ed25519 key lifecycle for a trusted, local signing profile.

The caller selects a stable, owner-controlled directory outside artifact
workspaces. On Windows the caller provisions the directory's restrictive ACL.
Only public information is stored in the registry. Treat the registry and its
persistent lock file as a unit and keep their paths stable.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from keyring.errors import PasswordDeleteError

from privacy_gateway.keystore import KeyNotFoundError, KeystoreError, _get_backend
from privacy_gateway.publish import publish_temp

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

_SERVICE_PREFIX = "privacy_gateway.ed25519"
_SEED_USERNAME = "seed"
_STATES = frozenset({"active", "verify-only", "revoked"})


class SigningRegistryError(KeystoreError):
    """The trusted signing profile is invalid, busy or unavailable."""


class SignatureVerificationError(Exception):
    """The signature or its verification key is unacceptable."""


@dataclass(frozen=True)
class _Entry:
    public: bytes
    state: str


@dataclass
class _Registry:
    keys: dict[bytes, _Entry] = field(default_factory=dict)
    pending: bytes | None = None
    retiring: set[bytes] = field(default_factory=set)

    def active(self) -> bytes | None:
        return next(
            (kid for kid, entry in self.keys.items() if entry.state == "active"), None
        )


def _owner_controlled(info: os.stat_result) -> bool:
    if sys.platform == "win32":
        # The trusted caller provisions the profile directory's ACL.
        return True
    return info.st_uid == os.getuid() and not info.st_mode & 0o022


def _kid(public: bytes) -> bytes:
    return hashlib.sha256(public).digest()


def _hex32(value: object) -> bytes:
    if not isinstance(value, str) or len(value) != 64:
        raise ValueError
    decoded = bytes.fromhex(value)
    if decoded.hex() != value:
        raise ValueError
    return decoded


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _parse_registry(raw: str) -> _Registry:
    data = json.loads(raw, object_pairs_hook=_unique_object)
    if (
        not isinstance(data, dict)
        or data.keys() != {"version", "keys", "pending", "retiring"}
        or data["version"] != "1"
        or not isinstance(data["keys"], dict)
    ):
        raise ValueError

    registry = _Registry()
    for identifier, record in data["keys"].items():
        if not isinstance(record, dict) or record.keys() != {"public", "state"}:
            raise ValueError
        kid = _hex32(identifier)
        public = _hex32(record["public"])
        state = record["state"]
        if _kid(public) != kid or not isinstance(state, str) or state not in _STATES:
            raise ValueError
        registry.keys[kid] = _Entry(public, state)

    if sum(entry.state == "active" for entry in registry.keys.values()) > 1:
        raise ValueError
    if data["pending"] is not None:
        registry.pending = _hex32(data["pending"])
        if _kid(registry.pending) in registry.keys:
            raise ValueError
    if not isinstance(data["retiring"], list):
        raise ValueError
    for identifier in data["retiring"]:
        kid = _hex32(identifier)
        entry = registry.keys.get(kid)
        if entry is None or entry.state == "active" or kid in registry.retiring:
            raise ValueError
        registry.retiring.add(kid)
    return registry


class SigningKeys:
    """Manage and use Ed25519 keys for one explicitly configured profile."""

    def __init__(self, directory: Path) -> None:
        try:
            self._directory = directory.resolve(strict=True)
            info = self._directory.stat()
            if not self._directory.is_dir():
                raise SigningRegistryError("Signing profile requires a directory.")
            if not _owner_controlled(info):
                raise SigningRegistryError(
                    "Signing profile directory is not owner-controlled."
                )
        except (OSError, RuntimeError):
            raise SigningRegistryError(
                "Signing profile directory is unavailable."
            ) from None

        self._registry_path = self._directory / "ed25519-keys.json"
        self._lock_path = self._directory / "ed25519-keys.lock"
        identity = os.fsencode(os.path.normcase(self._directory))
        self._namespace = hashlib.sha256(identity).hexdigest()

    @contextmanager
    def _locked(self) -> Iterator[None]:
        # Keep this file at the same path so separate processes lock the same inode.
        try:
            if self._lock_path.is_symlink():
                raise SigningRegistryError("Invalid signing profile lock.")
            fd = os.open(self._lock_path, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                if sys.platform == "win32":
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                os.close(fd)
                raise
        except OSError:
            raise SigningRegistryError(
                "Signing profile lock is busy or unavailable."
            ) from None
        try:
            yield
        finally:
            os.close(fd)

    def _read(self, *, allow_new: bool = False) -> _Registry:
        try:
            if self._registry_path.is_symlink():
                raise SigningRegistryError("Invalid signing key registry.")
            info = self._registry_path.stat()
            if not stat.S_ISREG(info.st_mode) or not _owner_controlled(info):
                raise SigningRegistryError("Signing registry is not owner-controlled.")
            return _parse_registry(self._registry_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            if allow_new:
                return _Registry()
            raise SigningRegistryError("Signing key registry is missing.") from None
        except (OSError, ValueError, RecursionError):
            raise SigningRegistryError(
                "Signing key registry is invalid or unavailable."
            ) from None

    def _write(self, registry: _Registry) -> None:
        data = {
            "version": "1",
            "keys": {
                kid.hex(): {"public": entry.public.hex(), "state": entry.state}
                for kid, entry in registry.keys.items()
            },
            "pending": registry.pending.hex() if registry.pending is not None else None,
            "retiring": sorted(kid.hex() for kid in registry.retiring),
        }
        temporary: Path | None = None
        try:
            with NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=self._directory,
                prefix=".ed25519-",
                delete=False,
            ) as stream:
                temporary = Path(stream.name)
                json.dump(data, stream, sort_keys=True)
            publish_temp(temporary, self._registry_path, overwrite=True)
        except OSError:
            raise SigningRegistryError(
                "Signing key registry could not be published."
            ) from None
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def _service(self, kid: bytes) -> str:
        # WinVault uses the service as its primary credential target.
        return f"{_SERVICE_PREFIX}:{self._namespace}:{kid.hex()}"

    def _load_seed(self, kid: bytes) -> Ed25519PrivateKey | None:
        try:
            raw = _get_backend().get_password(self._service(kid), _SEED_USERNAME)
            if raw is None:
                return None
            key = Ed25519PrivateKey.from_private_bytes(_hex32(raw))
            if _kid(key.public_key().public_bytes_raw()) != kid:
                raise ValueError
            return key
        except Exception:
            raise KeystoreError("Signing key is invalid or unavailable.") from None

    def _save_seed(self, kid: bytes, key: Ed25519PrivateKey) -> None:
        try:
            backend = _get_backend()
            backend.set_password(
                self._service(kid), _SEED_USERNAME, key.private_bytes_raw().hex()
            )
        except Exception:
            raise KeystoreError("Signing key could not be stored.") from None

    def _delete_seed(self, kid: bytes) -> None:
        try:
            backend = _get_backend()
            service = self._service(kid)
            if backend.get_password(service, _SEED_USERNAME) is not None:
                try:
                    backend.delete_password(service, _SEED_USERNAME)
                except PasswordDeleteError:
                    if backend.get_password(service, _SEED_USERNAME) is not None:
                        raise
        except Exception:
            raise KeystoreError("Retired signing key could not be removed.") from None

    def validate_registry(self) -> None:
        """Check that the configured trusted registry exists and is well formed."""
        self._read()

    def stage_rotation(self) -> bytes:
        """Stage a new key or recover the already stored pending key.

        The first activation initializes a signing profile. If interrupted
        before seed storage, another call stages a fresh key. Verification
        never trusts the pending key before activation.
        """
        with self._locked():
            registry = self._read(allow_new=True)
            if registry.pending is not None:
                pending_kid = _kid(registry.pending)
                if self._load_seed(pending_kid) is not None:
                    return pending_kid

            key = Ed25519PrivateKey.generate()
            registry.pending = key.public_key().public_bytes_raw()
            kid = _kid(registry.pending)
            self._write(registry)
            self._save_seed(kid, key)
            return kid

    def activate(self, kid: bytes) -> None:
        """Confirm and activate the staged key, retrying cleanup on the same ID."""
        with self._locked():
            registry = self._read()
            active = registry.active()
            if active != kid and (
                registry.pending is None or _kid(registry.pending) != kid
            ):
                raise SigningRegistryError("Signing key is not pending activation.")
            if self._load_seed(kid) is None:
                raise KeystoreError("Signing key seed is missing.")
            if active == kid:
                self._finish_retirement(registry)
                return
            assert registry.pending is not None
            if active is not None:
                registry.keys[active] = _Entry(
                    registry.keys[active].public, "verify-only"
                )
            registry.keys[kid] = _Entry(registry.pending, "active")
            registry.pending = None
            if active is not None:
                registry.retiring.add(active)
            self._write(registry)
            self._finish_retirement(registry)

    def _finish_retirement(self, registry: _Registry) -> None:
        if registry.retiring:
            for kid in sorted(registry.retiring):
                self._delete_seed(kid)
            registry.retiring.clear()
            self._write(registry)

    def import_verification_key(self, public: bytes, *, fingerprint: bytes) -> bytes:
        """Trust an owner-supplied public key after full fingerprint comparison."""
        if len(public) != 32 or _kid(public) != fingerprint:
            raise SigningRegistryError("Verification key fingerprint does not match.")
        with self._locked():
            registry = self._read(allow_new=True)
            known = registry.keys.get(fingerprint)
            if known is not None:
                if known.state == "revoked":
                    raise SigningRegistryError("Verification key is revoked.")
                return fingerprint
            if registry.pending == public:
                raise SigningRegistryError("Verification key is pending activation.")
            registry.keys[fingerprint] = _Entry(public, "verify-only")
            self._write(registry)
        return fingerprint

    def revoke(self, kid: bytes) -> None:
        """Revoke trust first, then remove any local seed. Retry by the same ID."""
        with self._locked():
            registry = self._read()
            entry = registry.keys.get(kid)
            if entry is None:
                raise SigningRegistryError("Unknown verification key.")
            if entry.state != "revoked":
                registry.keys[kid] = _Entry(entry.public, "revoked")
                if entry.state == "active":
                    registry.retiring.add(kid)
                self._write(registry)
            if kid in registry.retiring:
                self._delete_seed(kid)
                registry.retiring.remove(kid)
                self._write(registry)

    def sign(self, build_message: Callable[[bytes], bytes]) -> tuple[bytes, bytes]:
        """Build and sign a message under one active-key snapshot.

        The internal message builder receives the key ID and must not reenter
        the profile. The private key stays inside the locked operation.
        """
        with self._locked():
            kid = self._read().active()
            if kid is None:
                raise KeyNotFoundError("Active signing key is missing.")
            key = self._load_seed(kid)
            if key is None:
                raise KeyNotFoundError("Active signing key is missing.")
            return kid, key.sign(build_message(kid))

    def verify(self, kid: bytes, message: bytes, signature: bytes) -> None:
        """Verify using one registry snapshot, without accessing the keyring."""
        registry = self._read()
        entry = registry.keys.get(kid)
        if entry is None or entry.state == "revoked":
            raise SignatureVerificationError("Signing key is not trusted.")
        try:
            Ed25519PublicKey.from_public_bytes(entry.public).verify(signature, message)
        except (InvalidSignature, ValueError):
            raise SignatureVerificationError("Signature verification failed.") from None
