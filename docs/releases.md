# Standalone crawler-ingest releases

The `crawler_ingest` Mix dependency installs a versioned GitHub release archive during
dependency compilation. The executable and its supporting files live in the OTP
application's `priv` directory. `CrawlerIngest.executable_path/0` returns the
absolute path for `Port.open/2` or `System.cmd/3`.

## Commands

| ZAQ or source entry point | CLI argv prefix | Purpose |
| --- | --- | --- |
| `pdf_to_md.py` | `pdf-to-md` | PDF conversion through OpenDataLoader, with optional image extraction |
| `docx_to_md.py` | `docx-to-md` | Word conversion, image extraction or descriptions |
| `pptx_to_md.py` | `pptx-to-md` | PowerPoint conversion, image extraction or descriptions |
| `xlsx_to_md.py` | `xlsx-to-md` | Excel and CSV conversion, including both Office image modes for XLSX |
| `image_dedup.py` | `image-dedup` | Detect and optionally remove duplicate images |
| `image_to_text.py` | `image-to-text` | Describe images. Use `--ping` to test the provider. |
| `clean_md.py` | `clean-md` | Remove duplicate image references in Markdown |
| `inject_descriptions.py` | `inject-descriptions` | Replace image references with descriptions |
| `office_pipeline.py` | `office-pipeline` | Single-document Office description entry point and result report |
| `pipeline.py` | `pipeline` | Full PDF pipeline with nested converter invocations |
| ZAQ AI diagnostics | `--version` | Report the installed CLI version |

Existing arguments follow the subcommand in their original order. Root
`--help` lists all commands. Subcommand `--help` shows its options. A usage
error exits with status 2. Conversion failures and reports follow the source
commands. `ZAQ_PROGRESS ` lines contain JSON objects and arrive on stdout as
the work proceeds. Provider arguments and environment variables keep the same
meaning. The Mix dependency and CLI read the version from `version.txt`.

