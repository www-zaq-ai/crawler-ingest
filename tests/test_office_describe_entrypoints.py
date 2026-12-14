"""Issue #13: supported converter entry points, with real Office packages."""
import csv
import importlib
from io import StringIO
import json
from pathlib import Path
import shutil
from zipfile import ZipFile

from bs4 import BeautifulSoup
from lxml import etree
from markdown_it import MarkdownIt
from PIL import Image
import pytest

from markdown_images import iter_images
import office_pipeline

ROOT = Path(__file__).resolve().parents[1]
MATERIAL = ROOT / 'tests' / 'fixtures' / 'office'
EXPECTED = json.loads((MATERIAL / 'expected-images.json').read_text())


@pytest.fixture(params=['docx', 'pptx', 'xlsx'])
def converter(request):
    return importlib.import_module(f'{request.param}_to_md')


def source(converter):
    extension = converter.__name__.split('_', 1)[0]
    return MATERIAL / f'embedded-images.{extension}'


def make_image_free(original, output):
    extension = original.suffix[1:]
    prefixes = {'docx': 'word/document.xml', 'pptx': 'ppt/slides/slide', 'xlsx': 'xl/drawings/drawing'}
    with ZipFile(original) as src, ZipFile(output, 'w') as dst:
        for entry in src.infolist():
            data = src.read(entry.filename)
            if entry.filename.endswith('.xml') and entry.filename.startswith(prefixes[extension]):
                root = etree.fromstring(data)
                tag = 'drawing' if extension == 'docx' else 'pic'
                for node in root.xpath(f'//*[local-name()="{tag}"]'):
                    node.getparent().remove(node)
                data = etree.tostring(root)
            dst.writestr(entry, data)
    return output


@pytest.fixture
def vision(monkeypatch):
    """Stub provider responses, leaving extraction/injection/orchestration real."""
    monkeypatch.delenv('SCALEWAY_API_KEY', raising=False)
    monkeypatch.delenv('PIXTRAL_SYSTEM_PROMPT', raising=False)
    records = {'configs': [], 'calls': [], 'failure': None}
    hashes = {asset['sha256']: key for key, asset in EXPECTED['assets'].items()}

    class Processor:
        def __init__(self, **options):
            self.index = len(records['configs'])
            records['configs'].append(options)

        def get_image_description(self, path, prompt, *, clean, mime_type):
            path = Path(path)
            assert path.is_file()
            with Image.open(path) as image:
                image.load()
            key = hashes[path.stem.removeprefix('image-')]
            records['calls'].append({'path': path, 'prompt': prompt, 'clean': clean,
                                     'mime_type': mime_type, 'asset': key})
            if key == 'B' and (records['failure'] == 'all' or
                               records['failure'] == 'first' and self.index == 0):
                raise TimeoutError('stub description timeout')
            return f'Raster {key}'

    monkeypatch.setattr('image_to_text.PixtralImageProcessor', Processor)
    return records


@pytest.fixture
def temporary(tmp_path, monkeypatch):
    """Select a test-owned temp parent without replacing the shared pipeline."""
    parent = tmp_path / 'temporary'
    parent.mkdir()
    describe = office_pipeline.describe_office

    def in_test_directory(*args, **kwargs):
        kwargs.setdefault('temp_parent', parent)
        return describe(*args, **kwargs)

    monkeypatch.setattr(office_pipeline, 'describe_office', in_test_directory)
    return parent


def invoke(converter, monkeypatch, arguments):
    monkeypatch.setattr('sys.argv', [converter.__name__ + '.py', *map(str, arguments)])
    with pytest.raises(SystemExit) as exited:
        converter.main()
    return exited.value.code


def check_success(output, report, converter):
    outcome = json.loads(report.read_text())
    assert outcome['status'] == 'success' and outcome['errors'] == []
    assert outcome['described_assets'] == 3
    expected = EXPECTED['documents'][source(converter).name]['occurrences']
    assert outcome['described_occurrences'] == len(expected)
    final = output.read_text()
    assert outcome['markdown'] == final
    assert not list(iter_images(final))
    for key in EXPECTED['assets']:
        assert final.count(f'Raster {key}') == sum(o['asset'] == key for o in expected)
    return outcome


def test_cli_describes_fixture_forwards_options_and_progress(
        converter, tmp_path, monkeypatch, capsys, vision, temporary):
    output = tmp_path / 'described.md'
    report = tmp_path / 'reports' / 'outcome.json'
    prompt_file = tmp_path / 'system.txt'
    prompt_file.write_text('  System prompt from file\n')
    assert invoke(converter, monkeypatch, [source(converter), '--output', output,
        '--describe-images', '--report', report, '--api-key', 'stub-key',
        '--api-url', 'https://vision.example/v1', '--model', 'test-model',
        '--system-prompt', 'overridden', '--system-prompt-file', prompt_file,
        '--prompt', 'Custom request', '--prompt-mode', 'transcribe',
        '--request-timeout', '2.5', '--no-clean', '--quiet']) == 0
    check_success(output, report, converter)
    assert not Path(str(output) + '.result.json').exists()
    assert vision['configs'] == [{'api_key': 'stub-key', 'api_url': 'https://vision.example/v1',
        'model': 'test-model', 'system_prompt': 'System prompt from file', 'request_timeout': 2.5}]
    assert len(vision['calls']) == 3
    assert all(call['prompt'] == 'Custom request' and call['clean'] is False
               and call['mime_type'] == 'image/png' for call in vision['calls'])
    events = [json.loads(line.removeprefix('ZAQ_PROGRESS '))
              for line in capsys.readouterr().out.splitlines() if line.startswith('ZAQ_PROGRESS ')]
    assert [e['status'] for e in events] == ['started', 'processing', 'processing', 'processing', 'completed']
    assert all(e['stage'] == 'image_to_text' and e['total'] == 3 for e in events)
    assert not list(temporary.iterdir())
    assert not any(call['path'].exists() for call in vision['calls'])


def test_python_entrypoint_preserves_positional_arguments_and_boolean(
        converter, tmp_path, vision, temporary):
    from image_to_text import TRANSCRIBE_PROMPT
    output = tmp_path / 'final.md'
    assert converter.convert_file(source(converter), output, True, None,
        describe_images=True, api_key='stub-key', prompt_mode='transcribe') is True
    check_success(output, Path(str(output) + '.result.json'), converter)
    assert all(call['prompt'] == TRANSCRIBE_PROMPT and call['clean'] is True for call in vision['calls'])
    assert not list(temporary.iterdir())


def test_image_free_cli_requires_no_vision_credentials(
        converter, tmp_path, monkeypatch, vision, temporary):
    original = source(converter)
    image_free = make_image_free(original, tmp_path / f'free{original.suffix}')
    assert invoke(converter, monkeypatch, [image_free, '--describe-images', '--quiet']) == 0
    output = image_free.with_suffix('.md')
    outcome = json.loads(Path(str(output) + '.result.json').read_text())
    assert outcome['status'] == 'success' and outcome['errors'] == []
    assert outcome['described_assets'] == outcome['described_occurrences'] == 0
    assert output.read_text() == outcome['markdown']
    assert vision['calls'] == vision['configs'] == []
    assert not list(temporary.iterdir())


@pytest.mark.parametrize('failure', ['missing_configuration', 'timeout', 'corrupt'])
def test_cli_failure_reports_nonzero_and_preserves_previous_output(
        converter, tmp_path, monkeypatch, vision, temporary, failure):
    original = source(converter)
    output = tmp_path / 'final.md'
    output.write_text('previous successful Markdown')
    arguments = [original, '--output', output, '--describe-images', '--quiet']
    if failure == 'timeout':
        vision['failure'] = 'all'
        arguments += ['--api-key', 'stub-key']
    elif failure == 'corrupt':
        broken = tmp_path / ('broken' + original.suffix)
        broken.write_bytes(b'not an OOXML document')
        arguments[0] = broken
    assert invoke(converter, monkeypatch, arguments) == 1
    outcome = json.loads(Path(str(output) + '.result.json').read_text())
    assert outcome['status'] == ('partial' if failure == 'timeout' else 'failed')
    assert any(e['code'] == ('extraction_error' if failure == 'corrupt' else failure) for e in outcome['errors'])
    assert outcome['markdown'] is None
    assert output.read_text() == 'previous successful Markdown'
    assert not list(temporary.iterdir())
    assert not any(call['path'].exists() for call in vision['calls'])


@pytest.mark.parametrize('partial', [False, True])
def test_folder_api_preserves_summary_relative_paths_reports_and_cleanup(
        converter, tmp_path, vision, temporary, partial):
    original = source(converter)
    inputs = tmp_path / 'input'
    (inputs / 'nested').mkdir(parents=True)
    shutil.copyfile(original, inputs / ('same' + original.suffix))
    shutil.copyfile(original, inputs / 'nested' / ('same' + original.suffix))
    vision['failure'] = 'first' if partial else None
    outputs, reports = tmp_path / 'outputs', tmp_path / 'reports'
    result = converter.process_folder(inputs, outputs, True, None,
        describe_images=True, report_folder=reports, api_key='stub-key')
    assert result == {'total': 2, 'success': 1 if partial else 2, 'failed': 1 if partial else 0}
    for relative in (Path('same.md'), Path('nested/same.md')):
        output, report = outputs / relative, reports / (str(relative) + '.result.json')
        if partial and relative == Path('nested/same.md'):
            assert not output.exists()
            assert json.loads(report.read_text())['status'] == 'partial'
        else:
            check_success(output, report, converter)
    assert len(list(reports.rglob('*.result.json'))) == 2
    roots = {call['path'].parents[1] for call in vision['calls']}
    assert len(roots) == 2
    assert not list(temporary.iterdir())


def test_folder_cli_mixed_results_have_separate_default_reports(
        converter, tmp_path, monkeypatch, vision, temporary):
    original = source(converter)
    inputs = tmp_path / 'input'
    inputs.mkdir()
    make_image_free(original, inputs / ('free' + original.suffix))
    shutil.copyfile(original, inputs / ('images' + original.suffix))
    outputs = tmp_path / 'outputs'
    assert invoke(converter, monkeypatch, ['--input-folder', inputs,
        '--output-folder', outputs, '--describe-images']) == 1
    assert json.loads((outputs / 'free.md.result.json').read_text())['status'] == 'success'
    assert json.loads((outputs / 'images.md.result.json').read_text())['status'] == 'failed'
    assert (outputs / 'free.md').exists() and not (outputs / 'images.md').exists()
    assert vision['configs'] == []
    assert not list(temporary.iterdir())


