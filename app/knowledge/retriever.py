"""TF-IDF + Cosine Similarity information retrieval over chunked retail knowledge documents."""

from pathlib import Path
import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sqlalchemy.orm import Session

from app.config import settings
from app.knowledge.chunker import ingest_knowledge_corpus
from app.models import KnowledgeChunk, KnowledgeDocument


_RETRIEVER_CACHE: dict | None = None
MIN_RELEVANCE_SCORE = 0.08


def build_or_load_rag_index(db: Session, force_rebuild: bool = False) -> dict:
    """Build or load TF-IDF matrix over KnowledgeChunk rows."""
    global _RETRIEVER_CACHE
    if _RETRIEVER_CACHE is not None and not force_rebuild:
        return _RETRIEVER_CACHE

    ingest_knowledge_corpus(db)
    index_path = Path(settings.rag_index_path)

    rows = (
        db.query(KnowledgeChunk, KnowledgeDocument)
        .join(KnowledgeDocument, KnowledgeChunk.document_id == KnowledgeDocument.id)
        .order_by(KnowledgeChunk.id.asc())
        .all()
    )

    if not rows:
        raise RuntimeError("No knowledge chunks found to index.")

    corpus_texts = [f"{doc.title} {chunk.section_heading} {chunk.text}" for chunk, doc in rows]
    vectorizer = TfidfVectorizer(ngram_range=(1, 2), stop_words="english", min_df=1)
    matrix = vectorizer.fit_transform(corpus_texts)

    meta_rows = []
    sections_by_doc: dict[str, list[dict]] = {}
    for chunk, doc in rows:
        item = {
            "chunk_id": chunk.id,
            "doc_key": doc.doc_key,
            "doc_title": doc.title,
            "doc_category": doc.category,
            "chunk_strategy": chunk.chunk_strategy,
            "section_heading": chunk.section_heading,
            "text": chunk.text,
            "token_count": chunk.token_count,
        }
        meta_rows.append(item)
        if chunk.chunk_strategy == "section":
            sections_by_doc.setdefault(doc.doc_key, []).append(item)

    bundle = {
        "vectorizer": vectorizer,
        "matrix": matrix,
        "chunks": meta_rows,
        "sections_by_doc": sections_by_doc,
    }
    index_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, index_path)
    _RETRIEVER_CACHE = bundle
    return bundle


def clear_rag_cache() -> None:
    global _RETRIEVER_CACHE
    _RETRIEVER_CACHE = None


def _resolve_to_complete_section(item: dict, sections_by_doc: dict[str, list[dict]]) -> dict:
    """Map any sliding-window chunk back to its complete parent section so sentences are never clipped."""
    if item["chunk_strategy"] == "section":
        return dict(item)

    candidates = sections_by_doc.get(item["doc_key"], [])
    if not candidates:
        return dict(item)

    window_words = set(w.lower().strip(".,;:()[]{}") for w in item["text"].split() if len(w) > 3)
    best_sec = None
    best_overlap = -1
    for sec in candidates:
        sec_words = set(w.lower().strip(".,;:()[]{}") for w in f"{sec['section_heading']} {sec['text']}".split() if len(w) > 3)
        overlap = len(window_words & sec_words)
        if overlap > best_overlap:
            best_overlap = overlap
            best_sec = sec

    if best_sec is None:
        return dict(item)

    resolved = dict(best_sec)
    resolved["similarity_score"] = item.get("similarity_score", 0.0)
    resolved["chunk_strategy"] = f"sliding_overlap -> section"
    return resolved


def retrieve_relevant_chunks(
    db: Session,
    query: str,
    top_k: int = 4,
    min_score: float = MIN_RELEVANCE_SCORE,
) -> list[dict]:
    """Retrieve top-k complete policy sections ranked by TF-IDF cosine similarity above threshold."""
    bundle = build_or_load_rag_index(db)
    vectorizer: TfidfVectorizer = bundle["vectorizer"]
    matrix = bundle["matrix"]
    chunks = bundle["chunks"]
    sections_by_doc = bundle.get("sections_by_doc", {})

    q_vec = vectorizer.transform([query])
    sims = cosine_similarity(q_vec, matrix).flatten()
    ranked_indices = np.argsort(sims)[::-1]

    deduped: dict[tuple[str, str], dict] = {}
    for idx in ranked_indices:
        score = float(sims[int(idx)])
        if score < min_score:
            break

        raw_item = dict(chunks[int(idx)])
        raw_item["similarity_score"] = round(score, 4)
        resolved = _resolve_to_complete_section(raw_item, sections_by_doc)
        key = (resolved["doc_key"], resolved["section_heading"])

        if key not in deduped or resolved["similarity_score"] > deduped[key]["similarity_score"]:
            deduped[key] = resolved

        if len(deduped) >= top_k:
            break

    return sorted(deduped.values(), key=lambda x: x["similarity_score"], reverse=True)[:top_k]
