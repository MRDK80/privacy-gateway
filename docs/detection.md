# Entity detection

[English](detection.md) | [Русский](detection.ru.md)

<!-- pgw-section: security-boundary -->
## Purpose and boundary

Detection is the diagnostic core: controlled text-input reading and deterministic
identification of potentially sensitive entities. It covers `.txt`/stdin with
encoding/size controls, regex and YAML dictionaries, metadata-only diagnostic
CLI output, synthetic unit tests and Linux/Windows support.

The `allonym detect` command has human-readable output; operational JSON mode is not
supported (ADR-150/ADR-151). Use `allonym --describe` for actual command/output-format
capabilities. Do not confuse JSON-like entity lines in a human report with a
versioned operational JSON envelope.

Other modules handle tokenization ([token format](token-format.md)), encryption/
keys/manifests, preparation and restoration. Allonym does not send text
to an external provider. Doctor's separately approved local D-Bus capability
queries are not external-provider calls; see ADR-113. See the
[pipeline architecture](ARCHITECTURE.md).

## Supported entities

### Regex detection

| Type | Pattern class | Confidence |
| --- | --- | --- |
| `EMAIL` | Email addresses | HIGH |
| `PHONE` | Russian/international telephone patterns | MEDIUM |
| `HOST` | IPv4 addresses | HIGH |
| `ENDPOINT` | HTTP/HTTPS URLs | HIGH |
| `RESOURCE` | UNC, Windows drive and POSIX paths | HIGH |
| `DATE` | YYYY-MM-DD, DD.MM.YYYY, DD/MM/YYYY | HIGH |
| `AMOUNT` | Amounts with a currency symbol/word | MEDIUM |

`HOST` detection is IPv4, not a promise to tokenize every IPv6 address. The
independent output validator has its own IPv6/entropy checks and may block
residual data the detector did not replace. Detection and validation scopes are
not interchangeable.

### Internal secret findings

Secret values are not exposed in the public entity model:

| secret_kind | Pattern examples |
| --- | --- |
| `PASSWORD` | password/passwd assignment |
| `API_TOKEN` | api_token/api_key assignment |
| `PRIVATE_KEY` | PEM private-key header |
| `CONNECTION_STRING` | Server/Database connection-string pattern |

These are pattern classes, not exhaustive recognition of secrets. Multiline or
unknown formats and passwords outside keyword patterns can be missed.

### YAML dictionary entities

`PERSON`, `ORG`, `SYSTEM`, `PROJECT`, `DEPARTMENT`, `ROLE`, `ENVIRONMENT`.
Dictionary values must be synthetic. Matching is exact case-insensitive occurrence,
not NER. `DOCUMENT` is additionally detected only under the explicit private
text labels and JSON/YAML field names in [ADR-519](ADR-519-explicit-document-context.md).
The entire marked value, including indented continuation lines or a structured
multiline scalar, is one finding. Public document numbers are not inferred from
their shape. `METRIC` and `DURATION` exist in EntityType but have no current
detectors.

<a id="financial-identifiers"></a>
### Tax and banking identifiers

Set `financial_identifiers: true` in the detector's `entities.yaml` to enable
the profile in diagnostic detection and preparation. It is off by default.
The standard routing rules allow these tokens. A custom routing allowlist
must include the types it allows `prepare` to substitute.

| Scope | Supported fields and checks |
| --- | --- |
| Russia | Organization and individual INN (`RUINN`, 10 or 12 digits with check digits), KPP (`RUKPP`, nine characters), and bank BIK (`RUBIK`, nine digits). Settlement and correspondent accounts (`RUACCOUNT`, `RUCORR`) have 20 digits. With a uniquely paired BIK, the account key is checked. |
| United States | EIN (`USEIN`, nine digits with an optional hyphen after the first two), ABA routing number (`USABA`, nine digits with a checksum), and account number (`USACCOUNT`, up to 17 ASCII letters and digits with at least one digit). |
| United Kingdom | Sort code (`UKSORT`, six digits, optionally grouped in pairs with spaces or hyphens) and account number (`UKACCOUNT`, eight digits). UK bank-specific modulus checks are outside this profile. |
| International | IBAN (`IBAN`, country-specific length and BBAN structure from the pinned Swift registry, plus MOD 97) and SWIFT BIC (`SWIFTBIC`, eight or eleven alphanumeric characters with a recognized country code, including `XK`). |

Numeric account values can use the permitted internal spaces or hyphens.
Printed IBANs can use space-separated groups of four with a shorter final
group. IBAN and BIC matching accept ASCII letter case variants.

The profile works on labelled fields with their values on the same line.
The language of a label and the jurisdiction of its value are separate.
`Russian Tax ID` can identify a Russian INN in an English invoice.
`Tax ID` and `Account number` alone are insufficient. Any cue used to
resolve them must belong to the same party or bank block. A new block starts
at a blank line or a recognized party, bank or payment header. An IBAN or
SWIFT BIC prefix applies to that code and does not resolve nearby fields.

With the profile active, a clearly supported field that has an invalid value
or conflicting context blocks `prepare`. The independent validation pass
also checks that the expected source fields were actually replaced. Generic
fields with insufficient context and order numbers do not receive financial
tokens. Other detectors still apply to their text. The same digits can
therefore remain visible in an order field and be replaced in a financial
field. Only value spans are replaced. Labels and outer delimiters stay in
the document. Restoration uses the exact original spelling and separators.

Checks establish format plausibility. Issuer and account existence are
outside the profile. SSN, ITIN, payment cards, additional national formats
and multiline fields are outside its scope. The
[ADR](ADR-488-financial-identifiers.md) defines the full format matrix, and
the [RU/EN example](../examples/README.md#financial-identifiers-demo) shows a
local signed round trip and both ambiguity outcomes.

## Cross-platform paths

RESOURCE patterns operate on text, not filesystem access. UNC `\\server\share\dir`,
Windows `C:\path\to\file` and POSIX `/opt/app/data/file` can be recognized regardless
of the host OS. CI uses Ubuntu/Windows; recognition of POSIX/macOS-style text is
not proof of a macOS runtime CI matrix.

## Limits and false negatives

Regex does not verify that a domain, telephone number or other object exists.
Dictionaries are a deliberately limited MVP, not NER. False positives and false
negatives are possible; diagnostic output is not a disclosure authorization.
Encoding is not guessed. POSIX patterns require at least two segments (`/a/b`)
to reduce false matches on fractions/dates. Indirect identification from context
and combinations of fields remains possible. Pseudonymization is reversible,
not guaranteed anonymization.

## Overlap resolution

Choose lower numerical priority first, then a longer match, then smaller `start`.
Do not create duplicate findings at the same position.

| Priority | Type |
| --- | --- |
|0 | PRIVATE_KEY, CONNECTION_STRING, API_TOKEN, PASSWORD |
|1 | ENDPOINT |
|2 | EMAIL |
|3 | RESOURCE |
|4 | HOST |
|5 | PHONE |
|6 | AMOUNT |
|7 | DATE |
|8 | Dictionary entities |

## Output safety

Diagnostic stdout/stderr excludes original input/entity values. `fingerprint`
is the first 12 hex characters of SHA-256 over the UTF-8 value, not encrypted data
or proof of anonymity. Models' repr/str do not expose values. Keep any diagnostic
metadata within the documented trust boundary; the external payload is only the
intended protected text, not arbitrary diagnostics.

`allonym detect` does not create `READY` and offers no legal safety guarantee. It is
technical diagnostics, not permission to send the original document. See the
[security model](SECURITY.md) for preparation, restoration and residual risks.
