"""Stage high-water marks for an extracted dd6928c xlsx_to_md.py.

Run with the extracted module path as argv[1]. This is diagnostic evidence,
separate from the unchanged, uninstrumented acceptance benchmark.
"""

import importlib.util
import json
from pathlib import Path
import resource
import sys
from tempfile import TemporaryDirectory
import time


ROOT = Path(__file__).resolve().parents[2]
stages = []
started = time.perf_counter()


def checkpoint(stage):
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_bytes = peak if sys.platform == "darwin" else peak * 1024
    stages.append({"stage": stage, "peak_rss_mib": peak_bytes / 1048576,
                   "elapsed_seconds": time.perf_counter() - started})


checkpoint("interpreter and diagnostic imports")
spec = importlib.util.spec_from_file_location("baseline", sys.argv[1])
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
print(json.dumps({"revision": "dd6928c2c3fe4d3e79ae109692407fcc07bf0bbc",
                  "note": "Instrumented cumulative OS high-water marks, not live RSS or an allocation breakdown.",
                  "stages": stages}, indent=2))
