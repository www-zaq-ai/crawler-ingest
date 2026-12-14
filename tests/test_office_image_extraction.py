"""Issue #9 acceptance tests using real Office files and local descriptions.

Exercises opt-in --images-dir extraction with checked-in fixtures.
Legacy invocations must retain their existing behavior. No vision API is used.
"""

import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

from bs4 import BeautifulSoup
from markdown_it import MarkdownIt
from PIL import Image
import pytest

from inject_descriptions import inject_descriptions


ROOT = Path(__file__).resolve().parents[1]
MATERIAL = ROOT / "tests" / "fixtures" / "office"
EXPECTED = json.loads((MATERIAL / "expected-images.json").read_text())
# These controlled fixtures use simple alt text and URLs; this is not a general
# Markdown parser and should not be reused for production extraction.
IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")


def pixel_identity(path):
    """Allow lossless format normalization without depending on output names."""
    with Image.open(path) as image:
        image.load()  # Fail for invalid/truncated extracted bytes.
        return image.size, hashlib.sha256(image.convert("RGB").tobytes()).hexdigest()


def assert_literal_cell(markdown, literal):
    html = MarkdownIt().enable("table").render(markdown)
    document = BeautifulSoup(html, "html.parser")
    assert sum(cell.get_text() == literal for cell in document.select("td")) == 1
    assert not document.select("table img")


@pytest.mark.parametrize("extension", ["docx", "pptx", "xlsx"])
def test_office_fixture_contains_expected_image_occurrences(extension):
    """Keep a missing or accidentally changed fixture from mimicking the bug."""
    from lxml import etree

    filename = f"embedded-images.{extension}"
    prefixes = {"docx": "word/document.xml", "pptx": "ppt/slides/slide", "xlsx": "xl/drawings/drawing"}
    with ZipFile(MATERIAL / filename) as package:
        assert package.testzip() is None
        parts = [name for name in package.namelist()
                 if name.startswith(prefixes[extension]) and name.endswith(".xml")]
        occurrences = sum(
            len(etree.fromstring(package.read(name)).xpath('//*[local-name()="blip"]'))
            for name in parts
        )
        assert occurrences == len(EXPECTED["documents"][filename]["occurrences"])
        media_hashes = {
            hashlib.sha256(package.read(name)).hexdigest()
            for name in package.namelist() if "/media/" in name and not name.endswith("/")
        }
        assert media_hashes == {asset["sha256"] for asset in EXPECTED["assets"].values()}


@pytest.mark.parametrize("extension", ["docx", "pptx", "xlsx"])
def test_office_extracts_real_assets_and_describes_every_occurrence(extension, tmp_path):
    filename = f"embedded-images.{extension}"
    expected = EXPECTED["documents"][filename]
    # Spaces exercise URL encoding. All generated artifacts belong to tmp_path.
    markdown_path = tmp_path / "converted.md"
    images_dir = tmp_path / "image assets"
    source = MATERIAL / filename
    if extension == "xlsx":
        literal = f"![example](image%20assets/image-{EXPECTED['assets']['A']['sha256']}.png)"
        source = tmp_path / filename
        with ZipFile(MATERIAL / filename) as original, ZipFile(source, "w") as modified:
            for entry in original.infolist():
                data = original.read(entry)
                if entry.filename == "xl/worksheets/sheet1.xml":
                    data = data.replace(b">TABLE<", f">{literal}<".encode())
                modified.writestr(entry, data)
    result = subprocess.run(
        [sys.executable, str(ROOT / f"{extension}_to_md.py"),
         str(source), "--output", str(markdown_path),
         "--images-dir", str(images_dir)],
        cwd=tmp_path, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, (
        f"Issue #9: {extension.upper()} must support opt-in --images-dir extraction.\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    markdown = markdown_path.read_text()
    if extension == "xlsx":
        assert_literal_cell(markdown, literal)
    references = list(IMAGE.finditer(markdown))
    assert len(references) == len(expected["occurrences"]), (
        "Every picture occurrence must survive, including repeats and image-only content"
    )
    known_assets = {pixel_identity(MATERIAL / asset["path"]): key
                    for key, asset in EXPECTED["assets"].items()}
    found = []
    descriptions = {}
    asset_paths = {}
    for reference in references:
        url = urlsplit(reference.group(2).strip("<>"))
        assert not url.scheme and not url.netloc, "Expected a local extracted asset, not a data URI"
        path = (markdown_path.parent / unquote(url.path)).resolve()
        assert path.is_relative_to(images_dir.resolve()), "Asset escaped caller-owned image directory"
        assert path.is_file(), f"Dangling image reference: {reference.group(0)}"
        identity = pixel_identity(path)
        assert identity in known_assets, "Extracted pixels differ from every source picture"
        key = known_assets[identity]
        found.append(key)
        asset_paths.setdefault(key, set()).add(path)
        description = EXPECTED["assets"][key]["stub_description"]
        assert path.name not in descriptions or descriptions[path.name] == description, "Basename collision"
        descriptions[path.name] = description

    assert found == [item["asset"] for item in expected["occurrences"]]
    assert len(asset_paths) == expected["unique_assets"]
    assert all(len(paths) == 1 for paths in asset_paths.values()), (
        "Identical pictures must share a canonical asset so the existing scanner describes them once"
    )

    if extension == "docx":
        assert markdown.index("BEFORE-A") < references[0].start()
        assert references[0].end() < markdown.index("BETWEEN-A-B") < references[1].start()
        assert "END-DOCX" in markdown
        table_line = next(line for line in markdown.splitlines() if "TABLE-C" in line)
        heading_line = next(line for line in markdown.splitlines() if "HEADING-B" in line)
        assert references[3].group(0) in table_line
        assert heading_line.startswith("#") and references[4].group(0) in heading_line
    elif extension == "pptx":
        sections = re.split(r"<!-- Slide number: \d+ -->", markdown)[1:]
        assert len(sections) == 3
        assert [len(IMAGE.findall(section)) for section in sections] == [2, 3, 1]
        assert "The two pictures at right form one group." in sections[1]
    else:
        sections = re.split(r"(?m)^## ", markdown)[1:]
        assert [section.splitlines()[0] for section in sections] == ["Overview", "Repeated assets", "Image only"]
        assert [len(IMAGE.findall(section)) for section in sections] == [2, 2, 1]
        assert "Keep these cells and both pictures" in sections[0]
        assert "C4" in sections[0] and "C18" in sections[0]
        assert "C4" in sections[1] and "C4" in sections[2]

    # Stub the provider output, not conversion or injection. This exercises the
    # existing filename-to-description boundary without network/credentials.
    final, replacements = inject_descriptions(
        str(markdown_path), descriptions,
        output_file=str(tmp_path / "described.md"), format_style="inline",
    )
    assert replacements == len(expected["occurrences"])
    if extension == "xlsx":
        assert_literal_cell(final, literal)
    assert not IMAGE.search(final)
    assert "data:image/" not in final and "base64" not in final
    for key, asset in EXPECTED["assets"].items():
        assert final.count(asset["stub_description"]) == found.count(key)
    if extension == "docx":
        table_line = next(line for line in final.splitlines() if "TABLE-C" in line)
        assert EXPECTED["assets"]["C"]["stub_description"] in table_line
        assert table_line.count("|") == 3
        heading_line = next(line for line in final.splitlines() if "HEADING-B" in line)
        assert heading_line.startswith("#")
        assert EXPECTED["assets"]["B"]["stub_description"] in heading_line
