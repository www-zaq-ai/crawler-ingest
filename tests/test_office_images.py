"""Office artifact, error, lifecycle and description contracts; no live vision."""
from concurrent.futures import ThreadPoolExecutor
import base64
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import struct
from unittest.mock import Mock
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from PIL import Image
import pytest

from inject_descriptions import inject_descriptions
from markdown_images import iter_images
from office_images import extract_office, manifest_path
from office_pipeline import describe_office

MATERIAL = Path(__file__).resolve().parent / 'fixtures' / 'office'
EXPECTED = json.loads((MATERIAL / 'expected-images.json').read_text())


def source(extension):
    return MATERIAL / f'embedded-images.{extension}'


@pytest.mark.parametrize('extension', ['docx', 'pptx', 'xlsx'])
@pytest.mark.parametrize('with_images', [False, True], ids=['text-only', 'with-images'])
@pytest.mark.parametrize('literal', ['data:image/', ';base64,'])
def test_literal_image_encoding_text_is_not_an_unresolved_payload(
        tmp_path, monkeypatch, extension, with_images, literal):
    """Source prose is not an image payload, even beside real embedded pictures."""
    from lxml import etree
    from markitdown import MarkItDown

    monkeypatch.delenv('SCALEWAY_API_KEY', raising=False)
    sentence = f'This technical note explains the literal marker {literal} in data URLs.'

    def change_document(name, data):
        prefixes = {'docx': 'word/document.xml', 'pptx': 'ppt/slides/slide',
                    'xlsx': 'xl/drawings/drawing'}
        if not name.endswith('.xml') or not name.startswith(prefixes[extension]):
            return data
        root = etree.fromstring(data)
        if not with_images:
            # Remove actual picture containers, leaving valid Office documents.
            tag = 'drawing' if extension == 'docx' else 'pic'
            for node in root.xpath(f'//*[local-name()="{tag}"]'):
                node.getparent().remove(node)
        if extension in {'docx', 'pptx'}:
            texts = root.xpath('//*[local-name()="t"]')
            if texts:
                texts[0].text = sentence
        return etree.tostring(root)

    changed = rewrite_package(source(extension), tmp_path / f'literal.{extension}', change_document)
    if extension == 'xlsx':
        from openpyxl import load_workbook
        workbook = load_workbook(changed)
        workbook.worksheets[0]['A1'] = sentence
        workbook.save(changed)

    # Control: established conversion preserves the source text successfully.
    assert sentence in MarkItDown().convert(changed).text_content
    temporary = tmp_path / 'temporary'
    temporary.mkdir()
    final_path = tmp_path / 'final.md'
    processor = StubProcessor() if with_images else None
    result = describe_office(changed, final_path, processor=processor, temp_parent=temporary)

    assert result['status'] == 'success', result['errors']
    assert result['errors'] == []
    assert result['manifest']['status'] == 'success'
    assert result['manifest']['errors'] == []
    assert sentence in result['markdown']
    assert final_path.read_text() == result['markdown']
    assert not list(iter_images(result['markdown']))
    expected_count = len(EXPECTED['documents'][source(extension).name]['occurrences']) if with_images else 0
    assert result['described_occurrences'] == expected_count
    assert result['described_assets'] == (3 if with_images else 0)
    assert not list(temporary.iterdir())
    if with_images:
        assert len(processor.paths) == 3
        assert not any(path.exists() for path in processor.paths)


def rewrite_package(original, destination, transform):
    with ZipFile(original) as src, ZipFile(destination, 'w') as dst:
        for item in src.infolist():
            dst.writestr(item, transform(item.filename, src.read(item.filename)))
    return destination


def replace_asset(tmp_path, extension, replacement, mime='image/png'):
    digest = EXPECTED['assets']['A']['sha256']

    def transform(name, data):
        if '/media/' in name and hashlib.sha256(data).hexdigest() == digest:
            return replacement
        if name == '[Content_Types].xml' and mime != 'image/png':
            # All fixture images use PNG; their real format is detected from bytes.
            return data.replace(b'image/png', mime.encode())
        return data

    return rewrite_package(source(extension), tmp_path / f'changed.{extension}', transform)


@pytest.mark.parametrize('extension', ['docx', 'pptx', 'xlsx'])
def test_manifest_separates_assets_from_occurrences(extension, tmp_path):
    output = tmp_path / 'doc.md'
    manifest = extract_office(source(extension), output, tmp_path / 'assets')
    assert manifest == json.loads(manifest_path(output).read_text())
    assert manifest['status'] == 'success'
    assert len(manifest['assets']) == 3
    expected = EXPECTED['documents'][source(extension).name]['occurrences']
    assert [o['asset_id'] for o in manifest['occurrences']] == [EXPECTED['assets'][o['asset']]['sha256'] for o in expected]
    assert [o['order'] for o in manifest['occurrences']] == list(range(1, len(expected) + 1))
    assert all(o['alt'] for o in manifest['occurrences'])
    assert all(a['mime'] == 'image/png' and a['status'] == 'ready' for a in manifest['assets'])
    assert len(list((tmp_path / 'assets').iterdir())) == 3
    if extension == 'pptx':
        assert [o['slide'] for o in manifest['occurrences']] == [o['slide'] for o in expected]
        assert [o['slide_occurrence'] for o in manifest['occurrences']] == [1, 2, 1, 2, 3, 1]
    if extension == 'xlsx':
        for actual, wanted in zip(manifest['occurrences'], expected):
            assert {k: actual[k] for k in ('worksheet', 'anchor_type', 'cell')} == {k: wanted[k] for k in ('worksheet', 'anchor_type', 'cell')}
        absolute = manifest['occurrences'][3]
        assert absolute['cell'] is None and 'from' not in absolute
        assert set(absolute['pos']) == {'x', 'y'}
        assert 'to' in manifest['occurrences'][1]
    assert all('page' not in o for o in manifest['occurrences'])


