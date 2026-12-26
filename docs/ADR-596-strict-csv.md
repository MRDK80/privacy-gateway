# ADR-596. Strict CSV round trip

Status: accepted for implementation. Scope: [#596](https://github.com/MRDK80/allonym/issues/596).
This decision follows [ADR-525](ADR-525-format-expansion-evaluation.md) and
the local artifact and validation rules of
[ADR-438](ADR-438-structured-json.md) and [ADR-440](ADR-440-structured-yaml.md).

## Input and decoded table

Select CSV explicitly via `prepare --input-format csv` or
`PrivacyGateway.prepare(..., input_format="csv")`. Accept one flat UTF-8
table without BOM, with comma separators and double-quoted fields. A double
quote inside a quoted field is doubled. Between records use LF or CRLF
consistently, with an optional final record break. Inside a quoted field
preserve LF and CRLF as data. Reject bare CR, invalid quoting and control
characters other than permitted line breaks. Export uses CRLF between records.
No dialect detection, alternate spreadsheet locale, or sidecar is supported.

Require a header and at least one data record, each with the same width of
at least two columns. Reject empty records, empty or externally padded
headers, and duplicate headers under NFKC plus case folding. Preserve the
original spelling. Cells are strings, including empty values and leading zeros.

Use at most 512 KiB of UTF-8 for each input or emitted document, 2,000 data
records, 64 columns, 32,768 cells including headers, and 16,384 Unicode code
points per cell. Enforce limits during parsing and before export.

## Preparation and review

Apply existing policy to decoded cell values and validate the exact serialized
CSV proposed for export independently. Protect approved findings in data
cells and refuse sensitive headers, unprotectable values, inconsistent
substitutions, or incomplete validation. Square brackets in headers and
unbound square brackets in protected data cells are refused so that
restoration cannot interpret literal brackets as token delimiters.
Fail without producing a new artifact.
Reject formula-like cells on input, protected output and restored output when
the first non-space character is `=`, `+`, `-`, or `@`, including the
corresponding fullwidth variants. Reject leading record-break characters in
decoded cells. Quoting is for CSV structure and provides no formula safety
guarantee for other consumers. Target consumers must use the defined dialect.

## Strict restoration

Use signed route revision 2.3 with explicit CSV format and the SHA-256 of
the canonical protected table. Canonicalization uses the CSV serializer
with CRLF record separators and deterministic quoting. The authenticated
manifest continues to supply token replacements. Compare the canonical
protected table before loading the manifest and before token restoration.
A response with equivalent decoded cells in the same order may use different
quote spelling and consistent record breaks. Changed cell values,
headers, column order, or row order cause refusal without an output file.

Reparse and validate the restored table before returning it. Preserve
decoded values and structure over a round trip, including embedded line
breaks. Text, JSON and YAML routes retain their existing formats. CSV is a
round-trip format in this release. Restoration of edited CSV responses
requires a separate decision.
