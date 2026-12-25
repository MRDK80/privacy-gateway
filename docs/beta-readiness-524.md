# Beta release rehearsal and readiness assessment (#524)

Status: **preliminary, hold the Beta release decision**. This rehearsal is pinned
to roadmap commit `5db3e6702e979ba39c2897026b7872e86e2fb704` before the
user-journey review in #523. Rebuild and repeat the gates on the later roadmap
commit before a final readiness recommendation. No version, tag, release,
workflow dispatch, package-index setting, or publication was changed.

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

| Artifact | SHA-256 from this local build |
| --- | --- |
| `privacy_gateway-0.5.0-py3-none-any.whl` | `177223f1cf1f4b2fcdc7733db838000bcb86de1c8dc4e28373911f5156497030` |
| `privacy_gateway-0.5.0.tar.gz` | `f051c77fb7d30cb282493100643a587fbc672d4d5d40fc62be856a8b35eacf4b` |

The full local gate on the documentation change passed: `pytest -q` reported
1,466 passed, 8 skipped and 12 xfailed; Ruff, mypy (138 files) and all
pre-commit hooks passed. The baseline roadmap SHA has five successful push
CI checks: Ubuntu and Windows on Python 3.11 and 3.12 (run 51697775287), plus
pre-commit (run 51697775247). They do not replace exact CI for a future #524
task PR or for the roadmap after #523.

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

At this preliminary snapshot, roadmap epics #511 and #512 are open; #523 and
#524 are open under #511, and #525 and #526 are open under #512. The #512
format/integration assessment does not block Beta by the roadmap's stated
ordering. No separate open defect issue was found in that issue inventory.
This does not establish an absence of defects. The
unresolved #523 user-journey review is a completion gate for #524, and any
confirmed disclosure or data-loss defect blocks release under roadmap #505.

## Decision, final gate, and recovery

**Current recommendation: HOLD.** Finish #523 and rerun the package gate,
four local quality commands, exact task and roadmap CI, and a synthetic
install-to-restore journey on the final source SHA. Then record a final
`ready with stated limits` or `blocked` decision with exact evidence. The
Beta naming/version and publication setup require separate owner decisions.

This rehearsal can be undone by removing its disposable build directory and
venvs; it did not alter a release identifier or public package. For any future
partial or uncertain publication, first compare primary action results and
PyPI filenames/hashes read-only. Do not retry an upload automatically,
overwrite a version, or move a tag. [RELEASE.md](RELEASE.md) and
[POST_PUBLICATION.md](POST_PUBLICATION.md) define the separate production and
post-publication requirements; this local simulation is not their completion.
