"""Internal Office description orchestration used by the existing converters.

This helper owns its temporary directory. Extraction-only converters do not.
No PDF orchestration or provider implementation is replaced.
"""
import argparse
from collections import Counter
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import sys
import tempfile

from inject_descriptions import inject_descriptions
from markdown_images import SpreadsheetTables, iter_images
from office_images import atomic_write, extract_office, stage_write
from office_paths import portable_path_key, validate_artifact_paths


def describe_office(source, output=None, *, processor=None, api_key=None,
                    api_url=None, model=None, system_prompt=None, prompt=None,
                    prompt_mode='describe', clean=True, request_timeout=60,
                    temp_parent=None):
    """Return a JSON-serializable outcome; publish output only on full success.

    An injected processor implements PixtralImageProcessor.get_image_description.
    It is intended for tests or caller-configured instances of that processor,
    not as a new provider interface. Failed/partial results include the manifest
    and per-asset errors, never Markdown with expired temporary references.
    Exceptions at conversion/provider boundaries become structured errors;
    temporary files are also cleaned on exceptions escaping this function.
    """
    result = {'schema_version': 1, 'status': 'failed', 'markdown': None,
              'errors': [], 'manifest': None, 'described_assets': 0,
              'described_occurrences': 0}
    try:
        if output is not None:
            validate_artifact_paths([source], [output])
        if not math.isfinite(request_timeout) or request_timeout <= 0:
            raise ValueError('request_timeout must be finite and positive')
        if prompt_mode not in {'describe', 'transcribe'}:
            raise ValueError('prompt_mode must be describe or transcribe')
        with tempfile.TemporaryDirectory(prefix='office-', dir=temp_parent) as temporary:
            root = Path(temporary)
            markdown_path = root / 'extracted.md'
            images = root / 'images'
            tables = None
            if Path(source).suffix.lower() in {'.csv', '.xlsx'}:
                tables = SpreadsheetTables()
                manifest = extract_office(source, markdown_path, images, protected_tables=tables)
            else:
                manifest = extract_office(source, markdown_path, images)
            result['manifest'] = manifest
            result['errors'].extend(manifest['errors'])
            if not markdown_path.exists():
                return result
            ready = [a for a in manifest['assets'] if a['status'] == 'ready']
            if ready and processor is None:
                if not (api_key or os.getenv('SCALEWAY_API_KEY')):
                    result['errors'].append({'code': 'missing_configuration',
                                             'message': 'Set SCALEWAY_API_KEY or pass api_key to describe Office images'})
                    return result
                from image_to_text import PixtralImageProcessor
                processor = PixtralImageProcessor(
                    api_key=api_key, api_url=api_url, model=model,
                    system_prompt=(system_prompt if system_prompt is not None
                                   else os.getenv('PIXTRAL_SYSTEM_PROMPT')),
                    request_timeout=request_timeout)
            descriptions = {}
            if ready:
                from image_to_text import DESCRIBE_PROMPT, TRANSCRIBE_PROMPT, emit_progress
                selected_prompt = prompt or (TRANSCRIBE_PROMPT if prompt_mode == 'transcribe' else DESCRIBE_PROMPT)
                emit_progress('image_to_text', 0, len(ready), status='started')
                for index, asset in enumerate(ready, 1):
                    emit_progress('image_to_text', index, len(ready), label=asset['filename'])
                    try:
                        description = processor.get_image_description(
                            str(images / asset['filename']), selected_prompt,
                            clean=clean, mime_type=asset['mime'])
                        if not isinstance(description, str) or not description.strip() or description.startswith('ERROR:'):
                            raise ValueError('Empty or error description returned')
                        descriptions[asset['filename']] = description
                        asset['description_status'] = 'success'
                    except Exception as exc:
                        # SDKs wrap transport timeouts in their own TimeoutError
                        # subclasses; retain a stable public outcome code.
                        code = 'timeout' if any('timeout' in cls.__name__.lower() for cls in type(exc).__mro__) else 'description_error'
                        asset['description_status'] = code
                        result['errors'].append({'code': code, 'asset_id': asset['id'], 'message': str(exc)})
                emit_progress('image_to_text', len(ready), len(ready), status='completed')
            result['described_assets'] = len(descriptions)
            final, count = inject_descriptions(str(markdown_path), descriptions, format_style='auto')
            result['described_occurrences'] = count
            if count != len(manifest['occurrences']) and not result['errors']:
                result['errors'].append({'code': 'incomplete_injection', 'message': 'Not all image occurrences received descriptions'})
            if result['errors']:
                result['status'] = 'partial' if descriptions else 'failed'
                return result
            # Replacement counts above account for extracted occurrences; any
            # remaining parsed image (local or data URI) is incomplete injection.
            # Encoding markers alone can be ordinary document text.
            if any(iter_images(final)):
                result['errors'].append({'code': 'incomplete_injection', 'message': 'Image references or embedded image payloads remain'})
                return result
            if tables is not None:
                final = tables.restore(final)
            if output is not None:
                atomic_write(output, final.encode('utf-8'))
            result.update(status='success', markdown=final)
            return result
    except Exception as exc:
        result['errors'].append({'code': 'pipeline_error', 'message': str(exc)})
        return result


