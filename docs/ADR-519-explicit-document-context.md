# ADR-519: Explicit private document context

Status: accepted for task #519 by the owner after the #442 assessment. This
decision narrows the first #509 coverage change to `DOCUMENT`.

## Decision

`DOCUMENT` protection requires an explicit private document label. The
detector never infers privacy from a document number's shape.

For text, a line beginning with `private document`, `private internal
contract`, `секретный internal contract`, `confidential document`, `секретный
документ`, `внутренний документ`, or `конфиденциальный договор`, followed by `:`, marks the rest of
that line and immediately following indented nonblank lines as one document
value. The label and the terminating newline stay unchanged. A blank line or
an unindented line ends the value. A label with no value is not a finding.

For JSON and YAML, a nonempty string value under the exact key
`private_doc`, `internal_doc`, `секретный_док`, or
`внутр_док` is one document value, including all newlines in the
decoded scalar. A nonstring nonempty value under such a key is refused rather
than silently exported. Ordinary `document`, public labels and public examples
are unchanged unless an existing detector applies. Structured output retains
the original key and value type. These short labels pass the existing
independent high-entropy validator; longer labels that it rejects remain
blocked, and the validator is not weakened.

The entire marked value receives one `DOCUMENT` token. Existing keyword-secret
and blocked routing findings inside it still refuse preparation; the new
finding cannot hide them. The independent validator and strict restore rules
remain in force. No token, manifest, route, CLI, or Library API shape changes.

`METRIC` and `DURATION` require separate context policies. The narrower change
does not claim complete document discovery or general multiline secret safety.

## Evidence and verification

The frozen #516 text matrix contained an unprotected private internal contract
and a public tutorial negative for each language. Task #519 adds positive and
negative RU/EN text, JSON and YAML tests, multiline boundary tests, nested
secret refusal, round trip and a replay of the frozen #516 aggregate. Only
synthetic values are used. Exact CI on supported Python/OS combinations and
the protected outbound text are required before delivery.
