from __future__ import annotations

from dataclasses import dataclass, field
from langsmith import traceable

from core.config import Settings, logger
from core.state import SourceCitation
from agents.retriever import retrieve_context, retrieve_sources, retrieve_sources_with_mode

_DEFAULT_RETRIEVE_SOURCES = retrieve_sources


@dataclass(frozen=True)
class RetrievalResult:
    context: str
    sources: list[SourceCitation] = field(default_factory=list)
    best_score: float | None = None
    retrieval_mode: str = "none"


ABSTENTION_MESSAGES = {
    "medical": (
        "No reliable source was found in the knowledge base for this medical question. "
        "Please consult a qualified doctor for guidance about your situation."
    ),
    "legal": (
        "No reliable source was found in the knowledge base for this legal question. "
        "Please consult a qualified lawyer for advice about your situation."
    ),
}


def abstention_message(domain: str) -> str:
    return ABSTENTION_MESSAGES.get(
        str(domain),
        "No reliable source was found in the knowledge base. Please consult a qualified professional.",
    )


def get_best_score(retrieval: RetrievalResult) -> float | None:
    """Return the highest source score, or None when no scored source exists."""
    if retrieval.best_score is not None:
        return retrieval.best_score
    scores = [float(source.score) for source in retrieval.sources if source.score is not None]
    return max(scores) if scores else None


def _infer_retrieval_mode(sources: list[SourceCitation]) -> str:
    """Legacy fallback for mocked results lacking an explicit mode."""
    if not sources:
        return "none"
    scores = [float(source.score) for source in sources if source.score is not None]
    # Keyword fallback scores are integer overlap counts; vector scores are
    # rounded similarity values.
    if scores and all(score.is_integer() for score in scores):
        return "keyword"
    return "vector"


def get_retrieval_mode(retrieval: RetrievalResult) -> str:
    mode = getattr(retrieval, "retrieval_mode", "none") or "none"
    if mode in {"vector", "keyword"}:
        return mode
    return _infer_retrieval_mode(getattr(retrieval, "sources", []))


def is_retrieval_grounded(retrieval: RetrievalResult, settings: Settings) -> bool:
    """True only when retrieval is enabled, has sources, and meets the mode threshold."""
    if not settings.enable_retriever:
        return False
    best_score = get_best_score(retrieval)
    if not retrieval.sources or best_score is None:
        return False
    mode = get_retrieval_mode(retrieval)
    if mode == "keyword":
        return best_score >= settings.retrieval_min_keyword_overlap
    return best_score >= settings.retrieval_min_score


@traceable(name="retrieval_service_context")
def get_retrieved_context(query: str, domain: str, settings: Settings) -> str:
    return get_retrieval_result(query=query, domain=domain, settings=settings).context


@traceable(name="retrieval_service")
def get_retrieval_result(query: str, domain: str, settings: Settings) -> RetrievalResult:
    if not settings.enable_retriever:
        logger.info("Retriever disabled in settings. Skipping search.")
        return RetrievalResult(context="", sources=[], best_score=None, retrieval_mode="none")

    try:
        if retrieve_sources is _DEFAULT_RETRIEVE_SOURCES:
            sources, mode = retrieve_sources_with_mode(query=query, domain=domain)
        else:
            # Respect test/legacy monkeypatches of retrieve_sources.
            sources = retrieve_sources(query=query, domain=domain)
            mode = _infer_retrieval_mode(sources)
        if sources:
            context = "\n\n".join(f"Source ({source.source}): {source.snippet}" for source in sources)
            logger.info("Retrieved %d sources for domain '%s' (%s)", len(sources), domain, mode)
        else:
            context = retrieve_context(query=query, domain=domain)
            logger.info("Retrieved text context for domain '%s' (%s)", domain, mode)

        score_values = [float(source.score) for source in sources if source.score is not None]
        best_score = max(score_values) if score_values else None
        return RetrievalResult(
            context=context,
            sources=sources,
            best_score=best_score,
            retrieval_mode=mode,
        )

    except Exception as exc:
        logger.error("Vector database retrieval failed for domain '%s': %s", domain, exc, exc_info=True)
        # Fail securely without crashing the router pipeline
        return RetrievalResult(context="", sources=[], best_score=None, retrieval_mode="none")