def _add_description_arguments(parser):
    """Shared CLI options; converters retain ownership of their entry points."""
    parser.add_argument('--describe-images', action='store_true',
                        help='Describe embedded images and clean temporary assets; writes <output>.result.json')
    parser.add_argument('--report', type=Path, help='Description report path (single-file mode)')
    parser.add_argument('--report-folder', type=Path, help='Description reports root (folder mode)')
    for option in ('api-key', 'api-url', 'model', 'prompt', 'system-prompt'):
        parser.add_argument('--' + option)
    parser.add_argument('--system-prompt-file', help='System prompt file, or - for stdin')
    parser.add_argument('--prompt-mode', choices=['describe', 'transcribe'])
    parser.add_argument('--request-timeout', type=float, help='Per-request timeout in seconds (default: 60)')
    parser.add_argument('--no-clean', dest='clean', action='store_false', default=None,
                        help='Skip description response cleaning')


def _description_cli_options(parser, args):
    options = {name: getattr(args, name) for name in (
        'api_key', 'api_url', 'model', 'prompt', 'system_prompt',
        'system_prompt_file', 'prompt_mode', 'request_timeout', 'clean')
        if getattr(args, name) is not None}
    if args.describe_images and args.images_dir is not None:
        parser.error('--describe-images cannot be combined with --images-dir')
    if (options or args.report is not None or args.report_folder is not None) and not args.describe_images:
        parser.error('Vision configuration and reports require --describe-images')
    if args.input_folder and args.report is not None:
        parser.error('Use --report-folder instead of --report in folder mode')
    if not args.input_folder and args.report_folder is not None:
        parser.error('--report-folder requires --input-folder')
    if args.describe_images:
        options['describe_images'] = True
        if args.report is not None:
            options['report'] = args.report
        if args.report_folder is not None:
            options['report_folder'] = args.report_folder
    return options


def _dispatch_office_mode(source, output, quiet=False, *, images_dir=None,
                          describe_images=False, report=None, **options):
    """Return a handled boolean, or None for the legacy converter path."""
    if describe_images:
        return _convert_described_file(source, output, quiet, images_dir=images_dir,
                                       report=report, **options)
    if report is not None or options:
        raise ValueError('Description options and reports require describe_images=True')
    if images_dir is None:
        return None
    manifest = extract_office(source, output, images_dir)
    if manifest['status'] != 'success':
        print(f"  ✘  {source.name}: image extraction {manifest['status']}; "
              f"see {output}.images.json", file=sys.stderr)
        return False
    _conversion_succeeded(source, output, quiet)
    return True


def _conversion_succeeded(source, output, quiet):
    if not quiet:
        print(f'  ✔  {source.name}  →  {output}')


