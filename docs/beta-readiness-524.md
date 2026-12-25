# Beta release rehearsal and readiness assessment (#524)

Status: **local rehearsal passed; hold Beta publication**. The baseline is
roadmap commit `e95717014be9cc9e84cf7d356d5d502b2095dfc7`, after the
completed RU/EN user-journey review in #523. The exact local task candidate,
artifact hashes and gate results are recorded in the private task handoff.
Task PR and final roadmap-to-main CI are separate pending gates. No version,
tag, release, workflow dispatch, package-index setting, or publication was changed.

## Scope and reproducible local rehearsal

The source has canonical package version `0.5.0`, `requires-python >=3.11`, and
supported Python classifiers for 3.11 and 3.12. The current development-status
classifier is **Alpha**, so a Beta label needs a separate metadata/version
decision rather than an implied claim from this report. The existing `v0.5.0`
tag points to an older source and must not be moved.

On Linux Mint 22.3 with Python 3.12.3, an isolated editable `.[dev]`
environment ran the nonpublishing package gate through the project `run-on-d`
wrapper, with a unique temporary root outside the checkout:

```text
python tools/verify_package_build.py --temp-root <fresh-D-temp-root>
```

The gate archived exact HEAD, built an sdist and a wheel from that sdist,
checked version/license/package metadata, installed each distribution in a
separate clean venv, checked installed metadata, the real `pgw` entry point,
`--help`, `--describe`, `doctor`, and a synthetic Library API prepare/restore
round trip using only in-memory test keys. It also checked the documented Linux
CLI and Library installation, reinstall and uninstall cycles and ran the
post-publication verifier with a local fixture. Results: normal build PASS,
documented installation PASS for both entry points, and
`LOCAL_SIMULATION_PASS`. The fixture result is not a PyPI publication test.
The documented installation commands use their historical immutable source
pin `21509e10055c36931fd51d71cbaeafdd3e73570a`; their native Linux
install/reinstall/uninstall result does not prove installation of the current
task commit. The separate wheel/sdist clean installs do exercise the current
candidate's package content.

The first post-#523 probe at local merge commit
`95ea4771fc6cdd17b5b1fbf551f242561d206019` produced:

| Artifact | SHA-256 from the post-#523 probe |
| --- | --- |
| `privacy_gateway-0.5.0-py3-none-any.whl` | `e37b3c4ae6c7257ca64af52612a9d2099333ffda9e7168128503c335207bb610` |
| `privacy_gateway-0.5.0.tar.gz` | `bd30a84731f867ff7170e40e5742fa26c4e353b0ac6e25a03ecc12afb3aaee04` |

On the post-#523 source, a focused synthetic suite passed all seven cases:
RU/EN CLI entry-point and Library API preparation/restoration for text, JSON
and YAML, plus restore after moving a signed local artifact directory. Text
was compared exactly; structured formats by parsed structure and values.
The CLI cases in that suite run the source entry point with an isolated test
keyring; the separate package gate tests installed wheel/sdist smoke with one
synthetic text round trip. Neither test sends data to an external provider.

The full local gate on the final documentation commit is recorded with exact
counts in the private task handoff. The post-#523 baseline roadmap SHA has
five successful push CI checks: Ubuntu and Windows on Python 3.11 and 3.12
(run 51702605905), plus pre-commit (run 51702605891). They do not replace
exact CI for a future #524 task PR or its post-merge roadmap SHA.

## Existing metrics and residual risks

The frozen 80-case synthetic comparison from #509 ended at TP 30, FP 2, FN 10,
TN 38, and six outgoing misses. Those counts describe that fixture set; they
are neither population accuracy nor proof that arbitrary user documents are
safe. The small RU/EN spaCy pair was rejected on quality (0 of 6 required
groups), so no production NER is assumed. The #510 dense-document profile
measured a local p95 improvement for 62,813 bytes and 2,731 tokens from
354.49 to 72.24 ms, with similar peak RSS. It did not establish Windows
latency or a memory reduction.

The detector remains intentionally bounded: unknown or contextual private
data may be missed; `METRIC` and `DURATION` have no current detectors. The
protected text must be reviewed manually before any external handoff.
`PENDING` is not approval. Pseudonymization is reversible, restored text is
sensitive, the system keyring is required in normal use, and only the intended
protected text may cross the provider boundary. See [detection](detection.md),
[security](SECURITY.md), and the root README for the full limitations.

At this assessment, roadmap epics #511 and #512 are open; #523 is closed and
#524 is open under #511, while #525 and #526 are open under #512. The #512
format/integration assessment does not block Beta by the roadmap's stated
ordering. No separate open defect issue was found in that issue inventory.
This does not establish an absence of defects. Any
confirmed disclosure or data-loss defect blocks release under roadmap #505.

## Decision, final gate, and recovery

**Current recommendation: local candidate is ready for task PR review after its
exact checks; Beta publication remains HOLD.** Complete exact task PR,
post-merge roadmap, and final main CI before calling the source release-ready.
The local package and RU/EN checks above support a limited Beta candidate,
not a blanket privacy claim. The owner must decide whether the documented
false negatives and manual-review requirement are acceptable for a Beta;
choosing a new version/Beta classifier and validating protected environment,
PyPI identity and a real release dry-run are separate release steps. A failed
gate or confirmed disclosure/data loss makes the decision BLOCKED until
corrected and rechecked.

This rehearsal can be undone by removing its disposable build directory and
venvs; it did not alter a release identifier or public package. For any future
partial or uncertain publication, first compare primary action results and
PyPI filenames/hashes read-only. Do not retry an upload automatically,
overwrite a version, or move a tag. [RELEASE.md](RELEASE.md) and
[POST_PUBLICATION.md](POST_PUBLICATION.md) define the separate production and
post-publication requirements; this local simulation is not their completion.
