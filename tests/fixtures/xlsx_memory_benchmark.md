# Issue #15 memory benchmark contract

`xlsx_memory_30000x10.xlsx` is a test input: one worksheet, ten headers and
30,000 rows of distinct `item-{row}-{column}` strings, without images or provider
calls. `xlsx_memory_30000x10.expected.md` is an independent correctness oracle
captured from the pre-fix converter. Both stay tracked and unchanged. Neither is
a run report. Tests and generators never derive expected Markdown from the
candidate converter.

Generate a workbook with the same cell values outside the measured process:

```sh
venv/bin/python tests/make_xlsx_memory_fixture.py
```

The default destination is the ignored
`.benchmark-results/xlsx-memory/fixtures/xlsx_memory_30000x10.xlsx`. Use `--output`
to choose another path. To deliberately restore the tracked test input, specify
`--output tests/fixtures/xlsx_memory_30000x10.xlsx`; this never regenerates the
expected Markdown.
openpyxl updates core modification metadata when saving, so a regenerated XLSX
can have a different ZIP hash. The acceptance test uses the frozen tracked input.

Run the acceptance check:

```sh
XLSX_MEMORY_CHECK=target venv/bin/python -m pytest tests/test_xlsx_memory.py -q -s
```

Reports default to `.benchmark-results/xlsx-memory/target.json`. Override with
`XLSX_MEMORY_REPORT=/absolute/path/target.json`; directories are created.
Generated reports and historical measurements must remain ignored or external.
Retrieve historical evidence from Beadwork `work-2si.4` planning attachments.
See [all runners and reproduction instructions](../../benchmarks/xlsx-memory/README.md).

The benchmark is skipped unless selected. Target mode requires peak RSS
**<90 MiB**. Baseline mode (`XLSX_MEMORY_CHECK=baseline`) asserts the old
**>600 MiB** reproduction and is only for the pre-fix implementation, using
the same dependencies and hardware. It is not a required check on the current
streaming converter.

Each run starts a fresh interpreter and calls the real `convert_file` entry
point. OS `ru_maxrss` includes startup, imports, native buffers and conversion;
it is not incremental memory above an application's baseline. The test
reports `peak_rss_bytes` after normalizing Linux KiB to bytes. Fixture generation, environment
metadata and output validation stay outside the measured interval/high-water
capture. Reports include HEAD, converter source hashes, environment versions,
fixture/output hashes, file sizes and elapsed time.

Every one of the 300,000 cells is checked, then the entire published output is
compared byte-for-byte with the frozen oracle, including headings, separators,
ordering, whitespace and end-of-file. Neither the assertions nor thresholds
depend on a saved measurement report. Keep the oracle unchanged. This checks
the string-cell fixture, not every Excel feature. The RSS target is specific
to this environment; it is not a guarantee for all workbooks, concurrent jobs,
the actual ZAQ consumer or image-enabled conversion.
