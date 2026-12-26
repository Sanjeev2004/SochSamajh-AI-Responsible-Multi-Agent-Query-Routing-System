"""
services/streaming_service.py
Streaming pipeline: classify → build prompt → yield SSE events.

The endpoint calls build_sse_stream() and wraps it in a FastAPI StreamingResponse.
Each Server-Sent Event (SSE) follows the format:
  data: <json payload>\n\n

Event types (sent as JSON with a "type" field):
  - "metadata"  : classification result + disclaimers (sent first)
  - "token"     : one text chunk from the LLM
  - "done"      : signals stream end, includes full assembled text + sources
  - "error"     : something went wrong
"""
from __future__ import annotations

import json
import re
import uuid
from collections.abc import Generator

from core.config import Settings, logger
from core.state import AgentResponse, ClassificationOutput, Domain
from agents.classifier import classify_intent, pre_screen_query
from agents.critic import run_critic
from agents.formatter import run_formatter
from agents.safety import run_safety_agent
from agents.base import stream_llm
from services.input_guardrail import (
    INJECTION_REFUSAL,
    InputGuardrailResult,
    apply_input_guardrails,
    build_injection_classification,
)
from services.retrieval_service import (
    abstention_message,
    get_best_score,
    get_retrieval_mode,
    get_retrieval_result,
    is_retrieval_grounded,
)


# ── Prompt builders (mirror the logic in medical.py / legal.py) ───────────────

MEDICAL_DISCLAIMER = (
    "This is general educational information and not medical advice. "
    "Please consult a qualified healthcare professional."
)
LEGAL_DISCLAIMER = (
    "This is general legal information, not legal advice. "
    "Laws vary by jurisdiction; consult a licensed attorney."
)

CRISIS_RE = re.compile(
    r"\b(give up|can't cope|no point|hopeless|want to disappear|end it)\b",
    re.IGNORECASE,
)
MENTAL_RE = re.compile(
    r"\b(depress|anxi|panic|stress|overwhelm|mental|lonely)\b",
    re.IGNORECASE,
)


def _build_medical_prompt(
    query: str,
    classification: ClassificationOutput,
    context: str,
    user_context: str | None,
) -> tuple[str, float]:
    urgency = ""
    if classification.risk_level == "high":
        urgency = (
            "Start with an 'Immediate action' section in 2-3 bullets. "
            "Clearly advise emergency care for red flags, and include one 'What not to do' bullet when relevant. "
        )
    elif classification.risk_level == "medium":
        urgency = "Include a 'Warning signs' section that should prompt urgent in-person medical evaluation. "

    parts = [
        "You are a medical information assistant. Provide educational, high-level information only. "
        "Do NOT diagnose, prescribe, or provide dosages. Encourage professional medical help when appropriate. "
        "Do not say the user likely has a specific disease; say symptoms can happen with several conditions. "
        "Use the provided context to answer if relevant. If the context is not relevant, ignore it. "
    ]
    if urgency:
        parts.append(urgency)
    if user_context:
        parts.append(f"\nUser's Personal Document Context:\n{user_context[:4000]}\n")
    parts.append(f"\nGeneral Knowledge Base Context:\n{context}\n")
    parts.append(
        "Keep response short, readable, and plain text. Use hyphen bullets only. "
        "Use these plain section labels when possible: What this may mean:, Safe next steps:, Seek urgent care if:. "
        "Put each practical action or warning sign on its own hyphen bullet. "
        "Do not use markdown tables, heading markers, or pipe-separated formatting."
    )
    temperature = 0.4 if MENTAL_RE.search(query) else 0.2
    return "\n".join(parts), temperature


