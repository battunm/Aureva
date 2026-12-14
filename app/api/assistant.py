"""Knowledge intelligence, RAG retrieval, Knowledge Graph, and Assistant endpoints."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.knowledge.assistant import answer_business_query
from app.knowledge.graph import query_graph_context
from app.models import KnowledgeChunk, KnowledgeDocument, User
from app.schemas import AssistantQueryRequest
from app.security import get_current_user


router = APIRouter(prefix="/api", tags=["Knowledge & Assistant"])


@router.post("/assistant/query")
def assistant_query(
    payload: AssistantQueryRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return answer_business_query(
        db,
        query=payload.query,
        user=user,
        product_id=payload.product_id,
        region_id=payload.region_id,
        segment_id=payload.segment_id,
        top_k=payload.top_k,
    )


@router.get("/knowledge/graph")
def knowledge_graph(
    q: str = Query(default="Mumbai Electronics Diwali"),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return query_graph_context(db, q)


@router.get("/knowledge/documents")
def knowledge_documents(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    docs = db.query(KnowledgeDocument).order_by(KnowledgeDocument.id.asc()).all()
    results = []
    for d in docs:
        sec_cnt = (
            db.query(KnowledgeChunk)
            .filter(KnowledgeChunk.document_id == d.id, KnowledgeChunk.chunk_strategy == "section")
            .count()
        )
        ov_cnt = (
            db.query(KnowledgeChunk)
            .filter(KnowledgeChunk.document_id == d.id, KnowledgeChunk.chunk_strategy == "sliding_overlap")
            .count()
        )
        results.append(
            {
                "id": d.id,
                "doc_key": d.doc_key,
                "title": d.title,
                "category": d.category,
                "section_chunks": sec_cnt,
                "overlap_chunks": ov_cnt,
            }
        )
    return results
