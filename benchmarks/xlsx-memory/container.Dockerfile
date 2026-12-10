FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
RUN python -m pip install --no-cache-dir openpyxl==3.1.5 numpy==2.5.3 lxml==6.1.3
WORKDIR /source