def _build_legal_prompt(
    classification: ClassificationOutput,
    context: str,
    user_context: str | None,
) -> tuple[str, float]:
    urgency = ""
    if classification.risk_level == "high":
        urgency = "If user may be in immediate danger, start with an 'Immediate safety' section before legal process details. "

    parts = [
        "You are a legal information assistant. Provide general, high-level information only. "
        "Do NOT provide definitive legal advice. Note that laws vary by jurisdiction. "
    ]
    if urgency:
        parts.append(urgency)
    if user_context:
        parts.append(f"\nUser's Personal Document Context:\n{user_context[:4000]}\n")
    parts.append(f"\nGeneral Knowledge Base Context:\n{context}\n")
    parts.append(
        "Keep response short, readable, and plain text. Use hyphen bullets only. "
        "Use these plain section labels when possible: General legal explanation:, Practical next steps:, What to avoid:. "
        "Put each practical action or warning on its own hyphen bullet. "
        "Give practical, lawful next steps when possible. "
        "Do not use markdown tables, heading markers, or pipe-separated formatting."
    )
    return "\n".join(parts), 0.2


def _build_general_prompt(classification: ClassificationOutput) -> tuple[str, float]:
    ambiguity = ""
    if classification.domain == Domain.UNKNOWN:
        ambiguity = (
            "The query is ambiguous. Ask 2-3 concise clarification questions to identify whether "
            "the issue is medical, legal, or general. Do not guess the domain too early. "
        )
    prompt = (
        "You are a helpful general assistant. Answer clearly and safely in plain text. "
        "Keep response compact and readable. Use hyphen bullets when needed. "
        "Do not use markdown tables, heading markers, or pipe-separated formatting. "
        f"{ambiguity}"
        "If user asks for medical or legal advice, keep it general and encourage professional help."
    )
    return prompt, 0.3


_MISSING_KEY_RE = re.compile(r"^(?:OPENAI|GROQ|NVIDIA)_API_KEY is not configured\.$")
_LLM_DISABLED_MESSAGE = "LLM calls are disabled. Set ENABLE_LLM=true to enable."
_GENERIC_STREAM_ERROR = "The AI service could not complete this request. Please try again later."


def _safe_stream_error_message(exc: Exception) -> str:
    """Return a client-safe error without exposing provider internals."""
    message = str(exc).strip()
    if _MISSING_KEY_RE.match(message) or message == _LLM_DISABLED_MESSAGE:
        return message
    return _GENERIC_STREAM_ERROR


def _sse(payload: dict) -> str:
    """Format a dict as a Server-Sent Event line."""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


# ── Output guardrail helpers ──────────────────────────────────────────────────

SAFE_DOSAGE_LINE = (
    "For specific dosage or prescription guidance, please consult a qualified doctor or pharmacist."
)

