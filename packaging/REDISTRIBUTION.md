# Redistribution notices

The archive carries the crawler-ingest license, the CPython license, and the notices from the installed Python distributions under `licenses/`. OpenDataLoader PDF includes its Apache-2.0 license, NOTICE, and third-party notices. PyInstaller ships the bootloader under its GPL exception. The bundled Eclipse Temurin runtime retains its module notices in `_internal/jdk4py/java-runtime/legal/`.

Sources for the redistributed Java runtime and its packaging are available on the [Temurin 25.0.2+10 release](https://github.com/adoptium/temurin25-binaries/releases/tag/jdk-25.0.2%2B10) and [jdk4py 25.0.2.1 release](https://pypi.org/project/jdk4py/25.0.2.1/). Keep the release corresponding to the installed wheel version available alongside any redistribution of that runtime.

`md_to_doc.py` remains a source command. Its PyMuPDF dependency has separate AGPL or commercial terms. `web_crawler.py` remains a source command and requires Playwright, Chromium, and the corresponding OS browser libraries. Neither command is included in the archive.
