# 📄 crawler-ingest

A pipeline that converts PDFs into clean, vector-DB-ready markdown — extracting images, deduplicating them, generating text descriptions via AI, and injecting everything back into polished documents. Includes a web crawler to discover and download content from entire websites.

---

## ✨ Features

- **Web Crawler** — discover all pages on a site, download PDFs, convert HTML to markdown
- **CSV Reports** — detailed crawl reports for filtering and reviewing discovered content
- **PDF → Markdown** conversion with image extraction
- **Page-aware extraction** — classifies pages as image-heavy or text-heavy, strips junk text from slide pages
- **Table reconstruction** — detects multi-column datasheet layouts and rebuilds them as proper markdown tables
- **Image-region text cleanup** — removes OCR artifacts from text overlapping image bounding boxes
- **Page separators** — `<!-- page: N -->` comments for downstream chunkers
- **DOCX → Markdown** conversion using markitdown (tables, headings, lists)
- **XLSX → Markdown** conversion using read-only openpyxl (multi-sheet, incremental markdown tables)
- **PPTX → Markdown** conversion using markitdown (slide text, titles, speaker notes)
- **Markdown → PDF** conversion (the reverse direction) using markdown-pdf — self-contained, no external engine
- **Image deduplication** using perceptual hashing
- **AI-powered image descriptions** via Pixtral API with describe/transcribe prompt modes
- **Automated cleanup** of duplicate references in markdown
- **Full pipeline** mode for one-command processing

---

## Standalone converters

The release archives provide one `crawler-ingest` command with bundled Python,
Java and converter libraries. ZAQ installs the archive through the tagged
`crawler_ingest` Mix dependency. See the [release and integration guide](docs/releases.md)
for supported platforms, command mappings and local builds.

## 🚀 Quick Start

### Crawl a website

```bash
# Discover all pages and PDFs (dry run with report)
python web_crawler.py https://example.com --dry-run

# Crawl and download everything
python web_crawler.py https://example.com -o ./crawled

# Download only PDFs
python web_crawler.py https://example.com -o ./crawled --pdfs-only
```

### Process PDFs

```bash
python pipeline.py report.pdf
```

The pipeline handles extraction, deduplication, description generation, cleanup, and injection automatically.

**Output:**
```
clean_report.md          # Final markdown ready for vector DB
images/report/           # Unique images only
  descriptions.json      # All image descriptions
  duplicate_mapping.txt  # Record of what was removed
```

### Convert DOCX files

```bash
# Single file
python docx_to_md.py report.docx

# Entire folder
python docx_to_md.py --input-folder ./docs --output-folder ./markdown
```

### Convert XLSX files

```bash
# Single file (all sheets)
python xlsx_to_md.py report.xlsx

# Entire folder
python xlsx_to_md.py --input-folder ./sheets --output-folder ./markdown
```

### Convert PPTX files

```bash
# Single file
python pptx_to_md.py slides.pptx

# Entire folder
python pptx_to_md.py --input-folder ./decks --output-folder ./markdown
```

### Convert Markdown to PDF (reverse)

```bash
# Single file
python md_to_doc.py report.md

# Entire folder
python md_to_doc.py --input-folder ./markdown --output-folder ./pdfs
```

---

## 🌐 Web Crawler

The crawler takes a starting URL, discovers all pages on the same domain via breadth-first traversal, downloads PDFs, and converts HTML pages to markdown.

### Usage

```bash
# Dry run — discover pages and generate a CSV report
python web_crawler.py https://example.com --dry-run

# Full crawl with output
python web_crawler.py https://example.com -o ./crawled

# Only grab PDFs
python web_crawler.py https://example.com -o ./crawled --pdfs-only

# Limit scope
python web_crawler.py https://example.com -o ./crawled --max-depth 3 --max-pages 100

# Custom request delay
python web_crawler.py https://example.com -o ./crawled --delay 1.5
```

### Output Structure

