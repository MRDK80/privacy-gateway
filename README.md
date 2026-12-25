# Allonym

[English](https://github.com/MRDK80/privacy-gateway/blob/main/README.md) | [Русский](https://github.com/MRDK80/privacy-gateway/blob/main/README.ru.md)

A local CLI and Python library for preparing corporate text before manually
sending it to an external language model. It detects supported PII and secrets,
replaces values with tokens such as `[TYPE_N]`, encrypts the mapping, validates
the protected text, and restores original values in the model's response locally.

For individual users and small teams working locally before a manual LLM
handoff. The operator reviews the protected text and keeps restoration material
on the local system.

## Status

The local detection, pseudonymization, artifact preparation, independent
validation, strict response restoration and key-management stages are implemented,
along with a stable library API. Package metadata declares
`Development Status :: 3 - Alpha`. See the [changelog](https://github.com/MRDK80/privacy-gateway/blob/main/CHANGELOG.md).

This English entry point is part of an ongoing documentation migration. Linked
guides may still be in Russian. CLI text follows the approved English default;
the [language policy](https://github.com/MRDK80/privacy-gateway/blob/main/docs/LANGUAGE_POLICY.md)
explains the migration scope. A link does not imply that its target is translated.

<!-- pgw-section: protection-boundary -->
## Protection boundary

Allonym performs pseudonymization, not guaranteed anonymization.

What it provides:

- Original values are encrypted locally; `manifest.json`, `route.json` and
  operational reports do not contain those values in plaintext.
- The external model's response is untrusted input: `restore` classifies tokens
  and uses strict mode by default.
- The restoration context, manifest and key material stay local. Send only the
  protected text intended for the external consumer, never the entire prepared
  payload.
- Ed25519 authenticates route 2.0 and its digest of the selected manifest.

What it does not provide:

- False negatives remain possible. Detection uses implemented rules and dictionaries, with optional local NER;
  unknown data classes may remain undetected.
- Multiline secrets and passwords outside keyword patterns are not recognized.
- Indirect identification from combinations of pseudonymized fields is not prevented.
- An intact signed pair may be replayed within the same trust profile.
- The result of `restore` is plaintext and needs the same protection as the source.

See the [security model](https://github.com/MRDK80/privacy-gateway/blob/main/docs/SECURITY.md),
[threat-model overview](https://github.com/MRDK80/privacy-gateway/blob/main/docs/threat-model.md), and
[supported entities and detection limits](https://github.com/MRDK80/privacy-gateway/blob/main/docs/detection.md).

The only declared optional extra is `dev`, containing development and quality
tools. The base installation provides both CLI and Library API; no additional
product extras are declared. See [local NER setup](https://github.com/MRDK80/privacy-gateway/blob/main/docs/local-ner.md).

## Requirements

- Python 3.11 or newer for installation; supported and tested minor versions
  are 3.11 and 3.12 on Linux and Windows.
- Linux: `gnome-keyring` or another SecretService-compatible daemon.
- macOS: Keychain (the backend is supported; macOS is not part of the CI matrix).
- Windows: Windows Credential Vault.

The encryption key is stored in the system keyring. Headless environments need
an active keyring session (`dbus-run-session` and `gnome-keyring-daemon`);
see the [security guide](https://github.com/MRDK80/privacy-gateway/blob/main/docs/SECURITY.md).

The `keyring` library selects the backend. Allonym calls
`keyring.get_keyring()` and checks the selected class against an allowlist of
system backends before accessing keys. Allonym does not support a
`PGW_KEYRING_BACKEND` override.

<!-- pgw-section: installation -->
## Installation

For the CLI, use pipx with Python 3.11 or 3.12. Until a separately approved PyPI
publication, install the verified source commit rather than a same-named package
from an index. If pipx is already installed, on Linux with `python3.12` available:

```bash
pipx install --python python3.12 "git+https://github.com/MRDK80/privacy-gateway.git@55fa6354b7e263e3ce89607e06e7a44c04cdc2bd"
allonym --help
allonym doctor
```

If `allonym` is not on PATH, use the executable path shown by pipx. The
[installation guide](https://github.com/MRDK80/privacy-gateway/blob/main/docs/INSTALLATION.md) provides separate Linux and Windows
PowerShell commands without shell-profile changes, pipx bootstrap, library
installation through venv/pip, updates, uninstalling and safe diagnostics.

For development and quality gates, see [CONTRIBUTING.md](https://github.com/MRDK80/privacy-gateway/blob/main/CONTRIBUTING.md).
The [dependency contract](https://github.com/MRDK80/privacy-gateway/blob/main/docs/DEPENDENCIES.md) describes the sole `dev` extra.
There are no product NER, proxy or provider extras.

## First run

The example below needs a separate repository checkout containing `examples`;
pipx and wheel installations do not install repository examples. Use the
[installation guide](https://github.com/MRDK80/privacy-gateway/blob/main/docs/INSTALLATION.md) to choose CLI and library environments.
Run the key command with the installed `allonym`, and the Python example with the
interpreter of a venv containing the library.

Choose a stable owner-controlled directory outside the artifact workspace for the
signing profile. On Windows configure its ACL for the owner. Initialize it once
in the trusted local environment with a supported system keyring. The following
operator snippet uses the signing module shipped with this version:

```python
from pathlib import Path
from allonym.signing_keys import SigningKeys

profile = Path("signing-profile")
profile.mkdir(mode=0o700)
keys = SigningKeys(profile)
keys.activate(keys.stage_rotation())
```

Keep this directory local. Use the same profile to restore after a restart.
For an older archive of known provenance, select `--legacy-unsigned` on that
restore invocation. This mode accepts only route versions 1.0–1.2.

```bash
allonym key create
python examples/01_quickstart.py
```

`allonym key create` creates the active key in the system keyring. Without a key,
the example fails with a key-store error: this is expected fail-closed behavior.
The example runs `prepare` → a local deterministic response → `restore` →
`discard`, uses only synthetic data and makes no network requests.

Expected output:

```text
tokens_prepared=<N>
tokens_restored=<N>
tokens_missing=0
protected_leak_free=True
roundtrip_exact=True
workspace_clean=True
```

## CLI

Use `allonym --describe` as the source of current command and parameter syntax;
`allonym --help` and individual command help provide interactive guidance.
The key-management operations are `create`, `status` and `rotate` under `allonym key`.
The `pgw` command remains a compatibility alias for at least the first three
published Allonym releases; removal requires a separate decision.

A minimal end-to-end flow:

```bash
allonym prepare --signing-profile ./signing-profile input.txt --out ./pgw_out
# Send only ./pgw_out/prompt.txt to the external model.
# Save the response as llm_reply.txt.
allonym restore --signing-profile ./signing-profile llm_reply.txt --route ./pgw_out/route.json --out restored.txt
```

After a successful prepare, inspect `prompt.txt` locally before any handoff:
supported detection can miss sensitive context. If prepare reports `PENDING`
(exit 2) or `BLOCKED` (exit 3), no usable artifact set is created; do not send
anything. Review the input locally and stop or correct it before preparing
again. There is no CLI flag to approve a `PENDING` result. The
[CLI round-trip guide](https://github.com/MRDK80/privacy-gateway/blob/main/examples/06_cli_round_trip.md) gives the full synthetic
inspection, local artifact-directory relocation and restore steps; the
[installation guide](https://github.com/MRDK80/privacy-gateway/blob/main/docs/INSTALLATION.md) covers reinstall and update.

Strict mode is the default: an unknown or malformed token causes exit code 5,
and no result file is created. Lenient mode requires explicit `--lenient`;
it does not make the model's response trustworthy.

See the [CLI round-trip example](https://github.com/MRDK80/privacy-gateway/blob/main/examples/06_cli_round_trip.md) for verified
flags, exit codes and Bash/PowerShell differences, the
[key-rotation example](https://github.com/MRDK80/privacy-gateway/blob/main/examples/05_key_rotation.md), and the
[architecture guide](https://github.com/MRDK80/privacy-gateway/blob/main/docs/ARCHITECTURE.md) for exit codes, restoration modes
and token classification. `allonym detect` reports detection metadata without
original values; it is not permission to send source text.

<!-- pgw-section: library -->
## Library usage

The following sketch assumes a configured keyring and an existing key. `text`
and `external_processor` are supplied by the application:

```python
from pathlib import Path
from allonym import GatewayConfig, PrivacyGateway

gateway = PrivacyGateway(GatewayConfig(signing_profile_dir=Path("signing-profile")))

prepared = gateway.prepare(text, correlation_id="req-1")
response_text = external_processor(prepared.text)
restored = gateway.restore(response_text, context=prepared.context)

gateway.discard(prepared.context)
```

`prepare` returns protected text and an opaque restoration context. `restore`
checks protected-artifact integrity before returning plaintext. The consumer
calls `discard` to remove artifacts. The [library contract](https://github.com/MRDK80/privacy-gateway/blob/main/docs/LIBRARY_API.md)
defines the lifecycle and exceptions; the [token-format guide](https://github.com/MRDK80/privacy-gateway/blob/main/docs/token-format.md)
defines token syntax. The sketch is not a guarantee that cleanup succeeds after
an application failure; cleanup and other limits are documented in the contract.

## Examples

The [examples index](https://github.com/MRDK80/privacy-gateway/blob/main/examples/README.md) contains reproducible scenarios and
prerequisites: a minimal round trip, a full flow with several entity types,
secret blocking, an untrusted model response, key rotation and a CLI round trip.

<!-- pgw-section: limitations -->
## Known limitations

- Rotation retains one retired key (ADR-23). After a second rotation, manifests
  from the oldest generation can no longer be read.
- Tokens are not stable across runs: numbering is per document, so `[EMAIL_1]`
  can refer to different values in different runs.
- Detection diagnostics do not authorize source-text disclosure.
- `PENDING` is not a permissive `OK`: manual review cannot export an artifact
  that prepare refused to create.
- TOCTOU protection during overwrite needs separate test and implementation-audit
  evidence; this README makes no blanket guarantee.

## Development

[CONTRIBUTING.md](https://github.com/MRDK80/privacy-gateway/blob/main/CONTRIBUTING.md) defines the mandatory local quality gate,
branching model, Python-version policy and reporting requirements.

Do not add real corporate data to the repository. Examples use synthetic values
such as `user@example.com`, `192.0.2.10`, `2001:db8::1` and `+7 900 000-00-00`.
See the [repository security policy](https://github.com/MRDK80/privacy-gateway/blob/main/SECURITY.md) for vulnerability reporting
and the [technical security model](https://github.com/MRDK80/privacy-gateway/blob/main/docs/SECURITY.md).

## Documentation

| Document | Contents |
| --- | --- |
| [Architecture](https://github.com/MRDK80/privacy-gateway/blob/main/docs/ARCHITECTURE.md) | Pipeline, data model, artifact formats and exit codes |
| [Library API](https://github.com/MRDK80/privacy-gateway/blob/main/docs/LIBRARY_API.md) | Public API, context lifecycle and exceptions |
| [Security](https://github.com/MRDK80/privacy-gateway/blob/main/docs/SECURITY.md) | Threat model, trust boundaries and key handling |
| [Detection](https://github.com/MRDK80/privacy-gateway/blob/main/docs/detection.md) | Supported entities and detector limitations |
| [Token format](https://github.com/MRDK80/privacy-gateway/blob/main/docs/token-format.md) | Syntax, numbering and restoration behavior |
| [Decisions](https://github.com/MRDK80/privacy-gateway/blob/main/docs/DECISIONS.md) | Architectural decision record |
| [Examples](https://github.com/MRDK80/privacy-gateway/blob/main/examples/README.md) | Reproducible examples index |
| [Contributing](https://github.com/MRDK80/privacy-gateway/blob/main/CONTRIBUTING.md) | Definition of Done, quality gate and branching model |
| [Language policy](https://github.com/MRDK80/privacy-gateway/blob/main/docs/LANGUAGE_POLICY.md) | Canonical languages and migration/synchronization rules |

## License

MIT — see [LICENSE](https://github.com/MRDK80/privacy-gateway/blob/main/LICENSE).
