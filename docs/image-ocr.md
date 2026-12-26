# Local image OCR

Use the optional `ocr` extra to turn one local PNG or JPEG containing printed
Russian or English into protected **text**. The normal image limit is 10 MiB,
4096 pixels per side, and 12 million pixels total. Allonym derives the format from
the image and refuses a conflicting filename extension or explicit declaration.
Animation and multi-picture JPEG are refused. The decoder applies EXIF
orientation and flattens transparency onto white. No image is exported.

## Local setup

Install a trusted local Tesseract 5 executable and its English and Russian
LSTM language files. The OCR path checks the SHA-256 of that executable and of
`eng.traineddata` and `rus.traineddata`. Obtain these pins from the installation
you trust and keep the executable directory under your control. The caller
must use a local filesystem, including for mapped drives and symlink targets.
Allonym never looks for another executable or downloads language data. Use a
trusted native Tesseract installation, including its platform libraries and
system loader environment. Use the native binary without a wrapper that starts
descendants. The application does not configure an OS network sandbox for that
executable. Pillow is pinned by the extra.

```bash
python -m pip install 'allonym[ocr]'
```

For the CLI, also install Python's optional Tk support and run in a trusted
local graphical session. Use an operator-owned JSON configuration with these
five keys:

| Key | Value |
| --- | --- |
| `executable` | Absolute local path to Tesseract. On Windows, select the executable file ending in `.exe`. |
| `tessdata` | Absolute local directory containing the language files. |
| `executable_sha256` | Lowercase SHA-256 of the trusted executable. |
| `eng_sha256` | Lowercase SHA-256 of `eng.traineddata`. |
| `rus_sha256` | Lowercase SHA-256 of `rus.traineddata`. |

Use the existing signing profile and keyring:

```bash
allonym prepare-image FILE --ocr-config OCR_CONFIG --signing-profile PROFILE --out OUTPUT_DIRECTORY
```

The local window shows the
orientation-normalized source at full pixel scale and its detected transcript.
Scroll through both. Confirm only if the entire transcript matches the image and
the document falls inside the printed-text scope. Closing the window or choosing
Cancel refuses preparation. The command has no batch confirmation flag or
JSON operation. Review the resulting protected text before sending it anywhere.

## Library API

Call `PrivacyGateway.prepare_image(path, ocr=config, review=reviewer)`.
`ImageOCRConfig` carries the same executable, model directory and three digests.
The trusted local callback gets an `ImageReview` with sanitized raster bytes in
`png` and sensitive OCR text in `transcript`. It must compare both in a trusted
local interface and return exactly `True` only after complete review. Keep both
fields local and transient. On success the method returns the existing
`PreparedPayload`. Review its protected text before handoff and use the normal
`restore` and `discard` lifecycle. Restore returns text, never original pixels.

OCR can miss entire regions despite high reported confidence. The feature cannot
identify a face, an icon, a QR code or other non-text private information. It
refuses low-confidence, empty, malformed or oversized OCR output and mismatched,
incomplete or changed input. If the image or transcript cannot be fully checked,
cancel or return `False`. Library failures are reported through the existing
public error types without paths or source contents. The normalized raster and
transcript are local review material and must not be sent to a provider.

See [ADR-594](ADR-594-local-image-ocr.md) and the [security model](SECURITY.md).