`office_images.py`, `office_paths.py`, `markdown_images.py` and `xlsx_tables.py`
are shared converter modules. `web_crawler.py` is available from source with
Playwright, Chromium and the browser's OS libraries. `md_to_doc.py` is available
from source and uses PyMuPDF under its [separate redistribution terms](https://pymupdf.io/licensing).

## Build and verify a candidate

Every branch push runs **Build and test crawler-ingest archives** for the
pushed commit. Pull requests targeting `main` also test the proposed merge.
In GitHub Actions, open the run for the revision you want to review. Download
`archive-<build>-<target>` for the tarball and its SHA-256 file, and `evidence-<build>-<target>`
for the comparison results. Unzip the Actions artifact before using the tarball
with ZAQ. These trial builds have read-only repository permissions. Only the
upstream release workflow publishes GitHub releases.

For example, `feat/standalone-releases` produces the build name
`0.1.0-feat-standalone-releases-beta`. PRs use the source branch. The `main`
branch and the release workflow use `0.1.0`. The label identifies the Actions
artifacts and tarball. The CLI and Mix wrapper keep the version in `version.txt`
so ZAQ can install a branch archive with a checkout of its source.

Build on the target architecture with Python 3.13. The release matrix builds
Linux glibc x86_64 and arm64 on Ubuntu 24.04 and macOS arm64 on macOS 15.
Linux installation requires glibc 2.39 or later. ZAQ's production base is
Debian trixie-slim with the OS libraries and fonts installed by its Dockerfile.

```bash
python3.13 -m venv venv
venv/bin/python -m pip install --no-deps -r requirements.lock -r requirements-build.lock
venv/bin/python -m pip check
venv/bin/python scripts/build_release.py
```

Each `crawler-ingest-v<build>-<target>.tar.gz` contains a `crawler-ingest/`
directory with the executable, `_internal/`, `licenses/` and `release.txt`.
The metadata records the version and target on separate lines. The USTAR
archive preserves internal relative symlinks and executable permission bits.
Use the entire directory after unpacking. PyInstaller signs Mach-O files ad hoc
on arm64. The build copies the Java runtime with its original layout and
signatures and retains its `legal/` directory. See the [notices and source references](../packaging/REDISTRIBUTION.md).

The release check runs source and archived commands from temporary directories
with filenames containing spaces. It records argv, exit status, stdout, stderr,
progress, reports and output trees. The local HTTP stub serves fixture image
descriptions and waits for progress before replying. The matrix also checks
Java-backed PDF conversion and Office image extraction as an unprivileged
user in a read-only Debian trixie container with networking disabled. The
unpacked macOS archive is checked for architecture and signatures.

```bash
venv/bin/python scripts/check_release.py --source . --record /tmp/crawler-source.json
venv/bin/python scripts/check_release.py --binary /path/to/crawler-ingest/crawler-ingest \
    --record /tmp/crawler-archive.json --compare /tmp/crawler-source.json
bash scripts/check_mix_consumer.sh /absolute/path/to/archive.tar.gz
mix test
```

The XLS fixture is a generated BIFF8 workbook with one text value. The PDF
image fixture comes from `tests/make_sample_pdf.py`. The long-identifier XLSX
uses `tests/xlsx_test_workbooks.py` with a 310-digit value and a blank cell.
ZAQ at `e13e902aa` used source pin `e5b48a9`. Compared with crawler-ingest
`8ee5ff0`, that pin converts the long identifier to `inf` in both Office image
modes. The other captured conversions and progress events match. The harness
captures the PDF, DOCX, PPTX, XLSX, XLS, CSV, folder, provider ping, failure and
timeout cases. Browser setup and Markdown-to-PDF rendering are outside the
standalone release fixtures.

## Install an unpublished candidate in ZAQ

From the ZAQ checkout, set the following variables for a candidate built for
the same platform as the Elixir VM. Use the checksum generated alongside that
archive. The path dependency lets you build before the GitHub tag and assets
are published. It also lets you test future candidates alongside a release pin.

```bash
export CRAWLER_INGEST_PATH=/absolute/path/to/crawler-ingest
export CRAWLER_INGEST_ARCHIVE=/absolute/path/to/crawler-ingest-v0.1.0-macos-arm64.tar.gz
export CRAWLER_INGEST_ARCHIVE_SHA256="$(cut -d ' ' -f1 "$CRAWLER_INGEST_ARCHIVE.sha256")"
mix deps.compile crawler_ingest
mix test test/zaq/ingestion/python
```

The version and SHA-256 identify a cached manifest, and the version, target and
SHA-256 identify a cached archive. `CRAWLER_INGEST_CACHE_DIR` can select an
isolated cache. The installer verifies the pinned SHA-256 of `checksums.txt`
before using its entries, then verifies the target archive before extraction
and installs it atomically. A valid cache works offline. A damaged entry
is fetched again when needed. To rebuild the installed dependency directory,
run `mix deps.clean crawler_ingest --build` and then `mix deps.compile crawler_ingest`.

## Cut and verify a release

1. Run **Build and test crawler-ingest archives** against the proposed source
   commit. Confirm all three targets ran the source tests, compared the
   archives against the source fixtures and passed the relocated Mix consumer.
2. Confirm maintainers can open Release Please PRs and write GitHub releases in
   `www-zaq-ai/crawler-ingest`. Upstream Actions permissions require maintainer
   verification.
3. Review the Release Please PR. Its first version is `0.1.0` and the tag is
   `v0.1.0`. Verify the changelog, manifest and `version.txt` before merging it.
   The workflow creates a draft GitHub release and builds the exact tag on all
   supported targets. It checks each archive against its SHA-256 sidecar.
4. The publication job generates `checksums.txt` from the tested archives and
   uploads the three archives and manifest to the draft. After verifying the
   uploaded bytes, it makes the GitHub release public, verifies anonymous
   downloads and builds a fresh consumer of the Git tag with the published
   manifest pin. Keep the source SHA, workflow run, tag, archive digests and
   SHA-256 of `checksums.txt` for the rollout.
5. Download `checksums.txt` from the release, compute its SHA-256 and check it
   against the successful workflow summary. Fill in
   `@crawler_ingest_manifest_sha256` next to the matching tag in ZAQ's `mix.exs`.
   Unset the local candidate variables and run `mix deps.get`. Review the Git
   commit recorded in `mix.lock` against the release tag. Keep the manifest pin
   and real Git lock together in the ZAQ change. The unreleased build expects
   the explicit local candidate path until the release pin is reviewed.
6. Run a clean ZAQ build on macOS arm64 and build the production Linux images
   for amd64 and arm64. Exercise Office images and a Java-backed PDF, verify the
   version in AI Diagnostics, and check application startup and database
   provisioning as deployed. Repeat ingestion after relocating the release with
   asset downloads disabled. Record representative conversion timings, peak
   memory and image sizes against the prior ZAQ image.
7. Rehearse a candidate upgrade with a fresh cache. Restore the previous ZAQ
   lock and release image to roll back. The first standalone release rolls
   back to the previous deployed ZAQ image and its existing dependencies.

If a Release Please run stops during upload or verification, rerun its failed
job with the original matrix artifacts. Existing GitHub assets are compared
byte-for-byte with those artifacts. If they differ, or the original artifacts
expired, resolve the publication state and cut a new version. Keep tagged
source and published bytes immutable.

## Local candidate evidence

The Apple Silicon candidate (`PyInstaller 6.22.3` and Python 3.13.0) was about
126 MiB compressed and 308 MiB unpacked. Both executable signatures checked.
The moved archive ran with read-only files, no host Python or Java on `PATH`,
and only the local vision stub as its provider. The same archive installed in
a fresh Mix consumer, rebuilt with an offline cache and ran after relocation
of the OTP release. On a fresh macOS extraction, the first `--version` launch
took 9.19 seconds and the repeat took 0.19 seconds. Source `--version` took
0.02 seconds. ZAQ checks the version asynchronously with a 30-second idle
timeout. The boundary PDF took 0.58 seconds
from source and 1.11 seconds from the archive with peak RSS of approximately
87 and 78 MiB respectively, measured by macOS `/usr/bin/time -l`. These are
single runs for the local development machine.

The local archive matched the direct source in 21 conversion and failure
cases covering 42 files. The packaged CLI also passed help, version and
unknown-command checks. Nine wrapper tests passed, including concurrent
installation, manifest and archive mismatch rejection, and offline cache reuse.
A scratch Git consumer loaded the pending wrapper, downloaded the pinned
manifest and native archive from a local fixture server, rebuilt offline and
converted a PDF from the relocated OTP release. ZAQ's focused suite
passed 241 tests and properties against the candidate. Diagnostics and database
configuration passed a separate set of 20 checks after the asynchronous
version probe was added. Chromium passed three existing ingestion journeys,
with one fixture skipped. ZAQ's precommit suite passed 12,642 checks, with
one skipped and 180 excluded by its normal test configuration.

The native Linux jobs, published Git tag and asset installation, ZAQ production image
builds, deployment startup and rollout rehearsal remain release acceptance
checks. The local test environment has no running Docker daemon.
