"""Stage high-water marks for an extracted dd6928c xlsx_to_md.py.

Run with the extracted module path as argv[1]. This is diagnostic evidence,
separate from the unchanged, uninstrumented acceptance benchmark.
"""

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import resource
import sys
from tempfile import TemporaryDirectory
import time


ROOT = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("module", type=Path, help="Extracted baseline xlsx_to_md.py")
parser.add_argument("--revision", required=True, help="Revision of the extracted module")
parser.add_argument("--report", type=Path,
                    default=ROOT / ".benchmark-results/work-hb3/baseline-stages.json")
args = parser.parse_args()
stages = []
started = time.perf_counter()


def checkpoint(stage):
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_bytes = peak if sys.platform == "darwin" else peak * 1024
    stages.append({"stage": stage, "peak_rss_mib": peak_bytes / 1048576,
                   "elapsed_seconds": time.perf_counter() - started})


checkpoint("interpreter and diagnostic imports")
spec = importlib.util.spec_from_file_location("baseline", args.module)
baseline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)
checkpoint("MarkItDown import and initialization")
import pandas as pd
from markitdown.converters._html_converter import HtmlConverter


def trace(function, label):
    def wrapped(*args, **kwargs):
        result = function(*args, **kwargs)
        checkpoint(label)
        return result
    return wrapped


pd.read_excel = trace(pd.read_excel, "all worksheet DataFrames loaded")
pd.DataFrame.to_html = trace(pd.DataFrame.to_html, "DataFrame HTML generated")
HtmlConverter.convert = trace(HtmlConverter.convert, "HTML parsed and converted to Markdown")
with TemporaryDirectory() as directory:
    assert baseline.convert_file(ROOT / "tests/fixtures/xlsx_memory_30000x10.xlsx",
                                 Path(directory) / "output.md", quiet=True)
checkpoint("convert_file returned")
evidence = json.dumps({"revision": args.revision,
                  "source_sha256": hashlib.sha256(args.module.read_bytes()).hexdigest(),
                  "note": "Instrumented cumulative OS high-water marks, not live RSS or an allocation breakdown.",
                  "stages": stages}, indent=2) + "\n"
args.report.parent.mkdir(parents=True, exist_ok=True)
args.report.write_text(evidence, encoding="utf-8")
print(evidence)