@pytest.mark.parametrize('extension', ['docx', 'pptx', 'xlsx'])
@pytest.mark.parametrize('payload,mime,code', [
    (b'broken png', 'image/png', 'malformed_image'),
    (b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10"/></svg>', 'image/svg+xml', 'unsupported_image'),
])
def test_bad_images_report_partial_results_without_losing_other_occurrences(tmp_path, extension, payload, mime, code):
    changed = replace_asset(tmp_path, extension, payload, mime)
    out = tmp_path / 'doc.md'
    manifest = extract_office(changed, out, tmp_path / 'assets')
    assert manifest['status'] == 'partial', manifest
    assert len(manifest['occurrences']) == len(EXPECTED['documents'][source(extension).name]['occurrences'])
    assert any(a['status'] == code for a in manifest['assets'])
    assert all(e['code'] == code for e in manifest['errors'])
    assert '[Image unavailable:' in out.read_text()
    assert 'data:image/' not in out.read_text()


@pytest.mark.parametrize('extension', ['docx', 'pptx', 'xlsx'])
def test_tiff_normalization_and_exact_byte_dedup(tmp_path, extension):
    buffer = BytesIO()
    with Image.open(MATERIAL / 'assets/image-a.png') as image:
        image.save(buffer, format='TIFF')
    changed = replace_asset(tmp_path, extension, buffer.getvalue(), 'image/tiff')
    manifest = extract_office(changed, tmp_path / 'doc.md', tmp_path / 'assets')
    assert manifest['status'] == 'success', manifest
    assert len(manifest['assets']) == 3
    normalized = next(a for a in manifest['assets'] if a['source_sha256'] == hashlib.sha256(buffer.getvalue()).hexdigest())
    with Image.open(tmp_path / 'assets' / normalized['filename']) as image, Image.open(MATERIAL / 'assets/image-a.png') as original:
        assert image.format == 'PNG'
        assert image.convert('RGB').tobytes() == original.convert('RGB').tobytes()


def extract_xlsx_test_image(tmp_path, payload, mime):
    import xlsx_to_md

    changed = replace_asset(tmp_path, 'xlsx', payload, mime)
    output = tmp_path / 'out.md'
    images = tmp_path / 'assets'
    assert xlsx_to_md.convert_file(changed, output, images_dir=images)
    manifest = json.loads(manifest_path(output).read_text())
    asset_id = hashlib.sha256(payload).hexdigest()
    asset = next(asset for asset in manifest['assets'] if asset['id'] == asset_id)
    assert asset['source_mime'] == mime
    return images / asset['filename']


@pytest.mark.parametrize(('source_format', 'mode', 'byte_order', 'mime', 'white_is_zero'), [
    ('PNG', 'I;16', '<', 'image/png', False),
    ('TIFF', 'I;16', '<', 'image/tiff', False),
    ('TIFF', 'I;16', '<', 'image/tiff', True),
    ('TIFF', 'I;16B', '>', 'image/tiff', False),
], ids=['png', 'tiff-little-endian', 'tiff-white-is-zero', 'tiff-big-endian'])
def test_xlsx_preserves_16bit_grayscale_intensities(tmp_path, source_format, mode, byte_order, mime, white_is_zero):

    samples = (0, 1024, 32768, 65535)
    buffer = BytesIO()
    options = {'transparency': 1024} if source_format == 'PNG' else {}
    if white_is_zero:
        options = {'tiffinfo': {262: 0}}  # PhotometricInterpretation: WhiteIsZero
    with Image.frombytes(mode, (len(samples), 1), struct.pack(f'{byte_order}4H', *samples)) as image:
        image.save(buffer, format=source_format, **options)
    payload = buffer.getvalue()
    with Image.open(extract_xlsx_test_image(tmp_path, payload, mime)) as image:
        assert image.format == 'PNG'
        expected = (65535, 64511, 32767, 0) if white_is_zero else samples
        assert image.get_flattened_data() == expected
        if source_format == 'PNG':
            assert image.info['transparency'] == 1024


def test_xlsx_scales_12bit_tiff_to_png_intensities(tmp_path):
    payload = (MATERIAL / 'assets/grayscale-12bit.tif').read_bytes()
    with Image.open(extract_xlsx_test_image(tmp_path, payload, 'image/tiff')) as image:
        # The TIFF stores 0, 13, 255, 1024, 2048 and 4095 on a 12-bit scale.
        assert image.get_flattened_data() == (0, 208, 4081, 16388, 32776, 65535)


def test_distinct_originals_are_not_perceptually_deduplicated(tmp_path):
    # Same pixels, different PNG metadata: Office uses exact original bytes.
    from PIL.PngImagePlugin import PngInfo
    extra = PngInfo()
    extra.add_text('source', 'different original')
    buffer = BytesIO()
    with Image.open(MATERIAL / 'assets/image-b.png') as image:
        image.save(buffer, format='PNG', pnginfo=extra)
    changed = replace_asset(tmp_path, 'docx', buffer.getvalue())
    manifest = extract_office(changed, tmp_path / 'doc.md', tmp_path / 'assets')
    assert manifest['status'] == 'success'
    assert len(manifest['assets']) == 3


@pytest.mark.parametrize('collision', ['file', 'symlink'])
def test_existing_asset_is_never_overwritten_or_followed(tmp_path, collision):
    directory = tmp_path / 'assets'
    directory.mkdir()
    name = f"image-{EXPECTED['assets']['A']['sha256']}.png"
    target = directory / name
    outside = tmp_path / 'caller.txt'
    outside.write_bytes(b'caller data')
    if collision == 'symlink':
        target.symlink_to(outside)
    else:
        target.write_bytes(b'caller data')
    manifest = extract_office(source('docx'), tmp_path / 'doc.md', directory)
    assert manifest['status'] != 'success'
    assert outside.read_bytes() == b'caller data'
    assert target.read_bytes() == b'caller data'
    assert not list(directory.glob('.office-*'))


def test_extraction_rejects_markdown_output_aliasing_a_png_asset(tmp_path):
    directory = tmp_path / 'assets'
    initial = extract_office(source('docx'), tmp_path / 'first.md', directory)
    assert initial['status'] == 'success'
    asset = directory / initial['assets'][0]['filename']
    original_png = asset.read_bytes()

    result = extract_office(source('docx'), asset, directory)

    assert asset.read_bytes() == original_png
    assert result['status'] != 'success'


def test_docx_literal_tilde_paragraph_preserves_picture_descriptions(tmp_path):
    from lxml import etree
    from markdown_images import unescape

    def prepend_literal(name, data):
        if name != 'word/document.xml':
            return data
        root = etree.fromstring(data)
        word = '{' + root.nsmap['w'] + '}'
        paragraph = etree.Element(word + 'p')
        run = etree.SubElement(paragraph, word + 'r')
        etree.SubElement(run, word + 't').text = '~~~'
        root.find(word + 'body').insert(0, paragraph)
        return etree.tostring(root)

    revised = rewrite_package(source('docx'), tmp_path / 'literal.docx', prepend_literal)
    output = tmp_path / 'described.md'
    processor = StubProcessor(['Raster A', 'Raster B', 'Raster C'])

    result = describe_office(revised, output, processor=processor)

    assert result['status'] == 'success', result['errors']
    markdown = unescape(output.read_text())
    assert '~~~' in markdown.splitlines()
    assert result['described_occurrences'] == markdown.count('Raster ') == 5
    assert not list(iter_images(output.read_text()))


def test_concurrent_conversions_share_only_exact_assets(tmp_path):
    def convert(index):
        extension = ['docx', 'pptx', 'xlsx'][index % 3]
        out = tmp_path / f'{index}.md'
        manifest = extract_office(source(extension), out, tmp_path / 'assets')
        assert manifest['status'] == 'success', manifest
        for image in iter_images(out.read_text()):
            assert (out.parent / image.url).is_file()
        return manifest

    with ThreadPoolExecutor(max_workers=6) as pool:
        manifests = list(pool.map(convert, range(6)))
    assert len(list((tmp_path / 'assets').iterdir())) == 3
    assert {a['filename'] for m in manifests for a in m['assets']} == {p.name for p in (tmp_path / 'assets').iterdir()}


def test_xlsx_sheet_identity_does_not_depend_on_heading_text(tmp_path):
    from openpyxl import load_workbook
    workbook = load_workbook(source('xlsx'))
    workbook.worksheets[0].title = 'A\n## B | _sheet_'
    workbook.worksheets[1].title = 'A'
    changed = tmp_path / 'renamed.xlsx'
    workbook.save(changed)
    manifest = extract_office(changed, tmp_path / 'out.md', tmp_path / 'assets')
    assert manifest['status'] == 'success', manifest
    assert [o['worksheet'] for o in manifest['occurrences']] == ['A\n## B | _sheet_'] * 2 + ['A'] * 2 + ['Image only']
    assert len(re.findall(r'^## ', (tmp_path / 'out.md').read_text(), re.M)) == 3


class StubProcessor:
    def __init__(self, responses=None):
        self.paths = []
        self.responses = iter(responses) if responses else None

    def get_image_description(self, path, prompt, *, clean, mime_type):
        assert Path(path).is_file()  # Extraction does not prematurely clean up.
        assert mime_type == 'image/png'
        with Image.open(path) as image:
            image.load()
        self.paths.append(Path(path))
        value = next(self.responses) if self.responses else 'Visible text | brackets [x]\nsecond line **literal**'
        if isinstance(value, BaseException):
            raise value
        return value


def test_xlsx_describes_drawings_in_workbook_at_package_relationship_target(tmp_path):
    original = source('xlsx')
    moved = tmp_path / 'renamed.xlsx'
    parts = {
        'xl/workbook.xml': 'xl/renamed.xml',
        'xl/_rels/workbook.xml.rels': 'xl/_rels/renamed.xml.rels',
    }
    with ZipFile(original) as src, ZipFile(moved, 'w') as dst:
        for name in src.namelist():
            data = src.read(name)
            if name in ('_rels/.rels', '[Content_Types].xml'):
                data = data.replace(b'xl/workbook.xml', b'xl/renamed.xml')
            dst.writestr(parts.get(name, name), data)

    output = tmp_path / 'out.md'
    result = describe_office(moved, output, processor=StubProcessor())
    assert result['status'] == 'success', result['errors']
    assert result['described_occurrences'] == len(EXPECTED['documents'][original.name]['occurrences'])
    assert '## Overview' in output.read_text()
    assert 'TABLE' in output.read_text()


@pytest.mark.parametrize('extension', ['docx', 'pptx', 'xlsx'])
def test_full_pipeline_describes_unique_assets_preserves_occurrences_and_cleans(tmp_path, extension):
    processor = StubProcessor()
    out = tmp_path / 'final.md'
    temporary = tmp_path / 'temp'
    temporary.mkdir()
    result = describe_office(source(extension), out, processor=processor, temp_parent=temporary)
    assert result['status'] == 'success', result
    assert result['described_assets'] == 3 and len(processor.paths) == 3
    assert result['described_occurrences'] == len(EXPECTED['documents'][source(extension).name]['occurrences'])
    assert result['markdown'] == out.read_text()
    assert not list(iter_images(result['markdown']))
    assert 'base64' not in result['markdown'] and 'data:image' not in result['markdown']
    assert not list(temporary.iterdir()) and not any(p.exists() for p in processor.paths)
    if extension == 'docx':
        table_line = next(line for line in result['markdown'].splitlines() if 'TABLE-C' in line)
        # Only the original structural pipes remain unescaped.
        assert len(re.findall(r'(?<!\\)\|', table_line)) == 3
        assert r'\| brackets \[x\] second line \*\*literal\*\*' in table_line
        heading = next(line for line in result['markdown'].splitlines() if 'HEADING-B' in line)
        assert heading.startswith('#') and 'second line' in heading


@pytest.mark.parametrize('failure,code', [
    (TimeoutError('slow request'), 'timeout'),
    (RuntimeError('provider failure'), 'description_error'),
    ('ERROR: upstream error', 'description_error'),
    ('', 'description_error'),
])
def test_partial_description_results_are_machine_readable_and_cleaned(tmp_path, failure, code):
    processor = StubProcessor(['First description', failure, 'Third description'])
    out = tmp_path / 'final.md'
    out.write_text('previous successful output')
    result = describe_office(source('docx'), out, processor=processor, temp_parent=tmp_path)
    assert result['status'] == 'partial'
    assert result['markdown'] is None
    assert result['described_assets'] == 2
    assert result['errors'][0]['code'] == code
    assert out.read_text() == 'previous successful output'
    assert not list(tmp_path.glob('office-*'))


def test_missing_configuration_is_actionable_and_cleanup_occurs(tmp_path, monkeypatch):
    monkeypatch.delenv('SCALEWAY_API_KEY', raising=False)
    result = describe_office(source('xlsx'), temp_parent=tmp_path)
    assert result['status'] == 'failed'
    assert result['errors'][0]['code'] == 'missing_configuration'
    assert 'SCALEWAY_API_KEY' in result['errors'][0]['message']
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('extension', ['docx', 'pptx', 'xlsx'])
def test_image_free_inputs_need_no_vision_configuration(tmp_path, monkeypatch, extension):
    monkeypatch.delenv('SCALEWAY_API_KEY', raising=False)

    def remove_pictures(name, data):
        if not name.endswith('.xml') or not name.startswith(('word/document', 'ppt/slides/slide', 'xl/drawings/drawing')):
            return data
        root = ET.fromstring(data)
        for parent in root.iter():
            for child in list(parent):
                if child.tag.rsplit('}', 1)[-1] in {'drawing', 'pic'}:
                    parent.remove(child)
        return ET.tostring(root)

    changed = rewrite_package(source(extension), tmp_path / f'no-images.{extension}', remove_pictures)
    processor = Mock()
    result = describe_office(changed, processor=processor, temp_parent=tmp_path)
    assert result['status'] == 'success', result
    assert result['described_assets'] == result['described_occurrences'] == 0
    processor.get_image_description.assert_not_called()
    assert not list(tmp_path.glob('office-*'))


def test_cleanup_on_fatal_conversion_error_and_unexpected_injection_exception(tmp_path, monkeypatch):
    invalid = tmp_path / 'invalid.docx'
    invalid.write_bytes(b'not an office document')
    result = describe_office(invalid, temp_parent=tmp_path)
    assert result['status'] == 'failed'
    assert result['errors'][0]['code'] == 'extraction_error'
    assert not list(tmp_path.glob('office-*'))
    monkeypatch.setattr('office_pipeline.inject_descriptions', Mock(side_effect=RuntimeError('disk error')))
    processor = StubProcessor()
    result = describe_office(source('pptx'), processor=processor, temp_parent=tmp_path)
    assert result['status'] == 'failed'
    assert result['errors'][-1]['code'] == 'pipeline_error'
    assert not list(tmp_path.glob('office-*'))
    assert not any(p.exists() for p in processor.paths)


def test_cleanup_even_on_cancellation(tmp_path):
    processor = StubProcessor([KeyboardInterrupt()])
    with pytest.raises(KeyboardInterrupt):
        describe_office(source('docx'), processor=processor, temp_parent=tmp_path)
    assert not list(tmp_path.iterdir())


def test_markdown_escaping_balanced_urls_and_multiline_auto_injection(tmp_path):
    markdown = tmp_path / 'example.md'
    markdown.write_text('''# Title ![a \\] b](<image%20one.png>) tail

| value | ![nested [alt]](folder/image(two).png "title") |
| --- | --- |

![ordinary](plain.png)

`![example](plain.png)`

```md
![also example](plain.png)
```
''')
    description = 'A | B [x] <tag> \\ **bold**\n## Next line'
    final, count = inject_descriptions(str(markdown), {
        'image one.png': description, 'image(two).png': description,
        'plain.png': description}, format_style='auto')
    assert count == 3
    assert final.splitlines()[0].startswith('# Title ')
    assert r'A \| B \[x\] &lt;tag&gt; \\ \*\*bold\*\* \#\# Next line' in final
    assert '\n> \\#\\# Next line\n' in final
    assert '`![example](plain.png)`' in final and '![also example](plain.png)' in final
    table_line = next(line for line in final.splitlines() if line.startswith('| value'))
    assert len(re.findall(r'(?<!\\)\|', table_line)) == 3


def test_pptx_chart_text_is_preserved_with_extraction(tmp_path):
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches
    deck = Presentation(source('pptx'))
    data = CategoryChartData()
    data.categories = ['Apples', 'Oranges']
    data.add_series('Quantity', (3, 8))
    deck.slides[0].shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(4), Inches(4), Inches(2), data)
    changed = tmp_path / 'chart.pptx'
    deck.save(changed)
    from markitdown import MarkItDown
    baseline = MarkItDown().convert(changed).text_content
    output = tmp_path / 'chart.md'
    manifest = extract_office(changed, output, tmp_path / 'images')
    assert manifest['status'] == 'success'
    chart = baseline[baseline.index('### Chart'):baseline.index('<!-- Slide number: 2 -->')].strip()
    assert chart in output.read_text()