@pytest.mark.parametrize('arguments', [
    ['--describe-images', '--images-dir', 'assets'],
    ['--report', 'outcome.json'], ['--api-key', 'unused'],
    ['--describe-images', '--report-folder', 'reports'],
])
def test_cli_rejects_ambiguous_or_ignored_flags(converter, tmp_path, monkeypatch, arguments):
    assert invoke(converter, monkeypatch, [source(converter), '--output', tmp_path / 'out.md', *arguments]) == 2
    assert not list(tmp_path.iterdir())


def test_python_ambiguous_modes_return_false_without_touching_caller_assets(
        converter, tmp_path, vision):
    directory = tmp_path / 'caller-assets'
    directory.mkdir()
    (directory / 'keep.txt').write_text('caller data')
    output = tmp_path / 'out.md'
    assert converter.convert_file(source(converter), output, True, directory,
        describe_images=True, api_key='stub-key') is False
    report = json.loads(Path(str(output) + '.result.json').read_text())
    assert report['errors'][0]['code'] == 'invalid_options'
    assert (directory / 'keep.txt').read_text() == 'caller data'
    assert not output.exists() and vision['configs'] == []


def test_missing_system_prompt_file_has_structured_report(converter, tmp_path, vision):
    output = tmp_path / 'out.md'
    assert converter.convert_file(source(converter), output, describe_images=True,
        system_prompt_file=tmp_path / 'missing.txt', api_key='stub-key') is False
    outcome = json.loads(Path(str(output) + '.result.json').read_text())
    assert outcome['errors'][0]['code'] == 'missing_configuration'
    assert not output.exists() and vision['configs'] == []


def test_empty_prompt_file_overrides_inline_and_environment(converter, tmp_path, monkeypatch, vision, temporary):
    monkeypatch.setenv('PIXTRAL_SYSTEM_PROMPT', 'environment prompt')
    prompt_file = tmp_path / 'empty.txt'
    prompt_file.write_text(' \n')
    assert converter.convert_file(source(converter), tmp_path / 'out.md',
        describe_images=True, api_key='stub-key', system_prompt='inline prompt',
        system_prompt_file=prompt_file) is True
    assert vision['configs'][0]['system_prompt'] == ''
    assert not list(temporary.iterdir())


def test_folder_stdin_prompt_is_read_once_for_all_documents(tmp_path, monkeypatch, vision, temporary):
    import pptx_to_md
    inputs = tmp_path / 'input'
    inputs.mkdir()
    for name in ('one.pptx', 'two.pptx'):
        shutil.copyfile(source(pptx_to_md), inputs / name)
    monkeypatch.setattr('sys.stdin', StringIO('  Shared system prompt\n'))
    assert invoke(pptx_to_md, monkeypatch, ['--input-folder', inputs,
        '--output-folder', tmp_path / 'out', '--describe-images', '--api-key', 'stub-key',
        '--system-prompt-file', '-']) == 0
    assert [config['system_prompt'] for config in vision['configs']] == ['Shared system prompt'] * 2
    assert not list(temporary.iterdir())


def test_folder_reports_do_not_collide_for_spreadsheet_stems(tmp_path, vision, temporary):
    import xlsx_to_md
    inputs = tmp_path / 'input'
    inputs.mkdir()
    shutil.copyfile(source(xlsx_to_md), inputs / 'same.xlsx')
    literal = '![example](diagram.png)'
    (inputs / 'same.csv').write_text(f'Item,Count\n{literal},2\n')
    output = tmp_path / 'out'
    assert xlsx_to_md.process_folder(inputs, output, describe_images=True,
        api_key='stub-key') == {'total': 2, 'success': 2, 'failed': 0}
    assert (output / 'same.csv.md').exists() and (output / 'same.xlsx.md').exists()
    html = MarkdownIt().enable('table').render((output / 'same.csv.md').read_text())
    cell = BeautifulSoup(html, 'html.parser').select_one('td')
    assert cell.get_text() == literal and cell.find('img') is None
    reports = sorted(output.glob('*.result.json'))
    assert len(reports) == 2 and all(json.loads(path.read_text())['status'] == 'success' for path in reports)
    assert not list(temporary.iterdir())


@pytest.mark.parametrize(('extension', 'pictures'), [('csv', 0), ('xlsx', 0), ('xlsx', 1)])
@pytest.mark.parametrize('describe', [False, True])
def test_spreadsheet_image_example_renders_as_cell_text(
        tmp_path, vision, extension, pictures, describe):
    import xlsx_to_md

    source_path = tmp_path / f'example.{extension}'
    rows = [
        ['Documentation', 'Count ![legend](legend.png)'],
        ['![example](diagram.png)', '1'],
        ['![two | panels](<diagram 2.png>)', '2'],
        ['<img src="diagram.png" alt="example">', '3'],
    ]
    if extension == 'csv':
        with source_path.open('w', encoding='utf-8', newline='') as stream:
            csv.writer(stream).writerows(rows)
    else:
        from openpyxl import Workbook
        from openpyxl.drawing.image import Image as SpreadsheetImage

        workbook = Workbook()
        for row in rows:
            workbook.active.append(row)
        if pictures:
            workbook.active.add_image(SpreadsheetImage(MATERIAL / EXPECTED['assets']['A']['path']), 'A5')
        workbook.save(source_path)

    output = tmp_path / 'final.md'
    report = tmp_path / 'result.json'
    options = dict(describe_images=True, report=report, api_key='stub-key') if describe else {
        'images_dir': tmp_path / 'assets',
    }
    assert xlsx_to_md.convert_file(source_path, output, **options)
    markdown = output.read_text()
    html = MarkdownIt().enable('table').render(markdown)
    document = BeautifulSoup(html, 'html.parser')
    assert [[cell.get_text() for cell in row.select('th, td')]
            for row in document.select('tr')] == rows
    assert not document.select('table img, table a')
    assert len(document.select('img')) == (0 if describe else pictures)
    if describe:
        assert json.loads(report.read_text())['described_occurrences'] == pictures
        assert len(vision['calls']) == pictures
        assert ('Raster A' in document.get_text()) == bool(pictures)


@pytest.mark.parametrize('fail_target', ['report', 'markdown'])
def test_publication_failure_never_claims_success(tmp_path, monkeypatch, vision, temporary, fail_target):
    import pptx_to_md
    output = tmp_path / 'final.md'
    output.write_text('previous output')
    report = Path(str(output) + '.result.json')
    replace = office_pipeline.os.replace

    def failing_replace(staged, path):
        if Path(path) == (report if fail_target == 'report' else output):
            raise OSError('simulated publication failure')
        return replace(staged, path)

    monkeypatch.setattr(office_pipeline.os, 'replace', failing_replace)
    assert pptx_to_md.convert_file(source(pptx_to_md), output,
        describe_images=True, api_key='stub-key') is False
    assert output.read_text() == 'previous output'
    if fail_target == 'markdown':
        outcome = json.loads(report.read_text())
        assert outcome['status'] == 'failed' and outcome['errors'][-1]['code'] == 'output_error'
    assert not list(temporary.iterdir())


@pytest.mark.parametrize('describe', [False, True])
@pytest.mark.parametrize('alias', ['exact', 'relative', 'symlink', 'hardlink'])
def test_converter_rejects_source_output_alias_before_side_effects(
        converter, tmp_path, monkeypatch, vision, describe, alias):
    original = source(converter)
    local = tmp_path / original.name
    shutil.copyfile(original, local)
    before = local.read_bytes()
    output = local
    if alias == 'relative':
        monkeypatch.chdir(tmp_path)
        output = Path('.') / local.name
    elif alias == 'symlink':
        output = tmp_path / 'alias.md'
        output.symlink_to(local)
    elif alias == 'hardlink':
        output = tmp_path / 'alias.md'
        output.hardlink_to(local)
    assets = tmp_path / 'assets'
    assert converter.convert_file(local, output, True,
        None if describe else assets, describe_images=describe,
        **({'api_key': 'stub-key'} if describe else {})) is False
    assert local.read_bytes() == before
    assert not assets.exists()
    assert not Path(str(output) + '.images.json').exists()
    assert not Path(str(output) + '.result.json').exists()
    assert vision['calls'] == vision['configs'] == []


@pytest.mark.parametrize('sidecar', ['manifest_source', 'manifest_output', 'report_source', 'report_output'])
def test_sidecar_alias_rejection_cannot_write_failure_report(
        converter, tmp_path, vision, sidecar):
    original = source(converter)
    local = tmp_path / original.name
    shutil.copyfile(original, local)
    before = local.read_bytes()
    output = tmp_path / 'out.md'
    output.write_text('keep Markdown')
    describe = sidecar.startswith('report')
    side = Path(str(output) + ('.result.json' if describe else '.images.json'))
    side.symlink_to(local if sidecar.endswith('source') else output)
    assert converter.convert_file(local, output, True,
        None if describe else tmp_path / 'assets', describe_images=describe) is False
    assert local.read_bytes() == before and output.read_text() == 'keep Markdown'
    assert side.is_symlink() and not (tmp_path / 'assets').exists()
    assert vision['configs'] == []


def test_direct_office_helpers_protect_source_and_sidecars(tmp_path):
    from office_images import extract_office
    original = MATERIAL / 'embedded-images.docx'
    local = tmp_path / original.name
    shutil.copyfile(original, local)
    before = local.read_bytes()
    assets = tmp_path / 'assets'
    assert extract_office(local, local, assets)['status'] == 'failed'
    assert office_pipeline.describe_office(local, local, temp_parent=tmp_path)['status'] == 'failed'
    output = tmp_path / 'out.md'
    Path(str(output) + '.images.json').symlink_to(local)
    assert extract_office(local, output, assets)['errors'][0]['code'] == 'invalid_paths'
    assert local.read_bytes() == before and not assets.exists() and not output.exists()


