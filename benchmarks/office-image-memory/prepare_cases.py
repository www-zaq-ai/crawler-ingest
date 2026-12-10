"""Generate scaling inputs outside measured workers; never change frozen evidence."""

from io import BytesIO
from itertools import repeat
from pathlib import Path
import random
import sys
from zipfile import ZipFile

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
from make_office_image_fixtures import make_docx, make_pptx, write_zip


def main(destination):
    destination.mkdir(parents=True, exist_ok=True)
    with ZipFile(ROOT / "tests/fixtures/office_image_memory/shared-image-64.docx") as archive:
        shared = archive.read("word/media/shared.png")
    for count in (1, 16, 32, 64):
        docx = destination / f"shared-image-{count}.docx"
        make_docx(docx, shared, count)
        make_pptx(docx.with_suffix(".pptx"), repeat(shared, count))

    images = []
    for index in range(4):
        buffer = BytesIO()
        with Image.frombytes("RGB", (512, 512), random.Random(100 + index).randbytes(512 * 512 * 3)) as image:
            image.save(buffer, format="PNG")
        images.append(buffer.getvalue())
    # Four assets repeated four times, with all 16 occurrence labels retained.
    docx = destination / "distinct-4x4.docx"
    make_docx(docx, images[0], 16)
    with ZipFile(docx) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    document = entries["word/document.xml"].decode()
    for index in range(1, 17):
        document = document.replace('r:embed="rIdImage"', f'r:embed="rIdAsset{(index - 1) % 4}"', 1)
    entries["word/document.xml"] = document.encode()
    rels = ['<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
    del entries["word/media/shared.png"]
    for index, data in enumerate(images):
        entries[f"word/media/asset-{index}.png"] = data
        rels.append(f'<Relationship Id="rIdAsset{index}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/asset-{index}.png"/>')
    entries["word/_rels/document.xml.rels"] = ("".join(rels) + "</Relationships>").encode()
    write_zip(docx, entries)
    make_pptx(docx.with_suffix(".pptx"), images * 4)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