@pytest.mark.parametrize('extension', ['docx', 'pptx', 'xlsx'])
@pytest.mark.parametrize('alt', ['A [label] | value ) <tag> \\ path',
                               'unmatched ] bracket [ and trailing \\'])
def test_original_alt_text_and_hostile_names_are_safe(tmp_path, extension, alt):

    def change_names(name, data):
        if not name.endswith('.xml') or not name.startswith(('word/document', 'ppt/slides/slide', 'xl/drawings/drawing')):
            return data
        root = ET.fromstring(data)
        for node in root.iter():
            if node.tag.rsplit('}', 1)[-1] in {'docPr', 'cNvPr'}:
                node.set('descr', alt)
                node.set('name', '../../same filename.png')
        return ET.tostring(root)

    changed = rewrite_package(source(extension), tmp_path / f'named.{extension}', change_names)
    manifest = extract_office(changed, tmp_path / 'out.md', tmp_path / 'assets')
    assert manifest['status'] == 'success', manifest
    assert all(o['alt'] == alt for o in manifest['occurrences'])
    assert len(manifest['assets']) == 3
    assert all(re.fullmatch(r'image-[a-f0-9]{64}\.png', a['filename']) for a in manifest['assets'])
    processor = StubProcessor()
    result = describe_office(changed, processor=processor)
    assert result['status'] == 'success', result
    assert result['described_occurrences'] == len(manifest['occurrences'])


