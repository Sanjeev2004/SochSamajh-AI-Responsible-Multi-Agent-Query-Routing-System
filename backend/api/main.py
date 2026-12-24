import asyncio
import uuid
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, Request, UploadFile, File
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator

from core.config import Settings, logger
from core.graph import run_router
from core.state import RouterResponse, SafetyFlags
from api.feedback import router as feedback_router, _ensure_db
from services.input_guardrail import (
    INJECTION_REFUSAL,
    apply_input_guardrails,
    build_injection_classification,
    redact_pii,
)
from services.memory_service import memory
from services.rate_limit import InMemoryRateLimiter, get_client_ip

settings = Settings.load()

# ── Rate limiter ─────────────────────────────────────────────────────────────
# In-memory per client IP: resets on restart and is not shared across workers.
rate_limiter = InMemoryRateLimiter()


# ── Lifespan (improvement #4 — replaces deprecated @app.on_event) ─────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    # ── Startup ──
    # 1. Initialise feedback DB
    await _ensure_db()
    logger.info("Feedback database initialised")

    # 2. Warm up retriever only when explicitly enabled (avoids OOM on free tier).
    if settings.enable_retriever:
        async def _warmup() -> None:
            try:
                from agents.retriever import retriever
                loop = asyncio.get_running_loop()
                await loop.run_in_executor(None, retriever._initialize)
                logger.info("Retriever warmed up on startup")
            except Exception:
                logger.exception("Retriever warmup failed — continuing without it")

        asyncio.create_task(_warmup())
    else:
        logger.info("Retriever warmup skipped (ENABLE_RETRIEVER=false)")
    yield
    # ── Shutdown ── (nothing to clean up currently)


app = FastAPI(
    title="Medical and Legal Query Router",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(feedback_router)

allow_credentials = True
if "*" in settings.backend_cors_origins:
    allow_credentials = False

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.backend_cors_origins,
    allow_credentials=allow_credentials,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.exception(f"Unhandled server error for {request.url.path}")
    return JSONResponse(
        status_code=500,
        content={
            "detail": "An internal server error occurred. Please try again later.",
            "path": request.url.path,
        },
    )


# ── Request models ─────────────────────────────────────────────────────────────

class RouteRequest(BaseModel):
    query: str = Field(min_length=1)
    user_context: Optional[str] = None
    session_id: Optional[str] = None  # improvement #3: conversation memory

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Query must not be empty.")
        return trimmed


def _enforce_request_limits(request: Request, payload: RouteRequest) -> None:
    """Apply per-IP rate limit and query length checks before any processing."""
    decision = rate_limiter.check(
        get_client_ip(request),
        settings.rate_limit_requests,
        settings.rate_limit_window_seconds,
    )
    if not decision.allowed:
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded. Please try again later.",
            headers={"Retry-After": str(decision.retry_after_seconds)},
        )
    if not payload.query.strip():
        raise HTTPException(status_code=422, detail="Query must not be empty.")
    if len(payload.query) > settings.max_query_length:
        raise HTTPException(
            status_code=413,
            detail=(
                "Query exceeds the maximum allowed length of "
                f"{settings.max_query_length} characters."
            ),
        )


# ── Helpers ────────────────────────────────────────────────────────────────────

def _build_context(payload: RouteRequest) -> str | None:
    """Merge document context with conversation history when session_id provided."""
    if not payload.session_id:
        return payload.user_context

    history_ctx = memory.get_context(payload.session_id)
    if not history_ctx:
        return payload.user_context

    doc_ctx = payload.user_context or ""
    return (
        f"Conversation history (last {5} turns):\n{history_ctx}\n\n"
        f"Current document context:\n{doc_ctx}"
    ).strip()


# ── Endpoints ──────────────────────────────────────────────────────────────────

@app.post("/api/upload")
async def upload_document(file: UploadFile = File(...)) -> dict:
    from services.document_parser import extract_text_from_upload
    text = await extract_text_from_upload(file)
    if not text:
        raise HTTPException(
            status_code=400,
            detail="Could not extract text from file. Ensure it is a valid PDF or TXT.",
        )
    return {"text": text}


