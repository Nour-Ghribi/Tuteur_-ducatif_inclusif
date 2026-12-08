"""Text extraction from uploaded course files: PDF, Word (.docx), plain text and Markdown.

Pure Python on purpose (pypdf, zipfile, ElementTree): no native library to install or to trust
with untrusted files. Every file is checked against its declared type before it is parsed, and
the parsers are bounded (pages, uncompressed size) so a crafted file cannot exhaust the server.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree

MAX_PAGES = 1000
MAX_DOCX_XML_BYTES = 30 * 1024 * 1024
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
}


class ExtractionError(Exception):
    """The file cannot be read; ``code`` is shown to the user (translated by the UI)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ExtractedPage:
    number: int | None  # 1-based; None when the format has no pages (Word, text)
    text: str


def extension_of(filename: str) -> str:
    dot = filename.rfind(".")
    return filename[dot:].lower() if dot >= 0 else ""


def extract_pages(filename: str, data: bytes) -> list[ExtractedPage]:
    extension = extension_of(filename)
    if extension == ".pdf":
        return _pdf(data)
    if extension == ".docx":
        return _docx(data)
    if extension in (".txt", ".md"):
        return [ExtractedPage(None, _plain_text(data))]
    raise ExtractionError("unsupported_format")


def _pdf(data: bytes) -> list[ExtractedPage]:
    if not data.startswith(b"%PDF"):
        raise ExtractionError("not_a_pdf")
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ExtractionError("encrypted_pdf")
        if len(reader.pages) > MAX_PAGES:
            raise ExtractionError("too_many_pages")
        return [
            ExtractedPage(number, (page.extract_text() or "").strip())
            for number, page in enumerate(reader.pages, start=1)
        ]
    except ExtractionError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError) as exc:
        raise ExtractionError("unreadable_file") from exc


def _docx(data: bytes) -> list[ExtractedPage]:
    if not data.startswith(b"PK\x03\x04"):
        raise ExtractionError("not_a_docx")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML_BYTES:  # zip bomb
                raise ExtractionError("file_too_large")
            root = ElementTree.fromstring(archive.read(info))
    except ExtractionError:
        raise
    except (KeyError, zipfile.BadZipFile, ElementTree.ParseError) as exc:
        raise ExtractionError("unreadable_file") from exc
    paragraphs = []
    for paragraph in root.iter(f"{_W}p"):
        text = "".join(node.text or "" for node in paragraph.iter(f"{_W}t"))
        if text.strip():
            paragraphs.append(text.strip())
    return [ExtractedPage(None, "\n\n".join(paragraphs))]


def _plain_text(data: bytes) -> str:
    if b"\x00" in data[:8192]:
        raise ExtractionError("not_a_text_file")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding).strip()
        except UnicodeDecodeError:
            continue
    raise ExtractionError("not_a_text_file")
