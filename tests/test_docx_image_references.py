"""Real-package compatibility and allocation checks for ordinary Office images."""

from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipExtFile

import mammoth
from markitdown import MarkItDown, StreamInfo
import pytest

import docx_images
import docx_to_md
from make_office_image_fixtures import make_docx, write_zip


FIXTURE = Path(__file__).parent / "fixtures/office_image_memory/shared-image-64.docx"


def converted(path, **options):
    return docx_to_md._converter.convert(str(path), **options).text_content


def rich_document(path):
    # Two distinct assets with different declared MIME; one reused in a table.
    from PIL import Image

    with ZipFile(FIXTURE) as archive:
        png = archive.read("word/media/shared.png")
    make_docx(path, png, 3)
    with ZipFile(path) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    xml = entries["word/document.xml"].decode()
    start = xml.index("<w:p>")
    stop = xml.index("<w:sectPr/>")
    body = xml[start:stop]
    blocks = body.split("<w:p><w:r><w:t>Before image")
    second = "<w:p><w:r><w:t>Before image" + blocks[2]
    second = second.replace('r:embed="rIdImage"', 'r:embed="rIdSecond"')
    second = second.replace('descr="Alt image 002"', 'descr="Café &amp; quoted &quot;alt&quot; [two]"')
    third = "<w:p><w:r><w:t>Before image" + blocks[3]
    body = ("<w:p><w:r><w:t>Before image" + blocks[1] + second +
            "<w:tbl><w:tr><w:tc>" + third + "</w:tc></w:tr></w:tbl>")
    prefix = '''<w:p><w:pPr><w:pStyle w:val="Custom"/></w:pPr><w:r><w:t>Styled heading</w:t></w:r></w:p>
<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>Bold</w:t></w:r><w:r><w:t xml:space="preserve"> mixed </w:t></w:r><w:r><w:rPr><w:i/></w:rPr><w:t>italic</w:t></w:r></w:p>
<w:p><w:r><w:t>Caption: first figure</w:t></w:r></w:p>
<w:p><m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"><m:r><m:t>x+1</m:t></m:r></m:oMath></w:p>'''
    entries["word/document.xml"] = (xml[:start] + prefix + body + xml[stop:]).encode()
    jpeg = BytesIO()
    with Image.new("RGB", (8, 8), "blue") as image:
        image.save(jpeg, format="JPEG")
    entries["word/media/second.jpg"] = jpeg.getvalue()
    entries["[Content_Types].xml"] = entries["[Content_Types].xml"].replace(
        b"</Types>", b'<Default Extension="jpg" ContentType="image/jpeg"/></Types>')
    entries["word/_rels/document.xml.rels"] = entries["word/_rels/document.xml.rels"].replace(
        b"</Relationships>", b'<Relationship Id="rIdSecond" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/second.jpg"/><Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
    entries["word/styles.xml"] = b'<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:style w:type="paragraph" w:styleId="Custom"><w:name w:val="Custom"/></w:style></w:styles>'
    write_zip(path, entries)
    return entries


def test_real_styles_math_table_caption_alt_and_distinct_images(tmp_path):
    path = tmp_path / "mixed.docx"
    rich_document(path)
    options = {"style_map": "p[style-name='Custom'] => h2:fresh"}
    expected = MarkItDown().convert(str(path), **options).text_content
    actual = converted(path, **options)
    assert actual == expected
    assert "## Styled heading" in actual
    assert "**Bold** mixed *italic*" in actual
    assert "Caption: first figure" in actual
    assert "$x+1$" in actual
    assert 'Café & quoted "alt" [two]' in actual
    assert actual.count("data:image/png;base64...") == 2
    assert actual.count("data:image/jpeg;base64...") == 1
    assert "|" in actual and "Before image 003" in actual
    assert actual.index("Before image 001") < actual.index("Before image 002") < actual.index("Before image 003")


def test_repeated_image_payload_read_once_and_never_base64_encoded(monkeypatch):
    reads = []
    original_read = ZipExtFile.read

    def read(stream, *args, **kwargs):
        if "/media/" in stream.name:
            reads.append(stream.name)
        return original_read(stream, *args, **kwargs)

    def forbidden(*args, **kwargs):
        pytest.fail("Mammoth must never construct image data URIs")

    monkeypatch.setattr(ZipExtFile, "read", read)
    monkeypatch.setattr(mammoth.images, "data_uri", forbidden)
    htmls = []
    original_html = docx_images.OrdinaryDocxConverter()._html_converter.convert_string

    def html(value, **options):
        htmls.append(value)
        return original_html(value, **options)

    adapter = docx_to_md._converter._converters[0].converter
    monkeypatch.setattr(adapter._html_converter, "convert_string", html)
    actual = converted(FIXTURE)
    assert reads == ["word/media/shared.png"]  # MarkItDown ZIP preprocessing only
    assert len(htmls) == 1
    assert htmls[0].count('<img ') == 64
    assert len(htmls[0]) < 15_000  # independent of 64 x 1,049,752 base64 bytes
    assert actual.encode() == FIXTURE.with_suffix(".docx.expected.md").read_bytes()


@pytest.mark.parametrize("linked", [False, True])
def test_missing_and_external_images_keep_backend_error_behavior(tmp_path, linked):
    path = tmp_path / "bad-image.docx"
    entries = rich_document(path)
    if linked:
        entries["word/document.xml"] = entries["word/document.xml"].replace(b'r:embed="rIdImage"', b'r:link="rIdImage"')
        entries["word/_rels/document.xml.rels"] = entries["word/_rels/document.xml.rels"].replace(
            b'Target="media/shared.png"', b'Target="https://example.invalid/image.png" TargetMode="External"')
    else:
        del entries["word/media/shared.png"]
    write_zip(path, entries)
    if linked:
        assert converted(path) == MarkItDown().convert(str(path)).text_content
        assert "data:image/png" not in converted(path)
    else:
        output = tmp_path / "output.md"
        output.write_text("previous output")
        assert not docx_to_md.convert_file(path, output, quiet=True)
        assert output.read_text() == "previous output"


@pytest.mark.parametrize("stage", ["success", "mammoth", "html"])
def test_private_preprocessed_stream_closed_on_every_path(monkeypatch, stage):
    prepared = BytesIO(FIXTURE.read_bytes())
    monkeypatch.setattr(docx_images, "pre_process_docx", lambda source: prepared)
    adapter = docx_images.OrdinaryDocxConverter()

    def fail(*args, **kwargs):
        raise RuntimeError("conversion failed")

    if stage == "mammoth":
        monkeypatch.setattr(mammoth, "convert_to_html", fail)
    elif stage == "html":
        monkeypatch.setattr(adapter._html_converter, "convert_string", fail)
    with FIXTURE.open("rb") as source:
        if stage == "success":
            adapter.convert(source, StreamInfo(extension=".docx"))
        else:
            with pytest.raises(RuntimeError, match="conversion failed"):
                adapter.convert(source, StreamInfo(extension=".docx"))
        assert not source.closed
    assert prepared.closed


def test_image_retention_requires_the_separate_extraction_implementation():
    with pytest.raises(ValueError, match="cannot retain image payloads"):
        docx_images.OrdinaryDocxConverter().convert(None, None, keep_data_uris=True)


def test_failed_adapter_has_no_base64_fallback(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("preprocessing failed")

    monkeypatch.setattr(docx_images, "pre_process_docx", fail)
    monkeypatch.setattr(mammoth.images, "data_uri", lambda *a: pytest.fail("unsafe fallback"))
    output = tmp_path / "out.md"
    assert not docx_to_md.convert_file(FIXTURE, output, quiet=True)
    assert not output.exists()


def test_ordinary_pptx_preserves_notes_groups_table_and_occurrence_metadata(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches
    import pptx_to_md

    with ZipFile(FIXTURE) as archive:
        data = archive.read("word/media/shared.png")
    presentation = Presentation()
    for index in (1, 2):
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        slide.shapes.add_textbox(0, 0, Inches(8), Inches(1)).text = f"Before slide {index}"
        group = slide.shapes.add_group_shape()
        picture = group.shapes.add_picture(BytesIO(data), 0, Inches(1), width=Inches(1))
        picture._element.nvPicPr.cNvPr.set("descr", f"Grouped alt {index}")
        table = slide.shapes.add_table(2, 2, 0, Inches(3), Inches(4), Inches(2)).table
        table.cell(0, 0).text = f"Header {index}"
        table.cell(1, 1).text = f"Cell {index}"
        slide.notes_slide.notes_text_frame.text = f"Notes for slide {index}"
    source, output = tmp_path / "mixed.pptx", tmp_path / "mixed.md"
    presentation.save(source)
    assert pptx_to_md.convert_file(source, output, quiet=True)
    actual = output.read_text()
    assert actual == MarkItDown().convert(str(source)).text_content
    for index in (1, 2):
        assert f"![Grouped alt {index}](Picture" in actual
        assert f"Header {index}" in actual and f"Cell {index}" in actual
        assert f"Notes for slide {index}" in actual
    assert actual.index("Before slide 1") < actual.index("Before slide 2")
    assert "base64" not in actual