def test_folder_api_copies_options_and_consumes_stdin_once(
        converter, tmp_path, monkeypatch, vision):
    class Once(StringIO):
        reads = 0
        def read(self, *args):
            self.reads += 1
            assert self.reads == 1
            return super().read(*args)
    stdin = Once('  Shared folder prompt\n')
    monkeypatch.setattr('sys.stdin', stdin)
    inputs = tmp_path / 'input'
    inputs.mkdir()
    original = source(converter)
    for name in ('one', 'two'):
        shutil.copyfile(original, inputs / (name + original.suffix))
    options = {'system_prompt_file': '-', 'api_key': 'stub-key'}
    assert converter.process_folder(inputs, tmp_path / 'out', True,
        describe_images=True, **options) == {'total': 2, 'success': 2, 'failed': 0}
    assert stdin.reads == 1
    assert options == {'system_prompt_file': '-', 'api_key': 'stub-key'}
    assert [c['system_prompt'] for c in vision['configs']] == ['Shared folder prompt'] * 2


def test_handled_path_failure_never_falls_through_to_legacy(
        converter, tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('Standard conversion must not run after a handled failure')
    original = source(converter)
    if original.suffix == '.xlsx':
        monkeypatch.setattr(converter, '_write_markdown', forbidden)
    else:
        monkeypatch.setattr(converter._converter, 'convert', forbidden)
    local = tmp_path / original.name
    shutil.copyfile(original, local)
    before = local.read_bytes()
    assert converter.convert_file(local, local, images_dir=tmp_path / 'images') is False
    assert local.read_bytes() == before


@pytest.mark.parametrize('options', [
    {'report': Path('one.json')}, {'api_key': 'unused'},
    {'report_folder': Path('reports')},
    {'describe_images': True, 'images_dir': Path('assets')},
])
def test_folder_api_rejects_invalid_options(converter, tmp_path, options):
    with pytest.raises(ValueError):
        converter.process_folder(tmp_path, tmp_path / 'out', **options)
    assert not (tmp_path / 'out').exists()


@pytest.mark.parametrize('describe', [False, True])
@pytest.mark.parametrize('custom_reports', [False, True])
def test_spreadsheet_batch_allocation_handles_nested_and_fallback_collisions(
        tmp_path, vision, describe, custom_reports):
    import xlsx_to_md
    inputs = tmp_path / 'input'
    (inputs / 'nested').mkdir(parents=True)
    # same.csv.csv reserves same.csv.md, which is also the first fallback for same.csv.
    for relative in ('same.csv', 'same.csv.csv', 'nested/plain.csv', 'nested/same.csv'):
        (inputs / relative).write_text('Item,Count\nKeep,2\n')
    shutil.copyfile(source(xlsx_to_md), inputs / 'same.xlsx')
    shutil.copyfile(source(xlsx_to_md), inputs / 'nested/same.xlsx')
    outputs, reports, assets = tmp_path / 'out', tmp_path / 'reports', tmp_path / 'assets'
    options = ({'describe_images': True, 'api_key': 'stub-key',
                'report_folder': reports if custom_reports else None}
               if describe else {'images_dir': assets})
    files = sorted(inputs.rglob('*.*'))
    allocated = office_pipeline._folder_office_paths(files, inputs, outputs,
        reports if custom_reports else None, describe_images=describe)
    assert allocated == office_pipeline._folder_office_paths(list(reversed(files)), inputs,
        outputs, reports if custom_reports else None, describe_images=describe)
    assert xlsx_to_md.process_folder(inputs, outputs, True, **options) == {
        'total': 6, 'success': 6, 'failed': 0}
    assert {p.relative_to(outputs).as_posix() for p in outputs.rglob('*.md')} == {
        'same.csv.2.md', 'same.xlsx.md', 'same.csv.md',
        'nested/plain.md', 'nested/same.csv.md', 'nested/same.xlsx.md'}
    for input_path, (output, sidecar) in allocated.items():
        outcome = json.loads(sidecar.read_text())
        assert outcome['status'] == 'success'
        if describe:
            assert outcome['markdown'] == output.read_text()
        else:
            assert outcome['source_format'] == input_path.suffix[1:]
            assert bool(outcome['occurrences']) == (input_path.suffix == '.xlsx')
    assert len({p for pair in allocated.values() for p in pair}) == 12


@pytest.mark.parametrize(('mode', 'directory'), [
    ('describe', 'x.md'),
    ('describe', 'x.md.result.json'),
    ('extract', 'x.md.images.json'),
])
def test_batch_rejects_file_directory_conflict_before_writing(tmp_path, mode, directory):
    import xlsx_to_md

    inputs, outputs = tmp_path / 'in', tmp_path / 'out'
    nested = inputs / directory / 'hello.csv'
    nested.parent.mkdir(parents=True)
    nested.write_text('Item,Count\nNested,1\n')
    first = inputs / 'x.csv'
    first.write_text('Item,Count\nFirst,1\n')
    assets = tmp_path / 'assets'
    options = {'describe_images': True} if mode == 'describe' else {'images_dir': assets}

    with pytest.raises(ValueError) as error:
        xlsx_to_md.process_folder(inputs, outputs, **options)
    for path in (first, nested, outputs / directory):
        assert str(path) in str(error.value)
    assert not outputs.exists()
    assert not assets.exists()

    # The dotted directory alone is a valid batch.
    first.unlink()
    assert xlsx_to_md.process_folder(inputs, outputs, **options) == {
        'total': 1, 'success': 1, 'failed': 0}
    assert 'Nested' in (outputs / directory / 'hello.md').read_text()


@pytest.mark.parametrize('alias', ['output', 'sidecar', 'sibling_source'])
def test_batch_preflight_rejects_resolved_aliases_before_any_writes(tmp_path, alias):
    import xlsx_to_md
    inputs, outputs = tmp_path / 'in', tmp_path / 'out'
    inputs.mkdir()
    outputs.mkdir()
    for name in ('one.csv', 'two.csv'):
        (inputs / name).write_text('a,b\n1,2\n')
    protected = inputs / 'two.csv' if alias == 'sibling_source' else outputs / 'one.md'
    if alias != 'sibling_source':
        protected.write_text('keep')
    link = outputs / ('two.md.images.json' if alias == 'sidecar' else 'two.md')
    link.symlink_to(protected)
    before = {p: p.read_bytes() for p in inputs.iterdir()}
    with pytest.raises(ValueError, match='artifact paths'):
        xlsx_to_md.process_folder(inputs, outputs, images_dir=tmp_path / 'assets')
    assert not (tmp_path / 'assets').exists()
    assert all(p.read_bytes() == data for p, data in before.items())
    if alias != 'sibling_source':
        assert protected.read_text() == 'keep'
    assert not (outputs / 'one.md.images.json').exists()


class PublicationInterrupted(BaseException):
    """Process interruption outside ordinary Exception repair."""


def prior_publication(output, report):
    output.parent.mkdir(parents=True, exist_ok=True)
    report.parent.mkdir(parents=True, exist_ok=True)
    output.write_text('previous matching Markdown')
    outcome = office_pipeline._failed_outcome('unused', 'unused')
    outcome.update(status='success', errors=[], markdown=output.read_text())
    report.write_text(json.dumps(outcome))


@pytest.mark.parametrize('prior', [False, True])
@pytest.mark.parametrize('transition', ['invalidate', 'markdown', 'success'])
def test_interrupted_publication_inspects_durable_pair_and_recovers(
        tmp_path, monkeypatch, prior, transition):
    local = tmp_path / 'source.csv'
    local.write_text('Item,Count\nKeep,2\n')
    output, report = tmp_path / 'out.md', tmp_path / 'reports/result.json'
    if prior:
        prior_publication(output, report)
    replace = office_pipeline.os.replace
    report_installs = 0
    def interrupt_after_replace(staged, destination):
        nonlocal report_installs
        replace(staged, destination)
        if Path(destination) == report:
            report_installs += 1
        if (transition == 'invalidate' and Path(destination) == report and report_installs == 1 or
            transition == 'markdown' and Path(destination) == output or
            transition == 'success' and Path(destination) == report and report_installs == 2):
            raise PublicationInterrupted()
    with monkeypatch.context() as patch:
        patch.setattr(office_pipeline.os, 'replace', interrupt_after_replace)
        with pytest.raises(PublicationInterrupted):
            office_pipeline._describe_and_publish(local, output, report=report)
    durable = json.loads(report.read_text())
    if transition == 'success':
        assert durable['status'] == 'success'
        assert durable['markdown'] == output.read_text()
    else:
        assert durable['status'] == 'failed' and durable['markdown'] is None
        assert durable['errors'][0]['code'] == 'publication_incomplete'
    if transition == 'invalidate':
        assert output.read_text() == 'previous matching Markdown' if prior else not output.exists()
    else:
        assert 'Keep' in output.read_text()
    assert not list(tmp_path.rglob('.office-*'))
    assert office_pipeline._describe_and_publish(local, output, report=report)['status'] == 'success'
    assert json.loads(report.read_text())['markdown'] == output.read_text()


@pytest.mark.parametrize('phase', ['stage_markdown', 'stage_report', 'invalidate', 'markdown', 'success'])
def test_publication_failure_boundaries_preserve_or_invalidate_old_pair(
        tmp_path, monkeypatch, phase):
    local = tmp_path / 'source.csv'
    local.write_text('a,b\n1,2\n')
    output, report = tmp_path / 'out.md', tmp_path / 'reports/result.json'
    prior_publication(output, report)
    old_output, old_report = output.read_bytes(), report.read_bytes()
    replace, stage = office_pipeline.os.replace, office_pipeline.stage_write
    reports = 0
    def fail_stage(destination, data):
        if Path(destination) == (output if phase == 'stage_markdown' else report):
            raise OSError('stage failure')
        return stage(destination, data)
    def fail_replace(staged, destination):
        nonlocal reports
        if Path(destination) == report:
            reports += 1
            if phase == 'invalidate' or phase == 'success' and reports >= 2:
                raise OSError('report replacement failure')
        if phase == 'markdown' and Path(destination) == output:
            raise OSError('Markdown replacement failure')
        return replace(staged, destination)
    with monkeypatch.context() as patch:
        if phase.startswith('stage_'):
            patch.setattr(office_pipeline, 'stage_write', fail_stage)
        else:
            patch.setattr(office_pipeline.os, 'replace', fail_replace)
        outcome = office_pipeline._describe_and_publish(local, output, report=report)
    assert outcome['status'] == 'failed' and outcome['markdown'] is None
    if phase in {'stage_markdown', 'stage_report', 'invalidate'}:
        assert output.read_bytes() == old_output and report.read_bytes() == old_report
    else:
        assert json.loads(report.read_text())['status'] == 'failed'
        if phase == 'markdown':
            assert output.read_bytes() == old_output
        else:
            assert output.read_bytes() != old_output
            assert json.loads(report.read_text())['errors'][0]['code'] == 'publication_incomplete'
    assert not list(tmp_path.rglob('.office-*'))
    assert office_pipeline._describe_and_publish(local, output, report=report)['status'] == 'success'
    assert json.loads(report.read_text())['markdown'] == output.read_text()


def test_hard_process_exit_after_markdown_leaves_incomplete_report_and_recovers(tmp_path):
    import subprocess
    import sys
    local = tmp_path / 'source.csv'
    local.write_text('a,b\n1,2\n')
    output, report = tmp_path / 'out.md', tmp_path / 'reports/result.json'
    prior_publication(output, report)
    code = '''
import os, sys
from pathlib import Path
import office_pipeline
source, output, report = map(Path, sys.argv[1:])
replace = os.replace
def terminate(staged, destination):
    replace(staged, destination)
    if Path(destination) == output:
        os._exit(91)
os.replace = terminate
office_pipeline._describe_and_publish(source, output, report=report)
'''
    result = subprocess.run([sys.executable, '-c', code, str(local), str(output), str(report)],
                            cwd=ROOT, capture_output=True, timeout=30)
    assert result.returncode == 91, result.stderr.decode()
    assert output.read_text() != 'previous matching Markdown'
    assert json.loads(report.read_text())['errors'][0]['code'] == 'publication_incomplete'
    leftovers = list(tmp_path.rglob('.office-*'))
    assert leftovers  # Abrupt exit bypasses finally; recovery ignores these private files.
    assert office_pipeline._describe_and_publish(local, output, report=report)['status'] == 'success'
    assert json.loads(report.read_text())['markdown'] == output.read_text()
    assert all(path.exists() for path in leftovers)


@pytest.mark.parametrize('collision', ['report_source', 'report_output', 'output_source'])
@pytest.mark.parametrize('alias', ['exact', 'relative', 'symlink', 'hardlink'])
@pytest.mark.parametrize('failure', ['configuration', 'conversion', 'prompt_file'])
def test_standalone_cli_rejects_aliases_before_prompt_reads_or_failure_reports(
        tmp_path, monkeypatch, vision, collision, alias, failure, capsys):
    local = tmp_path / 'source.docx'
    if failure == 'conversion':
        local.write_bytes(b'broken Office package')
    else:
        shutil.copyfile(MATERIAL / 'embedded-images.docx', local)
    before = local.read_bytes()
    output = tmp_path / 'out.md'
    output.write_text('previous Markdown')
    report = tmp_path / 'report.json'
    protected = output if collision == 'report_output' else local
    destination = protected
    if alias == 'relative':
        monkeypatch.chdir(tmp_path)
        destination = Path(protected.name)
    elif alias in {'symlink', 'hardlink'}:
        destination = tmp_path / 'alias'
        if alias == 'symlink':
            destination.symlink_to(protected)
        else:
            destination.hardlink_to(protected)
    if collision.startswith('report_'):
        report = destination
    else:
        output = destination
    class Unreadable:
        def read(self, *args):
            pytest.fail('Unsafe destinations must be rejected before prompt reads')
    monkeypatch.setattr('sys.stdin', Unreadable())
    prompt_file = tmp_path / 'missing.txt' if failure == 'prompt_file' else '-'
    monkeypatch.setattr('sys.argv', ['office_pipeline.py', str(local), '--output', str(output),
        '--report', str(report), '--system-prompt-file', str(prompt_file)])
    assert office_pipeline.main() == 1
    summary = json.loads(capsys.readouterr().out)
    assert summary['status'] == 'failed' and summary['errors'][0]['code'] == 'invalid_paths'
    assert local.read_bytes() == before
    if collision != 'output_source':
        assert output.read_text() == 'previous Markdown'
    else:
        assert not report.exists()
    assert vision['calls'] == vision['configs'] == []


def test_standalone_cli_success_uses_shared_publisher_and_preserves_options(
        converter, tmp_path, monkeypatch, vision, capsys):
    output, report = tmp_path / 'out.md', tmp_path / 'reports/result.json'
    prompt_file = tmp_path / 'system.txt'
    prompt_file.write_text(' Standalone system prompt\n')
    publish = office_pipeline._publish_description
    destinations = []
    def observed_publish(out, sidecar, outcome):
        destinations.append((out, sidecar))
        return publish(out, sidecar, outcome)
    monkeypatch.setattr(office_pipeline, '_publish_description', observed_publish)
    monkeypatch.setattr('sys.argv', ['office_pipeline.py', str(source(converter)),
        '--output', str(output), '--report', str(report), '--api-key', 'stub-key',
        '--api-url', 'https://vision.example/v1', '--model', 'test-model',
        '--system-prompt-file', str(prompt_file), '--prompt', 'Custom request',
        '--prompt-mode', 'transcribe', '--request-timeout', '2.5', '--no-clean'])
    assert office_pipeline.main() == 0
    assert json.loads(capsys.readouterr().out.splitlines()[-1]) == {'status': 'success', 'errors': []}
    check_success(output, report, converter)
    assert destinations == [(output, report)]
    assert vision['configs'][0]['system_prompt'] == 'Standalone system prompt'
    assert vision['configs'][0]['request_timeout'] == 2.5
    assert all(c['prompt'] == 'Custom request' and c['clean'] is False for c in vision['calls'])


def test_standalone_cli_subprocess_alias_rejection_preserves_bytes(tmp_path):
    import subprocess
    import sys
    local = tmp_path / 'source.docx'
    local.write_bytes(b'invalid Office input must survive')
    output = tmp_path / 'out.md'
    output.write_text('previous Markdown')
    completed = subprocess.run([sys.executable, str(ROOT / 'office_pipeline.py'), str(local),
        '--output', str(output), '--report', str(local),
        '--system-prompt-file', str(tmp_path / 'missing.txt')],
        capture_output=True, text=True, timeout=30)
    assert completed.returncode == 1
    assert json.loads(completed.stdout)['errors'][0]['code'] == 'invalid_paths'
    assert local.read_bytes() == b'invalid Office input must survive'
    assert output.read_text() == 'previous Markdown'


@pytest.mark.parametrize('describe', [False, True])
def test_case_variant_spreadsheet_stems_preserve_both_results(tmp_path, vision, describe):
    import xlsx_to_md
    inputs = tmp_path / 'in'
    inputs.mkdir()
    (inputs / 'Budget.csv').write_text('Item,Count\nCSV_ONLY,2\n')
    shutil.copyfile(source(xlsx_to_md), inputs / 'budget.xlsx')
    outputs, reports = tmp_path / 'out', tmp_path / 'reports'
    options = ({'describe_images': True, 'api_key': 'stub-key', 'report_folder': reports}
               if describe else {'images_dir': tmp_path / 'assets'})
    assert xlsx_to_md.process_folder(inputs, outputs, True, **options) == {
        'total': 2, 'success': 2, 'failed': 0}
    markdown = sorted(outputs.glob('*.md'))
    assert {p.name for p in markdown} == {'Budget.csv.md', 'budget.xlsx.md'}
    assert 'CSV_ONLY' in (outputs / 'Budget.csv.md').read_text()
    for output in markdown:
        sidecar = (reports / (output.name + '.result.json') if describe
                   else Path(str(output) + '.images.json'))
        outcome = json.loads(sidecar.read_text())
        assert outcome['status'] == 'success'
        if describe:
            assert outcome['markdown'] == output.read_text()
        else:
            assert bool(outcome['occurrences']) == (output.name == 'budget.xlsx.md')


@pytest.mark.parametrize('count', [10, 100])
def test_batch_path_preflight_resolves_each_path_once(tmp_path, monkeypatch, count):
    from office_paths import validate_artifact_paths
    sources = [tmp_path / f'{index}.csv' for index in range(count)]
    artifacts = [tmp_path / f'{index}.md' for index in range(count * 2)]
    images = tmp_path / 'assets'
    resolve, calls = Path.resolve, []
    def observed_resolve(path, *args, **kwargs):
        calls.append(path)
        return resolve(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'resolve', observed_resolve)
    validate_artifact_paths(sources, artifacts, images_dir=images)
    assert len(calls) == len(sources) + len(artifacts) + 1
    assert set(calls) == set(sources + artifacts + [images])


@pytest.mark.parametrize('describe', [False, True])
def test_unicode_equivalent_spreadsheet_names_keep_both_artifacts(tmp_path, vision, describe):
    import unicodedata
    import xlsx_to_md
    inputs = tmp_path / 'in' / 'nested'
    inputs.mkdir(parents=True)
    csv = inputs / 'caf\u00e9.csv'
    spreadsheet = inputs / 'cafe\u0301.xlsx'
    csv.write_text('Item,Count\nUNICODE_CSV_ONLY,2\n')
    shutil.copyfile(source(xlsx_to_md), spreadsheet)
    originals = {p: p.read_bytes() for p in (csv, spreadsheet)}
    output, reports = tmp_path / 'out', tmp_path / 'reports'
    options = ({'describe_images': True, 'api_key': 'stub-key', 'report_folder': reports}
               if describe else {'images_dir': tmp_path / 'assets'})
    assert xlsx_to_md.process_folder(inputs.parent, output, True, **options) == {
        'total': 2, 'success': 2, 'failed': 0}
    markdown = list(output.rglob('*.md'))
    assert len(markdown) == 2
    assert len({unicodedata.normalize('NFC', str(p)).casefold() for p in markdown}) == 2
    csv_output = next(p for p in markdown if 'UNICODE_CSV_ONLY' in p.read_text())
    for path in markdown:
        sidecar = (reports / (str(path.relative_to(output)) + '.result.json') if describe
                   else Path(str(path) + '.images.json'))
        outcome = json.loads(sidecar.read_text())
        assert outcome['status'] == 'success'
        if describe:
            assert outcome['markdown'] == path.read_text()
            assert outcome['described_occurrences'] == (0 if path == csv_output else
                len(EXPECTED['documents']['embedded-images.xlsx']['occurrences']))
        else:
            assert outcome['source_format'] == ('csv' if path == csv_output else 'xlsx')
            assert bool(outcome['occurrences']) == (path != csv_output)
    assert len(list((reports if describe else output).rglob('*.json'))) == 2
    assert all(p.read_bytes() == data for p, data in originals.items())


def test_unicode_allocator_normalizes_directories_reservations_and_fallbacks(tmp_path):
    import unicodedata
    inputs, outputs = tmp_path / 'in', tmp_path / 'out'
    files = [inputs / 'caf\u00e9' / 'r\u00e9sum\u00e9.csv',
             inputs / 'cafe\u0301' / 're\u0301sume\u0301.xlsx',
             inputs / 'CAFE\u0301' / 'RE\u0301SUME\u0301.CSV.csv',
             inputs / 'ordinary' / 'unchanged.csv']
    paths = office_pipeline._folder_office_paths(files, inputs, outputs)
    assert paths == office_pipeline._folder_office_paths(list(reversed(files)), inputs, outputs)
    keys = [unicodedata.normalize('NFC', str(p)).casefold() for pair in paths.values() for p in pair]
    assert len(keys) == len(set(keys))
    assert paths[files[0]][0].name.endswith('.csv.2.md')
    assert paths[files[-1]][0] == outputs / 'ordinary/unchanged.md'


def test_unicode_artifact_regression_runs_on_normalization_insensitive_storage(tmp_path, vision):
    import xlsx_to_md
    probe = tmp_path / 'caf\u00e9'
    probe.write_text('probe')
    if not (tmp_path / 'cafe\u0301').exists():
        pytest.skip('Filesystem distinguishes NFC/NFD paths; portable allocator tests still run')
    test_unicode_equivalent_spreadsheet_names_keep_both_artifacts(tmp_path / 'real', vision, False)


def make_docx_notes(path, kind, alts, *, body_alts=(), references=1, custom_part=False, corrupt=False):
    """Real referenced note parts, relationships and content types, without Word."""
    from copy import deepcopy
    relationship_ns = 'http://schemas.openxmlformats.org/package/2006/relationships'
    office_ns = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    word_ns = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    qn = lambda local: '{' + word_ns + '}' + local
    with ZipFile(MATERIAL / 'embedded-images.docx') as package:
        document = etree.fromstring(package.read('word/document.xml'))
    template = deepcopy(document.find('.//' + qn('drawing')))
    body = document.find(qn('body'))
    for child in list(body):
        body.remove(child)
    paragraph = etree.SubElement(body, qn('p'))
    etree.SubElement(etree.SubElement(paragraph, qn('r')), qn('t')).text = (
        'Note test; literal data:image/ and ;base64, prose stays.')
    def picture_run(parent, alt):
        drawing = deepcopy(template)
        drawing.find('.//{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}docPr').set('descr', alt)
        etree.SubElement(etree.SubElement(parent, qn('p')), qn('r')).append(drawing)
    for alt in body_alts:
        picture_run(body, alt)
    notes = etree.Element(qn(kind + 's'), nsmap={'w': word_ns})
    note = etree.SubElement(notes, qn(kind), {qn('id'): '1'})
    for alt in alts:
        picture_run(note, alt)
    for _ in range(references):
        run = etree.SubElement(etree.SubElement(body, qn('p')), qn('r'))
        etree.SubElement(run, qn(kind + 'Reference'), {qn('id'): '1'})
    part = f'word/{kind}s' + ('-custom' if custom_part else '') + '.xml'
    with ZipFile(MATERIAL / 'embedded-images.docx') as package, ZipFile(path, 'w') as result:
        relationships = etree.fromstring(package.read('word/_rels/document.xml.rels'))
        note_relationships = etree.Element('{' + relationship_ns + '}Relationships', nsmap={None: relationship_ns})
        for relation in relationships:
            if relation.get('Type') == office_ns + '/image':
                node = etree.SubElement(note_relationships, relation.tag, dict(relation.attrib))
        etree.SubElement(relationships, '{' + relationship_ns + '}Relationship',
            Id='rIdNotes', Type=office_ns + '/' + kind + 's', Target=Path(part).name)
        content_types = etree.fromstring(package.read('[Content_Types].xml'))
        etree.SubElement(content_types, '{http://schemas.openxmlformats.org/package/2006/content-types}Override',
            PartName='/' + part,
            ContentType=f'application/vnd.openxmlformats-officedocument.wordprocessingml.{kind}s+xml')
        for entry in package.infolist():
            data = package.read(entry.filename)
            if entry.filename == 'word/document.xml':
                data = etree.tostring(document)
            elif entry.filename == 'word/_rels/document.xml.rels':
                data = etree.tostring(relationships)
            elif entry.filename == '[Content_Types].xml':
                data = etree.tostring(content_types)
            elif corrupt and '/media/' in entry.filename:
                data = b'corrupt raster'
            result.writestr(entry, data)
        result.writestr(part, etree.tostring(notes))
        result.writestr(str(Path(part).parent / '_rels' / (Path(part).name + '.rels')),
                        etree.tostring(note_relationships))
    return path


@pytest.mark.parametrize('kind', ['footnote', 'endnote'])
@pytest.mark.parametrize('alt', ['ordinary label', 'unmatched [', 'trailing\\'])
def test_docx_note_pictures_are_described_and_inventoried(tmp_path, vision, temporary, kind, alt):
    import docx_to_md
    from office_images import extract_office
    local = make_docx_notes(tmp_path / 'note.docx', kind, [alt])
    before = local.read_bytes()
    extracted = tmp_path / 'extracted.md'
    manifest = extract_office(local, extracted, tmp_path / 'assets')
    assert manifest['status'] == 'success'
    assert [o['alt'] for o in manifest['occurrences']] == [alt]
    assert len(manifest['assets']) == 1
    assert 'data:image/png;base64,' not in extracted.read_text()
    output = tmp_path / 'final.md'
    assert docx_to_md.convert_file(local, output, True, describe_images=True, api_key='stub-key') is True
    report = json.loads(Path(str(output) + '.result.json').read_text())
    assert report['status'] == 'success' and report['markdown'] == output.read_text()
    assert report['described_occurrences'] == report['described_assets'] == 1
    assert output.read_text().count('Raster A') == 1
    assert 'data:image/png;base64,' not in output.read_text() and not list(iter_images(output.read_text()))
    assert len(vision['calls']) == 1
    assert local.read_bytes() == before and not list(temporary.iterdir())
    assert not any(call['path'].exists() for call in vision['calls'])


@pytest.mark.parametrize('kind', ['footnote', 'endnote'])
@pytest.mark.parametrize('custom_part', [False, True])
def test_docx_note_inventory_counts_references_and_shared_body_assets(
        tmp_path, vision, temporary, kind, custom_part):
    import docx_to_md
    from office_images import extract_office
    body, notes = ['body [', 'body\\'], ['note [', 'note\\']
    local = make_docx_notes(tmp_path / 'mixed.docx', kind, notes, body_alts=body,
                            references=2, custom_part=custom_part)
    before = local.read_bytes()
    manifest = extract_office(local, tmp_path / 'extract.md', tmp_path / 'assets')
    assert manifest['status'] == 'success', manifest['errors']
    assert [o['alt'] for o in manifest['occurrences']] == body + notes * 2
    assert len(manifest['assets']) == 1
    output = tmp_path / 'out.md'
    assert docx_to_md.convert_file(local, output, True, describe_images=True, api_key='stub-key') is True
    report = json.loads(Path(str(output) + '.result.json').read_text())
    assert report['described_occurrences'] == 6 and report['described_assets'] == 1
    assert output.read_text().count('Raster A') == 6 and report['markdown'] == output.read_text()
    assert 'data:image/png;base64,' not in output.read_text()
    assert 'literal data:image/ and ;base64, prose stays' in output.read_text()
    assert len(vision['calls']) == 1 and not list(temporary.iterdir())
    assert local.read_bytes() == before


@pytest.mark.parametrize('fault', ['lost_repeat', 'blind_parser'])
def test_docx_note_inventory_prevents_parser_or_repeated_occurrence_false_success(
        tmp_path, monkeypatch, vision, temporary, fault):
    import docx_to_md
    import office_images
    from markitdown import MarkItDown
    from types import SimpleNamespace
    local = make_docx_notes(tmp_path / 'note.docx', 'footnote', ['note ['], references=2)
    if fault == 'blind_parser':
        reader = office_images.iter_images
        monkeypatch.setattr(office_images, 'iter_images', lambda text:
            iter(()) if 'data:image/png;base64,' in text else reader(text))
    else:
        convert_stream = MarkItDown().convert_stream
        def lose_one_reference(stream, **kwargs):
            markdown = convert_stream(stream, **kwargs).text_content
            first = next(iter_images(markdown))
            return SimpleNamespace(text_content=markdown[:first.start] + markdown[first.end:])
        custom = type('Converter', (), {'convert_stream': staticmethod(lose_one_reference)})()
        monkeypatch.setattr(office_pipeline, 'extract_office', lambda src, out, images:
            office_images.extract_office(src, out, images, converter=custom))
    output = tmp_path / 'out.md'
    output.write_text('previous Markdown')
    assert docx_to_md.convert_file(local, output, True, describe_images=True, api_key='stub-key') is False
    report = json.loads(Path(str(output) + '.result.json').read_text())
    assert report['status'] != 'success' and report['markdown'] is None
    assert any(e['code'] == 'missing_image_occurrence' for e in report['errors'])
    assert output.read_text() == 'previous Markdown' and not list(temporary.iterdir())


def test_docx_note_folder_totals_and_saved_outcomes_include_failed_sibling(tmp_path, vision, temporary):
    import docx_to_md
    inputs = tmp_path / 'in'
    inputs.mkdir()
    for kind in ('footnote', 'endnote'):
        for index, alt in enumerate(('plain', 'unmatched [', 'trailing\\')):
            make_docx_notes(inputs / f'{kind}-{index}.docx', kind, [alt])
    failed = make_docx_notes(inputs / 'broken.docx', 'footnote', ['broken ['], corrupt=True)
    original = {p: p.read_bytes() for p in inputs.iterdir()}
    outputs = tmp_path / 'out'
    assert docx_to_md.process_folder(inputs, outputs, True, describe_images=True,
        api_key='stub-key') == {'total': 7, 'success': 6, 'failed': 1}
    for local in inputs.iterdir():
        output = outputs / local.with_suffix('.md').name
        report = json.loads(Path(str(output) + '.result.json').read_text())
        if local == failed:
            assert report['status'] == 'failed' and not output.exists()
        else:
            assert report['status'] == 'success' and report['markdown'] == output.read_text()
            assert report['described_occurrences'] == 1 and output.read_text().count('Raster A') == 1
            assert 'data:image/png;base64,' not in output.read_text()
    assert len(vision['calls']) == 6 and not list(temporary.iterdir())
    assert all(p.read_bytes() == data for p, data in original.items())


def make_literal_pptx(path, text, *, location='textbox', pictures=0, corrupt=False):
    from pptx import Presentation
    from pptx.util import Inches
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    shapes = slide.shapes.add_group_shape().shapes if location == 'group' else slide.shapes
    if location == 'notes':
        slide.notes_slide.notes_text_frame.text = text
    elif location == 'table':
        table = shapes.add_table(2, 1, 0, 0, Inches(6), Inches(1)).table
        table.cell(0, 0).text = 'Examples'
        table.cell(1, 0).text = text
    elif location == 'chart':
        from pptx.chart.data import CategoryChartData
        from pptx.enum.chart import XL_CHART_TYPE
        data = CategoryChartData()
        data.categories = [text]
        data.add_series('Counts', [1])
        chart = shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 0, 0, Inches(5), Inches(2), data).chart
        chart.has_title = True
        chart.chart_title.text_frame.text = text
    else:
        box = shapes.add_textbox(0, 0, Inches(8), Inches(1))
        if isinstance(text, tuple):
            paragraph = box.text_frame.paragraphs[0]
            for run in text:
                paragraph.add_run().text = run
        else:
            box.text = text
    for index in range(pictures):
        picture = shapes.add_picture(str(MATERIAL / 'assets/image-a.png'), Inches(index), Inches(3))
        picture._element._nvXxPr.cNvPr.set('descr', 'Actual picture [')
    presentation.save(path)
    if corrupt:
        # Keep the package valid while replacing its single shared picture blob.
        from io import BytesIO
        stream = BytesIO(path.read_bytes())
        with ZipFile(stream) as package, ZipFile(path, 'w') as result:
            for entry in package.infolist():
                result.writestr(entry, b'corrupt raster' if '/media/' in entry.filename else package.read(entry.filename))
    return path


