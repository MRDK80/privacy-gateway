# ADR-488. Detect and reversibly replace tax and banking identifiers

Status — accepted by the owner on 3 December 2026.
[Task #488](https://github.com/MRDK80/privacy-gateway/issues/488) ·
[Epic #487](https://github.com/MRDK80/privacy-gateway/issues/487)

## Context and scope

The approved design covers tax and banking fields in Russian and English plain
text. The acceptance cases are a synthetic Russian billing document and an
English-language invoice. Preparation replaces the supported field values.
Labels, field delimiters and order numbers remain readable. Restoration of an
unedited protected document reproduces the decoded input text exactly.

The design covers the types in the matrix below. SSN, ITIN, payment cards,
other domestic identifier formats and multiline field extraction are outside v1.
The decisions build on the current detection, artifact authentication and
restoration contracts. [Detection](detection.md) · [Library API](LIBRARY_API.md)
· [Security](SECURITY.md) · [ADR-434](ADR-434-artifact-signing.md)

## Field context and value boundaries

- Resolve the meaning of the field label and the jurisdiction of the identifier
  separately. A jurisdiction-specific label such as `ИНН`, `INN` or
  `Russian Tax ID` can establish the type in either language. Generic labels
  such as `Tax ID` and `Account number` need an independent local cue. Document
  language, currency and digit count alone provide insufficient evidence.
- Bind a cue to the same party, bank and payment block. A blank line or a new
  party, bank or payment header ends that scope. A tax jurisdiction field such
  as `Tax jurisdiction: RU` can resolve `Tax ID` to an INN. A US tax jurisdiction
  leaves `Tax ID` ambiguous among US TINs. Require `EIN` or its expanded label for
  EIN. An explicit bank country or a unique accepted ABA routing number or sort
  code can resolve a generic account label in the same banking block. A Russian
  BIK establishes Russian banking context. A Russian account also needs an
  explicit settlement or correspondent label. A country embedded in an IBAN
  or a SWIFT BIC only identifies the jurisdiction of that code.
- Match labels case-insensitively at field boundaries and prefer the most
  specific label. Match a value on the same line after a field separator such as
  a colon, equals sign, tab or table pipe. The candidate must consume the full
  value up to the field boundary. Stop at the next field, a column separator,
  closing punctuation or the end of the line. Never accept a valid prefix of
  an oversized or malformed value.
- Use a half-open character span `[start, end)` into the decoded input. Keep
  labels, markers such as `№`, outer whitespace, enclosing punctuation and
  field delimiters outside the span. Accepted internal separators belong to
  the value span. In a combined `ИНН/КПП` field, select two value spans and
  preserve the slash and the spaces around it.
- Bare numbers, order fields and generic labels without sufficient local cues
  produce no financial finding. The existing detectors still apply to those
  occurrences. A supported field with conflicting jurisdiction or type cues,
  an invalid value, or a failed mandatory checksum produces no guessed
  diagnostic type and blocks preparation with the profile enabled. A generic
  account field in an otherwise identified Russian bank block also blocks if
  its account subtype cannot be determined. The policy applies per occurrence.
  An order number can therefore remain visible even if the same digits are
  replaced in a financial field elsewhere in the document.

## V1 format matrix

`N` is an ASCII digit. Reject all-zero numeric placeholders. Normalize valid
presentation forms only for validation. For grouped digit strings, accept an
ordinary space or no-break space between groups, or ASCII hyphens where allowed
by the matrix. Use the same separator class throughout a grouped value. Grouped
IBAN also accepts narrow no-break spaces. Apply ASCII case normalization only
to IBAN and SWIFT BIC validation. Save the original spelling, including every
internal delimiter and leading zero. Format and checksum acceptance establish
syntactic plausibility. There are no network lookups of issuers or accounts.

| Identifier and token type | Accepted spelling and field cues | Required checks |
| --- | --- | --- |
| Russian organization or individual INN · `RUINN` | 10 or 12 consecutive digits. `ИНН`, `ИНН физлица`, `INN`, `Russian Tax ID` or `Tax ID` with Russian tax context. The organization form can appear on the left of the slash in `ИНН/КПП`. | Verify the last digit of the 10-digit form and both final digits of the 12-digit form. |
| Russian KPP · `RUKPP` | `NNNNPPNNN` with each `P` a digit or uppercase ASCII letter. `КПП`, `KPP` or the right side of an explicitly labeled `ИНН/КПП` pair. | No checksum. Fully numeric `PP` must be in `01–99`. |
| Russian bank BIK · `RUBIK` | 9 consecutive digits. `БИК`, `Russian BIK`, or numeric `BIC` with Russian banking context. | First digit `0`, `1` or `2`, followed by a nonzero eight-digit identifier per 876-P. No standalone checksum. An `04` prefix is optional. |
| Russian settlement account · `RUACCOUNT` | 20 digits, compact or grouped by spaces or hyphens. `р/с`, `расчётный счёт`, `расчетный счет`, `Russian settlement account` or `Settlement account` in a Russian banking block. | With a unique paired BIK, prepend its last three digits and require MOD 10 with repeating weights `7,1,3`. Without a BIK, accept the structural match only with an unambiguous account label. |
| Russian correspondent account · `RUCORR` | The same 20-digit forms. `к/с`, `корреспондентский счёт`, `корреспондентский счет`, `Russian correspondent account` or `Correspondent account` in a Russian banking block. | For an ordinary pair with a unique BIK, prepend zero followed by BIK digits 5 and 6 and apply the same MOD 10. Without a BIK, require an unambiguous account label. For either account type, conflicting BIKs or a failed applicable check block preparation. Treasury accounts and the separate BIK Directory account control key are outside this check. |
| US EIN · `USEIN` | `NN-NNNNNNN` or 9 consecutive digits. `EIN` or `Employer Identification Number`. | No checksum or issued-prefix lookup. The SSN-shaped grouping `NNN-NN-NNNN` fails the EIN format. |
| US ABA routing number · `USABA` | 9 consecutive digits. `ABA routing number`, `ABA RTN`, `ACH routing number` or `Routing number` with US banking context. | Require MOD 10 with repeating weights `3,7,1`. No directory lookup or verification of eligibility for a payment rail. |
| US bank account · `USACCOUNT` | 1–17 ASCII letters and digits, with at least one digit. Fully numeric values can be grouped by spaces or hyphens. `US bank account number` or `Account number` with US banking context. | No universal checksum. The 17-character limit is a v1 profile boundary based on the ACH account field. |
| UK sort code · `UKSORT` | `NNNNNN`, `NN-NN-NN` or `NN NN NN`. `Sort code` or `UK sort code`. | No standalone checksum. May establish UK banking context for the associated account. |
| UK bank account · `UKACCOUNT` | Exactly 8 digits, compact or grouped by spaces or hyphens. `UK bank account number` or `Account number` with UK banking context. | Use structure and context. Pair validation requires the Vocalink weight and exception tables and is deferred. Short values are never padded and long values are never truncated. |
| IBAN · `IBAN` | `IBAN` label. Compact or printed in space-separated groups of four, with an optionally shorter final group. Begins with two country letters and two check digits. | Require registered country, exact country length and BBAN structure from a version-pinned SWIFT IBAN Registry, check digits `02–98`, and MOD 97 remainder 1. An unknown country in an `IBAN` field blocks preparation. |
| SWIFT BIC · `SWIFTBIC` | 8 or 11 consecutive ASCII characters. Four alphanumeric characters, two country letters, two alphanumeric characters and an optional three-character alphanumeric branch. `BIC`, `SWIFT`, `BIC/SWIFT` or `БИК (СВИФТ)`. | Require valid structure and country code. No checksum or BIC Directory lookup. |

Format references for the Russian fields. [FNS INN](https://www.nalog.gov.ru/rn77/fl/interest/inn/)
· [FNS INN and KPP slash notation](https://www.nalog.gov.ru/rn77/news/activities_fts/16575267/)
· [KPP structure under FNS Order ED-7-14/559@](https://www.nsd.ru/ru/news/ob-izmenenii-spetsifikatsij-elektronnyh-dokumentov-264957/)
· [Bank of Russia 876-P, Appendix 5](https://www.cbr.ru/Queries/XsltBlock/File/87500/-1/2606#page=53)
· [Bank of Russia account procedure 515](https://e-ecolog.ru/docs/BOO7A6Tg1sQ4IRjriEk8t)
· [Bank of Russia treasury account clarification](https://cbr.ru/explan/eks/)

Format references for US, UK and international fields.
[IRS EIN](https://www.irs.gov/irm/part21/irm_21-007-013r)
· [ABA routing policy](https://www.aba.com/news-research/analysis-guides/routing-number-policy-procedures)
· [Federal Reserve routing checksum](https://fraser.stlouisfed.org/title/federal-reserve-bank-new-york-circulars-466/8203-addition-check-digit-routing-number-field-checks-496539/fulltext)
· [Nacha ACH fields](https://achdevguide.nacha.org/ach-file-details)
· [Vocalink modulus checking](https://www.vocalink.com/tools/modulus-checking/)
· [SWIFT IBAN Registry](https://www.swift.com/standards/data-standards/iban-international-bank-account-number)
· [Swift BIC Policy](https://www2.swift.com/knowledgecentre/rest/v1/publications/bic_policy/_latest/bic_policy.pdf?logDownload=true#page=5)

## Preparation, validation and restoration

1. Evaluate secrets and `block_unconditionally` against candidates before
   overlap resolution can hide a blocking detection. Accepted financial spans
   can take precedence over a fully contained heuristic `PHONE`, `DATE`,
   `AMOUNT` or dictionary match. Preserve coverage checks for `LOC` and local
   NER findings. A crossing sensitive span blocks preparation if no allowed
   replacement plan can cover it fully while preserving the financial label.
2. Before replacement, the independent validator reads the original text
   locally and independently validates the tax and bank jurisdiction cues
   within each block. Retain the block's line range and jurisdiction evidence
   in memory, including conflicting cues, without retaining raw cue values.
   Keep tax and banking evidence scoped to their respective fields. Record
   each independently identified financial field's label, line number and
   ordinal among fields on that line for the residual scan. This matching
   does not rely on unchanged character offsets.
   Financial replacements preserve line boundaries, so the residual scan
   applies the evidence to the corresponding fields of the resulting text.
   A cue replaced by any detector still supplies its original, independently
   validated jurisdiction. The detector's accepted findings provide no
   coverage evidence, and a token-shaped string alone supplies no jurisdiction.
   If a block with supported or conflicting evidence or one of its identified
   fields cannot be associated with the resulting text, preparation fails closed.
   Apply the original validation rules too. A residual value in an identifiable
   financial field, an unresolved supported field, an input literal of a reserved
   financial token, or a financial finding that routing disallows results in
   `BLOCKED` with the profile enabled. Publish no new protected artifacts on
   this result. Local diagnostics can report rule, type and position.
   Keep source values and fragments out of diagnostics, logs and errors.
3. Use the existing token grammar, for example `[RUINN_1]`, with counters
   scoped to a document. Reuse a financial token only for the same type and
   exact source string. Different spellings of the same normalized identifier
   get distinct tokens. Different financial types also get distinct tokens
   for identical strings. Encrypt the exact source slice in the manifest and
   retain its association with the assigned token independently of the short
   diagnostic fingerprint. Restore substitutes that string without normalizing
   it. Keep the existing behavior for unknown, malformed, missing and
   duplicate tokens.

## Configuration and compatibility

Enable the entire profile with the boolean `financial_identifiers: true` in
the detector's `entities.yaml`. The absent and false cases retain the prior
behavior. The same setting drives diagnostic detection and both CLI and
library preparation. The existing `enabled_regex_types` setting governs the
legacy regex detectors independently of this profile. Add the new types to
the standard routing tokenization defaults. An explicit routing allowlist
retains its authority. A financial finding excluded from that list blocks
profile-enabled preparation.

Extend the accepted type vocabulary. Diagnostic `detect` retains its fields
and can report the new `type` values when enabled. The existing short
fingerprint remains diagnostic metadata. The CLI flags, JSON envelopes,
machine codes, exit codes and library model fields stay as specified in the
existing contracts. The external payload remains the intended protected text.
Keep metadata, keys, contexts, encrypted manifests and restored text local.
[ADR-150](ADR-150-cli-json-contract.md) · [ADR-151](ADR-151-cli-introspection.md)
· [Library API](LIBRARY_API.md)

The signed route 2.0 and manifest field layouts stay the same. Financial
types are valid only in signed route 2.0. Restore authenticates the signed
pair before decryption as in ADR-434 and does not consult the detector
configuration. The updated reader supports existing archives under their
current signed or explicitly selected legacy rules. Archives containing the
new types require an updated reader because older readers validate the
manifest's type vocabulary. [ADR-434](ADR-434-artifact-signing.md)

## Synthetic acceptance cases

Token indices in the tables are illustrative. In the English invoice, the ABA
and US account rows share one bank block. The sort code and UK account rows
share a different block.

| Russian billing document | Expected protected line |
| --- | --- |
| `ИНН/КПП: 0173123456 / 014301009` | `ИНН/КПП: [RUINN_2] / [RUKPP_1]` |
| `ИНН физлица: 017312345673` | `ИНН физлица: [RUINN_1]` |
| `БИК: 049999987` | `БИК: [RUBIK_1]` |
| `р/с: 40702 810 1 0000 0123456` | `р/с: [RUACCOUNT_1]` |
| `к/с: 30101810600000000987` | `к/с: [RUCORR_1]` |
| `Номер заказа: 014301009` | `Номер заказа: 014301009` |

| English invoice | Expected protected line |
| --- | --- |
| `Russian Tax ID: 0173123456` | `Russian Tax ID: [RUINN_1]` |
| `EIN: 01-2345007` | `EIN: [USEIN_1]` |
| `ABA routing number: 014301009` | `ABA routing number: [USABA_1]` |
| `Account number: 0000 7812` | `Account number: [USACCOUNT_1]` |
| `Sort code: 00-12-34` | `Sort code: [UKSORT_1]` |
| `Account number: 00001234` | `Account number: [UKACCOUNT_1]` |
| `IBAN: GB48 TSTQ 0012 3400 0012 34` | `IBAN: [IBAN_1]` |
| `BIC/SWIFT: TSTQGB2LXXX` | `BIC/SWIFT: [SWIFTBIC_1]` |
| `Order No.: 014301009` | `Order No.: 014301009` |

- Include `KPP: 014301009`, `Order No.: 014301009` and
  `ABA routing number: 014301009` in one input. Expect separate `RUKPP` and
  `USABA` tokens and the original order field.
- `Tax ID: 0173123456` and `Account number: 00001234` in blocks with no
  jurisdiction cues produce no financial findings. With conflicting US and UK
  cues in one bank block, the same account field blocks preparation. Verify
  that a cue across a blank line or party boundary cannot resolve the field.
- Corrupt the check digit in each of `Russian Tax ID: 0173123456`,
  `ИНН физлица: 017312345673`, `ABA routing number: 014301009`,
  `IBAN: GB48 TSTQ 0012 3400 0012 34` and the two Russian accounts above.
  With the same BIK for the account cases, each corrupted field blocks
  preparation. Also block an explicit financial field containing
  `КПП: 0143А1009` with Cyrillic `А`, `БИК: 349999987`,
  `EIN: 123-45-0007`, `Sort code: 00-123-4`,
  `UK bank account number: 0001234` or `BIC/SWIFT: TSTQGB2LXX`.
- Assert diagnostic types and exact value spans. Compare the entire protected
  text with the expected text, including labels, field separators and order
  numbers. Repeat with the profile disabled, a routing exclusion, a contained
  heuristic overlap and an overlap with a secret. Exercise independent
  validation with a financial value deliberately left in the protected text.
- Exercise both partial replacements below. Each pair of lines is a separate
  bank block whose routing field is its sole jurisdiction cue. Start with the
  original routing values from the invoice and simulate a detector miss on the
  corresponding generic account field. The independent residual validation
  must make `prepare` return `BLOCKED` without publishing new artifacts in
  each case.

  UK block after the partial replacement

  ```text
  Sort code: [UKSORT_1]
  Account number: 00001234
  ```

  US block after the partial replacement

  ```text
  ABA routing number: [USABA_1]
  Account number: 0000 7812
  ```

- Exercise the equivalent tax case with a synthetic `ORG` dictionary entry
  for `RU`. In the same tax block, the validator independently reads
  `Tax jurisdiction: RU` from the original text. Simulate a financial
  detector miss on the generic `Tax ID` field. If the dictionary replacement
  produces the following text, `prepare` must return `BLOCKED` without
  publishing new artifacts.

  ```text
  Tax jurisdiction: [ORG_1]
  Tax ID: 0173123456
  ```

- Pass the protected text verbatim to restore using the same trusted signing
  profile. Assert `restored_text == original_text` for both documents,
  including leading zeros, spaces in the accounts and IBAN, and hyphens in
  the EIN and sort code. Check differently spelled and repeated values,
  previously supported artifacts and a tampered signed pair. Equality here
  compares decoded text under the existing input contract. File encoding,
  BOM handling and newline normalization remain governed by that contract.
