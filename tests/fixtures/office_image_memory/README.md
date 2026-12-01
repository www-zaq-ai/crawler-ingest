# Repeated Office image memory benchmark

These are frozen **ordinary-conversion** fixtures and baseline results for
https://github.com/www-zaq-ai/crawler-ingest/issues/16. Each document references
the same 787,312-byte PNG 64 times, with distinct before/after text and alt text
at every occurrence. The ZIP contains exactly one media asset. The image has
512 x 512 deterministic random RGB pixels, so its compressed size is close to
the ~788 KB image in the issue. No provider calls are made.

| Format | Source bytes | Baseline peak RSS | Runtime including imports |
| --- | ---: | ---: | ---: |
| DOCX | 790,637 | 468.67 MiB | 1.13 s |
| PPTX | 881,764 | 133.48 MiB | 0.47 s |

See `docx-baseline.json` and `pptx-baseline.json` for exact results, source
revision, environment/dependency versions, fixture hashes and output hashes.
These local macOS arm64/Python 3.13.0 results are not container measurements.

## Run before and after implementation

```sh
OFFICE_IMAGE_MEMORY=1 OFFICE_IMAGE_REPORT_DIR=/tmp/office-image-before \
  venv/bin/python -m pytest tests/test_office_image_memory.py -q -s

# Run the identical command after the fix, using a different evidence directory.
OFFICE_IMAGE_MEMORY=1 OFFICE_IMAGE_REPORT_DIR=/tmp/office-image-after \
  venv/bin/python -m pytest tests/test_office_image_memory.py -q -s
```

Each format runs the real `docx_to_md.convert_file` or
`pptx_to_md.convert_file` in a fresh Python interpreter. The OS high-water mark
includes startup, imports, native buffers and conversion. The test normalizes
macOS byte/Linux KiB RSS units to MiB. Fixture generation, output inspection,
hashing and metadata collection happen outside the measured interval (output
inspection is in the parent process). Each worker has a 180-second timeout;
there is no enforced memory cap, so use an isolated container if one is needed.

The test checks the fixture hash, exact expected Markdown bytes and output hash,
all 64 image occurrences, and ordered before/after text. Reports include the
ratio to the frozen baseline. A report-only run does **not** assert improvement.
For a strict pass/fail budget, set either or both of:

```sh
# Illustrative budgets, not achieved results or agreed acceptance limits:
OFFICE_IMAGE_MEMORY=1 OFFICE_IMAGE_DOCX_MAX_RSS_MIB=200 OFFICE_IMAGE_PPTX_MAX_RSS_MIB=160 \
  OFFICE_IMAGE_REPORT_DIR=/tmp/office-image-target \
  venv/bin/python -m pytest tests/test_office_image_memory.py -q -s
```

The selected budget must be strictly greater than measured peak RSS. Choose and
record budgets before implementation; do not increase them just to pass. The
limits are environment-specific and configurable without changing the test.
Keep the test, source fixtures, expected outputs and baseline JSON unchanged
after freezing them. Save candidate reports elsewhere, as the test requires.
No benchmark runs by default in the ordinary test suite.

## Reproduction and scope

The generator creates input documents only, never expected Markdown or baseline
reports. Reproduce into a temporary directory, keeping frozen inputs untouched:

```sh
venv/bin/python tests/make_office_image_fixtures.py --output-dir /tmp/office-image-fixtures
# Optional scaling inputs; repeat with 1, 16, 32, and 64:
venv/bin/python tests/make_office_image_fixtures.py --occurrences 16 \
  --output-dir /tmp/office-image-fixtures
```

This test covers the ordinary DOCX problem and guards ordinary PPTX against
regression. Ordinary PPTX does not embed base64 image data; its low baseline
does not establish that the extraction-enabled problem is fixed.
The main-derived branch does not contain `office_images.py`; extraction-enabled
DOCX/PPTX, distinct-image cases, asset/description deduplication, per-occurrence
metadata and concurrent container measurements still need additional coverage
when that implementation is integrated. Do not close issue #16 using these
ordinary-mode results alone. Preserving current ordinary Markdown output does
not prove extraction-mode image quality or metadata correctness.

The Office image benchmark uses separate fixture and test paths from the XLSX
benchmark, so the two can be maintained independently.
