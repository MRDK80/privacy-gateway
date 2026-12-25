# ADR-526. Evaluate a local interface and integrations

Status — **Accepted as evaluation direction by the owner on 25 December 2026;
no implementation, security policy, or public contract change authorized**.
[Task #526](https://github.com/MRDK80/privacy-gateway/issues/526) ·
[Epic #512](https://github.com/MRDK80/privacy-gateway/issues/512) ·
[Roadmap #505](https://github.com/MRDK80/privacy-gateway/issues/505).

## Accepted direction and existing boundary

The owner selected a bounded **in-process adapter of the existing public
Library API** as the first no-service design target for a small synthetic batch.
This selects the evaluation direction, not a product implementation. It needs
no daemon, socket, HTTP listener, external provider, 1C connection, or new
public API. A GUI is a useful later client for operator review, but it does not
remove the need for the same
per-document orchestration and a separately designed review contract. A loopback
service is deferred until a concrete interoperability need justifies a new
authentication and process boundary; localhost alone is not authorization.

The current public facade supports explicit `text`, `json`, and `yaml` modes,
`prepare`, `restore`, and `discard` ([Library API](LIBRARY_API.md),
`src/privacy_gateway/facade.py`). `PreparedPayload` exposes protected text,
opaque context, correlation ID, and token count. It exposes no supported
replacement spans or detector findings. CLI and Library API have independent
contracts; a CLI JSON envelope or internal report is not an API for a GUI.
The [ADR-525 evaluation](ADR-525-format-expansion-evaluation.md) accepts bounded
CSV only as a **future design target**. No CSV/TSV/office input is accepted by
this evaluation or by the current facade.

The [security policy](SECURITY.md) permits only the intended protected document
to cross an external consumer boundary. Source and restored values, context,
route, manifest, signature, key material, configuration, and sensitive
diagnostics stay local. Protected output may still disclose unsupported or
contextual information; reversible pseudonymization is not anonymity. A
`BLOCKED` or `PENDING` prepare decision supplies no exportable payload. Strict
restore authenticates local artifacts and rejects unknown or malformed response
tokens; a missing known token is counted, not invented. Cleanup is explicit and
best effort under the documented residual limits.

## Comparison on the required scenarios

| Scenario | In-process Library API adapter | Local GUI | Selection consequence |
| --- | --- | --- | --- |
| Batch | A bounded caller can invoke one `prepare` per item, keep contexts separate, collect neutral per-item outcomes, and call `discard`. The facade provides no batch transaction, queue, retry, or persistence contract. | Queue and progress display help an operator, but the GUI still needs the same orchestration and local state policy. | Prototype the per-item lifecycle first. Do not promise all-or-nothing processing or automatic resumption. |
| Review of replacements | Protected text and token count can be shown beside the source on the trusted machine. A text diff is heuristic; JSON/YAML serialization may change presentation. | Visual comparison is useful, but exact highlighted spans, types, and per-token decisions require a separate supported review model. Widget history, clipboard, accessibility, crash logs, and screenshots can retain sensitive text. | Permit coarse document-level approve/refuse in a prototype. Do not claim exact replacement annotations or use internal manifests as a shortcut. |
| Dictionaries | `GatewayConfig.entities_config_path` selects a local detector YAML. The sample config has dictionary values, but the public API has no dictionary CRUD, revision, or concurrent-edit contract. | Editing needs schema validation, owner-only storage, revision pinning, conflict handling, rollback, and a decision about sensitive entries. | Use a fixed synthetic config for a batch. Defer editing and do not silently reload a changing file mid-batch. |
| 1C | A future caller could hand off only an explicitly selected protected document and a non-sensitive correlation handle, then treat the returned document as untrusted. | Manual review/copy is possible, but clipboard and UI automation are additional disclosure surfaces; they do not define 1C transport. | Sketch an exchange only. Encoding, transport, 1C permissions, authentication, lifetime, and error mapping need a separate decision and Windows/1C evidence. |

Choose the in-process prototype when it can demonstrate per-item refusal,
independent cleanup, and unchanged-response restoration without another trust
boundary. Choose a GUI when supervised human review is the primary workflow
**and** the review-data contract and local state protections are specified.
Choose a local service only when an actual client requires process separation
and its binding, authentication, authorization, concurrency, error, and
lifecycle rules are approved. None of these choices alone authorizes export
to an external provider.

## Trust boundaries and minimal prototype contract

1. The operator supplies a small, bounded list of synthetic documents with
   explicit format (`text`, `json`, or `yaml`) and generated non-sensitive IDs.
   Reject unsupported formats and oversize inputs. Do not select a parser from
   a file suffix or content guess. Each document gets a separate prepare
   context and result. JSON/YAML obey [ADR-438](ADR-438-structured-json.md) and
   [ADR-440](ADR-440-structured-yaml.md), including their signed format binding,
   resource limits, independent validation, and structure/type/value rules.
2. The adapter runs under the trusted local OS account with an owner-controlled
   signing profile and configuration. It never calls a real provider in this
   prototype. It offers only an `OK` document's `prepared.text` for deliberate
   local review or a synthetic unchanged-response round trip. A failed item
   cannot leak an earlier or later item's protected output. No automatic batch
   export follows from one success.
3. Keep source, configuration/dictionary, opaque context, artifacts, and
   restored output on the trusted side. A future 1C boundary receives only a
   deliberately selected protected document and non-sensitive handle; the
   handle conveys no authority to restore. A returned document is untrusted
   even when it came from a local process. `restore` uses the matching local
   context in strict mode. Restored text remains sensitive.
4. Release every owned context in a `finally` path after its synthetic response
   step, recording a neutral cleanup outcome. If release fails, surface an
   operator-visible neutral failure and preserve evidence for controlled local
   handling; do not claim secure erasure. Never log source/protected/restored
   document bodies, token candidates, dictionary entries, context tokens,
   paths, raw exceptions, or traceback causes. Status and bounded counts may
   be recorded only under the existing reporting boundary.

The adapter needs an application policy for batch size, memory, and operator
authority before implementation. This accepted direction does not define a
new Library API, precise preview model, dictionary editor, persistent queue,
CSV invocation, service protocol, or 1C connector. Each would alter the
surface or trust boundary and needs an owner-approved follow-on design.

## Decisions left open

- The bounded batch limit, memory budget, operator authority, and failure
  handling for an actual adapter implementation.
- A precise replacement-preview data model, dictionary editing and revision
  workflow, and GUI state/clipboard policy.
- Any HTTP service or real 1C transport, including authentication, process
  identity, encoding, lifecycle, diagnostics, and Windows/1C verification.
- A separate CSV implementation contract after ADR-525. The current selector
  remains limited to text, JSON, and YAML.

## Synthetic acceptance evidence required before implementation

- On one pinned SHA, prepare RU text, EN JSON with an exact large decimal, and
  YAML with a quoted email and typed boolean. Restore unchanged protected
  documents: compare text character-for-character and decoded structured
  keys, array order, scalar types, exact numbers, and values. Do not compare
  JSON/YAML whitespace or quote style.
- In one batch include a named-secret refusal, a policy `PENDING`, and an `OK`
  document. Only the `OK` item is reviewable; neither refusal yields an
  exportable document. A later strict restore with an invented token yields no
  restored result. Verify distinct contexts and explicit cleanup, including
  how a cleanup failure is surfaced without publishing sensitive details.
- Compare two synthetic, owner-controlled dictionary revisions in separate
  batches. A revision change during one batch is refused or deferred by the
  adapter; do not imply the facade itself pins detector configuration. The
  display must not claim token-to-source mappings it cannot prove.
- For a 1C interface sketch, use an in-memory synthetic stub only. It receives
  the selected protected document and a non-sensitive handle, never context or
  keys. A real 1C transport, GUI, keyring, external provider, and service are
  outside this decision and require separate evidence.

This document is a design comparison on roadmap base
`bfc6b0a496ae003321e4064b28817769746b918f`, which includes the accepted
ADR-525 evaluation. Its before/after demo shows only the documentation diff.
The first design target remains limited to text, JSON and YAML; any later CSV
implementation needs its own approved contract and verification.