def _prepare_folder_options(describe_images, images_dir, report_folder, options):
    """Validate folder flags and consume a shared prompt once on a private copy."""
    options = dict(options)
    if 'report' in options:
        raise ValueError('Use report_folder for per-document folder reports')
    if (report_folder is not None or options) and not describe_images:
        raise ValueError('Description options and reports require describe_images=True')
    if describe_images and images_dir is not None:
        raise ValueError('describe_images cannot be combined with images_dir')
    if describe_images and str(options.get('system_prompt_file')) == '-':
        options.pop('system_prompt_file')
        options['system_prompt'] = sys.stdin.read().strip()
    return options


def _failed_outcome(code, message):
    return {'schema_version': 1, 'status': 'failed', 'markdown': None,
            'errors': [{'code': code, 'message': message}], 'manifest': None,
            'described_assets': 0, 'described_occurrences': 0}


def _folder_office_paths(files, input_folder, output_folder, report_folder=None,
                         *, describe_images=False, images_dir=None, system_prompt_file=None):
    """Allocate the whole batch before writes, preserving ordinary names.

    Reserve noncolliding stem names first, then use full names for collisions.
    Normalize Unicode and case for whole relative allocation names so batches
    are safe on normalization/case-insensitive destinations too. This naming
    policy is deterministic across platforms.
    A monotonically increasing suffix resolves collisions with those reserved
    names. Resolved filesystem aliases are rejected by the shared preflight.
    Legacy mode deliberately does not use this allocator.
    """
    relatives = {path: path.relative_to(input_folder).with_suffix('.md') for path in files}
    counts = Counter(portable_path_key(relative) for relative in relatives.values())
    reserved = {key for key, count in counts.items() if count == 1}
    for path in sorted(files):
        if counts[portable_path_key(relatives[path])] == 1:
            continue
        full = path.relative_to(input_folder)
        candidate = Path(str(full) + '.md')
        number = 2
        while portable_path_key(candidate) in reserved:
            candidate = Path(str(full) + f'.{number}.md')
            number += 1
        relatives[path] = candidate
        reserved.add(portable_path_key(candidate))
    paths, artifacts = {}, []
    suffix = '.result.json' if describe_images else '.images.json'
    for path, relative in relatives.items():
        output = Path(output_folder) / relative
        sidecar = (Path(report_folder) / (str(relative) + suffix)
                   if describe_images and report_folder is not None
                   else Path(str(output) + suffix))
        paths[path] = (output, sidecar)
        artifacts.extend((output, sidecar))
    validate_artifact_paths(files, artifacts, images_dir=images_dir, system_prompt_file=system_prompt_file)
    # A generated file cannot also be a parent directory of another destination.
    files_by_path = {Path(portable_path_key(artifact.resolve())): (source, artifact)
                     for source, pair in paths.items() for artifact in pair}
    required_dirs = {key.parent: str(source) for key, (source, _) in files_by_path.items()}
    if images_dir is not None:
        required_dirs[Path(portable_path_key(Path(images_dir).resolve()))] = 'the images directory'
    for directory, owner in required_dirs.items():
        for ancestor in (directory, *directory.parents):
            if ancestor in files_by_path:
                source, artifact = files_by_path[ancestor]
                raise ValueError(f'{source} would write {artifact} as a file, '
                                 f'but {owner} requires it as a directory')
    return paths


def _publish_description(output, report, outcome):
    """Publish a report/Markdown pair with success as the final commit signal.

    Stage both files -> invalidate old success -> install Markdown -> success.
    Before invalidation the old pair survives; afterwards the visible report is
    failed/publication_incomplete until both new files are installed. A failed
    final report install may leave new Markdown with a failed report. Recovery
    regenerates the pair; callers must only accept status=success as completion.

    Ordinary exits clean staging files. Abrupt death can leave private .office-*
    files beside destinations: they are never read/reused by recovery and may
    be removed when no conversion is active. This protocol covers interruption,
    not concurrent writers to the same destinations or power-loss durability.
    """
    if outcome['status'] != 'success':
        atomic_write(report, _outcome_bytes(outcome))
        return
    with ExitStack() as cleanup:
        markdown_stage = stage_write(output, outcome['markdown'].encode('utf-8'))
        cleanup.callback(markdown_stage.unlink, missing_ok=True)
        report_stage = stage_write(report, _outcome_bytes(outcome))
        cleanup.callback(report_stage.unlink, missing_ok=True)
        incomplete = _failed_outcome('publication_incomplete',
            'Description publication incomplete; regenerate to recover')
        # If preparation or invalidation fails, Markdown remains untouched.
        atomic_write(report, _outcome_bytes(incomplete))
        try:
            os.replace(markdown_stage, output)
            os.replace(report_stage, report)
        except Exception as exc:
            failed = {**outcome, 'status': 'failed', 'markdown': None,
                      'errors': [*outcome['errors'], {'code': 'output_error', 'message': str(exc)}]}
            try:
                atomic_write(report, _outcome_bytes(failed))
            except Exception:
                pass  # Invalidation already left a durable non-success report.
            raise