```
./crawled/
  pdfs/                          # Downloaded PDFs (ready for pipeline.py)
  markdown/                      # HTML pages converted to .md
  crawl_report_<domain>_<ts>.csv # Crawl report
```

### CSV Report

A CSV report is generated automatically after each crawl (including dry runs). You can use it to review discovered pages, filter by depth, find which pages contain PDFs, and identify errors.

| Column | Description |
|--------|-------------|
| `url` | The page or PDF URL |
| `type` | `page` or `pdf` |
| `status` | `crawled`, `found` (dry-run), `downloaded`, or `error` |
| `depth` | How many links deep from the start URL |
| `title` | Page title (HTML pages only) |
| `pdf_links_count` | Number of PDFs found on that page |
| `found_on` | Parent page URL where the PDF was linked |
| `saved_as` | Local file path if downloaded |
| `size_kb` | PDF file size |
| `error` | Error message if failed |

Report options:

```bash
# Custom report path
python web_crawler.py https://example.com --dry-run --report ./report.csv

# Disable report
python web_crawler.py https://example.com -o ./crawled --no-report
```

### Crawler → Pipeline Workflow

```bash
# Step 1: Crawl and download PDFs
python web_crawler.py https://example.com -o ./crawled --pdfs-only

# Step 2: Process all downloaded PDFs
python pipeline.py --input-folder ./crawled/pdfs --output-folder ./markdown
```

---

## 📖 Pipeline Overview

| Step | Script | What it does |
|------|--------|--------------|
| 1 | `pdf_to_md.py` | Page-aware extraction: markdown + images, table reconstruction, image-heavy classification |
| 2 | `image_dedup.py` | Finds and removes duplicate images |
| 3 | `clean_md.py` | Removes or replaces duplicate image references |
| 4 | `image_to_text.py` | AI descriptions via Pixtral (auto-transcribe for image-heavy pages) |
| 5 | `inject_descriptions.py` | Replaces image tags with text descriptions |

---

## 📝 Document Conversion

Office converters produce final Markdown with image descriptions when passed
`--describe-images`, for example `python docx_to_md.py report.docx --describe-images`.
The same flag works with `pptx_to_md.py`, `xlsx_to_md.py` and folder conversion.
Use `--images-dir` separately for caller-owned extraction artifacts; description
mode cleans its temporary images. These flags are mutually exclusive.
Opt-in conversion includes pictures in referenced DOCX footnotes and endnotes.
Word and PowerPoint text containing Markdown image examples stays literal.
Embedded pictures are inventoried separately. Folder artifact allocation compares
Unicode-normalized, case-folded relative names and disambiguates collisions with
full input names and, when needed, numbered suffixes. If a generated file would
occupy a directory required by another output, the opt-in batch reports the
conflict before writing any documents.
Description reports default to `<output>.result.json`; use `--report` for a
custom single-file report or `--report-folder` for folder reports. Partial or
failed descriptions exit nonzero and do not replace final Markdown.
Run a converter with `--help` for vision configuration, prompt and timeout options.
Existing converter invocations retain their behavior.
The compatibility CLI `python office_pipeline.py input.docx --output final.md`
also uses guarded publication and prints a JSON status/error summary.

ZAQ continues to invoke `docx_to_md.py`, `pptx_to_md.py`, or `xlsx_to_md.py`.
Ship `office_images.py`, `office_pipeline.py`, `markdown_images.py`,
`office_paths.py`, and `xlsx_tables.py` with the converter scripts from the
same pinned crawler-ingest revision.

A description report with `status: success` certifies the published Markdown.
Publication stages both artifacts, installs a failed `publication_incomplete`
report, replaces Markdown, then installs success. If final report installation
fails, new Markdown can exist with a failed report. Rerun the conversion to
recover; treat incomplete reports as failures. Staging or initial invalidation
failure preserves the previous pair. Ordinary exits remove private `.office-*`
files; abrupt termination may leave them beside outputs. Recovery ignores these
files; remove leftovers only when no conversion is active. This protocol covers
process interruption; it does not promise concurrent publication to the same
paths, two-file atomicity, or power-loss durability.