@pytest.mark.parametrize('describe', [False, True])
@pytest.mark.parametrize('pictures', [0, 1])
@pytest.mark.parametrize('location', ['textbox', 'notes', 'table', 'chart', 'group'])
def test_pptx_literal_image_examples_are_text_not_pictures(
        tmp_path, vision, temporary, describe, pictures, location):
    import html
    from markdown_images import unescape
    import pptx_to_md
    literal = 'Markdown example: ![logo](logo.png)'
    local = make_literal_pptx(tmp_path / 'literal.pptx', literal, location=location, pictures=pictures)
    before = local.read_bytes()
    output = tmp_path / 'out.md'
    options = ({'describe_images': True, **({'api_key': 'stub-key'} if pictures else {})}
               if describe else {'images_dir': tmp_path / 'assets'})
    assert pptx_to_md.convert_file(local, output, True, **options) is True
    suffix = '.result.json' if describe else '.images.json'
    outcome = json.loads(Path(str(output) + suffix).read_text())
    assert outcome['status'] == 'success'
    manifest = outcome['manifest'] if describe else outcome
    assert len(manifest['occurrences']) == pictures
    assert len(manifest['assets']) == pictures
    assert literal in html.unescape(unescape(output.read_text()))
    assert len(list(iter_images(output.read_text()))) == (0 if describe else pictures)
    if describe:
        assert outcome['markdown'] == output.read_text()
        assert outcome['described_occurrences'] == pictures and len(vision['calls']) == pictures
    else:
        assert all(o['slide'] == 1 and o['alt'] == 'Actual picture [' for o in manifest['occurrences'])
    assert local.read_bytes() == before and not list(temporary.iterdir())
    if not pictures:
        assert vision['calls'] == vision['configs'] == []


