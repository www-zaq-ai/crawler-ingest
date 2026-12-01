# work-hb3 module analysis and branch review

## Module context

**Role and responsibility.** `xlsx_to_md.convert_file` owns dispatch, destination
publication, progress/error messages, and the boolean result. `process_folder`
owns recursive file selection and summary counts; `main` owns argument validation
and exit status. `xlsx_tables.write_xlsx_markdown` owns ordinary worksheet tables.
Image extraction, formula evaluation, PDF conversion, and container orchestration
are outside these modules.

**Dependencies and contracts.** CLI/folder callers provide `Path` inputs and
outputs. XLSX dispatch lazily imports openpyxl and uses read-only, cached-value
iteration. XLS/CSV dispatch lazily initializes the existing MarkItDown converter.
The table helper writes to a caller-owned text stream without returning document
text. Successful `convert_file` publishes UTF-8 Markdown and returns `True`;
conversion/publication exceptions report to stderr and return `False`.

**State ownership.** The helper owns the input stream and workbook until their
context/finally exits. One worksheet's column summaries and current row belong to
its conversion call; no row/document cache is kept. openpyxl owns shared strings,
styles, and workbook metadata. `convert_file` owns a destination-directory
private temporary directory and its output file until replacement/cleanup. The published destination belongs
to the caller. Only the legacy converter cache is module-global and process-lived.

**Flows and invariants.** XLSX input -> read-only summary pass -> read-only row
rendering -> temporary UTF-8 file -> atomic replace -> success. Failure before
replacement -> workbook/input close -> temporary-file removal -> failure with
prior destination preserved. A folder's successful sibling cannot erase another
file's failed count; CLI exits nonzero on any failure. Sheet order, headers,
blank/NA semantics, escaping and final whitespace must match the baseline within
the characterized contract. The frozen RSS/output benchmark remains authoritative.

**Risks and unknowns.** Default pandas inference/rendering is reproduced with
bounded summaries, not a complete pandas reimplementation. The compatibility
suite covers ordinary data types and explicit edge cases, not every possible
Excel encoding or all future dependency behavior. Shared strings/large style
metadata can grow with workbook size. Import-only memory from unrelated formats
is not removed from a process that has already loaded them. Image-enabled code
and the actual ZAQ consumer baseline are unavailable in this branch.

## Adversarial review

**Invariants/paths reviewed.** Real XLSX -> openpyxl -> per-column summaries ->
Markdown bytes -> temporary-file publication -> boolean -> folder totals/CLI
status; legacy XLS/CSV dispatch; workbook/input lifetime on success and failure.
The final file owner is `convert_file`; its signals are successful rendering,
stream close, and replacement. After replacement, progress printing and temporary
cleanup are the only operations. No application callbacks/observers are involved.

**Proven findings and resolutions.** Temporary comparisons with the exact pinned
pre-fix MarkItDown backend exposed generated-header priority, fractional-date
precision, mixed-object float rounding/bool identity, day-only/negative durations,
boolean spelling and early-year formatting differences. These were corrected
before implementation commit `0276fcc`. Permanent real-workbook comparisons
exercise these variants and the broader cell/sheet contract.

Independent review then reproduced three regressions: numeric precision loss for
mixed large/fractional values, conversion of Unicode digit identifiers to ASCII
numbers, and publication changing destination permissions to 0600. The three
regression tests were committed separately in `155258f`; all failed on `0276fcc`
and passed against pre-fix `dd6928c`. Fix commit `8bceffa` preserves those tests
unchanged and makes them pass. It corrects numeric width calculation, limits
numeric inference to ASCII digits, and creates output in a private temporary
directory using normal umask semantics while preserving an existing file's mode.

Re-review compared 11 alternative numeric/Unicode cases with the old backend,
including negative values, blank rows, reordered rows, fullwidth and Devanagari
digits, mixed scripts, and Unicode exponent strings. All matched. Separate
processes using umasks 002, 022 and 077 verified existing modes 0640/0664/0600,
normal new-file permissions, and content/mode preservation plus cleanup after
failed publication. All three findings are resolved in these reviewed paths.

**Suspicions disproved.** Mid-write failure with an absent and existing destination
closes the workbook, removes the temporary output, and preserves prior bytes.
A failed final rename also preserves prior bytes and removes the temp. A corrupt
workbook plus a successful sibling produces one success and one failure, with
both final files in the expected state. Cached and uncached formulas match the
baseline; styles do not create trailing rows/columns; chartsheets are skipped;
image-only sheets retain the baseline's empty table. Legacy formats still call
MarkItDown with the original path.

**Pre-existing behavior retained.** Pipes are not escaped and body control
characters become literal backslash escapes; this follows the old converter.
Formulas are not calculated. Embedded images are ignored by this ordinary path.

**Coverage/hygiene.** Full repository regression suite: 263 passed, one opt-in
RSS benchmark skipped; separate target run passes including exact bytes. Existing
PDF boundary tests stub the external loader; no new real Java/provider validation
is claimed. All six dd6928c benchmark files and the three review regression tests are unchanged.
Image integration, actual consumer memory, shared-string-heavy inputs, power loss
and hard-kill durability remain outside demonstrated coverage. Atomic replacement
protects normal exception paths; this change does not add fsync/crash recovery.

**Verdict.** Ordinary-path acceptance passes with the stated coverage limits.
No remaining reproduced correctness finding in the reviewed scope; upstream #15
still needs the image/consumer validation tracked by work-guu.
