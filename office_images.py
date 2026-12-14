"""Internal Office extraction contract. No vision requests or directory cleanup.

The caller owns images_dir and the Markdown/JSON outputs.
"""
import base64
import binascii
from collections import Counter
import csv
from dataclasses import dataclass, field
import hashlib
from io import BytesIO, StringIO
import json
import mimetypes
import os
from pathlib import Path
import posixpath
import re
import stat
import tempfile
import uuid
from urllib.parse import quote, unquote_to_bytes
from xml.etree import ElementTree as ET
from zipfile import ZipFile, is_zipfile

from PIL import Image, UnidentifiedImageError
from PIL.TiffImagePlugin import BITSPERSAMPLE, PHOTOMETRIC_INTERPRETATION

from markdown_images import SpreadsheetTables, escape_text, iter_images
from office_paths import manifest_path, validate_artifact_paths
from xlsx_tables import open_xlsx_workbook, write_worksheet_table

R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
XDR = 'http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing'
S = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
SLIDE_MARKERS = re.compile(r'(?m)^<!-- Slide number: (\d+) -->')


def stage_write(path, data):
    """Prepare a complete private file on the destination filesystem."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.office-', dir=path.parent)
    temporary = Path(temporary)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return temporary


def atomic_write(path, data):
    """Replace one caller-owned output atomically (no power-loss guarantee)."""
    temporary = stage_write(path, data)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _store_asset(directory, name, data):
    """Never overwrite caller files or follow a preexisting asset symlink.

    Link a fully written private file into place atomically, so readers in
    concurrent conversions cannot see a half-written canonical asset.
    """
    target = directory / name
    fd, temporary = tempfile.mkstemp(prefix='.office-', dir=directory)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
        try:
            os.link(temporary, target)
        except FileExistsError:
            # O_NOFOLLOW also closes the check/open symlink race.
            existing = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(existing, 'rb') as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode) or stream.read(len(data) + 1) != data:
                    raise ValueError(f'Asset filename collision: {name}')
    finally:
        Path(temporary).unlink(missing_ok=True)


class _AssetPathError(Exception):
    """An extraction artifact aliases a canonical image destination."""


class Extraction:
    def __init__(self, source, output, directory):
        self.output = Path(output)
        self.directory = Path(directory).resolve()
        self.manifest = {
            'schema_version': 1, 'source_format': Path(source).suffix.lower()[1:],
            'status': 'success', 'assets': [], 'occurrences': [], 'errors': [],
        }
        self.by_hash = {}

    def asset(self, data, mime):
        digest = hashlib.sha256(data).hexdigest()
        if digest in self.by_hash:
            return self.by_hash[digest]
        asset = {'id': digest, 'source_sha256': digest, 'source_mime': mime,
                 'status': 'ready', 'filename': None, 'mime': None}
        self.by_hash[digest] = asset
        self.manifest['assets'].append(asset)
        try:
            # Pillow identifies the actual format; never trust extensions or MIME.
            with Image.open(BytesIO(data)) as image:
                # Do not change process-wide warning filters in concurrent jobs.
                if Image.MAX_IMAGE_PIXELS and image.width * image.height > Image.MAX_IMAGE_PIXELS:
                    raise Image.DecompressionBombError('Image exceeds Pillow pixel limit')
                if image.format in {'WMF', 'EPS', 'PDF'}:
                    raise NotImplementedError('Vector rasterization is outside Office extraction scope')
                if getattr(image, 'n_frames', 1) != 1:
                    raise NotImplementedError('Animated/multiframe images are not supported')
                image.load()
                # PNG is lossless and accepted by the existing vision path.
                normalized = BytesIO()
                if image.format == 'TIFF' and image.mode in {'I;16', 'I;16B'}:
                    bits, = image.tag_v2[BITSPERSAMPLE]
                    white_is_zero = image.tag_v2.get(PHOTOMETRIC_INTERPRETATION, 0) == 0
                    if bits == 16 and not white_is_zero:
                        image.save(normalized, format='PNG')
                    else:
                        # PNG uses 65535 for white. Pillow exposes the raw TIFF samples.
                        scale = 65535 / ((1 << bits) - 1)
                        gain, offset = (-scale, 65535) if white_is_zero else (scale, 0)
                        with image.point(lambda sample: sample * gain + offset + 0.5) as grayscale:
                            grayscale.save(normalized, format='PNG')
                elif image.format == 'PNG' and image.mode == 'I;16':
                    image.save(normalized, format='PNG')
                else:
                    mode = 'RGBA' if 'A' in image.getbands() or 'transparency' in image.info else 'RGB'
                    image.convert(mode).save(normalized, format='PNG')
                payload = normalized.getvalue()
            # Source hash distinguishes distinct originals even if normalization
            # happens to produce the same pixels. Dedup is exact bytes only.
        except NotImplementedError as exc:
            asset.update(status='unsupported_image', message=str(exc))
        except UnidentifiedImageError:
            unsupported = mime in {'image/svg+xml', 'image/x-emf', 'image/emf', 'image/x-wmf', 'image/wmf', 'image/eps'} or data.lstrip().startswith((b'<svg', b'<?xml'))
            asset.update(status='unsupported_image' if unsupported else 'malformed_image',
                         message='Image cannot be decoded as a supported raster')
        except Exception as exc:
            # Format plugins can raise EOFError/struct.error as well as OSError
            # for corrupt payloads. All decoding failures belong to this asset.
            asset.update(status='malformed_image', message=str(exc))
        if asset['status'] == 'ready':
            name = f'image-{digest}.png'
            try:
                validate_artifact_paths([self.directory / name],
                                        [self.output, manifest_path(self.output)])
            except (OSError, ValueError) as exc:
                asset.update(status='asset_write_error', message=str(exc))
                raise _AssetPathError(str(exc)) from exc
            try:
                _store_asset(self.directory, name, payload)
                asset.update(filename=name, mime='image/png',
                             sha256=hashlib.sha256(payload).hexdigest())
            except (OSError, ValueError) as exc:
                asset.update(status='asset_write_error', message=str(exc))
        return asset

    def occurrence(self, asset, alt, position, source_mime=None):
        item = {'order': len(self.manifest['occurrences']) + 1,
                'asset_id': asset['id'] if asset else None, 'alt': alt,
                'source_mime': source_mime or (asset['source_mime'] if asset else None),
                **position}
        self.manifest['occurrences'].append(item)
        if asset and asset['status'] == 'ready':
            relative = os.path.relpath(self.directory / asset['filename'], self.output.parent.resolve())
            url = quote(Path(relative).as_posix(), safe='/.-_~')
            item['url'] = url
            return f'![{escape_text(alt)}]({url})'
        code = asset['status'] if asset else 'malformed_image'
        self.manifest['errors'].append({'code': code, 'occurrence': item['order'],
                                        'asset_id': item['asset_id']})
        return f'[Image unavailable: {code}]'

    def rewrite(self, markdown, alt_labels=None, original_images=None, expected_occurrences=None):
        output, cursor = [], 0
        slide_counts = {}
        seen_labels = Counter()
        word_inventory = (expected_occurrences
                          if self.manifest['source_format'] == 'docx' else None)
        markers = (SLIDE_MARKERS.finditer(markdown)
                   if self.manifest['source_format'] == 'pptx' else iter(()))
        marker = next(markers, None)
        slide = None
        for image in iter_images(markdown):
            output.append(markdown[cursor:image.start])
            cursor = image.end
            seen_labels[image.alt] += 1
            if word_inventory is not None and image.alt not in word_inventory:
                output.append('[Image unavailable: unexpected_image_occurrence]')
                continue
            while marker is not None and marker.end() <= image.start:
                slide = int(marker[1])
                marker = next(markers, None)
            position = {}
            if slide is not None:
                slide_counts[slide] = slide_counts.get(slide, 0) + 1
                position = {'slide': slide, 'slide_occurrence': slide_counts[slide]}
            alt = (alt_labels or {}).get(image.alt, image.alt)
            asset, mime = None, None
            match = re.fullmatch(r'data:([^;,]+)((?:;[^,]*)?),(.+)', image.url, re.DOTALL)
            if match:
                mime = match[1].lower()
                try:
                    data = base64.b64decode(match[3], validate=True) if ';base64' in match[2].lower() else unquote_to_bytes(match[3])
                    if original_images:
                        data, mime = original_images.get(hashlib.sha256(data).hexdigest(), (data, mime))
                    asset = self.asset(data, mime)
                except (ValueError, binascii.Error):
                    pass
            output.append(self.occurrence(asset, alt, position, mime))
        output.append(markdown[cursor:])
        expected = (Counter((alt_labels or {}).keys()) if expected_occurrences is None
                    else expected_occurrences)
        for missing in sorted(expected - seen_labels):
            self.manifest['errors'].append({'code': 'missing_image_occurrence',
                                            'alt': alt_labels[missing],
                                            'count': expected[missing] - seen_labels[missing]})
        if expected_occurrences is not None and seen_labels - expected:
            self.manifest['errors'].append({'code': 'unexpected_image_occurrence',
                                            'message': 'Converted pictures exceed the source inventory'})
        return ''.join(output)

    def finish(self, markdown, tables=None):
        # Validate actual image references, not marker strings in source prose.
        # Counts matter: exact duplicate assets still have distinct occurrences.
        expected = Counter(o['url'] for o in self.manifest['occurrences'] if 'url' in o)
        actual = Counter(image.url for image in iter_images(markdown))
        if actual != expected:
            code = 'unresolved_image_payload' if actual - expected else 'missing_image_occurrence'
            self.manifest['errors'].append({
                'code': code, 'message': 'Image destinations do not match extracted occurrences'})
        if self.manifest['errors']:
            self.manifest['status'] = 'partial' if any(a['status'] == 'ready' for a in self.manifest['assets']) else 'failed'
        if tables is not None:
            self.manifest['spreadsheet_tables'] = tables.fingerprints()
            markdown = tables.restore(markdown)
        atomic_write(self.output, markdown.encode('utf-8'))
        atomic_write(manifest_path(self.output), json.dumps(self.manifest, indent=2, ensure_ascii=False).encode('utf-8'))
        return self.manifest


def _rewrite_zip(package, replacements):
    """Copy an open package in entry order without reading replaced members."""
    buffer = BytesIO()
    with ZipFile(buffer, 'w') as copy:
        for item in package.infolist():
            data = (replacements[item.filename] if item.filename in replacements
                    else package.read(item.filename))
            copy.writestr(item, data)
    buffer.seek(0)
    return buffer


def _content_type_maps(root):
    """Return OOXML defaults and overrides; callers own MIME fallbacks/edits."""
    defaults = {n.get('Extension'): n.get('ContentType') for n in root if n.tag.endswith('Default')}
    overrides = {n.get('PartName').lstrip('/'): n.get('ContentType') for n in root if n.tag.endswith('Override')}
    return defaults, overrides


@dataclass
class PictureInventory:
    labels: dict
    expected: Counter
    text_tokens: dict = field(default_factory=dict)

    def restore_text(self, markdown):
        # One pass: restoring literal text must not rescan earlier image payloads.
        return re.sub(r'office-text-[0-9a-f]{32}-[0-9]+-end',
                      lambda match: self.text_tokens.get(match[0], match[0]), markdown)


def _docx_parts(package):
    """Mirror pinned Mammoth part selection, including relationship fallbacks.

    Only referenced foot/endnotes are rendered by its default conversion;
    headers/footers and comments are not part of that rendering contract.
    """
    def select(targets, fallback):
        return next((part for part in targets.values() if part in package.namelist()), fallback)
    main = select(_relationships(package, '', 'officeDocument'), 'word/document.xml')
    return {'main': main, **{kind: select(_relationships(package, main, kind + 's'),
            'word/' + kind + 's.xml') for kind in ('footnote', 'endnote')}}


def _pptx_parts(package):
    """Ordered rendered slides and their note/chart text parts, via relationships."""
    main = next((part for part in _relationships(package, '', 'officeDocument').values()
                 if part in package.namelist()), 'ppt/presentation.xml')
    relationships = _relationships(package, main, 'slide')
    root = ET.fromstring(package.read(main))
    slides = [relationships[node.get('{' + R + '}id')]
              for node in root.iter('{http://schemas.openxmlformats.org/presentationml/2006/main}sldId')]
    text_parts = []
    for slide in slides:
        for kind in ('notesSlide', 'chart'):
            text_parts.extend(part for part in _relationships(package, slide, kind).values() if part)
    return slides, text_parts


def _vml_picture_label(node):
    """Carry a supported VML picture through Mammoth's DrawingML label path.

    Pinned Mammoth reads VML pixels but loses namespaced o:title. A private
    wrapper retains the same image relationship and introduces no rendering.
    """
    from lxml import etree
    word = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    wp = 'http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing'
    picture = 'http://schemas.openxmlformats.org/drawingml/2006/picture'
    drawing = etree.Element('{' + word + '}drawing')
    inline = etree.SubElement(drawing, '{' + wp + '}inline')
    label = etree.SubElement(inline, '{' + wp + '}docPr')
    graphic = etree.SubElement(inline, '{' + A + '}graphic')
    data = etree.SubElement(graphic, '{' + A + '}graphicData')
    pic = etree.SubElement(data, '{' + picture + '}pic')
    fill = etree.SubElement(pic, '{' + picture + '}blipFill')
    etree.SubElement(fill, '{' + A + '}blip', {'{' + R + '}embed': node.get('{' + R + '}id', '')})
    node.getparent().replace(node, drawing)
    return label


def _visible_word_nodes(root, namespace):
    from lxml import etree

    deletion = f'{{{namespace}}}del'
    row = f'{{{namespace}}}tr'
    row_deletion = f'{{{namespace}}}trPr/{deletion}'
    walker = etree.iterwalk(root, events=('start',))
    for _, node in walker:
        if node.tag == deletion or (node.tag == row and node.find(row_deletion) is not None):
            walker.skip_subtree()
        else:
            yield node


def _safe_labels(source, extension):
    """Tokenize source picture labels and inventory expected occurrences.

    Inventory comes from OOXML before Markdown parsing. Referenced note pictures
    count on each reference, including repeated references to the same note.
    Private rewritten packages keep the source immutable and labels escapable.
    """
    from lxml import etree
    office_title = '{urn:schemas-microsoft-com:office:office}title'
    labels, replacements, picture_counts, text_tokens = {}, {}, {}, {}
    nonce = uuid.uuid4().hex
    with ZipFile(source) as package:
        parts = _docx_parts(package) if extension == '.docx' else None
        if parts:
            word_tokens = {}
            for index, char in enumerate('<~`![]\\', 1):
                token = f'office-text-{nonce}-{index}-end'
                word_tokens[ord(char)] = token
                text_tokens[token] = '\\' + char
        slides, text_parts = _pptx_parts(package) if not parts else ([], [])
        names = list(dict.fromkeys(parts.values() if parts else slides + text_parts))
        roots = {}
        for name in names:
            if name not in package.namelist():
                continue
            root = etree.fromstring(package.read(name), etree.XMLParser(resolve_entities=False, no_network=True))
            roots[name] = root
            nodes = (root.xpath('//*[local-name()="docPr" or local-name()="imagedata"]')
                     if parts else root.xpath('//*[local-name()="cNvPr"]') if name in slides else [])
            for node in nodes:
                attribute, count = 'descr', 1
                if parts:
                    if etree.QName(node).localname == 'imagedata':
                        alt = node.get(office_title, '')
                        node = _vml_picture_label(node)
                    else:
                        count = len(node.getparent().xpath('.//*[local-name()="blip"]'))
                        if not count:
                            continue
                        alt = node.get('descr', '')
                        if not alt.strip():
                            alt = node.get('title', '')
                else:
                    if etree.QName(node.getparent()).localname != 'nvPicPr':
                        continue
                    alt = node.get('descr') or node.get('name', '')
                token = f'office-image-{nonce}-{len(labels) + 1}'
                labels[token] = alt
                picture_counts[node] = (token, count)
                node.set(attribute, token)
            if parts:
                # Protect source punctuation even when adjacent runs form an
                # image or fence. Restore it escaped for later Markdown scans.
                word = etree.QName(root).namespace
                for node in root.iter(f'{{{word}}}t'):
                    if node.text:
                        node.text = node.text.translate(word_tokens)
            else:
                # MarkItDown emits shape/notes/chart text as Markdown. Hide source
                # syntax until real pictures and slide markers have been processed.
                for node in root.iter():
                    if node.tag not in {'{' + A + '}t',
                            '{http://schemas.openxmlformats.org/drawingml/2006/chart}v'}:
                        continue
                    # Tokenize even a single tilde: adjacent runs can form a
                    # fence when joined. Escape tildes on restoration so later
                    # Markdown scans still see the pictures after that line.
                    if node.text and any(char in node.text for char in '![]\\`<>~'):
                        # The terminator keeps digits in the next run outside the token.
                        token = f'office-text-{nonce}-{len(text_tokens) + 1}-end'
                        text_tokens[token] = escape_text(node.text).replace('~', r'\~')
                        node.text = token
            replacements[name] = etree.tostring(root)
        def counts(nodes):
            result = Counter()
            for node in nodes:
                if node in picture_counts:
                    token, count = picture_counts[node]
                    result[token] += count
            return result
        if parts:
            main = roots[parts['main']]
            word = etree.QName(main).namespace
            expected = counts(_visible_word_nodes(main, word))
            references = {f'{{{word}}}{kind}Reference': []
                          for kind in ('footnote', 'endnote')}
            for node in _visible_word_nodes(main, word):
                if node.tag in references:
                    references[node.tag].append(node.get(f'{{{word}}}id'))
            for kind in ('footnote', 'endnote'):
                notes = roots.get(parts[kind])
                if notes is None:
                    continue
                note_word = etree.QName(notes).namespace
                by_id = {note.get('{' + note_word + '}id'): note for note in notes
                         if note.get('{' + note_word + '}type') not in {'separator', 'continuationSeparator'}}
                for reference_id in references[f'{{{word}}}{kind}Reference']:
                    note = by_id.get(reference_id)
                    if note is not None:
                        expected.update(counts(_visible_word_nodes(note, note_word)))
        else:
            expected = Counter()
            for slide in slides:
                expected.update(counts(roots[slide].iter()))
        buffer = _rewrite_zip(package, replacements)
    return buffer, PictureInventory(labels, expected, text_tokens)


def _pptx_input(path):
    """Keep a bad picture from aborting MarkItDown's entire presentation.

    python-pptx computes image MIME via Pillow and raises on unsupported or
    corrupt blobs before MarkItDown can retain them. In a private in-memory
    package substitute identifiable PNGs, then restore the original blobs at
    the shared URI boundary. No globals, source edits or chart rendering.
    """
    from pptx.parts.image import Image as PptxImage
    replacements, originals = {}, {}
    with ZipFile(path) as package:
        types = ET.fromstring(package.read('[Content_Types].xml'))
        defaults, overrides = _content_type_maps(types)
        image_parts = set()
        slides, _ = _pptx_parts(package)
        for slide in slides:
            image_parts.update(part for part in _relationships(package, slide, 'image').values() if part)
        for name in sorted(image_parts):
            data = package.read(name)
            try:
                actual_mime = PptxImage.from_blob(data).content_type
            except Exception:
                from PIL.PngImagePlugin import PngInfo
                metadata = PngInfo()
                metadata.add_text('office-original-sha256', hashlib.sha256(data).hexdigest())
                buffer = BytesIO()
                Image.new('RGB', (1, 1)).save(buffer, format='PNG', pnginfo=metadata)
                replacement = buffer.getvalue()
                mime = overrides.get(name) or defaults.get(posixpath.splitext(name)[1].lstrip('.'))
                replacements[name] = replacement
                originals[hashlib.sha256(replacement).hexdigest()] = (data, mime)
                actual_mime = 'image/png'
            # python-pptx also dispatches image parts by declared content type;
            # unsupported declarations otherwise become generic Part objects.
            declared = overrides.get(name) or defaults.get(posixpath.splitext(name)[1].lstrip('.'))
            if declared != actual_mime:
                override = next((n for n in types if n.get('PartName') == '/' + name), None)
                if override is None:
                    override = ET.SubElement(types, '{http://schemas.openxmlformats.org/package/2006/content-types}Override', PartName='/' + name)
                override.set('ContentType', actual_mime)
                replacements['[Content_Types].xml'] = ET.tostring(types)
        if not replacements:
            return None, {}
        buffer = _rewrite_zip(package, replacements)
        return buffer, originals


def _relationships(package, part, relationship_type=None):
    rels = posixpath.join(posixpath.dirname(part), '_rels', posixpath.basename(part) + '.rels')
    if rels not in package.namelist():
        return {}
    return {node.get('Id'): (None if node.get('TargetMode') == 'External' else
            posixpath.normpath(posixpath.join(posixpath.dirname(part), node.get('Target', ''))).lstrip('/'))
            for node in ET.fromstring(package.read(rels))
            if relationship_type is None or node.get('Type', '').endswith('/' + relationship_type)}


def _cell(marker):
    from openpyxl.utils import get_column_letter
    return f"{get_column_letter(int(marker.find(f'{{{XDR}}}col').text) + 1)}{int(marker.find(f'{{{XDR}}}row').text) + 1}"


def _xlsx(extraction, source, converter, tables):
    sections = []
    with open_xlsx_workbook(source) as workbook_tables, ZipFile(source) as package:
        sheets = {sheet.title: sheet for sheet in workbook_tables.worksheets}
        workbook = next((part for part in _relationships(package, '', 'officeDocument').values()
                         if part in package.namelist()), 'xl/workbook.xml')
        rels = _relationships(package, workbook, 'worksheet')
        chartsheets = _relationships(package, workbook, 'chartsheet')
        content_types = ET.fromstring(package.read('[Content_Types].xml'))
        defaults, overrides = _content_type_maps(content_types)
        for sheet_index, sheet in enumerate(ET.fromstring(package.read(workbook)).find(f'{{{S}}}sheets'), 1):
            relationship_id = sheet.get(f'{{{R}}}id')
            if relationship_id in chartsheets:
                # Keep the original workbook index for subsequent worksheets.
                continue
            part = rels[relationship_id]
            name = sheet.get('name')
            with StringIO() as output:
                write_worksheet_table(sheets[name], output, literal_cells=True)
                table = output.getvalue()
            if converter is not None:
                from markitdown import StreamInfo

                # Explicit converters receive the already-rendered Markdown table.
                with BytesIO(table.encode('utf-8')) as stream:
                    table = converter.convert_stream(stream, stream_info=StreamInfo(
                        extension='.md', charset='utf-8')).text_content.strip()
            section = f'## {escape_text(name)}\n{tables.protect(table)}\n\n'
            sheet_rels = _relationships(package, part)
            pictures = []
            for drawing in ET.fromstring(package.read(part)).iter(f'{{{S}}}drawing'):
                drawing_part = sheet_rels.get(drawing.get(f'{{{R}}}id'))
                if not drawing_part:
                    extraction.manifest['errors'].append({'code': 'unsupported_drawing', 'worksheet': name})
                    continue
                drawing_rels = _relationships(package, drawing_part)
                anchors = list(ET.fromstring(package.read(drawing_part)))

                def anchor_order(anchor):
                    marker = anchor.find(f'{{{XDR}}}from')
                    if marker is not None:
                        return (0, int(marker.find(f'{{{XDR}}}row').text),
                                int(marker.find(f'{{{XDR}}}col').text))
                    pos = anchor.find(f'{{{XDR}}}pos')
                    return (1, int(pos.get('y', 0)), int(pos.get('x', 0))) if pos is not None else (2, 0, 0)

                # OOXML serializers group anchors by type, which is not worksheet
                # reading order. Stable ties retain drawing document order.
                for anchor in sorted(anchors, key=anchor_order):
                    anchor_type = anchor.tag.rsplit('}', 1)[-1]
                    for picture in anchor.iter(f'{{{XDR}}}pic'):
                        position = {'worksheet': name, 'worksheet_index': sheet_index,
                                    'anchor_type': anchor_type, 'cell': None}
                        for tag in ('from', 'to', 'pos', 'ext'):
                            node = anchor.find(f'{{{XDR}}}{tag}')
                            if node is not None:
                                position[tag] = {k: int(v) for k, v in node.attrib.items()} if node.attrib else {
                                    n.tag.rsplit('}', 1)[-1]: int(n.text) for n in node}
                        if anchor_type in {'oneCellAnchor', 'twoCellAnchor'}:
                            position['cell'] = _cell(anchor.find(f'{{{XDR}}}from'))
                        elif anchor_type != 'absoluteAnchor':
                            extraction.manifest['errors'].append({'code': 'unsupported_anchor', **position})
                        properties = picture.find(f'{{{XDR}}}nvPicPr/{{{XDR}}}cNvPr')
                        alt = properties.get('descr', properties.get('name', '')) if properties is not None else ''
                        blip = picture.find(f'.//{{{A}}}blip')
                        image_part = drawing_rels.get(blip.get(f'{{{R}}}embed')) if blip is not None else None
                        mime = overrides.get(image_part) or defaults.get(posixpath.splitext(image_part or '')[1].lstrip('.')) or mimetypes.guess_type(image_part or '')[0]
                        try:
                            payload = package.read(image_part) if image_part else None
                        except KeyError:
                            payload = None
                        asset = extraction.asset(payload, mime) if payload is not None else None
                        reference = extraction.occurrence(asset, alt, position, mime)
                        label = position['cell'] or ('absolute position' if anchor_type == 'absoluteAnchor' else 'unknown anchor')
                        pictures.append(f'{label}: {reference}')
            if pictures:
                section += '### Worksheet images\n\n' + '\n\n'.join(pictures) + '\n\n'
            sections.append(section)
    return ''.join(sections).strip()


def _csv_table(source):
    from charset_normalizer import from_bytes

    content = from_bytes(Path(source).read_bytes()).best()
    if content is None:
        raise ValueError('Could not determine CSV encoding')
    rows = csv.reader(StringIO(str(content), newline=''))
    header = next(rows, None)
    if header is None:
        return ''

    # Match MarkItDown's CSV table shape, escaping fields before joining them.
    def render_cell(value):
        if '![' in value or any(delimiter in value for delimiter in ('<', '|', '\r', '\n')):
            return escape_text(value)
        return value

    width = len(header)
    lines = [
        ' | '.join(map(render_cell, header)),
        ' | '.join(['---'] * width),
    ]
    for row in rows:
        fields = list(map(render_cell, row[:width]))
        fields.extend([''] * (width - len(fields)))
        lines.append(' | '.join(fields))
    return '\n'.join(f'| {line} |' for line in lines)


def extract_office(source, output, images_dir, converter=None, *, protected_tables=None):
    """Write extraction Markdown and <output>.images.json; return that manifest.

    Partial/fatal failures are explicit in the manifest; no asset is deleted.
    Caller output paths must be distinct for simultaneous conversions.
    A caller supplying protected_tables restores the tables after image injection.
    An explicit converter receives rendered Markdown tables for XLSX.
    """
    extraction = Extraction(source, output, images_dir)
    try:
        validate_artifact_paths([source], [output, manifest_path(output)], images_dir=images_dir)
    except (OSError, ValueError) as exc:
        # Invalid destinations must not reach even the failure-manifest writer.
        extraction.manifest.update(status='failed')
        extraction.manifest['errors'].append({'code': 'invalid_paths', 'message': str(exc)})
        return extraction.manifest
    try:
        extraction.directory.mkdir(parents=True, exist_ok=True)
        extension = Path(source).suffix.lower()
        if extension in {'.docx', '.pptx', '.xlsx'} and not is_zipfile(source):
            raise ValueError('Expected an OOXML ZIP package')
        tables = protected_tables
        if extension in {'.xlsx', '.csv'} and tables is None:
            tables = SpreadsheetTables()
        if extension == '.xlsx':
            markdown = _xlsx(extraction, source, converter, tables)
        elif extension in {'.docx', '.pptx'}:
            from markitdown import MarkItDown, StreamInfo

            converter = converter or MarkItDown()
            stream, originals = _pptx_input(source) if extension == '.pptx' else (None, {})
            stream, inventory = _safe_labels(stream or source, extension)
            markdown = converter.convert_stream(stream, stream_info=StreamInfo(extension=extension), keep_data_uris=True).text_content
            markdown = extraction.rewrite(markdown, inventory.labels, originals, inventory.expected)
            markdown = inventory.restore_text(markdown)
        elif extension == '.csv':
            markdown = tables.protect(_csv_table(source))
        else:
            raise ValueError(f'Office image extraction does not support {extension}')
        return extraction.finish(markdown, tables if protected_tables is None else None)
    except _AssetPathError as exc:
        # A canonical PNG can alias either output. Skip both publications.
        extraction.manifest.update(status='failed')
        extraction.manifest['errors'].append({'code': 'invalid_paths', 'message': str(exc)})
        return extraction.manifest
    except Exception as exc:
        extraction.manifest.update(status='failed')
        extraction.manifest['errors'].append({'code': 'extraction_error', 'message': str(exc)})
        atomic_write(manifest_path(output), json.dumps(extraction.manifest, indent=2, ensure_ascii=False).encode('utf-8'))
        return extraction.manifest
