"""ADR-434 wire format and trusted-profile selection for artifact signing."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from allonym.models import ConfigurationError
from allonym.signing_keys import (
    SignatureVerificationError,
    SigningKeys,
    SigningRegistryError,
)

if TYPE_CHECKING:
    from allonym.structured_document import StructuredFormat

SIGNED_ROUTE_VERSION = "2.0"
SIGNED_JSON_ROUTE_VERSION = "2.1"
SIGNED_YAML_ROUTE_VERSION = "2.2"
SIGNED_CSV_ROUTE_VERSION = "2.3"
SIGNED_TSV_ROUTE_VERSION = "2.4"
STRUCTURED_ROUTE_FORMATS: dict[str, StructuredFormat] = {
    SIGNED_JSON_ROUTE_VERSION: "json",
    SIGNED_YAML_ROUTE_VERSION: "yaml",
    SIGNED_CSV_ROUTE_VERSION: "csv",
    SIGNED_TSV_ROUTE_VERSION: "tsv",
}
TABLE_ROUTE_DIGEST_FIELDS: dict[StructuredFormat, str] = {
    "csv": "csv_table_sha256",
    "tsv": "tsv_table_sha256",
}
_HEADER_PREFIX = b"PGWS\x01"
_DOMAIN = b"PrivacyGateway/route-manifest-signature\x00"
_KEY_ID_SIZE = 32
_HEADER_SIZE = len(_HEADER_PREFIX) + _KEY_ID_SIZE
_SIDECAR_SIZE = _HEADER_SIZE + 64


class ArtifactIntegrityError(ConfigurationError):
    """The selected artifact pair failed authentication or format validation."""


def signing_profile(directory: Path | None, workspace_dir: Path) -> SigningKeys:
    if directory is None:
        raise SigningRegistryError("A trusted signing profile is required.")
    try:
        profile = directory.resolve(strict=True)
        workspace = workspace_dir.resolve()
    except (OSError, RuntimeError, ValueError):
        raise SigningRegistryError("Invalid signing profile or workspace.") from None
    if profile.is_relative_to(workspace) or workspace.is_relative_to(profile):
        raise SigningRegistryError("Signing profile and artifacts must be separate.")
    keys = SigningKeys(profile)
    keys.validate_registry()
    return keys


def signature_path(route_path: Path) -> Path:
    return route_path.with_name(route_path.name + ".sig")


def _message(kid: bytes, route: bytes) -> bytes:
    return _DOMAIN + _HEADER_PREFIX + kid + len(route).to_bytes(8, "big") + route


def sign_route(keys: SigningKeys, route: bytes) -> bytes:
    kid, signature = keys.sign(lambda kid: _message(kid, route))
    return _HEADER_PREFIX + kid + signature


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def read_signed_route(keys: SigningKeys, route_path: Path) -> dict[str, Any]:
    try:
        route = route_path.read_bytes()
        sidecar = signature_path(route_path).read_bytes()
        if len(sidecar) != _SIDECAR_SIZE or not sidecar.startswith(_HEADER_PREFIX):
            raise ValueError
        kid = sidecar[len(_HEADER_PREFIX):_HEADER_SIZE]
        keys.verify(kid, _message(kid, route), sidecar[_HEADER_SIZE:])
        data = json.loads(route.decode("utf-8"), object_pairs_hook=_unique_fields)
        if not isinstance(data, dict):
            raise ValueError
        version = data.get("format_version")
        if not isinstance(version, str):
            raise ValueError
        document_format = data.get("document_format")
        signed_format = STRUCTURED_ROUTE_FORMATS.get(version)
        if version == SIGNED_ROUTE_VERSION:
            if document_format in STRUCTURED_ROUTE_FORMATS.values():
                raise ValueError
        elif signed_format is None or document_format != signed_format:
            raise ValueError
        if data.get("status") != "OK" or not isinstance(data.get("manifest_path"), str):
            raise ValueError
        if (
            not data["manifest_path"]
            or not isinstance(data.get("timestamp"), str)
            or not isinstance(data.get("source_ref"), str)
            or not isinstance(data.get("manifest_sha256"), str)
            or not re.fullmatch(r"[a-f0-9]{64}", data["manifest_sha256"])
        ):
            raise ValueError
        if signed_format is not None and signed_format in TABLE_ROUTE_DIGEST_FIELDS:
            table_hash = data.get(TABLE_ROUTE_DIGEST_FIELDS[signed_format])
            if not isinstance(table_hash, str) or not re.fullmatch(
                r"[a-f0-9]{64}", table_hash
            ):
                raise ValueError
        counts = data.get("token_counts_by_type")
        if not isinstance(counts, dict) or any(
            type(n) is not int or n < 0 for n in counts.values()
        ):
            raise ValueError
        for field in ("token_count", "entity_count_detected", "entity_count_tokenized"):
            count = data.get(field)
            if type(count) is not int or count < 0:
                raise ValueError
        return data
    except (OSError, ValueError, RecursionError, SignatureVerificationError):
        raise ArtifactIntegrityError(
            "Artifact signature verification failed."
        ) from None


def read_signed_manifest(path: Path, expected_digest: object) -> bytes:
    try:
        manifest = path.read_bytes()
    except (OSError, ValueError):
        raise ArtifactIntegrityError("Signed manifest is unavailable.") from None
    if hashlib.sha256(manifest).hexdigest() != expected_digest:
        raise ArtifactIntegrityError("Signed manifest checksum mismatch.")
    return manifest
