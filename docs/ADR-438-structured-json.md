# ADR-438. Structured JSON preparation and restoration

Status — accepted by the owner on 5 December 2026. Implementation is tracked in
[#439](https://github.com/MRDK80/privacy-gateway/issues/439).
[Task #438](https://github.com/MRDK80/privacy-gateway/issues/438) ·
[Epic #437](https://github.com/MRDK80/privacy-gateway/issues/437)

## Mode and compatibility

Select structured JSON explicitly on prepare in the CLI and Library API. Files,
stdin and library strings follow the same document contract. The file suffix and
input contents do not select a mode. Existing callers default to plain text,
and the global CLI `--json` flag continues to select the operational response
envelope defined in [ADR-150](ADR-150-cli-json-contract.md). The CLI exposes the
new input selector through the [ADR-151](ADR-151-cli-introspection.md) command
catalog. This decision covers JSON prepare and restore. YAML has its own design
task [#440](https://github.com/MRDK80/privacy-gateway/issues/440).

Prepare binds the document format in a dedicated signed route revision. Reserve
`format_version: "2.1"` with required `document_format: "json"` for this path.
The signature encoding, verification profile and manifest digest follow
[ADR-434](ADR-434-artifact-signing.md). The token grammar and encrypted manifest
record layout remain the same. Restore verifies the signature before reading
the route format and checks the signed manifest digest before decryption. Signed
2.0 routes continue to select text. Apply the same signed LOC and financial
token record checks to 2.1. This extends the signed-format restriction in
[ADR-488](ADR-488-financial-identifiers.md#configuration-and-compatibility) to
allow financial record types in signed 2.0 text and signed 2.1 JSON routes.
Older releases reject 2.1 as an unsupported route revision. Reject a missing
or unexpected format in 2.1, an unsupported
revision, a conflicting selection and any attempt to use the unsigned legacy
path for a structured route. The provider response cannot select the mode.

## Accepted JSON

- Prepare and restore accept a single [RFC 8259](https://www.rfc-editor.org/rfc/rfc8259)
  JSON value, including a scalar, in strict UTF-8 bytes or equivalent Unicode
  scalars in the Library API. Reject a BOM, invalid UTF-8, invalid syntax,
  trailing content, non-finite numeric literals and unpaired surrogate
  escapes. A valid escaped surrogate pair decodes to its Unicode scalar.
- Reject duplicate object names at every level, including names that only
  become equal after decoding escapes. Compare decoded Unicode scalars without
  normalization or case folding. For example, `"email"` and `"\u0065mail"`
  collide in one object.
- Apply these limits before accepting a document. The UTF-8 byte limit is
  524,288 bytes for a prepare input and a restore response, measured before
  parsing and also applied to the serialized protected document so it can be
  restored unchanged. Library strings use their strict UTF-8 length. Allow at
  most 64 nested objects or arrays, counting a root container as depth one.
  Check depth during parsing. Cap restored output at 524,288 UTF-8 bytes too.
  Account for the encoded size of substitutions before allocating expanded
  strings or the full output. Use compact UTF-8 JSON with only necessary or
  shortest required escapes, and keep numeric lexemes. The unchanged round
  trip then fits in the original input byte budget. Reject any limit violation
  without a partial result.
- Keep number lexemes losslessly. No conversion through binary floating point,
  rounding, arithmetic expansion of exponents or numeric normalization is
  needed. Pass safe numbers, booleans and null through with their JSON types.

## Protection and export

1. Inspect decoded object names, string values and number lexemes under the
   applicable detection and routing policy. Check each scalar in its own field
   context and carry findings to the corresponding parsed location. JSON
   punctuation, escape sequences and the adjacency of unrelated values are
   not evidence of a match. Detection covers the configured recognizers and
   their applicable context. Apply the existing named-secret rules to decoded
   member names paired with their values, so a password field still triggers
   the secret policy when its value would pass an isolated scalar scan. Apply
   the same contextual checks in independent output validation.
2. Replace approved findings only inside string values. Use the existing
   per-document token allocation policy across all values and nesting levels.
   Preserve equal recognized occurrences under the existing reuse rules.
   Encrypt the exact decoded source string slice for each token, including
   literal quotes and backslashes. Reject a reserved token candidate already
   present in a decoded source key or string value. Original values, object
   names and response fragments stay out of logs and diagnostics.
3. Block the whole document for a sensitive key, a finding in a number or any
   other value that cannot be protected while preserving its type, a secret,
   a routing denial or a failed independent check. Keep safe object names
   unchanged. A field label can provide context for a sensitive value without
   itself being sensitive.
4. When the [ADR-488](ADR-488-financial-identifiers.md) profile is enabled,
   derive financial field and jurisdiction evidence from decoded names and
   sibling values in the same object. Treat nested objects and separate array
   elements as separate scopes. Preserve the existing label and jurisdiction
   rules, validation and routing decisions. A supported field with conflicting,
   unresolved or unsupported context or type blocks preparation. Apply the
   context to each occurrence. A number in an unrelated order field does not
   become a financial finding merely because it equals a protected value
   elsewhere.
5. Serialize the protected tree using a JSON encoder, parse those exact UTF-8
   bytes under the same rules and independently validate the output against
   the complete protection policy. Check decoded names and scalar values
   again, check the unchanged structure and types, and verify that approved
   substitutions account for the output tokens. For the financial profile,
   use independently established source field evidence to validate the
   corresponding output fields. The initial detector's findings and the
   presence of a token-shaped string alone cannot establish coverage. Publish
   a new protected payload only on OK. BLOCKED and PENDING yield no new
   protected payload or export authorization.

Only the serialized protected JSON intended for the external consumer can cross
the existing boundary. The original, restored document, manifest, route,
signature, local context, keys and sensitive diagnostics stay local. The
signature authenticates the route and manifest pair. The provider can still
change the document, and residual undetected data may remain. The established
[technical security policy](SECURITY.md) and
[Library API boundary](LIBRARY_API.md#lifecycle) apply.

## Restoration and equivalence

Parse the untrusted response under the same document rules. Substitute known
tokens once inside decoded string values and serialize the result with a JSON
encoder. Treat decrypted values as string data even when they contain quotes,
backslashes, JSON punctuation or token-like text. Reject token candidates in
object names. In strict mode, reject unknown and malformed candidates in string
values. The explicit lenient setting retains the existing leave-in-place and
warning behavior for those string candidates. A lenient call still requires a
valid structured document and authenticated artifacts. Omitted tokens remain
omitted and are reported. Repeated known tokens restore at every occurrence and
are reported under the existing policy.

An unchanged protected document restores to the original JSON tree. Equivalence
means the same decoded object names and associated values, the same array
lengths and element order, the same scalar types, exact number values and the
same Unicode scalar sequences in strings. Object member order, whitespace and
escape spelling are outside the equivalence condition. A valid edited response
within the output limit restores the response tree with substitutions. The contract does not claim
equivalence to the input after provider edits.

Use existing error categories from ADR-150 and the Library API. Prepare parse or
input-limit errors are input errors. Prepare policy failures use blocked or
pending as appropriate. Restore parse or resource-limit errors are restore errors.
Strict token failures use the strict-restore category and authentication errors
retain the integrity category. Report a bounded rule/category and, where useful,
a numeric position or index. Do not echo raw text, dynamic keys, paths through
the JSON tree, or token candidates supplied by the provider. A refusal returns
no output document for that operation.

## Synthetic acceptance cases

This input mixes Russian and English, contains two occurrences of the same
email and uses a number that cannot round-trip through a binary float.

```json
{"ru":{"тема":"Папка \"А\"\\Вход","почта":"sam@example.com"},"en":[{"email":"sam@example.com","amount":9007199254740993.25},null,true]}
```

Expected protected JSON, with illustrative token numbering.

```json
{"ru":{"тема":"Папка \"А\"\\Вход","почта":"[EMAIL_1]"},"en":[{"email":"[EMAIL_1]","amount":9007199254740993.25},null,true]}
```

Reparse the protected JSON, restore it unchanged and compare decoded structure,
types and values against the original. With the financial profile enabled,
`{"ИНН":"0173123456","EIN":"01-2345007"}` prepares as
`{"ИНН":"[RUINN_1]","EIN":"[USEIN_1]"}` and restores both exact strings.
The following refusal cases must produce no new document.

| Case | Example | Reason |
| --- | --- | --- |
| Russian financial field, profile enabled | `{"БИК":"049999987","р/с":40702810100000123456}` | The recognized account is a number. A string token would change its type. |
| English sensitive name | `{"owner@example.com":"example"}` | Detection in an object name blocks preparation. |
| Secret identified by its member name | `{"password":"sample-only"}` | The decoded name and value trigger the named-secret rule. <!-- # pragma: allowlist secret --> |
| Duplicate after escape decoding | `{"email":"a@example.com","\u0065mail":"b@example.com"}` | Both names decode to the same member in one object. |
| Strict response with an invented token | `{"email":"[EMAIL_999]"}` | That token is absent from the authenticated manifest. |

Implementation acceptance in #439 also covers scalar roots, Unicode decoding,
exact numeric lexemes, quotes and backslashes in substituted values, resource
limits including expansion of repeated tokens, nested duplicate names,
financial sibling context, policy denials,
route/version mismatch and preserved text behavior in the CLI and Library API.
