from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_data_files, copy_metadata

root = Path(SPECPATH).resolve().parent
sys.path.insert(0, str(root))
from crawler_ingest_cli import COMMANDS

datas = [(str(root / "version.txt"), ".")]
for package in ("opendataloader_pdf", "magika", "certifi", "jsonschema_specifications"):
    datas += collect_data_files(package)
for package in ("jdk4py", "markitdown", "opendataloader-pdf", "langchain-openai", "pandas", "openai"):
    datas += copy_metadata(package)

analysis = Analysis(
    [str(root / "crawler_ingest_cli.py")],
    pathex=[str(root)],
    datas=datas,
    hiddenimports=[name.replace("-", "_") for name in COMMANDS] +
                  ["mammoth", "openpyxl", "xlrd", "pptx", "lxml.etree"],
    excludes=["playwright", "pymupdf", "markdown_pdf", "fitz", "matplotlib", "IPython", "pytest", "tkinter"],
)
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, exclude_binaries=True, name="crawler-ingest", upx=False)
coll = COLLECT(exe, analysis.binaries, analysis.datas, name="crawler-ingest", upx=False)
