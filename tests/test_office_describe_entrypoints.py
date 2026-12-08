"""Issue #13: supported converter entry points, with real Office packages."""
import importlib
from io import StringIO
import json
from pathlib import Path
import shutil
from zipfile import ZipFile

from lxml import etree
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
    (inputs / 'same.csv').write_text('Item,Count\nKeep,2\n')
    output = tmp_path / 'out'
    assert xlsx_to_md.process_folder(inputs, output, describe_images=True,
        api_key='stub-key') == {'total': 2, 'success': 2, 'failed': 0}
    assert (output / 'same.csv.md').exists() and (output / 'same.xlsx.md').exists()
    reports = sorted(output.glob('*.result.json'))
    assert len(reports) == 2 and all(json.loads(path.read_text())['status'] == 'success' for path in reports)
    assert not list(temporary.iterdir())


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
        pytest.fail('Legacy conversion must not run after a handled failure')
    monkeypatch.setattr(converter._converter, 'convert', forbidden)
    local = tmp_path / source(converter).name
    shutil.copyfile(source(converter), local)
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
