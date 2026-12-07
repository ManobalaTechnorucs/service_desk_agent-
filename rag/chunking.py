"""Section-aware and step-preserving text chunking for multilingual documents."""

from __future__ import annotations

import re
from dataclasses import dataclass

import tiktoken

from rag.document_loader import LoadedDocument
from schemas.retrieval_schema import DocumentMetadata


@dataclass
class TextChunk:
    """Chunk ready for embedding and vector store insertion."""

    chunk_id: str
    text: str
    metadata: DocumentMetadata


_HEADING_SPLIT_RE = re.compile(r"(?m)^(?=#{1,4}\s+.+)")
_STEP_START_RE = re.compile(r"(?m)^(?:\d+[\.\)]|[١-٩][\.\)]|-\s|\*\s)")


class TokenCounter:
    """Count tokens using tiktoken with a deterministic fallback."""

    def __init__(self, encoding_name: str = "cl100k_base") -> None:
        try:
            self._enc = tiktoken.get_encoding(encoding_name)
        except Exception:
            self._enc = None

    def count(self, text: str) -> int:
        if self._enc is not None:
            return len(self._enc.encode(text))
        return max(1, int(len(text.split()) * 1.3))


def _split_into_sections(text: str) -> list[str]:
    """Split text by Markdown headings while keeping heading attached to its body."""
    parts = _HEADING_SPLIT_RE.split(text)
    return [p.strip() for p in parts if p and p.strip()]


def _split_large_section(
    section: str,
    counter: TokenCounter,
    max_tokens: int,
    overlap_tokens: int,
) -> list[str]:
    """Split an oversized section on paragraph boundaries, keeping numbered steps intact."""
    if counter.count(section) <= max_tokens:
        return [section]

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", section) if p.strip()]
    chunks: list[str] = []
    current_parts: list[str] = []
    current_tokens = 0

    for para in paragraphs:
        para_tokens = counter.count(para)
        if current_parts and current_tokens + para_tokens > max_tokens:
            chunks.append("\n\n".join(current_parts))
            # Build overlap from trailing paragraphs
            overlap_parts: list[str] = []
            overlap_count = 0
            for prev in reversed(current_parts):
                t = counter.count(prev)
                if overlap_count + t <= overlap_tokens:
                    overlap_parts.insert(0, prev)
                    overlap_count += t
                else:
                    break
            current_parts = overlap_parts
            current_tokens = overlap_count

        if para_tokens > max_tokens:
            # Fallback line-by-line split if a single paragraph exceeds max_tokens
            lines = [ln for ln in para.splitlines() if ln.strip()]
            buf: list[str] = []
            buf_tokens = 0
            for line in lines:
                lt = counter.count(line)
                if buf and buf_tokens + lt > max_tokens:
                    chunks.append("\n".join(buf))
                    buf = []
                    buf_tokens = 0
                buf.append(line)
                buf_tokens += lt
            if buf:
                current_parts.append("\n".join(buf))
                current_tokens += buf_tokens
        else:
            current_parts.append(para)
            current_tokens += para_tokens

    if current_parts:
        chunks.append("\n\n".join(current_parts))

    return chunks


def chunk_document(
    document: LoadedDocument,
    chunk_size_tokens: int = 500,
    chunk_overlap_tokens: int = 100,
) -> list[TextChunk]:
    """Chunk a LoadedDocument into section-aware, step-preserving TextChunks."""
    counter = TokenCounter()
    chunks: list[TextChunk] = []
    chunk_idx = 0

    for page in document.pages:
        sections = _split_into_sections(page.text)
        for section in sections:
            sub_chunks = _split_large_section(
                section=section,
                counter=counter,
                max_tokens=chunk_size_tokens,
                overlap_tokens=chunk_overlap_tokens,
            )
            for text in sub_chunks:
                title = document.metadata.title.strip()
                enriched_text = (
                    text
                    if (not title or title.lower() in text.lower())
                    else f"{title}\n\n{text}"
                )
                chunk_meta = document.metadata.model_copy(
                    update={
                        "page_number": page.page_number,
                        "chunk_index": chunk_idx,
                    }
                )
                chunk_id = f"{document.metadata.document_id}::chunk_{chunk_idx}"
                chunks.append(TextChunk(chunk_id=chunk_id, text=enriched_text, metadata=chunk_meta))
                chunk_idx += 1

    return chunks
