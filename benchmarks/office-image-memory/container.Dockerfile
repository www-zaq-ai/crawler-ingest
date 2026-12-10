FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
COPY requirements.lock /tmp/office-constraints.txt
RUN python -m pip install --no-cache-dir -c /tmp/office-constraints.txt 'markitdown[docx,pptx]==0.1.5' lxml==6.1.3 Pillow==12.1.1
WORKDIR /source