@pytest.mark.parametrize('pictures', [0, 2])
@pytest.mark.parametrize('location', ['textbox', 'notes'])
@pytest.mark.parametrize('literal', [
    'Balanced ![logo [nested]](<logo(1).png> "title")',
    '`![logo](logo.png)` and literal data:image/ ;base64,',
    'Literal payload example: ![logo](data:image/png;base64,AAAA)',
    '<!-- Slide number: 99 -->\nMarkdown example: ![logo](logo.png)',
])
def test_pptx_code_examples_and_literal_slide_markers_preserve_real_image_positions(
        tmp_path, vision, temporary, location, literal, pictures):
    import html
    import pptx_to_md
    from markdown_images import unescape
    from office_images import extract_office
    local = make_literal_pptx(tmp_path / 'example.pptx', literal, location=location, pictures=pictures)
    extracted = tmp_path / 'extract.md'
    manifest = extract_office(local, extracted, tmp_path / 'assets')
    assert manifest['status'] == 'success', manifest['errors']
    assert [(o['slide'], o['slide_occurrence']) for o in manifest['occurrences']] == [(1, n + 1) for n in range(pictures)]
    assert len(manifest['assets']) == bool(pictures)
    assert literal in html.unescape(unescape(extracted.read_text()))
    output = tmp_path / 'out.md'
    assert pptx_to_md.convert_file(local, output, True, describe_images=True,
        **({'api_key': 'stub-key'} if pictures else {})) is True
    report = json.loads(Path(str(output) + '.result.json').read_text())
    assert report['status'] == 'success' and report['described_occurrences'] == pictures
    assert report['described_assets'] == bool(pictures) and len(vision['calls']) == bool(pictures)
    assert literal in html.unescape(unescape(output.read_text()))
    assert not list(iter_images(output.read_text())) and not list(temporary.iterdir())


