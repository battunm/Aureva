"""Document chunking strategies: section-based and overlapping sliding-window chunking."""

from sqlalchemy.orm import Session

from app.knowledge.corpus import RETAIL_KNOWLEDGE_DOCUMENTS
from app.models import KnowledgeChunk, KnowledgeDocument


def chunk_by_sections(content: str) -> list[tuple[str, str]]:
    """Split markdown document into logical sections by '##' headings."""
    sections: list[tuple[str, str]] = []
    current_heading = "Overview"
    buffer: list[str] = []

    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            if buffer:
                text = "\n".join(buffer).strip()
                if text:
                    sections.append((current_heading, text))
                buffer = []
            current_heading = stripped[3:].strip()
        else:
            buffer.append(line)

    if buffer:
        text = "\n".join(buffer).strip()
        if text:
            sections.append((current_heading, text))

    return sections


def chunk_with_overlap(content: str, window_words: int = 55, overlap_words: int = 15) -> list[tuple[str, str]]:
    """Split document into overlapping word windows preserving context across boundaries."""
    clean_words = content.replace("## ", "").split()
    if not clean_words:
        return []

    chunks: list[tuple[str, str]] = []
    step = max(1, window_words - overlap_words)
    idx = 0
    chunk_num = 1
    while idx < len(clean_words):
        slice_words = clean_words[idx : idx + window_words]
        chunks.append((f"Window {chunk_num}", " ".join(slice_words)))
        if idx + window_words >= len(clean_words):
            break
        idx += step
        chunk_num += 1
    return chunks


def ingest_knowledge_corpus(db: Session) -> int:
    """Idempotently store knowledge documents and both section + overlapping chunks."""
    if db.query(KnowledgeChunk).count() > 0:
        return 0

    total_chunks = 0
    for doc_spec in RETAIL_KNOWLEDGE_DOCUMENTS:
        doc = db.query(KnowledgeDocument).filter(KnowledgeDocument.doc_key == doc_spec["doc_key"]).first()
        if not doc:
            doc = KnowledgeDocument(
                doc_key=doc_spec["doc_key"],
                title=doc_spec["title"],
                category=doc_spec["category"],
                content=doc_spec["content"],
            )
            db.add(doc)
            db.flush()

        # 1. Section-based chunks
        sec_chunks = chunk_by_sections(doc_spec["content"])
        for idx, (heading, text) in enumerate(sec_chunks):
            db.add(
                KnowledgeChunk(
                    document_id=doc.id,
                    chunk_strategy="section",
                    section_heading=heading,
                    chunk_index=idx,
                    text=text,
                    token_count=len(text.split()),
                )
            )
            total_chunks += 1

        # 2. Overlapping sliding-window chunks
        ov_chunks = chunk_with_overlap(doc_spec["content"], window_words=55, overlap_words=15)
        for idx, (heading, text) in enumerate(ov_chunks):
            db.add(
                KnowledgeChunk(
                    document_id=doc.id,
                    chunk_strategy="sliding_overlap",
                    section_heading=heading,
                    chunk_index=idx,
                    text=text,
                    token_count=len(text.split()),
                )
            )
            total_chunks += 1

    db.commit()
    return total_chunks
