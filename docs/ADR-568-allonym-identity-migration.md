# ADR-568: Allonym identity and compatibility migration

Status: **accepted by the owner on 26 December 2026 (MSK)** under
[#568](https://github.com/MRDK80/privacy-gateway/issues/568).
This decision authorizes the contract for implementation tasks; it does not
authorize a repository Settings change, release or PyPI publication. The
current source baseline is main
`385b9b27623e25bd4a46e5d09e2c0749a40507c3`.

The owner states that the current project has not been downloaded or used by
others. This is a planning assumption, not telemetry proof. The rename needs
no promise to migrate external installations. It still must not silently
delete local development material or weaken the signed-artifact checks.

## Decision

Make `allonym` the distribution name, canonical Python import, primary CLI
command, and eventual `MRDK80/allonym` repository name. Keep `pgw` as an
equivalent CLI entry point through at least the first three published
Allonym releases, counting prereleases and patch releases. Removal requires a
later explicit owner decision;
there is no automatic expiration. The existing public `privacy_gateway` Python
import will not be shipped by the new distribution. This is a deliberate
breaking import change, distinct from retaining the `pgw` command.

The legacy import cannot safely be offered as a convenience shim in the new
wheel: another maintainer's published `privacy-gateway` distribution also
installs `privacy_gateway`. Co-installation and uninstall would have ambiguous
file ownership. Any local code using the existing source installation must
change imports to `allonym`. The package must never silently import the
unrelated project.
The six public top-level Library API classes and public exceptions retain their
behavior and names under the new module. The old import's removal needs a
clear migration note and installed-package tests.

Both `allonym` and `pgw` invoke the same command implementation, with the same
subcommands, arguments, machine codes, process exit codes and refusal behavior.
They produce equivalent stdout and stderr, except for the executable name in
help, usage and human remediation text. `--help` and `--describe` identify the
invoked command as `allonym` or `pgw` respectively; the `program` field follows
the executable name. Machine-readable result fields and security decisions do
not vary with the alias. `python -m allonym` uses the new name. No
`python -m privacy_gateway` module is included. The current CLI has no
`--version` flag; this rename does not add one. Package metadata and the
relocated `__version__` literal report one identical version for both entry
points. Existing tests for `pgw --describe` continue to apply; new tests cover
the canonical entry point, human remediation strings and pipx
install/reinstall/upgrade for both commands.

## Existing protected state

No external state migration is promised under the owner's usage assumption.
Keeping existing local identifiers is nevertheless the smallest safe change:
it avoids new cryptographic formats and preserves development artifacts. Keep
the following identifiers and wire formats stable in the first Allonym release:

| Existing identity | Compatibility consequence |
| --- | --- |
| Fernet keyring service `privacy_gateway`, users `fernet_key` and `fernet_key_retired` | Existing manifests remain decryptable; changing the service would orphan the keys. |
| Signing seed service prefix `privacy_gateway.ed25519`, with a profile-path-derived suffix, user `seed` | Reuse the exact existing profile path to sign new artifacts; merely moving the profile changes the keyring lookup namespace. |
| `ed25519-keys.json`, its lock, route/manifest/prompt/signature filenames and signed route formats 2.0/2.1/2.2 | Existing signed text, JSON and YAML artifacts verify without rewriting or re-signing. |
| `PGWS` signature header and `PrivacyGateway/route-manifest-signature` domain | Signature checks retain their current authentication boundary. |
| RestoreContext version 2 MAC label `privacy-gateway/restore-context/v2`, `.pgw-owner` marker and quarantine prefix | Serialized contexts and owned workspace cleanup retain their existing trust checks. |

These are compatibility identifiers, not public product names. No automatic
profile-directory move, key duplication, keyring migration, signing-domain
rename, token-format change or silent re-encryption is proposed. An explicit
future migration needs a separate security decision and recovery plan. Existing
version-1 contexts remain unsupported; legacy unsigned routes still require
explicit per-call selection. A moved profile may permit verification with its
public registry, but cannot be assumed to have the signing seed at the new
path. Tests must distinguish restore from new prepare/sign after a move.

## Package and release identity

The only package version source remains a literal `__version__`, relocated
with the canonical module. The next version is a separate release decision;
the existing `v0.5.0` tag remains immutable and retains its historical source.
Active package metadata, build verifiers, install guides and release workflow
must use the new distribution and import names. Historical evidence and SHA
links remain truthful and are not bulk rewritten.

Concrete edit inventory for implementation: `pyproject.toml` (distribution,
scripts, dynamic version, package-data, project URLs and first-party settings);
the `src/privacy_gateway/` package tree, especially `__init__.py`,
`__main__.py`, `bootstrap.py` and `cli.py`; tests and fixtures that import the
package or assert CLI presentation; `tools/verify_package_build.py`,
`tools/verify_published_package.py` and `tools/release_evidence.py`;
`.github/workflows/publish-pypi.yml`; `docs/LIBRARY_API.md`,
`docs/RELEASE.md`, `docs/SECURITY.md`, bilingual README and installation guides.
Search the remaining active CI, documentation and tooling for old names, but
preserve historical records and the protected internal identifiers listed
above. Verify wheel and sdist file lists, entry-point metadata and pipx
upgrade/reinstall behavior after the edit.

At draft time the public PyPI JSON endpoint has no published `allonym` project
(HTTP 404). That does not prove availability or reserve the name. A PyPI
pending Trusted Publisher also does **not** reserve it. The earliest legitimate
name claim is the first actual published, functional Allonym prerelease after
its source, metadata, artifact contents, local installation, exact CI,
protected environment, Trusted Publisher identity and owner release approval
are checked. No empty stub, placeholder package or direct API-token fallback
is proposed. Beta publication remains HOLD under #554; a separately approved
alpha prerelease would not assert Beta readiness.

Repository rename follows the code's final roadmap-to-main merge and the
exact new-main CI, and requires separate owner approval for GitHub Settings.
GitHub redirects normal repository URLs and Git traffic but does not redirect
action or reusable-workflow references. Release admission, documentation,
connected automations, rulesets and PyPI OIDC identity must be checked at the
new address before a publication run. Do not reuse the old repository name
while relying on redirects.

## Required acceptance matrix

1. Compare clean wheel and sdist installs in separate venvs and pipx,
   including metadata, both CLI entry points and the canonical import. Prove
   the Allonym wheel and sdist do not ship `privacy_gateway` files by static
   file-list and wheel RECORD comparison; do not execute the unrelated package.
2. Verify `pgw` and `allonym` help, introspection, representative CLI and
   Library API operations, failures and exact command-name presentation.
3. Use only synthetic pre-rename artifacts and profile material to test
   signed text/JSON/YAML restore, fresh signing under the same profile path,
   process restart, moved-profile failure, malformed/foreign context refusal,
   strict unknown-token refusal and explicit discard. Never use a real
   keyring or user documents.
4. Run full local gate and exact Ubuntu/Windows Python 3.11/3.12 plus
   pre-commit CI on pinned task, roadmap and final main SHAs. Report local and
   CI results separately and preserve the existing no-export-on-refusal rule.
5. Before any PyPI publication, verify the actual uploaded artifact hashes,
   project owner, exact source/version/tag, environment approval and Trusted
   Publisher identity. A dry-run does not reserve the project name.

## Decisions still separate

- Decide separately on the exact first Allonym version, any early functional
  alpha publication, GitHub repository rename and final Beta release. This ADR
  by itself authorizes none of those external operations.