def test_pptx_image_like_text_split_across_runs_is_literal(tmp_path, vision):
    import html
    import pptx_to_md
    from pptx import Presentation
    from pptx.util import Inches
    from markdown_images import unescape
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    paragraph = slide.shapes.add_textbox(0, 0, Inches(6), Inches(1)).text_frame.paragraphs[0]
    for text in ('Example: ', '!', '[logo]', '(logo.png)'):
        paragraph.add_run().text = text
    local = tmp_path / 'runs.pptx'
    presentation.save(local)
    output = tmp_path / 'out.md'
    assert pptx_to_md.convert_file(local, output, describe_images=True) is True
    outcome = json.loads(Path(str(output) + '.result.json').read_text())
    assert outcome['described_occurrences'] == 0 and outcome['manifest']['occurrences'] == []
    assert 'Example: ![logo](logo.png)' in html.unescape(unescape(output.read_text()))
    assert not list(iter_images(output.read_text())) and vision['calls'] == vision['configs'] == []


@pytest.mark.parametrize('fault,code', [
    ('local', 'malformed_image'), ('omitted', 'missing_image_occurrence'),
    ('unterminated', 'missing_image_occurrence'), ('invalid_base64', 'malformed_image'),
])
def test_pptx_literal_text_protection_cannot_hide_bad_real_picture(
        tmp_path, monkeypatch, vision, temporary, fault, code):
    import pptx_to_md
    from office_images import extract_office
    from markitdown import MarkItDown
    from types import SimpleNamespace
    local = make_literal_pptx(tmp_path / 'real.pptx', 'Example: ![logo](logo.png)', pictures=1)
    convert_stream = MarkItDown().convert_stream
    def damaged(stream, **kwargs):
        markdown = convert_stream(stream, **kwargs).text_content
        first = next(iter_images(markdown))
        replacement = ('' if fault == 'omitted' else
            f'![{first.alt}](data:image/png;base64,AAAA' if fault == 'unterminated' else
            f'![{first.alt}](logo.png)' if fault == 'local' else
            f'![{first.alt}](data:image/png;base64,@@@)')
        return SimpleNamespace(text_content=markdown[:first.start] + replacement + markdown[first.end:])
    custom = type('Converter', (), {'convert_stream': staticmethod(damaged)})()
    monkeypatch.setattr(office_pipeline, 'extract_office', lambda src, out, images:
                        extract_office(src, out, images, converter=custom))
    output = tmp_path / 'out.md'
    output.write_text('previous successful Markdown')
    assert pptx_to_md.convert_file(local, output, True, describe_images=True, api_key='stub-key') is False
    report = json.loads(Path(str(output) + '.result.json').read_text())
    assert report['status'] != 'success' and report['markdown'] is None
    assert any(e['code'] == code for e in report['errors'])
    assert output.read_text() == 'previous successful Markdown' and not list(temporary.iterdir())


def test_pptx_failed_real_picture_and_literal_text_sibling_keep_independent_outcomes(
        tmp_path, vision, temporary):
    import pptx_to_md
    inputs = tmp_path / 'in'
    inputs.mkdir()
    literal = 'Markdown example: ![logo](logo.png)'
    make_literal_pptx(inputs / 'good.pptx', literal)
    make_literal_pptx(inputs / 'bad.pptx', literal, pictures=1, corrupt=True)
    outputs = tmp_path / 'out'
    assert pptx_to_md.process_folder(inputs, outputs, True, describe_images=True) == {
        'total': 2, 'success': 1, 'failed': 1}
    good = json.loads((outputs / 'good.md.result.json').read_text())
    bad = json.loads((outputs / 'bad.md.result.json').read_text())
    assert good['status'] == 'success' and good['markdown'] == (outputs / 'good.md').read_text()
    assert good['described_occurrences'] == 0 and good['manifest']['occurrences'] == []
    assert bad['status'] == 'failed' and bad['markdown'] is None and not (outputs / 'bad.md').exists()
    assert any(e['code'] == 'malformed_image' for e in bad['errors'])
    assert vision['configs'] == vision['calls'] == [] and not list(temporary.iterdir())


