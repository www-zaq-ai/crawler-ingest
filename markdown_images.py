"""Small source-span reader for inline Markdown images emitted by converters.

Handles escaped/nested alt brackets, balanced destinations, angle destinations
and optional titles. It deliberately does not resolve reference-style images.
"""
from dataclasses import dataclass
import hashlib
import re
import uuid


@dataclass(frozen=True)
class MarkdownImage:
    start: int
    end: int
    alt: str
    url: str


def _digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


class SpreadsheetTables:
    """Keep rendered spreadsheet cells opaque while processing worksheet drawings."""

    def __init__(self):
        self.prefix = uuid.uuid4().hex
        self.tables = []

    def protect(self, table):
        token = f'{self.prefix}-{len(self.tables)}-table'
        self.tables.append(table)
        return token

    def restore(self, markdown):
        return re.sub(self.prefix + r'-(\d+)-table',
                      lambda match: self.tables[int(match[1])], markdown)

    def fingerprints(self):
        """Index table digests by first line so later injection can locate them."""
        fingerprints = {}
        for table in self.tables:
            if table:
                # Markdown is read in universal newline mode during injection.
                table = table.replace('\r\n', '\n').replace('\r', '\n')
                first_line = _digest(table.partition('\n')[0])
                fingerprints.setdefault(first_line, {})[_digest(table)] = len(table)
        return fingerprints

    def protect_markdown(self, markdown, fingerprints):
        """Find complete tables by content, including after in-place injection."""
        pieces = []
        start = cursor = 0
        for line in markdown.split('\n'):
            if start >= cursor:
                matches = fingerprints.get(_digest(line), {})
                if isinstance(matches, dict):
                    # A table can include all rows of a shorter table.
                    candidates = sorted(((length, digest) for digest, length in matches.items()
                                         if type(length) is int and 0 < length <= len(markdown) - start),
                                        reverse=True)
                    for length, digest in candidates:
                        end = start + length
                        table = markdown[start:end]
                        if _digest(table) == digest:
                            pieces.extend((markdown[cursor:start], self.protect(table)))
                            cursor = end
                            break
            start += len(line) + 1
        pieces.append(markdown[cursor:])
        return ''.join(pieces)


def unescape(text):
    return re.sub(r'\\([!"#$%&\'()*+,\-./:;<=>?@\[\]\\^_`{|}~])', r'\1', text)


def escape_text(text):
    """Literal text, safe in a Markdown heading, alt label or table cell."""
    import html
    text = html.escape(str(text), quote=False)
    text = re.sub(r'([\\`*{}\[\]()#+.!_|>\-])', r'\\\1', text)
    return text.replace('\r\n', '\n').replace('\r', '\n').replace('\n', ' ')


def iter_images(text):
    i = 0
    fence = None
    while i < len(text):
        # Converter text may itself contain examples in fenced/inline code.
        if i == 0 or text[i - 1] == '\n':
            line_end = text.find('\n', i)
            line = text[i:line_end if line_end >= 0 else len(text)]
            marker = re.match(r' {0,3}(`{3,}|~{3,})', line)
            if marker:
                token = marker.group(1)
                if fence is None:
                    fence = token
                elif token[0] == fence[0] and len(token) >= len(fence):
                    fence = None
                i += len(line) + 1
                continue
            if fence:
                i += len(line) + 1
                continue
        if text[i] == '\\':
            i += 2
            continue
        if text[i] == '`':
            run = re.match(r'`+', text[i:]).group()
            close = text.find(run, i + len(run))
            i = close + len(run) if close >= 0 else i + len(run)
            continue
        if not text.startswith('![', i):
            i += 1
            continue
        j, depth = i + 2, 1
        while j < len(text) and depth:
            if text[j] == '\\':
                j += 2
                continue
            if text[j] == '[':
                depth += 1
            elif text[j] == ']':
                depth -= 1
            j += 1
        if depth or j >= len(text) or text[j] != '(':
            i += 2
            continue
        alt = unescape(text[i + 2:j - 1])
        k = j + 1
        while k < len(text) and text[k].isspace():
            k += 1
        start_url = k
        if k < len(text) and text[k] == '<':
            k += 1
            while k < len(text) and text[k] != '>':
                k += 2 if text[k] == '\\' else 1
            if k >= len(text):
                i += 2
                continue
            url = text[start_url + 1:k]
            k += 1
        else:
            balance = 0
            while k < len(text):
                c = text[k]
                if c == '\\':
                    k += 2
                    continue
                if c == '(':
                    balance += 1
                elif c == ')':
                    if balance == 0:
                        break
                    balance -= 1
                elif c.isspace() and balance == 0:
                    break
                k += 1
            url = text[start_url:k]
        # Consume optional title, without confusing parentheses within it.
        while k < len(text) and text[k].isspace():
            k += 1
        if k < len(text) and text[k] in '\"\'':
            quote = text[k]
            k += 1
            while k < len(text) and text[k] != quote:
                k += 2 if text[k] == '\\' else 1
            k += 1
            while k < len(text) and text[k].isspace():
                k += 1
        if k < len(text) and text[k] == ')':
            yield MarkdownImage(i, k + 1, alt, unescape(url))
            i = k + 1
        else:
            i += 2
