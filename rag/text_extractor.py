"""Text extraction and cleaning for PDF, DOCX, TXT, MD, and HTML documents."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from bs4 import BeautifulSoup
from docx import Document as DocxDocument
from pypdf import PdfReader


@dataclass
class ExtractedPage:
    """Extracted text segment with optional page number."""

    text: str
    page_number: int | None = None


_ARABIC_DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670]")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")


def clean_text(text: str) -> str:
    """Clean extracted text while preserving numbered troubleshooting steps and structure."""
    if not text:
        return ""
    # Normalize line endings and remove zero-width characters
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = cleaned.replace("\u200b", "").replace("\ufeff", "")
    # Remove Arabic diacritics (tashkeel) for cleaner indexing while keeping letters intact
    cleaned = _ARABIC_DIACRITICS_RE.sub("", cleaned)
    # Collapse excessive horizontal spaces per line
    lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in cleaned.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def normalize_for_search(text: str) -> str:
    """Normalize English and Arabic text for keyword/BM25 matching."""
    if not text:
        return ""
    text = clean_text(text).lower()
    # Standardize Arabic Alef variants and Teh Marbuta / Alef Maksura for search matching
    text = re.sub(r"[إأآا]", "ا", text)
    text = text.replace("ى", "ي").replace("ة", "ه")
    return text


def detect_text_language(text: str) -> str:
    """Detect whether text is primarily English ('en'), Arabic ('ar'), or 'mixed'."""
    arabic_chars = len(re.findall(r"[\u0600-\u06FF]", text))
    latin_chars = len(re.findall(r"[A-Za-z]", text))
    total = arabic_chars + latin_chars
    if total == 0:
        return "en"
    ar_ratio = arabic_chars / total
    if ar_ratio >= 0.7:
        return "ar"
    if ar_ratio <= 0.15:
        return "en"
    return "mixed"


def extract_from_pdf(path: Path) -> list[ExtractedPage]:
    """Extract text page by page from a PDF file."""
    reader = PdfReader(str(path))
    pages: list[ExtractedPage] = []
    for idx, page in enumerate(reader.pages, start=1):
        raw = page.extract_text() or ""
        cleaned = clean_text(raw)
        if cleaned:
            pages.append(ExtractedPage(text=cleaned, page_number=idx))
    return pages


def extract_from_docx(path: Path) -> list[ExtractedPage]:
    """Extract paragraphs and table rows from a Word (.docx) file."""
    doc = DocxDocument(str(path))
    parts: list[str] = []
    for para in doc.paragraphs:
        if para.text.strip():
            parts.append(para.text.strip())
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    cleaned = clean_text("\n".join(parts))
    return [ExtractedPage(text=cleaned, page_number=None)] if cleaned else []


def extract_from_html(html_content: str) -> list[ExtractedPage]:
    """Extract main readable text from HTML content."""
    soup = BeautifulSoup(html_content, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    cleaned = clean_text(text)
    return [ExtractedPage(text=cleaned, page_number=None)] if cleaned else []


def extract_from_plain_text(content: str) -> list[ExtractedPage]:
    """Extract and clean Markdown or plain text content."""
    cleaned = clean_text(content)
    return [ExtractedPage(text=cleaned, page_number=None)] if cleaned else []


def extract_pages(path: Path) -> list[ExtractedPage]:
    """Dispatch text extraction based on file extension."""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return extract_from_pdf(path)
    if suffix == ".docx":
        return extract_from_docx(path)
    if suffix in {".html", ".htm"}:
        return extract_from_html(path.read_text(encoding="utf-8", errors="replace"))
    if suffix in {".txt", ".md", ".markdown"}:
        return extract_from_plain_text(path.read_text(encoding="utf-8", errors="replace"))
    raise ValueError(f"Unsupported document format: {suffix}")


def extract_from_pages_iterable(pages: Iterable[ExtractedPage]) -> str:
    """Join extracted pages into a single string for hashing or preview."""
    return "\n\n".join(p.text for p in pages if p.text)