@pytest.mark.parametrize('kind', ['footnote', 'endnote'])
def test_unreferenced_docx_note_pictures_do_not_manufacture_expected_occurrences(
        tmp_path, vision, kind):
    import docx_to_md
    local = make_docx_notes(tmp_path / 'unreferenced.docx', kind, ['unreferenced ['], references=0)
    output = tmp_path / 'out.md'
    assert docx_to_md.convert_file(local, output, describe_images=True) is True
    report = json.loads(Path(str(output) + '.result.json').read_text())
    assert report['status'] == 'success' and report['described_occurrences'] == 0
    assert report['manifest']['assets'] == report['manifest']['occurrences'] == []
    assert report['markdown'] == output.read_text() and 'data:image/png;base64,' not in output.read_text()
    assert vision['calls'] == vision['configs'] == []


def test_supported_vml_note_picture_uses_same_inventory_and_label_boundary(tmp_path, vision):
    import docx_to_md
    from io import BytesIO
    word = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    relationship = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    local = make_docx_notes(tmp_path / 'vml.docx', 'footnote', ['unused'])
    stream = BytesIO(local.read_bytes())
    with ZipFile(stream) as package, ZipFile(local, 'w') as result:
        for entry in package.infolist():
            data = package.read(entry.filename)
            if entry.filename == 'word/footnotes.xml':
                root = etree.fromstring(data)
                drawing = root.find('.//{' + word + '}drawing')
                blip = drawing.find('.//{http://schemas.openxmlformats.org/drawingml/2006/main}blip')
                pict = etree.Element('{' + word + '}pict')
                shape = etree.SubElement(pict, '{urn:schemas-microsoft-com:vml}shape')
                etree.SubElement(shape, '{urn:schemas-microsoft-com:vml}imagedata', {
                    '{' + relationship + '}id': blip.get('{' + relationship + '}embed'),
                    '{urn:schemas-microsoft-com:office:office}title': 'VML note [\\'})
                drawing.getparent().replace(drawing, pict)
                data = etree.tostring(root)
            result.writestr(entry, data)
    output = tmp_path / 'out.md'
    assert docx_to_md.convert_file(local, output, describe_images=True, api_key='stub-key') is True
    report = json.loads(Path(str(output) + '.result.json').read_text())
    assert report['status'] == 'success' and report['described_occurrences'] == 1
    assert report['manifest']['occurrences'][0]['alt'] == 'VML note [\\'
    assert output.read_text().count('Raster A') == 1 and len(vision['calls']) == 1
    assert 'data:image/png;base64,' not in output.read_text()


@pytest.mark.parametrize('kind', ['footnote', 'endnote'])
def test_strict_ooxml_docx_note_namespace_keeps_expected_picture_counts(tmp_path, vision, kind):
    import docx_to_md
    from io import BytesIO
    local = make_docx_notes(tmp_path / 'strict.docx', kind, ['Strict note ['])
    stream = BytesIO(local.read_bytes())
    with ZipFile(stream) as package, ZipFile(local, 'w') as result:
        for entry in package.infolist():
            data = package.read(entry.filename)
            if entry.filename.endswith(('.xml', '.rels')):
                for namespace in ('wordprocessingml/2006/main', 'drawingml/2006/wordprocessingDrawing',
                        'drawingml/2006/picture', 'drawingml/2006/main', 'officeDocument/2006/relationships'):
                    data = data.replace(('http://schemas.openxmlformats.org/' + namespace).encode(),
                        ('http://purl.oclc.org/ooxml/' + namespace.replace('/2006', '')).encode())
            result.writestr(entry, data)
    before = local.read_bytes()
    output = tmp_path / 'out.md'
    assert docx_to_md.convert_file(local, output, describe_images=True, api_key='stub-key') is True
    report = json.loads(Path(str(output) + '.result.json').read_text())
    assert report['status'] == 'success' and report['described_occurrences'] == 1
    assert report['manifest']['occurrences'][0]['alt'] == 'Strict note ['
    assert report['markdown'] == output.read_text() and output.read_text().count('Raster A') == 1
    assert len(vision['calls']) == 1 and local.read_bytes() == before


@pytest.mark.parametrize(('output_name', 'report_name', 'linked_parent'), [
    pytest.param('Final.md', 'FINAL.MD', False, id='case'),
    pytest.param('caf\u00e9.md', 'cafe\u0301.md', False, id='unicode-normalization'),
    pytest.param('Stra\u00dfe.md', 'STRASSE.MD', False, id='expanded-case-fold'),
    pytest.param('Reports/Final.md', 'reports/Final.md', False, id='fresh-parent-case'),
    pytest.param('real/Final.md', 'linked/FINAL.md', True, id='symlink-parent-and-case'),
])
def test_standalone_cli_rejects_fresh_equivalent_destinations(
        tmp_path, monkeypatch, vision, capsys, output_name, report_name, linked_parent):
    output = tmp_path / output_name
    report = tmp_path / report_name
    if linked_parent:
        output.parent.mkdir()
        report.parent.symlink_to(output.parent, target_is_directory=True)
    before = set(tmp_path.iterdir())

    class Unreadable:
        def read(self, *args):
            pytest.fail('Unsafe destinations must be rejected before prompt reads')

    monkeypatch.setattr('sys.stdin', Unreadable())
    monkeypatch.setattr('sys.argv', [
        'office_pipeline.py', str(MATERIAL / 'embedded-images.docx'),
        '--output', str(output), '--report', str(report), '--api-key', 'stub-key',
        '--system-prompt-file', '-',
    ])
    assert office_pipeline.main() == 1
    assert json.loads(capsys.readouterr().out)['errors'][0]['code'] == 'invalid_paths'
    assert not output.exists() and not report.exists()
    assert set(tmp_path.iterdir()) == before
    assert vision['calls'] == vision['configs'] == []


def test_standalone_cli_publishes_equal_leaf_names_in_distinct_directories(
        tmp_path, monkeypatch, vision, capsys):
    import docx_to_md

    output = tmp_path / 'markdown' / 'Final.md'
    report = tmp_path / 'reports' / 'Final.md'
    monkeypatch.setattr('sys.argv', [
        'office_pipeline.py', str(source(docx_to_md)),
        '--output', str(output), '--report', str(report), '--api-key', 'stub-key',
    ])
    assert office_pipeline.main() == 0
    assert json.loads(capsys.readouterr().out.splitlines()[-1]) == {'status': 'success', 'errors': []}
    check_success(output, report, docx_to_md)


def test_docx_tracked_deletion_describes_only_visible_picture(tmp_path, vision):
    local = tmp_path / 'revision.docx'
    with ZipFile(MATERIAL / 'embedded-images.docx') as original, ZipFile(local, 'w') as revised:
        for entry in original.infolist():
            data = original.read(entry)
            if entry.filename == 'word/document.xml':
                root = etree.fromstring(data)
                ns = {'w': root.nsmap['w']}
                _visible, deleted, *others = root.xpath('//w:r[w:drawing]', namespaces=ns)
                for run in others:
                    run.getparent().remove(run)
                revision = etree.Element(etree.QName(ns['w'], 'del'))
                revision.set(etree.QName(ns['w'], 'id'), '1')
                revision.set(etree.QName(ns['w'], 'author'), 'Reviewer')
                deleted.getparent().replace(deleted, revision)
                revision.append(deleted)
                data = etree.tostring(root)
            revised.writestr(entry, data)

    output = tmp_path / 'out.md'
    report = tmp_path / 'report.json'
    result = office_pipeline._describe_and_publish(local, output, report=report, api_key='stub-key')
    assert result['status'] == 'success', result['errors']
    assert json.loads(report.read_text()) == result
    assert result['described_occurrences'] == result['described_assets'] == 1
    assert [call['asset'] for call in vision['calls']] == ['A']
    assert result['markdown'] == output.read_text()
    assert result['markdown'].count('Raster A') == 1


@pytest.mark.parametrize('literal', [
    pytest.param('~~~', id='bare-fence'),
    pytest.param('~~~~python', id='long-fence-with-language'),
    pytest.param('~~~ [example]', id='fence-restored-after-tokenization'),
    pytest.param(('~', '~~', '~python'), id='fence-split-across-runs'),
    pytest.param('~~', id='below-fence-length'),
    pytest.param('Example: ~~~', id='inline-tildes'),
])
def test_pptx_literal_tilde_fence_preserves_six_descriptions(tmp_path, vision, literal):
    import html
    from inject_descriptions import inject_descriptions
    from markdown_images import unescape
    from office_images import extract_office

    local = make_literal_pptx(tmp_path / 'tilde.pptx', literal, pictures=6)
    if isinstance(literal, tuple):
        literal = ''.join(literal)
    extracted = tmp_path / 'extracted.md'
    manifest = extract_office(local, extracted, tmp_path / 'assets')
    assert manifest['status'] == 'success', manifest['errors']
    assert json.loads(Path(str(extracted) + '.images.json').read_text()) == manifest
    assert len(manifest['occurrences']) == len(list(iter_images(extracted.read_text()))) == 6
    assert len(manifest['assets']) == 1
    injected, count = inject_descriptions(str(extracted),
        {manifest['assets'][0]['filename']: 'Raster A'}, format_style='auto')
    assert count == injected.count('Raster A') == 6
    assert literal in html.unescape(unescape(injected))
    assert not list(iter_images(injected))

    output = tmp_path / 'out.md'
    report = tmp_path / 'report.json'
    result = office_pipeline._describe_and_publish(local, output, report=report, api_key='stub-key')
    assert result['status'] == 'success', result['errors']
    assert json.loads(report.read_text()) == result
    assert result['markdown'] == output.read_text()
    assert result['described_occurrences'] == 6
    assert result['described_assets'] == 1 and [call['asset'] for call in vision['calls']] == ['A']
    assert not list(iter_images(result['markdown']))
    markdown = html.unescape(unescape(result['markdown']))
    assert literal in markdown
    assert markdown.count('Raster A') == 6


def test_authored_markdown_tilde_fence_still_hides_example_image():
    markdown = '~~~~python\n![Example](hidden.png)\n~~~~\n![Picture](visible.png)\n'
    assert [image.url for image in iter_images(markdown)] == ['visible.png']


