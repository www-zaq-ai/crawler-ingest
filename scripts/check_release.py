#!/usr/bin/env python3
"""Exercise the converter contract against direct source scripts or a release binary."""

import argparse
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
VERSION = (ROOT / "version.txt").read_text().strip()
STUB_KEY = "local-contract-credential"
DESCRIPTION = "A representative chart from the local stub."
IDENTIFIER = "9" * 310
PROGRESS = "ZAQ_PROGRESS "


class VisionStub(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.headers["Authorization"] == f"Bearer {STUB_KEY}"
        assert request["model"] == "contract-vision"
        assert request["messages"]
        if self.path.startswith("/timeout/"):
            time.sleep(2)
        if self.path.startswith("/gated/"):
            assert self.server.progress_seen.wait(15), "progress did not stream before vision returned"

        status = 400 if self.path.startswith("/failure/") else 200
        body = ({"error": {"message": "Local stub rejected this image"}} if status == 400 else
                {"id": "contract", "object": "chat.completion", "created": 1,
                 "model": "contract-vision", "choices": [{"index": 0, "finish_reason": "stop",
                 "message": {"role": "assistant", "content": DESCRIPTION}}]})
        response = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        try:
            self.wfile.write(response)
        except (BrokenPipeError, ConnectionResetError):
            pass  # Timeout probes intentionally close the connection early.


def contract(prefix, scripts_root, scratch, stub, isolated):
    source = scratch / "source files"
    outputs = scratch / "output files"
    source.mkdir(parents=True)
    outputs.mkdir()
    temporary = scratch / "temporary"
    temporary.mkdir()
    for path in (FIXTURES / "sample.pdf", FIXTURES / "picture-page.pdf", FIXTURES / "legacy-ledger.xls"):
        shutil.copyfile(path, source / path.name)
    for suffix in ("docx", "pptx", "xlsx"):
        name = f"embedded-images.{suffix}"
        shutil.copyfile(FIXTURES / "office" / name, source / name)
    shutil.copyfile(FIXTURES / "long-identifiers.xlsx", source / "identifiers.xlsx")
    (source / "ledger.csv").write_text("Account,Region\nCSV Ledger,Europe\n")
    (source / "broken.pdf").write_text("invalid PDF")

    env = {"HOME": str(temporary), "TMPDIR": str(temporary), "LANG": "C.UTF-8",
           "PATH": "/no-host-path" if isolated else os.environ.get("PATH", ""),
           "PYTHONUNBUFFERED": "1", "NO_PROXY": "127.0.0.1"}
    cases = {}

    def normalize(text):
        text = text.replace(str(scratch), "<scratch>").replace(str(stub.server_port), "<port>")
        return re.sub(r"(?:\[\d+\.\d+s\]|/temporary/[^/\s]+)", "<generated>", text)

    def run(case, command, *args, status=0, progress=False):
        argv = ([sys.executable, str(scripts_root / f"{command.replace('-', '_')}.py")]
                if scripts_root else [*prefix, command]) + list(map(str, args))
        stub.progress_seen.clear()
        with tempfile.TemporaryFile() as stderr:
            with subprocess.Popen(argv, cwd=outputs, env=env, stdout=subprocess.PIPE, stderr=stderr,
                                  text=True, encoding="utf-8", start_new_session=True) as process:
                lines = []

                def read_output():
                    for line in process.stdout:
                        lines.append(line)
                        if line.startswith(PROGRESS) and process.poll() is None:
                            stub.progress_seen.set()

                reader = Thread(target=read_output)
                reader.start()
                try:
                    code = process.wait(timeout=120)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, 9)
                    raise
                finally:
                    reader.join(timeout=5)
            stderr.seek(0)
            errors = stderr.read().decode()

        stdout = "".join(lines)
        assert code == status, f"{case}: exit {code}, expected {status}\n{stdout}\n{errors}"
        assert STUB_KEY not in stdout + errors, f"{case}: leaked credentials"
        if progress:
            assert stub.progress_seen.is_set(), f"{case}: no progress before exit"
        cases[case] = {"argv": [normalize(str(value)) for value in argv if str(value) != STUB_KEY],
                       "exit": code, "stdout": normalize(stdout), "stderr": normalize(errors),
                       "progress": [json.loads(line.removeprefix(PROGRESS)) for line in lines
                                    if line.startswith(PROGRESS)]}
        return stdout

    def vision(mode="success"):
        return ["--api-key", STUB_KEY, "--api-url", f"http://127.0.0.1:{stub.server_port}/{mode}/v1",
                "--model", "contract-vision"]

    if not scripts_root:
        assert f"crawler-ingest {VERSION}" in run("version", "--version")
        assert "pdf-to-md" in run("help", "--help")
        run("unknown", "not-a-command", status=2)

    run("pdf", "pdf-to-md", source / "sample.pdf", "boundary.md", "--with-images", "--images-dir", "pdf assets")
    assert "Boundary Fixture" in (outputs / "boundary.md").read_text()
    run("nested-pdf", "pipeline", source / "picture-page.pdf", "--output", "nested pdf.md",
        "--images-dir", "nested assets", *vision("gated"), progress=True)
    assert DESCRIPTION in (outputs / "nested pdf.md").read_text()
    run("nested-failure", "pipeline", source / "broken.pdf", "--output", "broken.md", status=1)

    for suffix in ("docx", "pptx", "xlsx"):
        command = f"{suffix}-to-md"
        document = source / f"embedded-images.{suffix}"
        run(f"{suffix}-plain", command, document, "--output", f"{suffix}-plain.md")
        run(f"{suffix}-extract", command, document, "--output", f"{suffix}-extract.md",
            "--images-dir", f"{suffix} assets")
        assert list((outputs / f"{suffix} assets").rglob("*.png")), suffix
        run(f"{suffix}-describe", command, document, "--output", f"{suffix}-describe.md",
            "--describe-images", "--report", f"{suffix}-report.json", *vision("gated"), progress=True)
        report = json.loads((outputs / f"{suffix}-report.json").read_text())
        assert report["status"] == "success" and not report["errors"] and report["described_assets"] == 3, report
        assert "representative chart" in (outputs / f"{suffix}-describe.md").read_text(), suffix

    for mode in ("extract", "describe"):
        flags = ["--images-dir", "identifier assets"] if mode == "extract" else ["--describe-images", *vision()]
        run(f"long-id-{mode}", "xlsx-to-md", source / "identifiers.xlsx", "--output", f"id-{mode}.md", *flags)
        # The historical source pin predates the long-identifier fix.
        if not scripts_root or scripts_root == ROOT:
            assert IDENTIFIER in (outputs / f"id-{mode}.md").read_text()

    run("xls", "xlsx-to-md", source / "legacy-ledger.xls", "--output", "xls.md")
    assert "Legacy office ledger" in (outputs / "xls.md").read_text()
    run("csv", "xlsx-to-md", source / "ledger.csv", "--output", "csv.md")
    assert "CSV Ledger" in (outputs / "csv.md").read_text()
    run("office-folder", "docx-to-md", "--input-folder", source, "--output-folder", "office folder",
        "--describe-images", "--report-folder", "folder reports", *vision())
    assert (outputs / "office folder/embedded-images.md").exists()
    assert list((outputs / "folder reports").rglob("*.json"))

    run("ping", "image-to-text", "--ping", *vision())
    run("malformed-flags", "docx-to-md", source / "embedded-images.docx",
        "--images-dir", "invalid extract", "--describe-images", status=2)

    for failure, expected_code in [("failure", "description_error"), ("timeout", "timeout")]:
        (outputs / f"{failure}.md").write_text("prior output")
        run(failure, "office-pipeline", source / "embedded-images.docx", "--output", f"{failure}.md",
            "--report", f"{failure}.json", "--request-timeout", "0.25", *vision(failure), status=1)
        report = json.loads((outputs / f"{failure}.json").read_text())
        assert report["status"] == "failed"
        assert any(error["code"] == expected_code for error in report["errors"]), report
        assert (outputs / f"{failure}.md").read_text() == "prior output"

    artifacts = {}
    for path in sorted(p for p in outputs.rglob("*") if p.is_file()):
        relative = str(path.relative_to(outputs))
        if path.suffix in {".md", ".json", ".txt"}:
            artifacts[relative] = normalize(path.read_text())
            assert STUB_KEY not in artifacts[relative], f"{relative}: leaked credentials"
        else:
            artifacts[relative] = sha256(path.read_bytes()).hexdigest()
    return {"cases": cases, "artifacts": artifacts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--binary", type=Path)
    selection.add_argument("--source", type=Path, help="Directory containing the direct Python entry points")
    selection.add_argument("--cli", action="store_true", help="Run the source CLI entry point")
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--compare", type=Path, help="Compare conversion outputs and progress against a source recording")
    args = parser.parse_args()
    stub = ThreadingHTTPServer(("127.0.0.1", 0), VisionStub)
    stub.progress_seen = Event()
    thread = Thread(target=stub.serve_forever, daemon=True)
    thread.start()
    try:
        with tempfile.TemporaryDirectory(prefix="crawler-ingest-contract-") as work:
            prefix = [str(args.binary.resolve())] if args.binary else [sys.executable, str(ROOT / "crawler_ingest_cli.py")]
            results = contract(prefix, args.source.resolve() if args.source else None, Path(work), stub, bool(args.binary))
    finally:
        stub.shutdown()
        stub.server_close()
    args.record.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")
    if args.compare:
        expected = json.loads(args.compare.read_text())
        assert expected["artifacts"].keys() == results["artifacts"].keys(), "artifact paths differ"
        for path, content in expected["artifacts"].items():
            assert content == results["artifacts"][path], f"artifact differs from source: {path}"
        for name, case in expected["cases"].items():
            assert case["exit"] == results["cases"][name]["exit"], f"exit differs from source: {name}"
            assert case["progress"] == results["cases"][name]["progress"], f"progress differs from source: {name}"
    print(f"Checked {len(results['cases'])} cases and captured {len(results['artifacts'])} artifacts")


if __name__ == "__main__":
    main()
