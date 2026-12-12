# ADR-440. Structured YAML subset

Status — accepted by the owner on 12 December 2026. Implementation is tracked in
[#441](https://github.com/MRDK80/privacy-gateway/issues/441).
[Task #440](https://github.com/MRDK80/privacy-gateway/issues/440) ·
[Epic #437](https://github.com/MRDK80/privacy-gateway/issues/437)

## Mode and signed artifacts

Select YAML explicitly for prepare with `--input-format yaml` in the CLI or
`input_format="yaml"` in the Library API. The CLI exposes the selector in the
[command catalog](ADR-151-cli-introspection.md). The global
operational JSON envelope follows [ADR-150](ADR-150-cli-json-contract.md).

A signed route with `format_version: "2.2"` requires
`document_format: "yaml"`. Restore chooses the document format after authenticating
the route and verifies the manifest against its signed digest before decrypting.
Reject an unsupported revision or a conflicting format binding. The signed
artifact protocol, token grammar and manifest records follow
[ADR-434](ADR-434-artifact-signing.md) and [ADR-438](ADR-438-structured-json.md).
The YAML revision inherits the signed financial and LOC record checks. Signed
2.0 and 2.1 select text and JSON respectively. Legacy unsigned routes are
ineligible for YAML restoration. The existing routing configuration remains a
separate input.

## Accepted YAML

The document grammar is a subset of [YAML 1.2.2](https://yaml.org/spec/1.2.2/).
Parse events, apply the following rules and build a plain data tree. Apply
the specified scalar resolution independently of PyYAML's default resolver.
Reject every directive in the bounded lexical scan, including reserved ones
that a parser may omit from document events. Reject explicit tags, anchors and
alias events before they can affect construction. Use the same parser and limits for prepare,
reparsing protected output and reading the restore response.

| Construct | Accepted | Refusal |
| --- | --- | --- |
| Stream | One UTF-8 document with an optional start marker and optional end marker | BOM, malformed UTF-8, an empty stream or document, a second document, or a directive |
| Collections | Block and flow mappings and sequences. A scalar may be the root | Malformed nesting and unsupported node constructs |
| Strings | Plain strings, single and double quotes, literal and folded blocks. Use YAML decoding, folding and chomping rules | Invalid escapes and decoded surrogate code points |
| Implicit values | Lowercase `null`, `true`, `false` and finite numbers matching the JSON number grammar | Implicit empty values and ambiguous plain scalar forms |
| Keys | Scalars resolved to strings. Compare decoded strings without normalization or case folding | Non-string or compound keys, duplicate decoded keys, sensitive keys, and the reserved merge key `<<`, including when quoted |
| Node properties | Ordinary mapping, sequence and scalar nodes | Explicit tags of any kind, anchors and aliases |

The allowed unquoted numbers use ASCII digits and the JSON decimal grammar.
Preserve the complete number lexeme, including exponent and fractional digits,
without expanding exponents or converting through a binary float. Quoted and
block scalars are strings. An ordinary plain scalar outside the allowed typed
forms is a string unless it is an ambiguous alternative spelling. Refuse plain
standard YAML 1.1 or 1.2 Core spellings that would resolve to a different
non-string type, including alternate booleans and nulls, other integer bases,
leading-zero integers, other floating-point spellings and non-finite values.
Refuse plain ISO date and timestamp forms as well. Use quotes for literal values
such as `"ON"`, `"0123"` and `"2026-12-05"`. An omitted value is refused.
An explicit `null` and a quoted empty string are distinct.

## Resource limits

- Cap UTF-8 input, response, protected output and restored output at 524,288 bytes
  each. Apply the raw input bound before parsing, including for Library strings.
- Permit at most 64 nested collections, with a root collection at depth one, and
  50,000 nodes, including keys. Enforce both limits while consuming parse events,
  before constructing the next node.
- Account for escaped output bytes and substitutions before allocating expanded
  output. During prepare, verify that serializing the original decoded tree
  would fit the restoration budget. This keeps the unchanged round trip within
  bounds even when quoting or escaping increases serialized size.

## Protection, export and restoration

Use the structured protection rules in ADR-438. Inspect decoded keys and values,
including named-secret rules and financial context from fields within the same
mapping. Replace eligible spans in string values using one token namespace per
document. Refuse reserved input token candidates, secrets, sensitive keys and
findings that cannot be replaced without changing their type. Keep number
lexemes and approved mapping keys intact. Comments are discarded before
serialization.

Emit valid YAML with explicit quoting for strings and string keys, preserving
number lexemes and scalar types. Reparse and independently validate the exact
protected output, including its shape, approved substitutions and residual
findings, before publishing. Only this protected YAML may cross the trust
boundary. Source and restored values, route, signature, manifest and key
material remain local. Failures use the existing input, processing, integrity
and restore categories. Diagnostics omit raw scalars, dynamic keys and
response fragments.

Restore substitutes tokens from the authenticated manifest in decoded string
values and re-encodes those values as YAML strings. Reuse the strict and lenient token
handling rules in ADR-438. A token candidate in a key always blocks restoration.
With an unchanged protected response, restore returns the same decoded
string keys, list order, scalar types and exact values. Member order, comments,
indentation, quote style and block presentation are outside the equivalence
condition. An edited response must still meet the subset and resource limits.

## Synthetic acceptance cases

With financial detection enabled, prepare this document, reparse its protected
output and restore that output unchanged.

```yaml
ru:
  описание: |-
    Папка "А"\Вход
    Связь с командой
  почта: sam@example.com
  ИНН: "0173123456"
en:
  - {contact: "sam@example.com", amount: 9007199254740993.25,
     enabled: true, note: null}
```

The two email values share a token. The quoted INN becomes a financial token.
The decoded newline, quotes and backslash survive, and the exact decimal,
boolean and null keep their types. Compare the original and restored trees
through the CLI and Library API. Also cover folded strings and flow collections.

Refusal fixtures cover duplicate keys after escape decoding, a sensitive key,
a named secret, a sensitive numeric financial value, a tag, an anchor and alias,
a merge key, a second document, ambiguous unquoted scalars and every resource
limit. A blocked prepare produces no new protected artifacts. A rejected
restore produces no output document. Implementation and the end-to-end demo
are required in #441.