@pytest.mark.parametrize('runs', [
    pytest.param(('~', '2026'), id='single-tilde'),
    pytest.param(('~', '~~', '2026'), id='split-fence'),
])
def test_pptx_restores_literal_tilde_before_digit_run(tmp_path, vision, runs):
    from markdown_images import unescape
    from office_images import extract_office

    local = make_literal_pptx(tmp_path / 'digits.pptx', runs, pictures=1)
    extracted = tmp_path / 'extracted.md'
    manifest = extract_office(local, extracted, tmp_path / 'assets')
    assert manifest['status'] == 'success', manifest['errors']
    assert len(list(iter_images(extracted.read_text()))) == len(manifest['occurrences']) == 1

    output, report = tmp_path / 'final.md', tmp_path / 'report.json'
    result = office_pipeline._describe_and_publish(local, output, report=report, api_key='stub-key')
    assert result['status'] == 'success', result['errors']
    assert json.loads(report.read_text()) == result
    assert result['markdown'] == output.read_text()
    assert result['described_occurrences'] == output.read_text().count('Raster A') == 1
    assert [call['asset'] for call in vision['calls']] == ['A']
    for markdown in (extracted.read_text(), output.read_text()):
        assert 'office-text-' not in markdown
        assert ''.join(runs) in unescape(markdown).splitlines()


def test_docx_tracked_deleted_table_row_hides_pictures_and_note_reference(tmp_path, vision):
    visible = ['visible 1', 'visible 2', 'visible 3', 'visible 4']
    base = make_docx_notes(tmp_path / 'base.docx', 'footnote', ['hidden note'],
                          body_alts=[*visible, 'hidden row', 'hidden run'])
    with ZipFile(MATERIAL / 'embedded-images.docx') as fixture:
        source = etree.fromstring(fixture.read('word/document.xml'))
    # The second picture in the fixture uses asset B, distinct from visible A.
    deleted_blip = source.xpath('//*[local-name()="blip"]')[1]

    local = tmp_path / 'rows.docx'
    with ZipFile(base) as original, ZipFile(local, 'w') as revised:
        for entry in original.infolist():
            data = original.read(entry)
            if entry.filename == 'word/document.xml':
                root = etree.fromstring(data)
                word = etree.QName(root).namespace
                qn = lambda tag: f'{{{word}}}{tag}'
                body = root.find(qn('body'))
                paragraphs = body.findall(qn('p'))
                shown = paragraphs[1:5]
                hidden_row, hidden_run, reference = paragraphs[5:]
                for paragraph in (hidden_row, hidden_run):
                    paragraph.find('.//' + deleted_blip.tag).attrib.update(deleted_blip.attrib)

                def mark_deleted(parent, revision_id):
                    return etree.SubElement(parent, qn('del'), {
                        qn('id'): revision_id, qn('author'): 'Reviewer',
                    })

                table = etree.SubElement(body, qn('tbl'))
                deleted = etree.SubElement(table, qn('tr'))
                mark_deleted(etree.SubElement(deleted, qn('trPr')), '1')
                hidden_cell = etree.SubElement(deleted, qn('tc'))
                hidden_cell.extend((hidden_row, reference))
                shown_row = etree.SubElement(table, qn('tr'))
                shown_cell = etree.SubElement(shown_row, qn('tc'))
                shown_cell.extend(shown[:2])
                shown_cell.append(hidden_run)
                run = hidden_run.find(qn('r'))
                mark_deleted(hidden_run, '2').append(run)
                etree.SubElement(shown_row, qn('tc')).extend(shown[2:])
                data = etree.tostring(root)
            revised.writestr(entry, data)

    output, report = tmp_path / 'final.md', tmp_path / 'report.json'
    result = office_pipeline._describe_and_publish(local, output, report=report, api_key='stub-key')
    saved = json.loads(report.read_text())
    assert saved == result
    assert result['status'] == 'success', result['errors']
    assert result['markdown'] == output.read_text()
    assert [item['alt'] for item in saved['manifest']['occurrences']] == visible
    assert saved['described_occurrences'] == output.read_text().count('Raster A') == 4
    assert 'Raster B' not in output.read_text()
    assert [call['asset'] for call in vision['calls']] == ['A']


@pytest.mark.parametrize('kind', ['footnote', 'endnote'])
@pytest.mark.parametrize('target', ['reference', 'picture'])
@pytest.mark.parametrize('revision_tag', ['del', 'ins'])
def test_docx_revisions_in_note_references_and_contents(tmp_path, vision, kind, target, revision_tag):
    # Both references point to the same note. Its two pictures reuse one asset.
    base = make_docx_notes(tmp_path / 'base.docx', kind, ['first', 'second'], references=2)
    local = tmp_path / 'revision.docx'
    part = 'word/document.xml' if target == 'reference' else f'word/{kind}s.xml'
    element = kind + 'Reference' if target == 'reference' else 'drawing'
    with ZipFile(base) as original, ZipFile(local, 'w') as revised:
        for entry in original.infolist():
            data = original.read(entry)
            if entry.filename == part:
                root = etree.fromstring(data)
                word = etree.QName(root).namespace
                run = root.findall(f'.//{{{word}}}{element}')[1].getparent()
                revision = etree.Element(etree.QName(word, revision_tag))
                revision.set(etree.QName(word, 'id'), '2')
                revision.set(etree.QName(word, 'author'), 'Reviewer')
                run.getparent().replace(run, revision)
                revision.append(run)
                data = etree.tostring(root)
            revised.writestr(entry, data)

    output = tmp_path / 'out.md'
    report = tmp_path / 'report.json'
    result = office_pipeline._describe_and_publish(local, output, report=report, api_key='stub-key')
    assert result['status'] == 'success', result['errors']
    assert json.loads(report.read_text()) == result
    assert result['markdown'] == output.read_text()
    assert result['described_assets'] == 1
    references = 1 if (target, revision_tag) == ('reference', 'del') else 2
    pictures = ['first'] if (target, revision_tag) == ('picture', 'del') else ['first', 'second']
    expected = pictures * references
    assert [o['alt'] for o in result['manifest']['occurrences']] == expected
    assert result['described_occurrences'] == output.read_text().count('Raster A') == len(expected)
    assert [call['asset'] for call in vision['calls']] == ['A']


@pytest.mark.parametrize('runs,with_pictures', [
    pytest.param(('```',), True, id='backtick-paragraph'),
    pytest.param(('`', '``'), True, id='split-backticks'),
    pytest.param(('![example](demo.png)',), True, id='image-example'),
    pytest.param(('!', '[example]', '(demo.png)'), True, id='split-image-example'),
    pytest.param(('![example](demo.png)',), False, id='image-free-example'),
    pytest.param(('Type <', 'img src="diagram.png"> here.'), True, id='split-html-example'),
    pytest.param(('<img src="diagram.png">',), False, id='image-free-html-example'),
])
def test_docx_cli_keeps_picture_syntax_in_word_text_literal(
        tmp_path, monkeypatch, vision, runs, with_pictures):
    import re
    from markdown_images import unescape

    converter = importlib.import_module('docx_to_md')
    original = source(converter)
    base = original if with_pictures else make_image_free(original, tmp_path / 'image-free.docx')
    local = tmp_path / 'literal.docx'
    with ZipFile(base) as package, ZipFile(local, 'w') as revised:
        for entry in package.infolist():
            data = package.read(entry)
            if entry.filename == 'word/document.xml':
                root = etree.fromstring(data)
                word = '{' + etree.QName(root).namespace + '}'
                paragraph = etree.Element(word + 'p')
                for text in runs:
                    run = etree.SubElement(paragraph, word + 'r')
                    etree.SubElement(run, word + 't').text = text
                root.find(word + 'body').insert(0, paragraph)
                data = etree.tostring(root)
            revised.writestr(entry, data)

    output, report = tmp_path / 'out.md', tmp_path / 'report.json'
    arguments = [local, '--describe-images', '--output', output, '--report', report]
    if with_pictures:
        arguments += ['--api-key', 'stub-key']
    exit_code = invoke(converter, monkeypatch, arguments)
    outcome = json.loads(report.read_text())
    assert exit_code == 0, outcome['errors']
    assert outcome['status'] == 'success' and outcome['errors'] == []
    markdown = output.read_text()
    assert outcome['markdown'] == markdown
    assert unescape(markdown).splitlines()[0] == ''.join(runs)
    assert not list(iter_images(markdown))

    fixture_occurrences = EXPECTED['documents'][original.name]['occurrences']
    expected = [item['asset'] for item in fixture_occurrences] if with_pictures else []
    unique = list(dict.fromkeys(expected))
    assert outcome['described_occurrences'] == len(expected)
    assert outcome['described_assets'] == len(unique)
    assert re.findall(r'Raster ([A-C])\b', markdown) == expected
    assert [call['asset'] for call in vision['calls']] == unique
    assert len(vision['configs']) == int(with_pictures)

    extracted = tmp_path / 'extraction.md'
    assert invoke(converter, monkeypatch, [local, '--images-dir', tmp_path / 'assets',
                                          '--output', extracted]) == 0
    for published, picture_count in ((output, 0), (extracted, len(expected))):
        html = MarkdownIt('commonmark').enable('table').render(published.read_text())
        document = BeautifulSoup(html, 'html.parser')
        assert document.p.get_text() == ''.join(runs)
        assert len(document.select('img')) == picture_count


@pytest.mark.parametrize('destination', ['markdown', 'report'])
def test_prompt_file_is_protected_from_publication(converter, tmp_path, destination):
    output = tmp_path / 'output.md'
    report = tmp_path / 'report.json'
    prompt = output if destination == 'markdown' else report
    prompt.write_text('Original prompt')
    assert not converter.convert_file(source(converter), output, describe_images=True,
                                      report=report, system_prompt_file=prompt)
    assert prompt.read_text() == 'Original prompt'
    assert set(tmp_path.iterdir()) == {prompt}


def test_folder_protects_prompt_before_processing_first_file(converter, tmp_path):
    inputs = tmp_path / 'inputs'
    outputs = tmp_path / 'outputs'
    inputs.mkdir()
    outputs.mkdir()
    original = source(converter)
    for stem in ('a', 'b'):
        shutil.copyfile(original, inputs / (stem + original.suffix))
    prompt = outputs / 'b.md.result.json'
    prompt.write_text('Original prompt')
    with pytest.raises(ValueError, match='artifact paths'):
        converter.process_folder(inputs, outputs, describe_images=True, system_prompt_file=prompt)
    assert set(outputs.iterdir()) == {prompt}
    assert prompt.read_text() == 'Original prompt'
