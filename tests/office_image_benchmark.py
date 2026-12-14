"""Shared fresh-interpreter worker and fixture checks for Office image benchmarks."""

from pathlib import Path
import sys


def worker_command(repo, source, output):
    return [sys.executable, str(Path(__file__).resolve()), str(repo.resolve()),
            str(source), str(output)]


def converter_source_sha256(repo):
    from hashlib import sha256

    sources = [repo / "docx_to_md.py", repo / "pptx_to_md.py"]
    adapter = repo / "docx_images.py"
    if adapter.is_file():
        sources.append(adapter)
    return {path.name: sha256(path.read_bytes()).hexdigest() for path in sources}


def report_environment(extra_dependencies=()):
    from importlib.metadata import version
    import platform

    packages = ("markitdown", "mammoth", "python-pptx", "Pillow", "lxml", "markdownify")
    return {
        "python": sys.version,
        "platform": platform.platform(),
        "architecture": platform.machine(),
        "dependencies": {name: version(name) for name in (*packages, *extra_dependencies)},
    }


def assert_placements(markdown, occurrences):
    assert markdown.count("![") == occurrences, "Every image occurrence must survive conversion"
    position = 0
    for number in range(1, occurrences + 1):
        for marker in (f"Before image {number:03d}", f"![Alt image {number:03d}](",
                       f"After image {number:03d}"):
            assert markdown.count(marker) == 1, f"Expected one {marker!r}"
            index = markdown.find(marker, position)
            assert index >= 0, f"Unexpected placement of {marker!r}"
            position = index + len(marker)


def measure(repo, source, output):
    import importlib
    import resource
    import time

    module_name = f"{source.suffix[1:]}_to_md"
    sys.path.insert(0, str(repo))
    started = time.perf_counter()
    converter = importlib.import_module(module_name)
    success = converter.convert_file(source, output, quiet=True)
    elapsed = time.perf_counter() - started
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

    if not success:
        raise SystemExit("Conversion failed")
    origin = Path(converter.__file__).resolve()
    if origin != repo / f"{module_name}.py":
        raise SystemExit(f"Expected {module_name} from {repo}, imported {origin}")
    return {
        "peak_rss_mib": peak / (1024**2 if sys.platform == "darwin" else 1024),
        "elapsed_seconds_including_import": elapsed,
    }


if __name__ == "__main__":
    import json

    print(json.dumps(measure(*(Path(argument) for argument in sys.argv[1:]))))