@app.get("/")
def root() -> dict:
    return {
        "service": app.title,
        "status": "ok",
        "health": "/api/health",
        "route": "/api/route",
        "stream": "/api/route/stream",
        "docs": "/docs",
    }


@app.get("/api/health")
def health_check() -> dict:
    return {
        "status": "ok",
        "llm_provider": settings.llm_provider,
        "model": settings.openai_model,
        "langsmith_project": settings.langsmith_project,
    }


@app.post("/api/route", response_model=RouterResponse)
async def route_query(request: Request, payload: RouteRequest) -> RouterResponse:
    _enforce_request_limits(request, payload)
    try:
        guard = apply_input_guardrails(payload.query)
        logger.info("Incoming route request | len=%d", len(guard.query))

        if guard.injection_blocked:
            classification = build_injection_classification(guard.injection_pattern)
            if payload.session_id:
                memory.add_turn(payload.session_id, "user", guard.query)
                memory.add_turn(payload.session_id, "assistant", INJECTION_REFUSAL)
            return RouterResponse(
                response=INJECTION_REFUSAL,
                classification=classification,
                disclaimers=[],
                safety_flags=SafetyFlags(self_harm=False, illegal_request=False, high_risk=True),
                request_id=str(uuid.uuid4()),
                sources=[],
                pipeline_trace=["input_guardrail"],
                pii_redacted=guard.pii_redacted,
                injection_blocked=True,
            )

        combined_context = _build_context(payload)
        pii_types = list(guard.pii_redacted)
        if combined_context:
            combined_context, context_pii = redact_pii(combined_context)
            pii_types.extend(t for t in context_pii if t not in pii_types)

        state = run_router(guard.query, settings=settings, user_context=combined_context)
        response = state["response"]
        classification = state["classification"]
        safety_flags = state["safety_flags"]

        # Store turns in memory for multi-turn sessions (#3) — redacted query only
        if payload.session_id:
            memory.add_turn(payload.session_id, "user", guard.query)
            memory.add_turn(payload.session_id, "assistant", response.content[:800])

        return RouterResponse(
            response=response.content,
            classification=classification,
            disclaimers=response.disclaimers + response.safety_notes,
            safety_flags=safety_flags,
            request_id=state.get("request_id", "unknown"),
            sources=response.sources,
            pipeline_trace=state.get("pipeline_trace", []),
            pii_redacted=pii_types,
            injection_blocked=False,
            grounded=response.grounded,
            retrieval_best_score=response.retrieval_best_score,
            retrieval_mode=response.retrieval_mode,
        )
    except Exception as exc:
        logger.exception("Routing failed")
        raise HTTPException(status_code=500, detail="Routing failed") from exc


@app.post("/api/route/stream")
async def route_query_stream(request: Request, payload: RouteRequest) -> StreamingResponse:
    """Server-Sent Events endpoint.

    Streams classification metadata immediately, then yields LLM tokens.
    Events are newline-delimited JSON with a 'type' field:
      metadata | token | done | error
    """
    _enforce_request_limits(request, payload)
    from services.streaming_service import build_sse_stream

    guard = apply_input_guardrails(payload.query)
    combined_context = _build_context(payload)
    if combined_context:
        combined_context, _ = redact_pii(combined_context)

    def _sync_gen():
        yield from build_sse_stream(
            query=guard.query,
            settings=settings,
            user_context=combined_context,
            guardrail=guard,
        )

    async def _async_gen():
        full_text_parts: list[str] = []
        loop = asyncio.get_running_loop()
        gen = _sync_gen()
        while True:
            chunk = await loop.run_in_executor(None, lambda: next(gen, None))
            if chunk is None:
                break
            yield chunk

        # After stream ends, persist turns to memory — redacted query only
        if payload.session_id:
            memory.add_turn(payload.session_id, "user", guard.query)

    logger.info("Incoming stream request | len=%d", len(guard.query))
    return StreamingResponse(
        _async_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.delete("/api/session/{session_id}")
def clear_session(session_id: str) -> dict:
    """Clear conversation memory for the given session (improvement #3)."""
    memory.clear(session_id)
    return {"cleared": session_id}