def test_multiframe_rasters_have_explicit_unsupported_outcome(tmp_path):
    buffer = BytesIO()
    Image.new('RGB', (8, 8), 'red').save(buffer, format='GIF', save_all=True,
                                         append_images=[Image.new('RGB', (8, 8), 'blue')])
    changed = replace_asset(tmp_path, 'docx', buffer.getvalue(), 'image/gif')
    manifest = extract_office(changed, tmp_path / 'out.md', tmp_path / 'assets')
    assert manifest['status'] == 'partial'
    bad = next(a for a in manifest['assets'] if a['status'] == 'unsupported_image')
    assert 'multiframe' in bad['message']


def test_pipeline_extraction_failure_never_claims_complete_description(tmp_path):
    changed = replace_asset(tmp_path, 'docx', b'broken image')
    result = describe_office(changed, processor=StubProcessor(), temp_parent=tmp_path)
    assert result['status'] == 'partial'
    assert result['markdown'] is None
    assert result['described_assets'] == 2
    assert any(e['code'] == 'malformed_image' for e in result['errors'])
    assert not list(tmp_path.glob('office-*'))


def test_image_to_text_opt_in_mime_and_transport_timeout_preserve_defaults(tmp_path, monkeypatch):
    from image_to_text import PixtralImageProcessor
    client = Mock()
    client.return_value.invoke.return_value.content = 'A picture'
    monkeypatch.setattr('image_to_text.ChatOpenAI', client)
    image = MATERIAL / 'assets/image-a.png'
    processor = PixtralImageProcessor(api_key='test', request_timeout=2.5)
    assert client.call_args.kwargs['timeout'] == 2.5
    assert client.call_args.kwargs['max_retries'] == 0
    processor.get_image_description(str(image), mime_type='image/png')
    messages = client.return_value.invoke.call_args.args[0]
    assert messages[-1].content[1]['image_url']['url'].startswith('data:image/png;base64,')
    client.reset_mock()
    processor = PixtralImageProcessor(api_key='test')
    assert 'timeout' not in client.call_args.kwargs
    assert 'max_retries' not in client.call_args.kwargs
    processor.get_image_description(str(image))
    messages = client.return_value.invoke.call_args.args[0]
    assert messages[-1].content[1]['image_url']['url'].startswith('data:image/jpeg;base64,')


