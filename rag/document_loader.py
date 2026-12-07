"""Document loader supporting local files and approved IT troubleshooting URLs."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx
import structlog

from rag.text_extractor import (
    ExtractedPage,
    detect_text_language,
    extract_from_html,
    extract_from_pages_iterable,
    extract_pages,
)
from schemas.retrieval_schema import DocumentMetadata

logger = structlog.get_logger(__name__)

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".markdown", ".html", ".htm"}


@dataclass
class LoadedDocument:
    """A loaded document with extracted pages and normalized metadata."""

    metadata: DocumentMetadata
    pages: list[ExtractedPage]


def compute_content_hash(text: str) -> str:
    """Return SHA-256 hex digest of normalized document content."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _parse_frontmatter(raw_text: str) -> tuple[dict[str, str], str]:
    """Parse optional YAML-like frontmatter block at the top of Markdown/TXT files."""
    if not raw_text.startswith("---"):
        return {}, raw_text
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", raw_text, flags=re.DOTALL)
    if not match:
        return {}, raw_text
    header_block, body = match.group(1), match.group(2)
    meta: dict[str, str] = {}
    for line in header_block.splitlines():
        if ":" in line:
            key, val = line.split(":", 1)
            meta[key.strip().lower()] = val.strip().strip('"').strip("'")
    return meta, body


def _infer_language_from_path(path: Path, text: str) -> str:
    parts = [p.lower() for p in path.parts]
    if "arabic" in parts or "ar" in parts:
        return "ar"
    if "english" in parts or "en" in parts:
        return "en"
    return detect_text_language(text)


class DocumentLoader:
    """Loads local knowledge base documents and approved IT troubleshooting URLs."""

    def __init__(self, approved_domains: list[str] | None = None) -> None:
        self.approved_domains = {d.lower() for d in (approved_domains or [])}

    def load_file(self, path: Path) -> LoadedDocument:
        """Load a single local file into a LoadedDocument."""
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(f"Document not found: {path}")
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            raise ValueError(f"Unsupported file type: {path.suffix}")

        frontmatter: dict[str, str] = {}
        if path.suffix.lower() in {".md", ".markdown", ".txt"}:
            raw = path.read_text(encoding="utf-8", errors="replace")
            frontmatter, body = _parse_frontmatter(raw)
            if frontmatter:
                from rag.text_extractor import extract_from_plain_text

                pages = extract_from_plain_text(body)
            else:
                pages = extract_pages(path)
        else:
            pages = extract_pages(path)

        full_text = extract_from_pages_iterable(pages)
        if not full_text:
            raise ValueError(f"No extractable text found in {path}")

        content_hash = compute_content_hash(full_text)
        doc_id = frontmatter.get("document_id") or f"DOC-{path.stem.upper()}"
        title = frontmatter.get("title") or path.stem.replace("_", " ").replace("-", " ").title()
        language = frontmatter.get("language") or _infer_language_from_path(path, full_text)
        if language not in {"en", "ar", "mixed"}:
            language = detect_text_language(full_text)

        access_raw = frontmatter.get("access_groups", "all_employees")
        access_groups = [g.strip() for g in access_raw.split(",") if g.strip()] or ["all_employees"]
        approved = frontmatter.get("approved", "true").lower() != "false"

        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).date().isoformat()
        metadata = DocumentMetadata(
            document_id=doc_id,
            title=title,
            source_url=frontmatter.get("source_url", ""),
            source_path=str(path.resolve()),
            language=language,  # type: ignore[arg-type]
            category=frontmatter.get("category", "General"),
            subcategory=frontmatter.get("subcategory", "General"),
            last_updated=frontmatter.get("last_updated", mtime),
            content_hash=content_hash,
            access_groups=access_groups,
            approved=approved,
        )
        return LoadedDocument(metadata=metadata, pages=pages)

    def load_directory(self, root_dir: Path) -> list[LoadedDocument]:
        """Recursively load all supported documents in a directory."""
        if not root_dir.exists():
            logger.warning("knowledge_base_directory_missing", path=str(root_dir))
            return []

        docs: list[LoadedDocument] = []
        for file_path in sorted(root_dir.rglob("*")):
            if file_path.is_file() and file_path.suffix.lower() in SUPPORTED_EXTENSIONS:
                try:
                    docs.append(self.load_file(file_path))
                except Exception as exc:
                    logger.error("document_load_failed", path=str(file_path), error=str(exc))
        return docs

    async def load_url(
        self,
        url: str,
        *,
        document_id: str | None = None,
        title: str | None = None,
        category: str = "Web KB",
        access_groups: list[str] | None = None,
    ) -> LoadedDocument:
        """Fetch and extract an approved IT troubleshooting webpage."""
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"Invalid URL: {url}")
        if self.approved_domains and parsed.netloc.lower() not in self.approved_domains:
            raise PermissionError(f"Domain '{parsed.netloc}' is not in approved_domains")

        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.get(url)
            resp.raise_for_status()

        pages = extract_from_html(resp.text)
        full_text = extract_from_pages_iterable(pages)
        if not full_text:
            raise ValueError(f"No extractable text found at URL: {url}")

        slug = re.sub(r"[^A-Za-z0-9]+", "-", parsed.path).strip("-") or "index"
        metadata = DocumentMetadata(
            document_id=document_id or f"WEB-{slug.upper()[:40]}",
            title=title or parsed.netloc + parsed.path,
            source_url=url,
            source_path=url,
            language=detect_text_language(full_text),  # type: ignore[arg-type]
            category=category,
            last_updated=datetime.now(timezone.utc).date().isoformat(),
            content_hash=compute_content_hash(full_text),
            access_groups=access_groups or ["all_employees"],
            approved=True,
        )
        return LoadedDocument(metadata=metadata, pages=pages)
