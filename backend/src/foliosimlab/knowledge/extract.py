"""Text extraction (stdlib only) into normalised sections.

HTML/XHTML: headings ``h1``-``h6`` start a section; block elements become lines; whitespace is
collapsed. Plain text: form feeds separate pages (one section per page). PDF is **not supported**
(no permissively licensed PDF dependency is installed); it is rejected with a visible key.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from html.parser import HTMLParser

HTML_TYPES = {"text/html", "application/xhtml+xml"}
TEXT_TYPES = {"text/plain"}
SUFFIX_TYPES = {
    ".html": "text/html", ".htm": "text/html", ".xhtml": "application/xhtml+xml",
    ".txt": "text/plain",
}  # fmt: skip
SKIP = {"script", "style", "head", "template"}
BLOCK = {
    "p", "div", "br", "li", "ul", "ol", "tr", "table", "section", "article", "pre",
    "blockquote", "header", "footer", "caption", "dt", "dd", "hr",
}  # fmt: skip
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


class ExtractError(ValueError):
    """Carries a message key (``knowledge.*``)."""


@dataclass(frozen=True)
class RawSection:
    heading: str | None
    text: str


def media_type_for(name: str, explicit: str | None = None) -> str:
    mt = explicit or SUFFIX_TYPES.get(name[name.rfind(".") :].lower() if "." in name else "")
    if mt == "application/pdf" or name.lower().endswith(".pdf"):
        raise ExtractError("knowledge.pdf_not_supported")
    if mt not in HTML_TYPES | TEXT_TYPES:
        raise ExtractError("knowledge.media_type_unsupported")
    return mt


def decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ExtractError("knowledge.decode_failed") from exc


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).replace("\xa0", " ")


class _Html(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.sections: list[RawSection] = []
        self.title = ""
        self._skip = 0
        self._in_title = False
        self._heading = False
        self._head_buf: list[str] = []
        self._cur_heading: str | None = None
        self._lines: list[str] = []
        self._buf: list[str] = []

    def _flush_line(self) -> None:
        line = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        self._buf = []
        if line:
            self._lines.append(line)

    def _close_section(self) -> None:
        self._flush_line()
        if self._lines:
            self.sections.append(RawSection(self._cur_heading, "\n".join(self._lines)))
        self._lines = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
        if tag in SKIP:
            self._skip += 1
        elif tag in HEADINGS:
            self._close_section()
            self._heading = True
            self._head_buf = []
        elif tag in BLOCK:
            self._flush_line()
        elif tag in {"td", "th"}:
            self._buf.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if tag in SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in HEADINGS and self._heading:
            self._heading = False
            head = re.sub(r"\s+", " ", "".join(self._head_buf)).strip()
            self._cur_heading = head or None
            if head:
                self._lines.append(head)
        elif tag in BLOCK:
            self._flush_line()

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        if self._skip:
            return
        (self._head_buf if self._heading else self._buf).append(_norm(data))

    def finish(self) -> list[RawSection]:
        self.close()
        self._close_section()
        return self.sections


def extract(data: bytes, media_type: str) -> tuple[str | None, list[RawSection]]:
    """Return ``(document title or None, sections)``; no text at all is an error."""
    text = decode(data)
    title: str | None = None
    if media_type in HTML_TYPES:
        parser = _Html()
        parser.feed(text)
        sections = parser.finish()
        title = re.sub(r"\s+", " ", parser.title).strip() or None
    else:
        norm = _norm(text).replace("\r\n", "\n").replace("\r", "\n")
        sections = []
        for page in norm.split("\f"):
            body = "\n".join(line.rstrip() for line in page.split("\n")).strip()
            if body:
                sections.append(RawSection(None, body))
    if not sections:
        raise ExtractError("knowledge.empty_document")
    return title, sections