def test_python_folder_entry_point_shares_assets_and_keeps_relative_outputs(tmp_path):
    import shutil
    from docx_to_md import process_folder
    inputs = tmp_path / 'input'
    (inputs / 'sub').mkdir(parents=True)
    shutil.copyfile(source('docx'), inputs / 'one.docx')
    shutil.copyfile(source('docx'), inputs / 'sub' / 'two.docx')
    result = process_folder(inputs, tmp_path / 'output', quiet=True, images_dir=tmp_path / 'assets')
    assert result == {'total': 2, 'success': 2, 'failed': 0}
    assert (tmp_path / 'output' / 'sub' / 'two.md').is_file()
    assert len(list((tmp_path / 'assets').iterdir())) == 3
    assert len(list((tmp_path / 'output').rglob('*.images.json'))) == 2


def test_cli_description_failure_has_nonzero_exit_and_machine_readable_report(tmp_path):
    import os
    import subprocess
    import sys
    env = os.environ.copy()
    env.pop('SCALEWAY_API_KEY', None)
    script = Path(__file__).resolve().parents[1] / 'office_pipeline.py'
    output = tmp_path / 'final.md'
    command = [sys.executable, str(script), str(source('docx')), '--output', str(output)]
    completed = subprocess.run(command, env=env, capture_output=True, text=True, timeout=30)
    assert completed.returncode == 1
    report = json.loads(Path(str(output) + '.result.json').read_text())
    assert report['status'] == 'failed'
    assert report['errors'][0]['code'] == 'missing_configuration'
    assert not output.exists()


def test_converter_cannot_silently_drop_expected_body_pictures(tmp_path):
    converter = Mock()
    converter.convert_stream.return_value.text_content = 'Some text with all pictures omitted'
    result = extract_office(source('docx'), tmp_path / 'out.md', tmp_path / 'assets', converter=converter)
    assert result['status'] == 'failed'
    assert len(result['errors']) == 5
    assert {e['code'] for e in result['errors']} == {'missing_image_occurrence'}


