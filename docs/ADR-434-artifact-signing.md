# ADR-434. Ed25519 authentication of route.json and manifest.json

Status — accepted by the owner on 29 November 2026. [Task #434](https://github.com/MRDK80/privacy-gateway/issues/434) · [Epic #433](https://github.com/MRDK80/privacy-gateway/issues/433)

## Context

Prepare publishes the manifest, hashes its bytes, publishes the protected prompt
and publishes the route last. Restore reads route 1.0 without a manifest checksum.
Versions 1.1 and 1.2 require `manifest_sha256`. Prepare emits 1.2 when the manifest
contains LOC and emits 1.1 otherwise. Restore requires a valid LOC record in 1.2
and rejects LOC in 1.0–1.1. [Architecture](ARCHITECTURE.md) · [ADR-431](ADR-431-loc-contract.md)

The explicit manifest override takes precedence. An absolute path from the
route is used as supplied. A relative path is resolved against the route
directory. The checksum covers the selected manifest and is checked before
Fernet key access or decryption. An actor who replaces both files can recompute
the checksum. Fernet authenticates encrypted records individually.
The Library API obtains the route path from `RestoreContext`, allows repeated
restoration and uses `IntegrityError` for artifact integrity failures.
[Security](SECURITY.md) · [Threat model](threat-model.md) · [Library API](LIBRARY_API.md)

## Adversary and guarantee

The adversary can read, remove, reorder and replace any file in the artifact
set, including the signature. They can change the route path field, recompute
the checksum, present observed artifacts again and control the provider
response. They cannot alter trusted local policy or the public-key registry or
access the Ed25519 private key, process memory, Fernet keys or the OS account
authority that controls these resources.

Restore accepts an artifact pair only if a key trusted in the selected profile
signed the route and the manifest bytes match the signed SHA-256 value. This
depends on Ed25519, SHA-256 and the integrity of the trusted local configuration.
Removing artifacts can deny service. The signature covers the pair. The prompt
and provider response retain their existing handling rules. Only the protected
text intended for the external consumer may cross the trust boundary.

## Wire format and signing input

The signed route has `format_version: "2.0"` and an adjacent binary
`route.json.sig`. The required route fields, including `manifest_sha256`, are
retained. LOC is optional in 2.0. A LOC record must follow the 1.2 record type and
token syntax. The manifest and token formats are unchanged.

Signature file version 1 is exactly 101 bytes. Offsets are zero-based. Bytes
0–3 are ASCII `PGWS`, byte 4 is `0x01`, bytes 5–36 contain the key ID and bytes
37–100 contain the raw 64-byte signature. The key ID is the binary SHA-256 of
the standard 32-byte raw Ed25519 public key. Version 1 uses pure Ed25519, with
no prehash mode or algorithm negotiation. [RFC 8032, §5.1](https://www.rfc-editor.org/rfc/rfc8032.html#section-5.1)

```text
R       = all bytes of route.json
M       = all bytes of manifest.json
kid     = SHA256(raw_public_key)
header  = ASCII("PGWS") || 0x01 || kid
message = ASCII("PrivacyGateway/route-manifest-signature") || 0x00
          || header || uint64_be(len(R)) || R
sidecar = header || Ed25519.Sign(private_key, message)
```

`R` is the exact UTF-8 file without a BOM. Its `manifest_sha256` value is exactly
64 lowercase ASCII hexadecimal characters encoding SHA-256(`M`). The signed
digest binds every byte of the manifest. Whitespace, field order, Unicode
escapes and line endings in the route are covered verbatim. The verifier
does not reserialize or normalize the JSON. Reject duplicate route object
keys, an unknown route or signature file version, a wrong signature file
length and trailing signature bytes. Changes to the wire format require
a separate version.

## Prepare and restore

1. Prepare selects the active signing key in the trusted profile. It hashes and
   signs snapshots that it owns and publishes those same bytes. It never signs
   bytes obtained by reopening a mutable destination. With `overwrite=False`,
   the existing preflight collision check includes the signature file. Publish
   manifest, prompt, signature and route in that order using the existing
   per-file atomic publication primitives. A partial failure or a concurrent
   update can temporarily make the set unrestorable. The set has no transaction
   or crash-durability guarantee. A signing failure aborts prepare without
   returning success or falling back to unsigned output.
2. In signed mode, restore reads the route and signature file, validates the
   signature file and resolves the key ID through trusted policy. It verifies
   the signature before parsing or acting on route fields. It parses the same
   verified route bytes, requires 2.0 and resolves the manifest using the
   existing override and absolute/relative path rules.
3. Restore checks SHA-256 on a snapshot of that manifest and processes those
   same bytes, including across Fernet key candidates. It never reopens the
   manifest path after verification. Pair authentication precedes Fernet key
   access, parsing the manifest and decrypting its records. Library API context
   handling and the separate workspace cleanup authorization are preserved.
   Restore publishes or returns text only after the applicable record and token
   checks pass.
4. A missing or malformed signature, an unknown or revoked key, an unsupported
   version, unavailable trusted policy or digest mismatch blocks text output
   and publication, including in lenient mode. Pair authentication failures
   use the existing CLI integrity error category and Library API
   `IntegrityError`. Local store failures use the existing configuration or
   key-store categories. The owner approved `--signing-profile DIR` and
   `GatewayConfig(signing_profile_dir=...)`, with explicit per-call legacy
   selection via `--legacy-unsigned` or `legacy_unsigned=True`. A missing or
   corrupt profile maps to configuration_error (exit 3) / ConfigurationError.
   Artifact authentication failure maps to configuration_error (exit 3) /
   IntegrityError. A missing active private key maps to key_not_found (exit 4)
   and a backend failure to keystore_error (exit 4), both KeyStoreError in the
   Library API. Diagnostics exclude artifact contents, key material and
   restored values. [CLI JSON contract](ADR-150-cli-json-contract.md)

## Key storage, trust and rotation

Generate an independent 32-byte Ed25519 seed using the crypto library's secure
generator. Store it in the system keyring in a namespace separate from Fernet.
The owner controls the profile's external verification registry in a local
directory outside the artifact workspace with restricted write access. Each
entry records the raw public key, key ID and state (`active`, `verify-only` or
`revoked`). Recompute the key ID on load. A profile has at most one active
signing key. The trusted operator or embedding application selects the profile
and its scope. Artifacts cannot select a profile or add trusted keys. Establish
trust by owner-controlled local initialization or by import after checking the
full fingerprint over a trusted channel. Disable automatic imports and trust
on first use.

Serialize rotation per profile. Create the new seed and confirm its public key
before atomically promoting the new entry to active and demoting the previous
entry to verify-only in the registry. Operations use a consistent registry
snapshot. An interrupted rotation can resume by key ID after checking the
key correspondence. A crash between stores can leave an inactive seed for
later cleanup. A missing active seed causes prepare to fail. Delete the old
seed after switching and after signing operations using its snapshot have
finished. Registry updates and keyring changes are separate operations.
Retain verify-only public keys for the lifetime of archives that need them.
Revocation rejects all signatures from the revoked key on subsequent checks,
including historical signatures. Reading historical pairs also requires the
applicable Fernet keys.

## Migration and downgrade protection

After adoption, standard prepare emits signed 2.0 pairs and standard restore
requires a signature by default in both CLI and Library API. A signing failure,
missing signature or claimed 1.x version never selects a different mode.
Standard restore rejects 1.0–1.2 even when their manifest checksum matches.

A trusted operator can explicitly select a separate legacy restore mode for
an individual operation after checking archive provenance. That mode accepts
only 1.0–1.2 and applies their existing checks. Legacy pairs lack proof of
origin. Downgrade protection applies to updated readers in the standard mode.
To migrate an archive, run prepare again from trusted source data. Automatic
signing of legacy pairs would let an already substituted pair acquire a valid
signature and is excluded.

## Replay

The owner explicitly excluded replay protection from #433. A correctly signed
pair can be presented again or substituted for a different pair within the
same trust profile. A signed timestamp records what the signer asserted. It
does not establish freshness or identify the expected pair for the current
request. Repeated restore remains supported.

If expected-pair checks are requested later, use a separate owner-approved
task. It needs a signed run identifier and trusted state outside the artifact
directory binding the restore request to its expected identifier. Single-use
restore additionally needs a rollback-resistant record of consumed identifiers
and a policy for retries, concurrency, state loss and failure between marking
consumption and returning output. A separate demo should restore the expected
pair and reject an older, correctly signed pair under the same trust profile,
with both Fernet keys available. A single-use demo should also show rejection
after restart and at most one success among concurrent attempts.

## Acceptance scenarios for implementation

- Publish an independent synthetic test vector with exact route bytes, manifest
  bytes, signing input, public key and signature file in hex and verify it
  across supported OSes. Restore expected synthetic Russian and English text
  through CLI and Library API. Cover a pair with LOC and one without LOC.
- For the epic demo, start with a genuine pair A and generate synthetic pair B
  with the same response token shapes and the same test Fernet profile. Replace
  A's manifest with B's and recompute the manifest checksum in A's route. In
  the baseline build, do this with a valid 1.1 or 1.2 pair and confirm that the
  checksum-only reader returns B's values. In the candidate build, use a signed
  2.0 pair and keep A's original signature. Confirm signature rejection before
  Fernet key access and no restored text on stdout, in a returned payload or in
  an output file. Record the actual error code or exception. Keep all artifacts
  and restored text local.
- Cover route-only and manifest-only tampering, missing or corrupt signature,
  unknown and revoked keys, all 1.0–1.2 downgrade paths, manifest overrides with
  identical and different bytes, path replacement between check and use,
  signing failure during prepare, legacy restore and normal key rotation.
  Verify the accepted replay semantics with two intact signed pairs and with
  repeated presentation of the same pair.