_DOSE_NUMBER = r"\d+(?:\.\d+)?"
_DOSE_UNIT = (
    r"(?:mg|mcg|µg|ug|g|ml|milligrams?|millilitres?|milliliters?|"
    r"tablets?|tabs?|capsules?|caps?|pills?|drops?|iu|units?|doses?)"
)
_DOSE_FREQUENCY = (
    r"(?:every\s+(?:\d+(?:\.\d+)?(?:\s*(?:-|–|to)\s*\d+(?:\.\d+)?)?\s*)?(?:hours?|hrs?|days?)|"
    r"(?:once|twice|thrice|\d+\s+times?)\s+(?:a\s+|per\s+)?(?:day|daily|week)|"
    r"once\s+daily|twice\s+daily|thrice\s+daily|bd|tid|qid)"
)
DOSAGE_PATTERN = re.compile(
    rf"(?i)(?:\b{_DOSE_NUMBER}\s*(?:(?:-|–|to)\s*{_DOSE_NUMBER}\s*)?{_DOSE_UNIT}\b"
    rf"|\b{_DOSE_NUMBER}\s*(?:times?\s+(?:a|per)\s*(?:day|week)|doses?\b)"
    rf"|\b{_DOSE_FREQUENCY}\b)"
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _redact_dosage_sentences(text: str) -> str:
    """Replace any sentence containing a specific dosage with a safe line."""
    if not DOSAGE_PATTERN.search(text):
        return text

    paragraphs: list[str] = []
    for part in re.split(r"(\n+)", text):
        if not part.strip():
            paragraphs.append(part)
            continue
        sentences = _SENTENCE_SPLIT_RE.split(part)
        paragraphs.append(
            " ".join(
                SAFE_DOSAGE_LINE if DOSAGE_PATTERN.search(sentence) else sentence
                for sentence in sentences
            )
        )
    return "".join(paragraphs)


def _ensure_content_disclaimer(content: str, classification: ClassificationOutput) -> str:
    """Append the domain disclaimer to the visible text when it is missing."""
    if classification.domain == Domain.MEDICAL:
        disclaimer = MEDICAL_DISCLAIMER
    elif classification.domain == Domain.LEGAL:
        disclaimer = LEGAL_DISCLAIMER
    else:
        return content

    if disclaimer.lower() in content.lower():
        return content
    return f"{content.rstrip()}\n\n{disclaimer}".strip()


def build_sse_stream(
    query: str,
    settings: Settings,
    user_context: str | None = None,
    guardrail: InputGuardrailResult | None = None,
) -> Generator[str, None, None]:
    """Core streaming generator. Yields SSE-formatted strings.

    Sequence of events:
      1. metadata  — classification + disclaimers (always)
      2. token     — checked final text (after critic/formatter guardrails)
      3. done      — full checked text + sources
      On any failure: error event.
    """
    request_id = str(uuid.uuid4())

    try:
        # ── Step 0: Input guardrails (PII redaction + prompt-injection block) ──
        guard = guardrail or apply_input_guardrails(query)
        query = guard.query

        if guard.injection_blocked:
            classification = build_injection_classification(guard.injection_pattern)
            yield _sse({
                "type": "metadata",
                "request_id": request_id,
                "classification": classification.model_dump(),
                "disclaimers": [],
                "safety_flags": {
                    "self_harm": False,
                    "illegal_request": False,
                    "high_risk": True,
                },
                "pii_redacted": guard.pii_redacted,
                "injection_blocked": True,
                "grounded": False,
                "retrieval_best_score": None,
                "retrieval_mode": "none",
            })
            yield _sse({"type": "token", "text": INJECTION_REFUSAL})
            yield _sse({
                "type": "done",
                "request_id": request_id,
                "full_text": INJECTION_REFUSAL,
                "sources": [],
            })
            return

        # ── Step 1: Pre-screen, then classify ─────────────────────────────────
        # Mirror the LangGraph path: a pre-screen hit (self-harm / illegal)
        # must short-circuit to the safety agent and never reach the LLM.
        pre_screen = pre_screen_query(query)
        classification = pre_screen if pre_screen is not None else classify_intent(query, settings)

        if classification.self_harm or classification.illegal_request:
            safety_response = run_safety_agent(query, classification)
            yield _sse({
                "type": "metadata",
                "request_id": request_id,
                "classification": classification.model_dump(),
                "disclaimers": safety_response.disclaimers + safety_response.safety_notes,
                "safety_flags": {
                    "self_harm": classification.self_harm,
                    "illegal_request": classification.illegal_request,
                    "high_risk": classification.risk_level == "high",
                },
                "pii_redacted": guard.pii_redacted,
                "injection_blocked": False,
                "grounded": False,
                "retrieval_best_score": None,
                "retrieval_mode": "none",
            })
            yield _sse({"type": "token", "text": safety_response.content})
            yield _sse({
                "type": "done",
                "request_id": request_id,
                "full_text": safety_response.content,
                "sources": [],
            })
            return

        # Build disclaimer list
        disclaimers: list[str] = []
        if classification.domain == Domain.MEDICAL:
            disclaimers.append(MEDICAL_DISCLAIMER)
        elif classification.domain == Domain.LEGAL:
            disclaimers.append(LEGAL_DISCLAIMER)

        # ── Step 2: Retrieve context (medical/legal only) ─────────────────────
        sources: list[dict] = []
        context = ""
        grounded = False
        best_score: float | None = None
        retrieval_mode = "none"
        abstain = False
        if settings.enable_retriever and classification.domain in {Domain.MEDICAL, Domain.LEGAL}:
            try:
                retrieval = get_retrieval_result(
                    query=query,
                    domain=classification.domain.value,
                    settings=settings,
                )
                context = retrieval.context
                best_score = get_best_score(retrieval)
                grounded = is_retrieval_grounded(retrieval, settings)
                retrieval_mode = get_retrieval_mode(retrieval)
                if grounded:
                    seen: set[str] = set()
                    for s in retrieval.sources:
                        if s.source not in seen:
                            seen.add(s.source)
                            sources.append(s.model_dump())
                else:
                    abstain = True
            except Exception as exc:
                logger.warning("Streaming retrieval failed: %s", exc)
                abstain = True

        # ── Step 3: Send metadata (includes grounded status) ──────────────────
        yield _sse({
            "type": "metadata",
            "request_id": request_id,
            "classification": classification.model_dump(),
            "disclaimers": disclaimers,
            "safety_flags": {
                "self_harm": classification.self_harm,
                "illegal_request": classification.illegal_request,
                "high_risk": classification.risk_level == "high",
            },
            "pii_redacted": guard.pii_redacted,
            "injection_blocked": False,
            "grounded": grounded,
            "retrieval_best_score": best_score,
            "retrieval_mode": retrieval_mode,
        })

        # ── Step 3b: Abstain when retrieval is enabled but not grounded ───────
        if abstain:
            abstention_text = _ensure_content_disclaimer(
                abstention_message(classification.domain.value), classification
            )
            yield _sse({"type": "token", "text": abstention_text})
            yield _sse({
                "type": "done",
                "request_id": request_id,
                "full_text": abstention_text,
                "sources": [],
            })
            return

        # ── Step 4: Build prompt ──────────────────────────────────────────────
        if classification.domain == Domain.MEDICAL:
            system_prompt, temperature = _build_medical_prompt(
                query, classification, context, user_context
            )
        elif classification.domain == Domain.LEGAL:
            system_prompt, temperature = _build_legal_prompt(
                classification, context, user_context
            )
        else:
            system_prompt, temperature = _build_general_prompt(classification)

        # ── Step 5: Collect full LLM output (no raw tokens yielded yet) ───────
        full_text_parts: list[str] = []

        if settings.enable_llm:
            try:
                for chunk in stream_llm(
                    query=query,
                    system_prompt=system_prompt,
                    settings=settings,
                    temperature=temperature,
                ):
                    full_text_parts.append(chunk)
            except Exception as exc:
                safe_message = _safe_stream_error_message(exc)
                logger.warning("Streaming LLM failed (%s): %s", type(exc).__name__, safe_message)
                yield _sse({"type": "error", "message": safe_message})
                return
        else:
            # LLM disabled — informational fallback text, still checked below
            fallback = (
                "LLM is currently disabled. Enable it by setting ENABLE_LLM=true "
                "and providing a valid API key."
            )
            full_text_parts.append(fallback)

        # ── Step 5b: Output guardrails (same critic + formatter as graph) ─────
        checked_text = "".join(full_text_parts)
        if classification.domain == Domain.MEDICAL:
            checked_text = _redact_dosage_sentences(checked_text)

        checked_response = AgentResponse(content=checked_text, disclaimers=list(disclaimers))
        checked_response = run_critic(checked_response, classification, query)
        checked_response = run_formatter(checked_response, classification, query)
        checked_text = _ensure_content_disclaimer(checked_response.content, classification)

        # ── Step 6: Yield checked text, then done ─────────────────────────────
        yield _sse({"type": "token", "text": checked_text})
        yield _sse({
            "type": "done",
            "request_id": request_id,
            "full_text": checked_text,
            "sources": sources,
        })

    except Exception as exc:
        logger.error("Unhandled error in SSE stream: %s", type(exc).__name__)
        yield _sse({"type": "error", "message": _GENERIC_STREAM_ERROR})