### Reading Office image reports

With `--images-dir`, each output has an extraction manifest named
`<output>.images.json`. In schema version 1, `assets` contains one record per
distinct source image. Its `id` and `source_sha256` are the SHA-256 of the
original bytes. A ready asset also records the saved PNG's `filename`, `mime`
and `sha256`. Use `source_mime` to identify the source media type.

Each placement has its own entry in `occurrences`. Its `asset_id` links back
to the asset, and its `url` points from the Markdown file to the saved image
when extraction succeeds. For example, this excerpt from a spreadsheet
occurrence identifies the second picture in document order:

```json
{
  "order": 2,
  "worksheet": "Budget",
  "worksheet_index": 1,
  "anchor_type": "oneCellAnchor",
  "cell": "C4",
  "from": {"col": 2, "colOff": 0, "row": 3, "rowOff": 0}
}
```

- In DOCX, `order` starts at 1 and follows the pictures in the converted document.
- In PPTX, `slide` and `slide_occurrence` give the slide number and the picture's one-based position on that slide.
- In XLSX, `worksheet_index` starts at 1 in workbook order. Cell anchors use A1 notation and retain the zero-based OOXML row and column in `from` and, for two-cell anchors, `to`. An absolute anchor has `cell: null` and a `pos`. Position, extent and cell-offset measurements use English Metric Units (EMUs).

With `--describe-images`, the result JSON includes the extraction `manifest`
when available. If the same picture appears three times and all descriptions
succeed, it contributes 1 to `described_assets` and 3 to `described_occurrences`.
Read `markdown` on `success`. On `partial` or `failed` it is null. Each
`errors` entry has a `code` and may include a `message`, `asset_id` or
`occurrence` identifying the affected placement.