def _outcome_bytes(outcome):
    return json.dumps(outcome, indent=2, ensure_ascii=False).encode('utf-8')


def _describe_and_publish(source, output, *, images_dir=None, report=None,
                          system_prompt_file=None, **options):
    """One guarded service for converter adapters and the compatibility CLI."""
    source, output = Path(source), Path(output)
    report = Path(report) if report is not None else Path(str(output) + '.result.json')
    try:
        validate_artifact_paths([source], [output, report], system_prompt_file=system_prompt_file)
    except (OSError, ValueError) as exc:
        # Do not let reporting an invalid path overwrite a protected file.
        return _failed_outcome('invalid_paths', str(exc))
    try:
        if images_dir is not None:
            raise ValueError('describe_images cannot be combined with images_dir')
        if system_prompt_file is not None:
            try:
                options['system_prompt'] = (sys.stdin.read() if str(system_prompt_file) == '-' else
                    Path(system_prompt_file).read_text(encoding='utf-8')).strip()
            except (OSError, UnicodeError) as exc:
                outcome = _failed_outcome('missing_configuration', str(exc))
            else:
                outcome = describe_office(source, **options)
        else:
            outcome = describe_office(source, **options)
    except (TypeError, ValueError) as exc:
        outcome = _failed_outcome('invalid_options', str(exc))
    except Exception as exc:
        outcome = _failed_outcome('pipeline_error', str(exc))
    try:
        _publish_description(output, report, outcome)
    except Exception as exc:
        outcome = {**outcome, 'status': 'failed', 'markdown': None,
                   'errors': [*outcome['errors'], {'code': 'output_error', 'message': str(exc)}]}
    return outcome


def _convert_described_file(source, output, quiet=False, **options):
    """Project the shared service's outcome to the public converter boolean."""
    outcome = _describe_and_publish(source, output, **options)
    if outcome['status'] != 'success':
        report = options.get('report') or Path(str(output) + '.result.json')
        print(f"  ✘  {Path(source).name}: image description {outcome['status']}; "
              f"see {report}: {outcome['errors']}", file=sys.stderr)
        return False
    _conversion_succeeded(Path(source), output, quiet)
    return True


def main():
    parser = argparse.ArgumentParser(description='Convert Office documents and describe embedded raster pictures')
    parser.add_argument('input', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--report', type=Path, help='JSON outcome (default: <output>.result.json)')
    parser.add_argument('--api-key')
    parser.add_argument('--api-url')
    parser.add_argument('--model')
    parser.add_argument('--system-prompt')
    parser.add_argument('--system-prompt-file', help='System prompt file, or - for stdin')
    parser.add_argument('--prompt')
    parser.add_argument('--prompt-mode', choices=['describe', 'transcribe'], default='describe')
    parser.add_argument('--no-clean', action='store_true')
    parser.add_argument('--request-timeout', type=float, default=60)
    args = parser.parse_args()
    outcome = _describe_and_publish(
        args.input, args.output, report=args.report, api_key=args.api_key,
        api_url=args.api_url, model=args.model, system_prompt=args.system_prompt,
        system_prompt_file=args.system_prompt_file, prompt=args.prompt,
        prompt_mode=args.prompt_mode, clean=not args.no_clean,
        request_timeout=args.request_timeout)
    print(json.dumps({'status': outcome['status'], 'errors': outcome['errors']}))
    return 0 if outcome['status'] == 'success' else 1


if __name__ == '__main__':
    raise SystemExit(main())
