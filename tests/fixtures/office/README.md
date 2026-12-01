# Office image fixtures

These genuine DOCX, PPTX and XLSX packages contain embedded PNGs for the Office
extraction and description tests. Tests use local stub descriptions and require
no vision credentials or provider calls.

| Document | Unique images | Occurrences | Coverage |
| --- | --- | --- | --- |
| `embedded-images.docx` | 3 | 5 | Body pictures, repeated assets, table-cell and heading pictures |
| `embedded-images.pptx` | 3 | 6 | Repeated assets, grouped pictures, image-only slide |
| `embedded-images.xlsx` | 3 | 5 | Multiple worksheets, repeated assets, all three anchor types, image-only sheet |

The PNG sources in `assets/` show:

- A: blue circle, “Start: collect documents”.
- B: red triangle, “Review: check image content”.
- C: green square, “Done: publish Markdown”.

Repeated pictures have identical bytes. `expected-images.json` records source
hashes, logical occurrence order, slide numbers, worksheet anchors and stub
text. Asset paths in the manifest are relative to this directory. Tests verify
Office ZIP integrity, source hashes, extracted pixels and every expected
occurrence. DOCX positions are logical occurrences, not physical pages; absolute
XLSX anchors have no cell coordinate.

Run the Office tests from the repository root:

```sh
venv/bin/python -m pytest tests/test_office_image_extraction.py tests/test_office_images.py tests/test_office_describe_entrypoints.py -q
```

The broader tests derive temporary packages from these inputs to exercise
image-free documents, chartsheets, literal encoding markers, unsupported and
malformed assets, escaping, errors, concurrency and cleanup.

## Regeneration

The checked-in packages are used directly during tests. Regeneration is optional
and requires `python-docx` in addition to the existing Pillow, python-pptx and
openpyxl dependencies. `python-docx` is a fixture-generation dependency only;
it is not required to run the tests or converters.

```sh
venv/bin/python tests/fixtures/office/generate_fixtures.py
```

The generator writes the Office documents, source PNGs and expected-image
manifest beside itself. Review regenerated binaries and hashes together;
rendered font/image bytes can differ between dependency versions. Visual layout
has not been verified in desktop Office applications.
