"""Converts retrieved knowledge chunks into the EvidenceReference schema used
throughout the compliance pipeline and the visible PDF."""

from app.agent.schemas import EvidenceReference, TrustNamespace
from app.retrieval.hybrid_search import RetrievedChunk

_EXCERPT_MAX_CHARS = 220


def chunk_to_evidence(chunk: RetrievedChunk) -> EvidenceReference:
    section = chunk.subsection_heading or chunk.section_heading
    excerpt = chunk.chunk_text.strip().replace("\n", " ")
    if len(excerpt) > _EXCERPT_MAX_CHARS:
        excerpt = excerpt[:_EXCERPT_MAX_CHARS].rsplit(" ", 1)[0] + "..."
    return EvidenceReference(
        source_file=chunk.source_file,
        page_number=chunk.page_number,
        section=section,
        excerpt=excerpt,
        relevance_score=chunk.score,
        trust_namespace=TrustNamespace(chunk.trust_namespace),
        document_version=chunk.document_version,
    )
