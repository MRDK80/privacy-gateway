# ADR-597. Strict TSV round trip

Status: accepted for implementation. Scope: [#597](https://github.com/MRDK80/allonym/issues/597).
This decision follows [ADR-525](ADR-525-format-expansion-evaluation.md)
and extends the table protection and signed round trip from
[ADR-596](ADR-596-strict-csv.md) with a separate wire format.

## Input and decoded table

Select TSV explicitly with `prepare --input-format tsv` or
`PrivacyGateway.prepare(..., input_format="tsv")`. Accept one flat UTF-8
table without BOM. A literal U+0009 separates cells. LF or CRLF separates
records, with one style per document and an optional final record break.
Reject bare CR, mixed record separators, and control or format characters
outside the defined separators. Also reject U+2028 and U+2029.

Reject U+0022 double quotes in any cell. A cell cannot contain a tab or
line break. Backslashes are literal, including a backslash followed by
`t`, `n` or `r`. The grammar has no quoting, escapes or dialect
detection. Canonical serialization uses literal tabs between cells and
CRLF after every record.

Require a header and at least one data record, each with the same width
of at least two columns. Reject blank records, empty or externally
padded headers, and duplicate headers under NFKC plus case folding. Cell
values are strings. Preserve empty data cells, including the last cell
in a record, and preserve leading zeros, spaces and original spelling.

Apply the same limits as CSV to each input, protected output and restored
output. Use at most 512 KiB of UTF-8, 2,000 data records, 64 columns,
32,768 cells including headers, and 16,384 Unicode code points per cell.
Enforce limits while parsing and before export.

## Preparation and review

Share CSV's table checks, cell protection, immutable header policy,
reserved token delimiters, and independent verification of authorized
substitutions. Reparse the exact serialized protected TSV with the TSV
parser. Refuse without a new artifact if any check fails. Apply the
same formula-like prefix policy as CSV to each decoded cell before
protection, before export and after restoration.

Only the reviewed protected table is eligible for external handoff.
Original and restored tables and signed artifacts stay local. Consumers
must use the defined TSV grammar. Spreadsheet auto-import is outside
this contract.

## Strict restoration

Use signed route revision 2.4 with explicit TSV format and
`tsv_table_sha256` for the canonical protected TSV. Match the decoded
cells and their order before reading the authenticated manifest. In
particular, uniform LF or CRLF and an optional final break are equivalent
when the table is otherwise identical. Edits to cell values, headers,
columns or rows, and a declared format that differs from the signed
route, are rejected without a new output file. The strict comparison
applies even when token restoration is configured as lenient.

Reparse and validate the restored table. Existing CSV 2.3 and all
earlier route revisions retain their formats and semantics.
