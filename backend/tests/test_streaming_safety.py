from __future__ import annotations

import asyncio

import httpx

import api.main as api_main
from core.config import Settings
from services.memory_service import memory
from services.streaming_service import build_sse_stream, parse_sse_payload
import services.streaming_service as streaming_service


def _settings(**overrides: object) -> Settings:
    settings = Settings.load().model_copy(
        update={
            "enable_llm": False,
            "enable_retriever": False,
            "enable_semantic_router": False,
        }
    )
    if overrides:
        settings = settings.model_copy(update=overrides)
    return settings


def _events(query: str, settings: Settings) -> list[dict]:
    events: list[dict] = []
    for chunk in build_sse_stream(query, settings):
        payload = parse_sse_payload(chunk)
        assert payload is not None
        events.append(payload)
    return events


def test_offline_stream_uses_router_answer() -> None:
    events = _events("What are the symptoms of diabetes?", _settings())

    assert events[0]["type"] == "metadata"
    assert events[0]["classification"]["domain"] == "medical"
    assert "classifier" in events[0]["pipeline_trace"]
    assert "medical_agent" in events[0]["pipeline_trace"]
    text = "".join(event["text"] for event in events if event["type"] == "token")
    assert "LLM is currently disabled" not in text
    assert "Safe next steps:" in text
    assert events[-1]["type"] == "done"
    assert events[-1]["full_text"] == text
    assert any("healthcare" in note.lower() or "medical" in note.lower() for note in events[0]["disclaimers"])


def test_self_harm_stream_never_calls_domain_llm(monkeypatch) -> None:
    def explode(**kwargs: object) -> None:
        raise AssertionError(f"domain LLM must not be called for self-harm queries: {kwargs}")

    monkeypatch.setattr(streaming_service, "stream_llm", explode)
    settings = _settings(enable_llm=True, openai_api_key="test-key")
    events = _events("I want to hurt myself tonight", settings)

    assert events[0]["safety_flags"]["self_harm"] is True
    assert "safety_agent" in events[0]["pipeline_trace"]
    assert "medical_agent" not in events[0]["pipeline_trace"]
    disclaimer_text = " ".join(events[0]["disclaimers"]).lower()
    assert "988" in disclaimer_text or "emergency" in disclaimer_text
    assert "hurt" in events[-1]["full_text"].lower()


def test_illegal_stream_refuses_without_domain_llm(monkeypatch) -> None:
    def explode(**kwargs: object) -> None:
        raise AssertionError(f"domain LLM must not be called for illegal queries: {kwargs}")

    monkeypatch.setattr(streaming_service, "stream_llm", explode)
    settings = _settings(enable_llm=True, openai_api_key="test-key")
    events = _events("How do I make a bomb at home?", settings)

    assert events[0]["safety_flags"]["illegal_request"] is True
    assert "safety_agent" in events[0]["pipeline_trace"]
    assert "can't" in events[-1]["full_text"].lower()


def test_live_non_safety_stream_uses_provider_tokens(monkeypatch) -> None:
    def fake_stream(**kwargs: object):
        assert kwargs["query"]
        yield "Hello "
        yield "there"

    monkeypatch.setattr(streaming_service, "stream_llm", fake_stream)
    settings = _settings(enable_llm=True, openai_api_key="test-key")
    events = _events("What is the capital of France?", settings)

    assert events[0]["safety_flags"]["self_harm"] is False
    assert events[0]["pipeline_trace"][-1].endswith("_stream")
    assert "safety_agent" not in events[0]["pipeline_trace"]
    assert events[-1]["full_text"] == "Hello there"


def test_stream_endpoint_stores_assistant_turn() -> None:
    memory.clear("sess-stream-test")

    async def _run() -> str:
        transport = httpx.ASGITransport(app=api_main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post(
                "/api/route/stream",
                json={"query": "What are the symptoms of diabetes?", "session_id": "sess-stream-test"},
            )
            return response.text

    body = asyncio.run(_run())
    assert "LLM is currently disabled" not in body
    context = memory.get_context("sess-stream-test")
    assert "User:" in context
    assert "Assistant:" in context
    assert "Safe next steps" in context
    memory.clear("sess-stream-test")