def test_image_only_word_document_has_described_content(tmp_path):
    def remove_text(name, data):
        if name != 'word/document.xml':
            return data
        from lxml import etree
        root = etree.fromstring(data)
        for node in root.xpath('//*[local-name()="t"]'):
            node.text = ''
        return etree.tostring(root)

    changed = rewrite_package(source('docx'), tmp_path / 'images-only.docx', remove_text)
    result = describe_office(changed, processor=StubProcessor(), temp_parent=tmp_path)
    assert result['status'] == 'success', result
    assert result['described_occurrences'] == 5
    assert 'Visible text' in result['markdown']
    assert not list(tmp_path.glob('office-*'))


def test_simultaneous_description_pipelines_own_their_cleanup(tmp_path):
    temporary = tmp_path / 'temporary'
    temporary.mkdir()

    def convert(index):
        processor = StubProcessor()
        result = describe_office(source(['docx', 'pptx', 'xlsx'][index % 3]),
                                 tmp_path / f'{index}.md', processor=processor,
                                 temp_parent=temporary)
        assert result['status'] == 'success', result
        assert not any(p.exists() for p in processor.paths)
        return processor.paths[0].parents[1]

    with ThreadPoolExecutor(max_workers=3) as pool:
        directories = list(pool.map(convert, range(6)))
    assert len(set(directories)) == 6
    assert not list(temporary.iterdir())


def test_bad_image_directory_still_produces_machine_readable_failure(tmp_path):
    directory = tmp_path / 'assets'
    directory.write_text('caller file')
    result = extract_office(source('docx'), tmp_path / 'out.md', directory)
    assert result['status'] == 'failed'
    assert result['errors'][0]['code'] == 'extraction_error'
    assert manifest_path(tmp_path / 'out.md').is_file()
    assert directory.read_text() == 'caller file'


@pytest.mark.parametrize('chart_position', [0, 1], ids=['chart-first', 'chart-between'])
@pytest.mark.parametrize('with_images', [False, True], ids=['without-images', 'with-images'])
def test_xlsx_chartsheet_does_not_interrupt_worksheet_conversion(
        tmp_path, monkeypatch, chart_position, with_images):
    from markitdown import MarkItDown
    from openpyxl import Workbook, load_workbook
    from openpyxl.chart import BarChart, Reference
    from openpyxl.drawing.image import Image as WorksheetImage

    monkeypatch.delenv('SCALEWAY_API_KEY', raising=False)
    workbook = Workbook()
    first = workbook.active
    first.title = 'First worksheet'
    first.append(['Item', 'Quantity'])
    first.append(['Keep apples', 3])
    first.append(['Keep oranges', 8])
    second = workbook.create_sheet('Second worksheet')
    second.append(['Status', 'Count'])
    second.append(['Keep reviewed', 5])
    if with_images:
        first.add_image(WorksheetImage(MATERIAL / 'assets/image-a.png'), 'C4')
        second.add_image(WorksheetImage(MATERIAL / 'assets/image-b.png'), 'D7')
        image_only = workbook.create_sheet('Image only')
        image_only.add_image(WorksheetImage(MATERIAL / 'assets/image-a.png'), 'E2')

    chartsheet = workbook.create_chartsheet('Chart overview', index=chart_position)
    chart = BarChart()
    chart.add_data(Reference(first, min_col=2, min_row=1, max_row=3), titles_from_data=True)
    chart.set_categories(Reference(first, min_col=1, min_row=2, max_row=3))
    chartsheet.add_chart(chart)
    source_path = tmp_path / 'with-chartsheet.xlsx'
    workbook.save(source_path)
    # Verify this is an actual chartsheet with a chart, not an empty worksheet.
    reopened = load_workbook(source_path)
    assert reopened.sheetnames[chart_position] == 'Chart overview'
    assert len(reopened.chartsheets) == 1
    assert len(reopened.chartsheets[0]._charts) == 1

    baseline = MarkItDown().convert(source_path).text_content
    output = tmp_path / 'extracted.md'
    images_dir = tmp_path / 'assets'
    manifest = extract_office(source_path, output, images_dir)
    assert manifest['status'] == 'success', manifest
    assert manifest['errors'] == []
    markdown = output.read_text()
    headings = ['First worksheet', 'Second worksheet'] + (['Image only'] if with_images else [])
    assert re.findall(r'^## (.*)$', markdown, re.M) == headings
    for text in ('Item', 'Quantity', 'Keep apples', 'Keep oranges', 'Status', 'Count', 'Keep reviewed'):
        assert text in baseline and text in markdown
    for table_row in (line for line in baseline.splitlines() if line.startswith('|')):
        assert table_row in markdown
    assert 'Chart overview' not in markdown

    expected_count = 3 if with_images else 0
    assert len(manifest['occurrences']) == len(list(iter_images(markdown))) == expected_count
    assert len(manifest['assets']) == (2 if with_images else 0)
    if with_images:
        assert [o['worksheet'] for o in manifest['occurrences']] == headings
        assert [o['worksheet_index'] for o in manifest['occurrences']] == (
            [2, 3, 4] if chart_position == 0 else [1, 3, 4])
        assert [o['order'] for o in manifest['occurrences']] == [1, 2, 3]
        assert [o['cell'] for o in manifest['occurrences']] == ['C4', 'D7', 'E2']
        assert [o['asset_id'] for o in manifest['occurrences']] == [
            EXPECTED['assets'][key]['sha256'] for key in ('A', 'B', 'A')]
        assert all((images_dir / a['filename']).is_file() for a in manifest['assets'])
    else:
        assert markdown == baseline

    temporary = tmp_path / 'temporary'
    temporary.mkdir()
    final_path = tmp_path / 'final.md'
    processor = StubProcessor(['Raster A', 'Raster B']) if with_images else None
    result = describe_office(source_path, final_path, processor=processor, temp_parent=temporary)
    assert result['status'] == 'success', result
    assert result['errors'] == []
    assert result['described_occurrences'] == expected_count
    assert result['described_assets'] == (2 if with_images else 0)
    assert [{k: v for k, v in occurrence.items() if k != 'url'}
            for occurrence in result['manifest']['occurrences']] == [
        {k: v for k, v in occurrence.items() if k != 'url'}
        for occurrence in manifest['occurrences']]
    assert final_path.read_text() == result['markdown']
    assert re.findall(r'^## (.*)$', result['markdown'], re.M) == headings
    assert 'Chart overview' not in result['markdown']
    for table_row in (line for line in baseline.splitlines() if line.startswith('|')):
        assert table_row in result['markdown']
    assert not list(iter_images(result['markdown']))
    assert 'data:image/' not in result['markdown'] and 'base64' not in result['markdown']
    assert not list(temporary.iterdir())
    if with_images:
        assert result['markdown'].count('Raster A') == 2
        assert result['markdown'].count('Raster B') == 1
        assert len(processor.paths) == 2
        assert not any(path.exists() for path in processor.paths)
    else:
        assert result['markdown'] == baseline

    converter = Mock()
    converter.convert_stream.side_effect = KeyError('worksheet table conversion failed')
    failed = extract_office(source_path, tmp_path / 'failed.md', images_dir, converter=converter)
    assert failed['status'] == 'failed'
    assert failed['errors'][0]['code'] == 'extraction_error'
    assert 'worksheet table conversion failed' in failed['errors'][0]['message']


