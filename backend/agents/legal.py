from __future__ import annotations

from langsmith import traceable

from core.config import Settings, logger
from core.state import AgentResponse, ClassificationOutput
from agents.base import call_llm
from agents.utils import _context_hint, MAX_QUERY_LENGTH
from services.retrieval_service import (
    RetrievalResult,
    abstention_message,
    get_best_score,
    get_retrieval_mode,
    get_retrieval_result,
    is_retrieval_grounded,
)

LEGAL_DISCLAIMER = (
    "This is general legal information, not legal advice. Laws vary by jurisdiction; consult a licensed attorney."
)


MAX_FALLBACK_STEPS = 5


def _fallback_legal_response(query: str, classification: ClassificationOutput, context: str) -> str:
    query_lower = query.lower()
    lines: list[str] = []

    if classification.risk_level == "high":
        lines.extend(
            [
                "Immediate safety:",
                "- If there is violence, threat, stalking, wrongful detention, or immediate danger, contact emergency services or local police first.",
                "- Move to a safer place if possible and contact a trusted person before focusing on documents.",
                "",
            ]
        )
    else:
        lines.extend(
            [
                "General legal explanation:",
                "- This looks like a practical legal-process question. The exact remedy depends on your city/state, documents, deadlines, and facts.",
                "",
            ]
        )

    steps = [
        "Create a short timeline with dates, amounts, people involved, and what was promised or refused.",
        "Collect proof: agreement, payment records, messages, emails, photos, notices, receipts, and ID/reference numbers.",
        "Send important communication in writing and keep delivery proof or acknowledgement.",
        "Speak with a licensed local lawyer or legal aid clinic before filing formal proceedings.",
    ]
    if any(term in query_lower for term in ("landlord", "deposit", "rent", "tenant")):
        steps.insert(0, "For a deposit dispute, check the rent agreement clause, payment proof, handover condition photos, and written demands already sent.")
    if "fir" in query_lower or "police" in query_lower:
        steps.insert(0, "For FIR/police issues, keep a copy of your written complaint and note the police station, date, officer name, and diary/reference number if given.")
    if any(term in query_lower for term in ("salary", "termination", "employer")):
        steps.insert(0, "For employment disputes, preserve offer letter, payslips, attendance proof, termination notice, and work communication.")

    lines.append("Practical next steps:")
    lines.extend(f"- {step}" for step in steps[:MAX_FALLBACK_STEPS])
    lines.extend(
        [
            "",
            "What to avoid:",
            "- Do not threaten, forge documents, delete messages, or rely only on verbal communication.",
            "- Do not miss limitation periods or official deadlines; ask a local professional if timing matters.",
        ]
    )

    return "\n".join(lines).strip() + _context_hint(context)


def _build_legal_prompt(context: str, urgency_instruction: str, user_context: str | None = None) -> str:
    parts = [
        "You are a legal information assistant. Provide general, high-level information only. ",
        "Do NOT provide definitive legal advice. Note that laws vary by jurisdiction. "
    ]
    if urgency_instruction:
        parts.append(urgency_instruction)
    
    if user_context:
        parts.append(f"\nUser's Personal Document Context:\n{user_context[:4000]}\n")
        
    parts.append(f"\nGeneral Knowledge Base Context:\n{context}\n")
    parts.append(
        "Keep response short, readable, and plain text. Use hyphen bullets only. "
        "Use these plain section labels when possible: General legal explanation:, Practical next steps:, What to avoid:. "
        "Put each practical action or warning on its own hyphen bullet. "
        "Give practical, lawful next steps when possible: what to do now, what records to collect, where to file, and who to contact. "
        "If the user asks for process, complaint, notice, rights, or documents, answer with concrete next-step bullets. "
        "Do not use markdown tables, heading markers, or pipe-separated formatting."
    )
    return "\n".join(parts)


@traceable(name="legal_agent")
def run_legal_agent(
    query: str, 
    classification: ClassificationOutput, 
    settings: Settings,
    user_context: str | None = None
) -> AgentResponse:
    query = query[:MAX_QUERY_LENGTH]
    try:
        retrieval = get_retrieval_result(query=query, domain="legal", settings=settings)
        context = retrieval.context
    except Exception as exc:
        logger.warning("Legal retrieval failed, proceeding without context: %s", exc)
        retrieval = RetrievalResult(context="", sources=[])
        context = ""

    best_score = get_best_score(retrieval)
    grounded = is_retrieval_grounded(retrieval, settings)
    retrieval_mode = get_retrieval_mode(retrieval)
    if settings.enable_retriever and not grounded:
        return AgentResponse(
            content=f"{abstention_message('legal')}\n\n{LEGAL_DISCLAIMER}",
            disclaimers=[LEGAL_DISCLAIMER],
            safety_notes=[],
            sources=[],
            grounded=False,
            retrieval_best_score=best_score,
            retrieval_mode=retrieval_mode,
        )

    try:
        urgency_instruction = ""
        if classification.risk_level == "high":
            urgency_instruction = (
                "If user may be in immediate danger, start with an 'Immediate safety' section before legal process details. "
            )

        system_prompt = _build_legal_prompt(context, urgency_instruction, user_context)

        content = call_llm(
            query=query,
            system_prompt=system_prompt,
            settings=settings,
            temperature=0.2
        )

        return AgentResponse(
            content=content,
            disclaimers=[LEGAL_DISCLAIMER],
            safety_notes=[],
            sources=retrieval.sources,
            grounded=grounded,
            retrieval_best_score=best_score,
            retrieval_mode=retrieval_mode,
        )
    except Exception as exc:
        if "LLM calls are disabled" in str(exc):
            logger.info("Legal agent using offline fallback because LLM calls are disabled.")
        else:
            logger.exception("Legal agent fell back to static response: %s", exc)
        fallback = _fallback_legal_response(query, classification, context)
        return AgentResponse(
            content=fallback,
            disclaimers=[LEGAL_DISCLAIMER],
            safety_notes=[],
            sources=retrieval.sources,
            grounded=grounded,
            retrieval_best_score=best_score,
            retrieval_mode=retrieval_mode,
        )
