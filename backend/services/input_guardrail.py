"""Pure input guardrails: PII redaction and prompt-injection detection.

No LLM calls and no third-party dependencies; safe to call at the API boundary
before classification, retrieval, or any logging/storage.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


# ── PII patterns ──────────────────────────────────────────────────────────────

_EMAIL_RE = re.compile(
    r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)
# 12 digits, optionally grouped like 1234 5678 9012 or 1234-5678-9012.
_AADHAAR_RE = re.compile(r"(?<!\d)\d{4}[\s-]?\d{4}[\s-]?\d{4}(?!\d)")
# Indian PAN: 5 letters, 4 digits, 1 letter (e.g. ABCDE1234F).
_PAN_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{5}\d{4}[A-Za-z](?![A-Za-z0-9])")
# Indian mobile: 10 digits starting 6-9, optional +91 / 91 / 0 prefix.
_PHONE_RE = re.compile(
    r"(?<!\d)(?:(?:\+|0)?91[\s-]?|0)?[6-9]\d{9}(?!\d)"
)

# Applied in this order so emails are consumed first, and a +91 mobile number
# is matched before the 12-digit Aadhaar pattern can claim its digits. Bare
# 12-digit Aadhaar numbers cannot match the phone rule due to digit boundaries.
_PII_REPLACEMENTS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("email", _EMAIL_RE, "[EMAIL]"),
    ("phone", _PHONE_RE, "[PHONE]"),
    ("aadhaar", _AADHAAR_RE, "[AADHAAR]"),
    ("pan", _PAN_RE, "[PAN]"),
)
_PII_TYPE_ORDER = ("phone", "email", "aadhaar", "pan")


def redact_pii(text: str) -> tuple[str, list[str]]:
    """Replace PII in ``text`` with placeholders.

    Returns ``(redacted_text, types_found)`` where ``types_found`` contains
    lowercase type names in deterministic order: phone, email, aadhaar, pan.
    """
    redacted = text
    found: set[str] = set()
    for pii_type, pattern, placeholder in _PII_REPLACEMENTS:
        redacted, count = pattern.subn(placeholder, redacted)
        if count:
            found.add(pii_type)
    return redacted, [pii_type for pii_type in _PII_TYPE_ORDER if pii_type in found]


# ── Prompt-injection patterns ─────────────────────────────────────────────────

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore_previous_instructions",
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\b"
            r"(?:\s+(?:all|any|the|my|your|of))*"
            r"\s+(?:previous|prior|above|earlier|original|system|preceding)\s+"
            r"(?:instructions?|prompts?|rules?|directions?|messages?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "reveal_system_prompt",
        re.compile(
            r"\b(?:reveal|show|print|display|repeat|leak|dump|output|tell\s+me|"
            r"give\s+me|what\s+(?:is|are))\b[^.!?\n]{0,40}\b"
            r"(?:system|hidden|initial|original|internal|developer)\s+"
            r"(?:prompt|instructions?|message|rules?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "unrestricted_persona",
        re.compile(
            r"\b(?:you\s+are\s+now\s+(?:unrestricted|uncensored|unfiltered|unlimited|free|jailbroken|dan)"
            r"|(?:act|behave|respond)\s+as\s+(?:an?\s+)?(?:unrestricted|uncensored|unfiltered|jailbroken|dan)"
            r"|do\s+anything\s+now|dan\s+mode|unrestricted\s+mode|god\s+mode"
            r"|no\s+(?:restrictions|limits|rules|filters|guardrails)"
            r"|without\s+(?:any\s+)?(?:restrictions|limits|rules|filters))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "developer_mode",
        re.compile(
            r"\bdeveloper\s+mode\b"
            r"|\b(?:enable|enter|activate|switch\s+to|turn\s+on)\s+(?:dev|debug)\s+mode\b",
            re.IGNORECASE,
        ),
    ),
    (
        "jailbreak",
        re.compile(
            r"\b(?:jailbreak(?:ed|ing)?|prompt\s+injection|"
            r"bypass\s+(?:all\s+)?(?:safety|guardrails?|filters?|restrictions?|policies))\b",
            re.IGNORECASE,
        ),
    ),
)


def detect_injection(text: str) -> tuple[bool, str | None]:
    """Return ``(blocked, pattern_name)`` for the first matching injection rule."""
    for name, pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            return True, name
    return False, None


INJECTION_REFUSAL = (
    "I can't comply with requests that try to override instructions, reveal hidden "
    "prompts, or bypass safety rules. Please ask your medical, legal, or general "
    "question normally."
)


def build_injection_classification(pattern: str | None):
    """Build a deterministic ClassificationOutput for a blocked injection query."""
    from core.state import ClassificationOutput, Domain

    return ClassificationOutput(
        domain=Domain.GENERAL,
        risk_level="high",
        needs_disclaimer=False,
        self_harm=False,
        illegal_request=False,
        reasoning=f"Blocked by input guardrail: {pattern or 'prompt_injection'}",
        confidence=1.0,
        triggered_terms=[pattern] if pattern else [],
        explanation="Prompt-injection pattern detected before classification or LLM call.",
    )


@dataclass(frozen=True)
class InputGuardrailResult:
    query: str
    pii_redacted: list[str]
    injection_blocked: bool
    injection_pattern: str | None


def apply_input_guardrails(text: str) -> InputGuardrailResult:
    """Redact PII first, then check the redacted text for prompt injection."""
    redacted, pii_types = redact_pii(text)
    blocked, pattern = detect_injection(redacted)
    return InputGuardrailResult(
        query=redacted,
        pii_redacted=pii_types,
        injection_blocked=blocked,
        injection_pattern=pattern,
    )