def unresolved_destination(kind):
    if kind == 'local':
        return 'images/missing.png'
    if kind == 'truncated':
        return 'data:image/png;base64...'
    return 'data:image/png;base64,' + base64.b64encode(
        (MATERIAL / 'assets/image-a.png').read_bytes()).decode('ascii')


@pytest.mark.parametrize('fault,code', [
    ('local', 'unresolved_image_payload'),
    ('data', 'unresolved_image_payload'),
    ('truncated', 'unresolved_image_payload'),
    ('lost-repeat', 'missing_image_occurrence'),
])
def test_extraction_validates_references_against_every_occurrence(tmp_path, monkeypatch, fault, code):
    """A leaking rewriter cannot hide behind successful asset/occurrence records."""
    from office_images import Extraction

    rewrite = Extraction.rewrite

    def incomplete_rewrite(self, *args, **kwargs):
        markdown = rewrite(self, *args, **kwargs)
        if fault == 'lost-repeat':
            # The first and third pictures share an asset: set comparison would
            # miss this dropped occurrence. The recorded count must still match.
            first = next(iter_images(markdown))
            return markdown[:first.start] + markdown[first.end:]
        return markdown + f'\n![unresolved]({unresolved_destination(fault)})\n'

    monkeypatch.setattr(Extraction, 'rewrite', incomplete_rewrite)
    temporary = tmp_path / 'temporary'
    temporary.mkdir()
    final_path = tmp_path / 'final.md'
    processor = StubProcessor()
    result = describe_office(source('docx'), final_path, processor=processor, temp_parent=temporary)
    assert result['status'] != 'success'
    assert result['markdown'] is None and not final_path.exists()
    assert any(error['code'] == code for error in result['manifest']['errors'])
    assert any(error['code'] == code for error in result['errors'])
    assert result['manifest']['status'] != 'success'
    assert not list(temporary.iterdir())
    assert not any(path.exists() for path in processor.paths)


@pytest.mark.parametrize('fault,code', [
    ('truncated', 'malformed_image'),
    ('invalid-base64', 'malformed_image'),
    ('local', 'malformed_image'),
    ('unterminated', 'missing_image_occurrence'),
    ('omitted', 'missing_image_occurrence'),
])
def test_bad_retained_images_never_produce_successful_final_markdown(tmp_path, monkeypatch, fault, code):
    """Simulate upstream URI truncation/omission using a genuine Office input."""
    from markitdown import MarkItDown
    from types import SimpleNamespace

    convert_stream = MarkItDown().convert_stream

    def corrupt_conversion(stream, **kwargs):
        markdown = convert_stream(stream, **kwargs).text_content
        first = next(iter_images(markdown))
        if fault == 'omitted':
            replacement = ''
        elif fault == 'unterminated':
            replacement = f'![{first.alt}](data:image/png;base64,AAAA'
        else:
            destination = ('data:image/png;base64,@@@' if fault == 'invalid-base64'
                           else unresolved_destination(fault))
            replacement = f'![{first.alt}]({destination})'
        return SimpleNamespace(text_content=markdown[:first.start] + replacement + markdown[first.end:])

    converter = Mock()
    converter.convert_stream.side_effect = corrupt_conversion
    monkeypatch.setattr('office_pipeline.extract_office', lambda src, out, images:
                        extract_office(src, out, images, converter=converter))
    temporary = tmp_path / 'temporary'
    temporary.mkdir()
    final_path = tmp_path / 'final.md'
    processor = StubProcessor()
    result = describe_office(source('docx'), final_path, processor=processor, temp_parent=temporary)
    assert result['status'] != 'success'
    assert any(error['code'] == code for error in result['errors'])
    assert result['markdown'] is None and not final_path.exists()
    assert not list(temporary.iterdir())
    assert not any(path.exists() for path in processor.paths)


@pytest.mark.parametrize('fault', ['local', 'data', 'truncated', 'undercount'])
def test_final_validation_rejects_remaining_images_and_incomplete_injection(tmp_path, monkeypatch, fault):
    def incomplete_injection(*args, **kwargs):
        markdown, count = inject_descriptions(*args, **kwargs)
        if fault == 'undercount':
            return markdown, count - 1
        # Even a correct reported replacement count cannot permit a leftover
        # image destination in otherwise fully described Markdown.
        return markdown + f'\n![left over]({unresolved_destination(fault)})\n', count

    monkeypatch.setattr('office_pipeline.inject_descriptions', incomplete_injection)
    temporary = tmp_path / 'temporary'
    temporary.mkdir()
    final_path = tmp_path / 'final.md'
    final_path.write_text('previous successful output')
    processor = StubProcessor()
    result = describe_office(source('docx'), final_path, processor=processor, temp_parent=temporary)
    assert result['status'] != 'success'
    assert result['errors'][-1]['code'] == 'incomplete_injection'
    assert result['markdown'] is None
    assert final_path.read_text() == 'previous successful output'
    assert not list(temporary.iterdir())
    assert len(processor.paths) == 3
    assert not any(path.exists() for path in processor.paths)


