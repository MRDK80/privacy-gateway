"""ADR-434 wire vector produced independently with OpenSSL pkeyutl -sign -rawin."""

import hashlib
from pathlib import Path

from privacy_gateway.artifact_signing import read_signed_manifest, read_signed_route
from privacy_gateway.signing_keys import SigningKeys


# Public synthetic wire bytes only. The OpenSSL private seed was discarded.
_OPENSSL_VECTOR = {
    "public": (
        "f169346f5240c9866789c527bc80d43fcaffb3af6f0a77f7faf5e9a40d7502cb"  # pragma: allowlist secret
    ),
    "route": (
        "7b22666f726d61745f76657273696f6e223a22322e30222c2273746174757322"  # pragma: allowlist secret
        "3a224f4b222c2274696d657374616d70223a22323032362d30312d3031543030"  # pragma: allowlist secret
        "3a30303a30305a222c22736f757263655f726566223a2273796e746865746963"  # pragma: allowlist secret
        "222c226d616e69666573745f70617468223a226d616e69666573742e6a736f6e"  # pragma: allowlist secret
        "222c226d616e69666573745f736861323536223a223466353363646131386332"  # pragma: allowlist secret
        "6261613063303335346262356639613365636265356564313261623464386531"  # pragma: allowlist secret
        "316261383733633266313131363132303262393435222c22746f6b656e5f636f"  # pragma: allowlist secret
        "756e74223a302c22746f6b656e5f636f756e74735f62795f74797065223a7b7d"  # pragma: allowlist secret
        "2c22656e746974795f636f756e745f6465746563746564223a302c22656e7469"  # pragma: allowlist secret
        "74795f636f756e745f746f6b656e697a6564223a307d"  # pragma: allowlist secret
    ),
    "manifest": (
        "5b5d"  # pragma: allowlist secret
    ),
    "message": (
        "50726976616379476174657761792f726f7574652d6d616e69666573742d7369"  # pragma: allowlist secret
        "676e6174757265005047575301114683fadbb9d5330941f45278de1a83b36871"  # pragma: allowlist secret
        "cac36fb65c9e5019b2658db9b300000000000001367b22666f726d61745f7665"  # pragma: allowlist secret
        "7273696f6e223a22322e30222c22737461747573223a224f4b222c2274696d65"  # pragma: allowlist secret
        "7374616d70223a22323032362d30312d30315430303a30303a30305a222c2273"  # pragma: allowlist secret
        "6f757263655f726566223a2273796e746865746963222c226d616e6966657374"  # pragma: allowlist secret
        "5f70617468223a226d616e69666573742e6a736f6e222c226d616e6966657374"  # pragma: allowlist secret
        "5f736861323536223a2234663533636461313863326261613063303335346262"  # pragma: allowlist secret
        "3566396133656362653565643132616234643865313162613837336332663131"  # pragma: allowlist secret
        "31363132303262393435222c22746f6b656e5f636f756e74223a302c22746f6b"  # pragma: allowlist secret
        "656e5f636f756e74735f62795f74797065223a7b7d2c22656e746974795f636f"  # pragma: allowlist secret
        "756e745f6465746563746564223a302c22656e746974795f636f756e745f746f"  # pragma: allowlist secret
        "6b656e697a6564223a307d"  # pragma: allowlist secret
    ),
    "sidecar": (
        "5047575301114683fadbb9d5330941f45278de1a83b36871cac36fb65c9e5019"  # pragma: allowlist secret
        "b2658db9b3aed95025df9fe2811420a8ab0012b7c90cc7b8083df3984a9c3549"  # pragma: allowlist secret
        "4b1f592d2a4513089082f5fa9e644063447d4c8ae72d96aa9f99999eb4a31033"  # pragma: allowlist secret
        "3a6b06a906"  # pragma: allowlist secret
    ),
}


def test_openssl_wire_vector(tmp_path: Path) -> None:
    vector = {name: bytes.fromhex(value) for name, value in _OPENSSL_VECTOR.items()}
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
