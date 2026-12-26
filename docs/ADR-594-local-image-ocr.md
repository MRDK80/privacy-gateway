# ADR-594: Local image OCR with reviewed text preparation

Status: draft for review. The owner accepted the text-first direction and pilot
input limits for [epic #594](https://github.com/MRDK80/allonym/issues/594).
This ADR records the proposed implementation contract and acceptance tests.

## Decision and scope

Support one local PNG or JPEG containing printed Russian or English text by
extracting a transcript with offline OCR. A trusted local operator reviews the
transcript against the oriented source before passing it to the existing text
preparation pipeline. The operator reviews the resulting protected text before
external handoff. The output uses the existing text contract described in the
[Library API](LIBRARY_API.md) and [security policy](SECURITY.md).

Image output, pixel redaction, image restoration, handwriting, graphical
identifiers and remote recognition are outside this first implementation.
Current text, JSON and YAML behavior is preserved. Existing restore operates on
text and returns sensitive plaintext. It cannot reconstruct image pixels, layout,
or text absent from the transcript.

## Accepted input

| Property | Pilot limit or required handling |
| --- | --- |
| Source | One explicitly selected local file whose decoded container is PNG or JPEG. The container identifies the format. If the file has an extension or a caller supplies a format, every such claim must match. Accept `.jpg` and `.jpeg` as aliases and match extensions case-insensitively. An extensionless file is eligible when its format is recognized. Refuse an unsupported extension or a mismatch before decode, with no format fallback. |
| Encoded bytes | At most 10 MiB (10,485,760 bytes). Reject past the bound while reading. |
| Image shape | One still frame, at most 4096 pixels per side and 12,000,000 pixels total. Validate dimensions before allocating a full raster. |
| Unsupported variants | Reject APNG, multi-picture JPEG/MPO, malformed or truncated files, ambiguous orientation and layouts the operator cannot completely review. |
| Orientation | Apply supported EXIF orientation once before OCR and review. For a valid file without orientation metadata, use the decoder's raster orientation. Reject invalid or conflicting orientation when detected. |
| Transparency | Use an opaque white background for preview and OCR. The same flattened pixels must be seen by both. Reject ambiguous source presentation. |
| OCR | Pinned local engine and RU/EN language data. One bounded worker per operation. OCR deadline 15 seconds, with process termination and no partial result on expiry. |
| Other metadata | Source metadata, thumbnails and attached data do not enter OCR as text, the transcript, or the protected output. No metadata copying to exports or logs. |

The implementation plan must pin decoder, engine and language-data versions,
provide a bounded decode and subprocess lifecycle on both target platforms,
and define limits on intermediate raster, transcript and worker output. Missing
local components must fail closed. No auto-download, remote fallback, or external
provider call is part of image input. Enforce the existing text input bound on the
accepted transcript before text preparation.

## Review and refusal

1. **Recognize locally.** Keep the source, normalized preview, transcript and
   any OCR scores or coordinates inside the local trust boundary. The OCR worker
   receives the normalized raster. A failure opening, decoding or normalizing
   the source, empty output, unavailable language data, worker failure or timeout
   stops preparation before an export exists.
2. **Confirm the transcript locally.** Present the complete oriented source and
   transcript to the operator. Unreadable text, known uncertainty that cannot be
   resolved, missing regions and unverified transcript contents stop this path.
   Confidence can flag uncertain words but does not certify coverage. A review
   applies to that source and the transcript the operator actually saw. A changed
   input invalidates confirmation. A CLI operation without a local reviewer and
   a Library API call without a review confirmation must fail closed.
3. **Prepare protected text.** Use the existing text detector, tokenizer and
   independent validator with the same refusal semantics. No protected payload
   is available on BLOCKED, PENDING, failure or incomplete review. After success,
   manual review of the complete protected text remains required before handoff.
   An OCR status never authorizes external transmission.
4. **Dispose locally.** Raw OCR text, image bytes, field positions, paths, EXIF,
   plaintext and protected-artifact references do not appear in normal output or
   diagnostics. Avoid persisting intermediate data by default. Where temporary
   storage is necessary, keep it under the local workspace policy and clean it
   after success, refusal, cancellation or failure, under existing residual limits.
   For the image adapter, this includes source and workspace paths, filenames,
   artifact references and paths present in decoder errors. Expose a neutral
   failure category instead. The operator's trusted local review may show the
   selected image. Existing text CLI path output is outside this rule.

The candidate CLI command is `prepare-image`. It presents a local, scrollable
Tk image/transcript confirmation window. The Library API adds
`PrivacyGateway.prepare_image` with an explicit caller-owned review callback.
The `ocr` extra pins Pillow for the separate decode process. Tesseract and the
two language files are operator-provisioned and hash-pinned. A 10-second decode
deadline and bounded worker output apply. A low-confidence OCR word (below 70
on the selected engine's scale) causes refusal in the pilot. Higher scores
still require complete manual review. See [the OCR guide](image-ocr.md). A status exposed by this adapter describes a local decision, never
OCR completeness or authorization to export. The current CLI and Library API keep
their existing names, defaults, exit codes and payload formats. No new route,
token or manifest version is proposed.

## Evidence and alternative considered

A Linux probe used six synthetic PNG and JPEG files, Tesseract 5.3.4 and pinned
English/Russian language data. Four of five text fixtures yielded an exact
synthetic private value after orientation normalization, up from three before
normalization. In the small-print fixture, exact recognition failed even though
the least confident reported word scored 96.1. On the same fixtures, masking
matched OCR word boxes fully covered the known private area in four cases but
left the small print and a marked-as-private non-text icon visible. A clean
metadata result did not imply private pixels were gone. Existing text facade,
detector and validator tests separately passed 299 cases on
`d301081699a4a7fe328e2f002290cddc314e0d62`.

Pixel masking introduces a new external file format and an independent burden
of verifying coverage of decoded pixels, public pixels, metadata and embedded
data. Destructive masking cannot restore pixels. Copying the source, layers or
recovery patches into an exported image would retain the data this workflow is
meant to protect. Any image export or original-image recovery needs a separate
decision. The Linux probe establishes neither OCR accuracy guarantees nor
Windows integration or a working end-to-end OCR adapter.

## Acceptance criteria

Use only synthetic fixtures, including public neighbors, and independently
known expected transcripts or failure outcomes. Pin tool and language-data
versions in the test records. Report installed or packaged behavior and
measurements separately from source tests.

| Area | Acceptance on Linux and Windows |
| --- | --- |
| Allowed input | A supported PNG and JPEG with printed RU/EN text. Include an EXIF-rotated JPEG and transparent PNG. The reviewed transcript matches its reference and public text survives protection and restore. |
| Limits and container | Verify valid bounds, each one-over boundary independently, high decoded size with small encoded size, extension and caller-claim mismatches, truncation, APNG/MPO, and invalid orientation. No full-size allocation before limit checks, and no export on refusal. |
| OCR and review | Exercise missing language data, worker failure, timeout, empty OCR, uncertain words and omitted tiny text despite high reported confidence. Confirm refusal or rejection without eligible output when review is incomplete, cancelled or stale. |
| CLI and Library API | Both use the reviewed text path and independent validator. Test synthetic successful prepare and strict restore, preservation of public text, BLOCKED/PENDING, missing confirmation, and no raw text or coordinates in errors or export artifacts. |
| Lifecycle and isolation | Verify local-only work with network denied during the probe and normal flow, bounded process and output handling, no residual worker after timeout, and cleanup of temporary artifacts. |
| Delivery | Record exact source SHA, pinned before/after demonstration, local quality gate and separate Ubuntu/Windows Python 3.11/3.12 CI on the current head and integration SHA. |

References: [Tesseract language selection](https://tesseract-ocr.github.io/tessdoc/Command-Line-Usage.html),
[PNG container and ancillary data](https://www.w3.org/TR/png-3/),
[orientation normalization](https://pillow.readthedocs.io/en/stable/reference/ImageOps.html#PIL.ImageOps.exif_transpose),
and [ADR-526](ADR-526-local-interface-evaluation.md).