def test_forward_slide_scan_preserves_attribution_and_dedup(tmp_path):
    from office_images import Extraction
    assets = tmp_path / 'assets'
    assets.mkdir()
    data = base64.b64encode((MATERIAL / 'assets/image-a.png').read_bytes()).decode()
    image = f'![token](data:image/png;base64,{data})\n'
    markdown = (image + '<!-- Slide number: 1 -->\n' + image * 2 +
                '<!-- Slide number: 2 -->\nEmpty slide\n' +
                '<!-- Slide number: 3 -->\n' + image +
                '<!-- Slide number: 3 -->\n' + image +
                ' <!-- Slide number: 99 -->\n' + image)
    extraction = Extraction('slides.pptx', tmp_path / 'out.md', assets)
    final = extraction.rewrite(markdown, {'token': 'original [alt]'}, {})
    manifest = extraction.finish(final)
    occurrences = manifest['occurrences']
    assert 'slide' not in occurrences[0]
    assert [o['slide'] for o in occurrences[1:]] == [1, 1, 3, 3, 3]
    assert [o['slide_occurrence'] for o in occurrences[1:]] == [1, 2, 1, 2, 3]
    assert all(o['alt'] == 'original [alt]' for o in occurrences)
    assert manifest['status'] == 'success'
    assert len(manifest['assets']) == 1 and len(list(iter_images(final))) == 6


@pytest.mark.parametrize('extension', ['docx', 'pptx'])
@pytest.mark.parametrize('count', [10, 100, 500])
def test_marker_scan_input_volume_is_linear_and_docx_skips_scan(
        tmp_path, monkeypatch, extension, count):
    import office_images
    pattern = office_images.SLIDE_MARKERS
    volumes, matched = [], []
    class CountedMarkers:
        def finditer(self, text):
            volumes.append(len(text))
            for match in pattern.finditer(text):
                matched.append(match.start())
                yield match
    monkeypatch.setattr(office_images, 'SLIDE_MARKERS', CountedMarkers())
    data = base64.b64encode((MATERIAL / 'assets/image-a.png').read_bytes()).decode()
    markdown = ''.join(f'<!-- Slide number: {index + 1} -->\n![a](data:image/png;base64,{data})\n'
                       for index in range(count))
    assets = tmp_path / 'assets'
    assets.mkdir()
    extraction = office_images.Extraction('file.' + extension, tmp_path / 'out.md', assets)
    final = extraction.rewrite(markdown)
    manifest = extraction.finish(final)
    assert manifest['status'] == 'success' and len(manifest['occurrences']) == count
    assert len(manifest['assets']) == 1
    if extension == 'pptx':
        assert volumes == [len(markdown)] and len(matched) == count
        assert [o['slide'] for o in manifest['occurrences']] == list(range(1, count + 1))
        assert all(o['slide_occurrence'] == 1 for o in manifest['occurrences'])
    else:
        assert volumes == matched == []
        assert all('slide' not in o for o in manifest['occurrences'])


def test_zip_rewrite_preserves_order_metadata_and_skips_replaced_reads(monkeypatch):
    from zipfile import ZipInfo, ZIP_DEFLATED
    from office_images import _rewrite_zip
    source_buffer = BytesIO()
    names = ['unchanged.xml', 'replaced.xml', 'empty.bin']
    with ZipFile(source_buffer, 'w') as package:
        for index, name in enumerate(names):
            entry = ZipInfo(name, (2020, 1, 2, 3, 4, 6))
            entry.compress_type = ZIP_DEFLATED
            entry.create_system = 3
            entry.external_attr = 0o100640 << 16
            entry.internal_attr = 1
            entry.comment = f'entry {index}'.encode()
            entry.extra = b'\xfe\xca\x02\x00ok'
            package.writestr(entry, f'original {index}'.encode())
    before = source_buffer.getvalue()
    fields = ['date_time', 'compress_type', 'create_system', 'external_attr',
              'internal_attr', 'comment', 'extra']
    with ZipFile(source_buffer) as package:
        metadata = {info.filename: [getattr(info, f) for f in fields] for info in package.infolist()}
        read, reads = package.read, []
        def guarded_read(name, *args, **kwargs):
            reads.append(name)
            assert name == 'unchanged.xml', 'A replaced member must not be decompressed'
            return read(name, *args, **kwargs)
        monkeypatch.setattr(package, 'read', guarded_read)
        rewritten = _rewrite_zip(package, {'replaced.xml': b'new contents', 'empty.bin': b''})
    assert reads == ['unchanged.xml']
    assert rewritten.seekable() and rewritten.tell() == 0
    with ZipFile(rewritten) as package:
        assert package.namelist() == names
        assert [package.read(name) for name in names] == [b'original 0', b'new contents', b'']
        assert {info.filename: [getattr(info, f) for f in fields]
                for info in package.infolist()} == metadata
    assert source_buffer.getvalue() == before


def test_shared_content_type_maps_retain_overrides_and_extension_defaults():
    from office_images import _content_type_maps
    root = ET.fromstring('''<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
        <Default Extension="png" ContentType="image/png"/>
        <Default Extension="bin" ContentType="application/octet-stream"/>
        <Override PartName="/ppt/media/image1.bin" ContentType="image/svg+xml"/>
    </Types>''')
    assert _content_type_maps(root) == ({'png': 'image/png', 'bin': 'application/octet-stream'},
        {'ppt/media/image1.bin': 'image/svg+xml'})
