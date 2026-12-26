# ADR-556: Explicit context for three residual private values

Status: accepted by the owner on 26 December 2026 for #556. This ADR records
the decision. The detector implementation is tracked separately in epic #555:
#557 (out-of-dictionary person), #558 (metric), #559 (duration), and #560
(independent verification).

## Problem and boundary

The frozen #516 synthetic matrix, replayed after #519, has six `OK` outbound
private-value misses: one RU and one EN for each of an out-of-dictionary
person, a metric, and a duration. The paired public examples are deliberately
similar. Dictionary lookup is exact, not general name recognition; a percent
sign or time unit alone cannot establish that a value is private. The
independent validator's `OK` is not a semantic disclosure guarantee.

The boundary follows [ADR-519](ADR-519-explicit-document-context.md):
protect an explicitly marked private value, leave an ordinary or explicitly
public value available to the consumer, and refuse a marked value that cannot
be safely interpreted. Do not infer privacy from a name's shape, a number, a
unit, a nearby unrelated word, or a guessed document-wide intent.

## Text contract

Only a label at the start of a line, followed by `:`, marks the value on that
line. ASCII case is ignored in English labels. Leading horizontal whitespace
is allowed. The label and line terminator remain unchanged. The value is the
nonempty remainder after the colon, excluding surrounding horizontal space
and a final sentence period. Do not span another line. Embedded sensitive
values still undergo existing independent checks; a new finding must not cover
and thereby authorize a secret or blocked route.

| Class | Private labels | Public control |
| --- | --- | --- |
| Out-of-dictionary person | `private internal person`, `секретный internal person`, `частное лицо`, `конфиденциальное лицо` | A fictional character under `public example` |
| METRIC | `private internal conversion`, `секретный internal conversion`, `private metric`, `внутренний показатель` | A percentage under `public tutorial` |
| DURATION | `private internal response time`, `секретный internal response time`, `private duration`, `внутренний срок реакции` | A time interval under `public tutorial` |

The frozen matrix uses the mixed-language labels above. The additional
labels support explicit marking in ordinary RU/EN text. For an
out-of-dictionary person, the mark produces an existing `PERSON` finding for
the entire value. The mark asserts privacy without general name recognition.
Existing dictionary findings continue to apply without these labels.

## JSON and YAML contract

An exact member name (case-insensitive, at any nesting depth) marks one
nonempty decoded string value. The private keys are:

| Class | Keys |
| --- | --- |
| Out-of-dictionary person | `private_person`, `internal_person`, `секретное_лицо`, `внутр_лицо` |
| METRIC | `private_metric`, `internal_metric`, `секретный_показатель`, `внутр_показатель` |
| DURATION | `private_duration`, `internal_duration`, `секретный_срок`, `внутр_срок` |

The marked scalar, including internal newlines, receives one finding and
restores to the identical decoded string. The key, container shape, value
type, and unrelated public values remain intact. Any nonstring value under a
private key refuses preparation without export, including `0`, `false`, `null`,
and empty containers. Values retain their types. An empty string has no
private value to protect. These rules apply to the keys in the table. The
existing `DOCUMENT` contract and generic keys retain their behavior.

## Ambiguity and precedence

An explicit private label or key with a nonempty value that cannot be safely
tokenized must produce a non-`OK` result with no exported payload. Refuse when
recognized marks disagree about the same value: a private mark combines with
an explicit public mark such as `public example:` or `public tutorial:`, or
two private marks of different classes overlap. A public neighbor applies
to its own value. Public marks leave the existing detectors in force. An
unmarked ambiguous value follows the existing rules and still requires
manual review before external handoff.
Existing secret and blocked-routing decisions take precedence over a new
contextual token. Preserve the independent validator, routing allowlist,
strict restore behavior, and the rule that only intended protected text can
cross the external boundary. CLI, Library API, token, manifest, and route
shapes retain their existing formats.

## Acceptance evidence and limits

A baseline replay on Allonym `main` at
`29238bd51e3257edc3b11a452a16019fd630dabf` with Python 3.12.3 measured the
registered 80 synthetic cases. The original registration and measurement script
were verified by SHA-256. A local adapter mapped the old module names to
`allonym` and left the registered cases and measurement script byte-identical.
The replay reproduced TP 30, FP 2, FN 10, TN 38, and six outbound misses.
The six misses are the RU and EN positives for each of the three target classes.
This baseline checks the behavior before implementation.

Retain the original scoring when recording the frozen comparison. Its
`DICTIONARY_OOV` ground-truth label differs from `PERSON`, so verify those cases
also through the outbound result and separate `PERSON` token assertions. A
refusal counts against outbound exposure only, with the detector counts
reported independently.

Pin both baseline and candidate SHAs. Replay the frozen #516 80-case matrix:
all six known private positives must cease being `OK` outbound misses, and
the two known frozen false positives must not increase. Test paired public
controls, adjacent punctuation, multiline and nested values, invalid types,
overlaps with secrets and blocked routing, and exact restore using synthetic
RU/EN text, JSON, and YAML through CLI and Library API. Register a separate
seeded holdout before tuning implementation and report its results separately
from the frozen replay. Local gate and exact Ubuntu/Windows CI are required
for each task. These tests do not establish universal recall, imply NER, or
remove the need for manual review of unsupported context. Beta remains HOLD
under #554 until a separate release decision.
