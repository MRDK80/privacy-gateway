# Architecture boundary audit (#521)

Status: measured on roadmap commit
`c74e90251f3cf80b7b91b26ccb88720722fd5859` (source tree
`b1dd3d272370fb4efe06b79bad87a69fb6665f24`). This audit does not change
runtime code or public contracts. The reference boundaries are in
[ARCHITECTURE.md](ARCHITECTURE.md), [LIBRARY_API.md](LIBRARY_API.md), and
[SECURITY.md](SECURITY.md).

## Method and dependency map

A local AST reader mapped direct first-party imports in 32 Python modules under
`src/privacy_gateway`: 98 edges and no static cycles. The analysis script and
a focused machine-readable map are retained privately. The important direct
boundaries are:

| Caller | Direct internal dependencies relevant to the contract |
| --- | --- |
| `__main__` | `bootstrap` |
| `cli` | `input_parser`, `structured_document`, `json_document`, `pipeline`, `restore`, `routing`, `keystore`, signing and diagnostic helpers |
| `facade` | `structured_document`, `json_document`, `pipeline`, `restore`, `routing`, `keystore`, signing and context helpers |
| `pipeline` | `detector`, `json_prepare`, `structured_document`, `tokenizer`, `validator`, `manifest`, `publish`, signing and key helpers |
| `input_parser` | `json_document`, `structured_document`, shared `models` |
| `structured_document` | `json_document`, `yaml_document` |
| `yaml_document` | `json_document` |
| `json_document` | no first-party imports |
| `restore` | `structured_document`, `json_document`, `manifest`, `crypto`, `keystore`, signing and routing helpers |

The parsers do not import CLI, facade, pipeline or restore. Restore does not
import CLI or facade. CLI and Library facade call shared internal operations;
the public Library boundary remains the top-level exports documented in
`docs/LIBRARY_API.md`. This import map is static and does not resolve calls
loaded by `import_module` or runtime dependency injection.

## Linter findings checked against code and tests

The repository's regular gate has no dedicated dependency-boundary linter.
`deslop-please` v0.3.0 (official Linux x86-64 archive SHA-256
`e14473cc75c707dbfb277cecebc336ba88de27412dfc534da69b24513ac98676`)
was run once with `--lang python` on `privacy_gateway`. It reported no module
cycles or tangles and three heuristic findings:

1. `FinancialObject.entities` is read by one caller in `json_prepare`. The
   object is an internal return value from `json_financial.inspect_object` for
   sibling-field classification. It is not a public field of the Library API.
   Replacing the one read with a forwarding method would add code without an
   observed failure or narrower module dependency.
2. `PerDocumentStrategy._supplemental_spans` is set via its existing
   `set_supplemental_spans` method by `json_prepare`; the caller does not read
   or write the private attribute. The scalar-local offsets must reach the
   token assignment strategy for the documented replacement behavior.
3. The root package has 32 Python files, exceeding the tool's 15-file
   directory heuristic. No cycle or contract violation follows from this
   count. Moving modules would churn imports without a demonstrated benefit.

The full local quality gate and contract tests passed in the task worktree with
this report present:
pytest 1463 passed, 8 skipped, 12 xfailed; Ruff passed; mypy 136 files passed;
pre-commit passed. `tests/test_public_contract.py`,
`tests/test_library_language.py`, `tests/test_doctor.py`,
`tests/test_cli_introspection.py`, `tests/test_structured_json_prepare.py` and
`tests/test_document_context.py` exercise the public exports, CLI catalog,
structured-field behavior and RU/EN text/JSON/YAML round trips. Direct CLI
`--describe` showed `detect`, `doctor`, key operations, `prepare` and `restore`;
top-level `__all__` matched the documented public model and exceptions.
The five GitHub post-merge checks on the roadmap commit also passed: Ubuntu and
Windows with Python 3.11 and 3.12, plus pre-commit. They are separate from the
local gate and do not test this report's later documentation commit.

## Decision and limits

No production refactor is justified by these three findings. Before and after
this audit, the runtime source tree and public behavior are identical. There is
no agreed code correction to rerun through the linter. The checks use synthetic
tests only; static imports cannot prove all runtime calls, data flows or
absence of a security defect. Any later boundary change requires its own
focused regression and unchanged CLI/Library contracts.