High-bit-depth grayscale JPEG 2000 and PGM drawings can lose contrast during
PNG normalization even when extraction reports success. [Known limitation, issue #20](https://github.com/www-zaq-ai/crawler-ingest/issues/20).

### DOCX → Markdown

Converts Word documents to clean markdown using **markitdown**.

```bash
# Single file
python docx_to_md.py report.docx

# Single file with custom output path
python docx_to_md.py report.docx --output report.md

# Entire folder (preserves sub-folder structure)
python docx_to_md.py --input-folder ./docs --output-folder ./markdown

# Quiet mode
python docx_to_md.py report.docx --quiet
```

**What it handles:**
- Headings, paragraphs, bullet and numbered lists
- Tables → proper `| col | col |` markdown tables
- Inline formatting: bold, italic, inline code
- Folder mode with sub-folder structure preservation

### PPTX → Markdown

Converts PowerPoint presentations to markdown using **markitdown**.

```bash
# Single file
python pptx_to_md.py slides.pptx

# Single file with custom output path
python pptx_to_md.py slides.pptx --output slides.md

# Entire folder (preserves sub-folder structure)
python pptx_to_md.py --input-folder ./decks --output-folder ./markdown

# Quiet mode
python pptx_to_md.py slides.pptx --quiet
```

**What it handles:**
- Slide titles and body text
- Speaker notes
- Folder mode with sub-folder structure preservation

### XLSX → Markdown

By default, XLSX conversion uses two read-only **openpyxl** passes: one summarizes column types and used ranges, and one writes Markdown rows directly. It avoids DataFrames, HTML trees, and whole-document strings. Standard XLS and CSV conversion uses **markitdown**, loaded only when needed. Each worksheet becomes an `## H2` section containing a markdown table.

Integer text that exceeds Python's configured decimal digit limit or would overflow a float keeps its original spelling, including leading zeros and padding on other text cells in the column. Retained blanks display as `NaN`. With a retained blank, the legacy converter could coerce a float-overflowing identifier to `inf` or `-inf`.

The streaming converter publishes regular file output atomically and sends completed Markdown directly to existing special destinations such as named pipes. A conversion failure preserves the existing destination. It uses cached formula values and ignores chartsheets and embedded images. Shared strings and workbook metadata still consume memory. The measured RSS target applies to the streaming benchmark and its environment.

Use `--describe-images` or `--images-dir` to process embedded XLSX images.
Both modes use the same read-only openpyxl table writer as default conversion,
preserving oversized text identifiers. They buffer each table for image
processing and associate drawings with their source worksheet.

```bash
# Single file (all sheets)
python xlsx_to_md.py report.xlsx

# Single file with custom output path
python xlsx_to_md.py report.xlsx --output report.md

# Entire folder (preserves sub-folder structure)
python xlsx_to_md.py --input-folder ./sheets --output-folder ./markdown

# Quiet mode
python xlsx_to_md.py report.xlsx --quiet
```

**What it handles:**
- `.xlsx`, `.xls`, and `.csv` files
- Multi-sheet Excel files — each sheet becomes an `## H2` section
- Folder mode with sub-folder structure preservation
- Empty rows and columns automatically dropped

**Example output:**
```markdown
## Sales

January — Revenue: 120000, Expenses: 80000, Profit: 40000.
February — Revenue: 135000, Expenses: 85000, Profit: 50000.
```

### Markdown → PDF (reverse direction)

The inverse of the converters above: turn a markdown file back into a document
with **`md_to_doc.py`**. PDF is rendered in-process via **markdown-pdf**
(PyMuPDF) — fully self-contained, with **no external PDF engine** (no LaTeX,
wkhtmltopdf, or LibreOffice) and no system binaries.

```bash
# Single file (report.md → report.pdf)
python md_to_doc.py report.md

# Explicit target + custom output path
python md_to_doc.py report.md --to pdf --output report.pdf

# Include a table-of-contents page and PDF bookmarks
python md_to_doc.py report.md --toc

# Entire folder (preserves sub-folder structure)
python md_to_doc.py --input-folder ./markdown --output-folder ./pdfs

# Quiet mode
python md_to_doc.py report.md --quiet
```

**What it handles:**
- Headings, paragraphs, bullet and numbered lists
- GitHub-flavored tables, strikethrough, and autolinks
- Relative image references (resolved from the markdown file's own folder)
- `--toc` adds a table-of-contents page plus PDF bookmarks
- Folder mode with sub-folder structure preservation

`--to` currently accepts `pdf`. Only self-contained targets will be added
here — formats that would require an external engine are intentionally excluded.

---

## 🔧 Step-by-Step Usage

If you prefer running each step manually, here's how.

### Step 1 — Extract PDF to Markdown

```bash
python pdf_to_md.py \
  --input-folder ./new_files \
  --output-folder ./new_output_files \
  --with-images \
  --images-dir ./new_images \
  --image-heavy-threshold 30
```

Each page is classified as **image-heavy** (< threshold words + has images) or **text-heavy**. Image-heavy pages have text artifacts stripped — Pixtral becomes the sole content source. Multi-column datasheet layouts are auto-detected and reconstructed as markdown tables. A `page_classification.json` manifest is written to the images folder for downstream tools.

### Step 2 — Deduplicate Images

Scan for duplicate images and generate a mapping file:

```bash
python image_dedup.py new_images/your_document_folder
```

Review the generated `duplicate_mapping.txt`, then delete duplicates:

```bash
python image_dedup.py new_images/your_document_folder --delete
```

The mapping file follows this format:

```
# Image Duplicate Mapping
# Format: DUPLICATE_IMAGE -> ORIGINAL_IMAGE

new_images/doc/doc.pdf-0-2.png -> new_images/doc/doc.pdf-1-1.png
new_images/doc/doc.pdf-10-0.png -> new_images/doc/doc.pdf-3-0.png
```

### Step 3 — Clean Markdown References

Remove duplicate image references from markdown, or replace them with the original:

```bash
# Remove all duplicate image references
python clean_md.py report.md --mapping ./images/report/duplicate_mapping.txt

# OR replace duplicates with the original reference
python clean_md.py report.md --mapping ./images/report/duplicate_mapping.txt --replace
```

### Step 4 — Generate Image Descriptions

Use the Pixtral API to generate text descriptions for images:

```bash
# Single image
python image_to_text.py chart.png

# Entire folder
python image_to_text.py --folder ./images/report --output descriptions.json

# Use transcribe mode for slides (extracts exact text, tables, references)
python image_to_text.py --folder ./images/report --output descriptions.json --prompt-mode transcribe

# Auto-select prompt per image using page classification from Step 1
python image_to_text.py --folder ./images/report --output descriptions.json \
  --page-classification ./images/report/page_classification.json

# Custom prompt
python image_to_text.py --folder ./images/report --output results.json \
  --prompt "Extract all text and numbers visible in this image"
```

### Step 5 — Inject Descriptions into Markdown

Replace image references with their generated text descriptions:

```bash
# In-place replacement
python inject_descriptions.py document.md --descriptions descriptions.json

# Save to new file
python inject_descriptions.py document.md --descriptions descriptions.json --output clean_document.md

# Process an entire folder
python inject_descriptions.py --folder ./docs --descriptions descriptions.json --output-folder ./clean_docs
```

---

## ⚙️ Pipeline Options

```bash
# Custom output path
python pipeline.py report.pdf --output clean_report.md

# Process a folder of PDFs
python pipeline.py --input-folder ./pdfs --output-folder ./markdown

# Adjust dedup sensitivity and description format
python pipeline.py report.pdf --threshold 3 --format paragraph --images-dir ./my_images

# Tune image-heavy page detection (default: 30 words)
python pipeline.py report.pdf --image-heavy-threshold 20

# Use transcribe prompt for all images (extracts exact text from slides)
python pipeline.py report.pdf --prompt-mode transcribe

# Keep duplicates for manual review
python pipeline.py report.pdf --keep-duplicates

# Quiet mode
python pipeline.py report.pdf --quiet
```

| Flag | Default | Description |
|------|---------|-------------|
| `--image-heavy-threshold` | `30` | Word count below which a page with images is classified as image-heavy (text stripped, Pixtral handles content) |
| `--prompt-mode` | `describe` | `describe` for photos/diagrams, `transcribe` for slides with text/tables to extract exactly |
| `--threshold` | `5` | Perceptual hash distance for image deduplication |
| `--format` | `blockquote` | Description injection format: `blockquote`, `paragraph`, `section`, `inline` |

---

## 📦 Installation

Use CPython 3.13 and the committed `requirements.lock` for a complete application dependency install:

```bash
bash setup.sh
venv/bin/python -m playwright install chromium  # Required for web crawler
```

`setup.sh` installs the exact locked versions with `--no-deps` and runs `pip check`. The lock includes the backends selected by the `markitdown` format extras. No system Java is needed: PDF extraction runs on `opendataloader-pdf`, and `jdk4py` supplies its JVM through a wheel. Set `SCALEWAY_API_KEY` for image descriptions, or pass `--api-key` to the pipeline.

When changing direct dependencies in `requirements.txt`, regenerate and review the single universal lock with **uv 0.10.9**:

```bash
uv pip compile --universal --python-version 3.13 requirements.txt --output-file requirements.lock
```

The universal resolution targets CPython 3.13 and is validated by clean installs on Linux amd64 and arm64 in CI. Re-run both architecture jobs after any lock change. ZAQ fetches this committed lock from a pinned crawler revision; it does not resolve dependencies during provisioning.

---

## 📜 License

This project is licensed under a custom open-source license. See [LICENSE](./LICENSE) for details.

**TL;DR:**
- ✅ Free for non-commercial use with attribution
- 📩 Commercial use requires written permission
- 🔄 Modifications must be contributed back
