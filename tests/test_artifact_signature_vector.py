"""ADR-434 wire vector produced independently with OpenSSL pkeyutl -sign -rawin."""

import hashlib
import tomllib
from pathlib import Path

from privacy_gateway.artifact_signing import read_signed_manifest, read_signed_route
from privacy_gateway.signing_keys import SigningKeys


def test_openssl_wire_vector(tmp_path: Path) -> None:
    path = Path(__file__).parent / "fixtures/artifact_signature_vector.toml"
    with path.open("rb") as stream:
        vector = {
            name: bytes.fromhex(value) for name, value in tomllib.load(stream).items()
        }
    profile = tmp_path / "trusted"
    profile.mkdir(mode=0o700)
    keys = SigningKeys(profile)
    kid = keys.import_verification_key(
        vector["public"], fingerprint=hashlib.sha256(vector["public"]).digest()
    )
    keys.verify(kid, vector["message"], vector["sidecar"][37:])
    route = tmp_path / "route.json"
    manifest = tmp_path / "manifest.json"
    route.write_bytes(vector["route"])
    manifest.write_bytes(vector["manifest"])
    (tmp_path / "route.json.sig").write_bytes(vector["sidecar"])
    data = read_signed_route(keys, route)
    assert read_signed_manifest(manifest, data["manifest_sha256"]) == vector["manifest"]
