# Issue #15 memory benchmark

`xlsx_memory_30000x10.xlsx` contains one worksheet, ten headers, and 30,000
data rows. Every cell contains a distinct `item-{row}-{column}` string. It has
no images and requires no provider calls. Regenerate with:

```sh
venv/bin/python tests/make_xlsx_memory_fixture.py
```

Run the current implementation's reproduction check (peak RSS **> 600 MiB**):

```sh
XLSX_MEMORY_CHECK=baseline \
XLSX_MEMORY_REPORT=tests/fixtures/xlsx_memory_baseline.json \
venv/bin/python -m pytest tests/test_xlsx_memory.py -q -s
```

After implementing the fix, run the same document against the target
(peak RSS **< 90 MiB**):

```sh
XLSX_MEMORY_CHECK=target \
XLSX_MEMORY_REPORT=tests/fixtures/xlsx_memory_target.json \
venv/bin/python -m pytest tests/test_xlsx_memory.py -q -s
```

The benchmark is skipped unless explicitly selected. The baseline check
deliberately asserts the old problem exists; it is not a permanent regression
requirement after the fix. Use target mode after implementation and preserve
the baseline JSON rather than overwriting it with candidate results.

Each run starts a fresh Python interpreter and calls the real `convert_file`
entry point. OS `ru_maxrss` captures the process lifetime high-water mark,
including Python startup, imports, native buffers, and conversion; it is not
incremental memory above the application's baseline. macOS reports bytes and
Linux reports KiB, which the test normalizes to MiB. Fixture generation and
output validation run outside the measured process. All 300,000 output cells
are checked so dropping data cannot satisfy the memory target.

Both modes also compare the entire output byte-for-byte against
`xlsx_memory_30000x10.expected.md`, captured from the pre-fix converter and
matching the output SHA-256 in the saved baseline report. This freezes sheet
headings, column headers, Markdown table separators, cell order, whitespace,
and the final newline. The first differing line is reported on failure.
The expected file is not regenerated during tests or by the workbook generator;
keep it unchanged when implementing the memory fix. This checks compatibility
for this string-cell workbook, not all Excel data types or formatting features.

Reports record runtime, environment/dependency versions, source HEAD, fixture
and output hashes, and file sizes. HEAD identifies the committed source only;
record any uncommitted converter changes separately. Compare the same fixture,
interpreter, dependencies, and hardware before and after. The requested 90 MiB
target is an acceptance goal, not a demonstrated result. Import overhead counts
toward it. These absolute thresholds are not portable guarantees, and this
single-process benchmark does not measure concurrent ZAQ/container memory or
image-enabled conversion.
