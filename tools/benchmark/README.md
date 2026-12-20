# Local paired privacy benchmark

`privacy_pipeline.py` implements the registered 192-pair protocol in
[`docs/privacy-pipeline-benchmark.md`](../../docs/privacy-pipeline-benchmark.md).
It uses the public Library API and an in-memory local key backend. Keep the
registration directory outside Git and restrict it to the owner: it contains
synthetic plaintext, protected text, artifacts, and the blinding seed.

Run all stages through `run-on-d` using the same Python environment. The
candidate and baseline source trees must be pinned to the full SHAs in the
registration. Capture resolved dependencies (`python -m pip freeze`) in a
private file before registering and pass its SHA-256 as `--dependencies`.

```text
privacy_pipeline.py register DIRECTORY --baseline-sha SHA --candidate-sha SHA --dependencies FREEZE_SHA256 --baseline-source SOURCE --candidate-source SOURCE
privacy_pipeline.py observe-pair DIRECTORY --baseline-source SOURCE --candidate-source SOURCE
privacy_pipeline.py blind DIRECTORY
privacy_pipeline.py score DIRECTORY
privacy_pipeline.py report DIRECTORY
```

Registration freezes fixture/scoring truth and script digests, thresholds,
execution and reporting seeds, API configuration, and a commitment to the
private blinding seed. Registration checks both source trees against the
declared Git commits and records their content digests. `observe-pair` checks
the paths and digests before and after execution; Git worktrees must also
have the declared HEAD and a clean status. It alternates revision order per
registered case. `blind` strips labels and writes a local observation mapping.
`score` consumes all blinded pairs once and freezes the score. `report` reveals labels
only after scoring and writes `aggregate-report.json`; only that file's counts
and decision may leave the private directory. Never rerun or overwrite a
registration. For a fixture, scoring, or implementation defect, preserve the
old directory and make a new registration for a full paired rerun.
