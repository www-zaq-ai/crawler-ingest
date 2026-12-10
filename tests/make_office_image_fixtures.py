"""Generate deterministic shared-image DOCX/PPTX fixtures outside measurement."""

import argparse
from io import BytesIO
from itertools import repeat
from pathlib import Path
import random
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from PIL import Image
from pptx import Presentation
from pptx.util import Inches


DESTINATION = Path(__file__).parent / "fixtures" / "office_image_memory"


def write_zip(path, entries):
    with ZipFile(path, "w") as archive:
        for name, content in sorted(entries.items()):
            info = ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            archive.writestr(info, content)


def make_docx(path, png, occurrences):
    paragraphs = []
    for index in range(1, occurrences + 1):
        paragraphs.append(f'''<w:p><w:r><w:t>Before image {index:03d}</w:t></w:r></w:p>
<w:p><w:r><w:drawing><wp:inline>
<wp:extent cx="914400" cy="914400"/>
<wp:docPr id="{index}" name="Shared image {index}" descr="Alt image {index:03d}"/>
<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">
<pic:pic><pic:nvPicPr><pic:cNvPr id="{index}" name="shared.png" descr="Alt image {index:03d}"/><pic:cNvPicPr/></pic:nvPicPr>
<pic:blipFill><a:blip r:embed="rIdImage"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>
<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>
</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>
<w:p><w:r><w:t>After image {index:03d}</w:t></w:r></w:p>''')
    document = '''<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><w:body>'''
    write_zip(path, {
        "[Content_Types].xml": '''<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>''',
        "_rels/.rels": '''<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>''',
        "word/_rels/document.xml.rels": '''<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rIdImage" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/shared.png"/></Relationships>''',
        "word/document.xml": document + "".join(paragraphs) + "<w:sectPr/></w:body></w:document>",
        "word/media/shared.png": png,
    })


def make_pptx(path, images):
    presentation = Presentation()
    for index, png in enumerate(images, 1):
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        for top, text in ((0, f"Before image {index:03d}"), (3, f"After image {index:03d}")):
            slide.shapes.add_textbox(Inches(0), Inches(top), Inches(8), Inches(1)).text = text
        picture = slide.shapes.add_picture(BytesIO(png), Inches(0), Inches(1), width=Inches(1))
        picture._element.nvPicPr.cNvPr.set("descr", f"Alt image {index:03d}")
    buffer = BytesIO()
    presentation.save(buffer)
    with ZipFile(buffer) as archive:
        write_zip(path, {name: archive.read(name) for name in archive.namelist()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=DESTINATION)
    parser.add_argument("--occurrences", type=int, choices=(1, 16, 32, 64), default=64)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    # Incompressible RGB pixels yield a ~788 KB PNG, as in issue #16.
    buffer = BytesIO()
    with Image.frombytes("RGB", (512, 512), random.Random(16).randbytes(512 * 512 * 3)) as image:
        image.save(buffer, format="PNG")
    png = buffer.getvalue()
    docx = args.output_dir / f"shared-image-{args.occurrences}.docx"
    pptx = docx.with_suffix(".pptx")
    make_docx(docx, png, args.occurrences)
    make_pptx(pptx, repeat(png, args.occurrences))
    for path in (docx, pptx):
        print(f"{path}: {path.stat().st_size} bytes; shared PNG: {len(png)} bytes")


if __name__ == "__main__":
    main()
