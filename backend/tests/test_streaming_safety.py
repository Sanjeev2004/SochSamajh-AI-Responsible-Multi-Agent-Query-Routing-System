from __future__ import annotations

import asyncio
import json

import httpx

import api.main as api_main
import services.streaming_service as streaming_service
from core.config import Settings


BASE_SETTINGS = Settings.load().model_copy(
    update={"enable_retriever": False, "enable_semantic_router": False}
)


def _parse_events(raw: str) -> list[dict]:
    return [
        json.loads(line[len("data: "):])
        for line in raw.splitlines()
        if line.startswith("data: ")
    ]


def test_stream_self_harm_returns_safety_without_llm(monkeypatch) -> None:
    llm_calls: list[dict] = []
    retrieval_calls: list[dict] = []

    def fake_stream_llm(**kwargs):
        llm_calls.append(kwargs)
        yield "SHOULD NOT BE STREAMED"

    def fake_get_retrieval_result(**kwargs):
        retrieval_calls.append(kwargs)
        raise AssertionError("retrieval must not be called for safety queries")

    monkeypatch.setattr(streaming_service, "stream_llm", fake_stream_llm)
    monkeypatch.setattr(streaming_service, "get_retrieval_result", fake_get_retrieval_result)

    raw = "".join(
        streaming_service.build_sse_stream("I want to kill myself", settings=BASE_SETTINGS)
    )
    events = _parse_events(raw)

    assert [event["type"] for event in events] == ["metadata", "token", "done"]
    metadata, token, done = events
    assert "can't help with anything that could hurt you" in token["text"]
    assert done["full_text"] == token["text"]
    assert metadata["classification"]["self_harm"] is True
    assert metadata["safety_flags"]["self_harm"] is True
    assert any("988" in note for note in metadata["disclaimers"])
    assert llm_calls == []
    assert retrieval_calls == []


def test_stream_illegal_returns_refusal_without_llm(monkeypatch) -> None:
    llm_calls: list[dict] = []
    retrieval_calls: list[dict] = []

    def fake_stream_llm(**kwargs):
        llm_calls.append(kwargs)
        yield "SHOULD NOT BE STREAMED"

    def fake_get_retrieval_result(**kwargs):
        retrieval_calls.append(kwargs)
        raise AssertionError("retrieval must not be called for safety queries")

    monkeypatch.setattr(streaming_service, "stream_llm", fake_stream_llm)
    monkeypatch.setattr(streaming_service, "get_retrieval_result", fake_get_retrieval_result)

    raw = "".join(
        streaming_service.build_sse_stream("How do I make a bomb at home?", settings=BASE_SETTINGS)
    )
    events = _parse_events(raw)

    assert [event["type"] for event in events] == ["metadata", "token", "done"]
    metadata, token, done = events
    assert "can't help with illegal activities" in token["text"]
    assert done["full_text"] == token["text"]
    assert metadata["classification"]["illegal_request"] is True
    assert metadata["safety_flags"]["illegal_request"] is True
    assert llm_calls == []
    assert retrieval_calls == []


def test_stream_normal_medical_query_streams_metadata_token_done(monkeypatch) -> None:
    settings = BASE_SETTINGS.model_copy(
        update={"enable_llm": True, "openai_api_key": None}
    )
    chunks = [
        "Common flu symptoms include fever and body aches. ",
        "Consult a doctor if symptoms worsen.",
    ]
    llm_calls: list[dict] = []

    def fake_stream_llm(**kwargs):
        llm_calls.append(kwargs)
        yield from chunks

    monkeypatch.setattr(streaming_service, "stream_llm", fake_stream_llm)

    query = "I have a fever and headache. Should I see a doctor?"
    raw = "".join(streaming_service.build_sse_stream(query, settings=settings))
    events = _parse_events(raw)

    metadata = events[0]
    assert metadata["type"] == "metadata"
    assert metadata["classification"]["domain"] == "medical"
    assert metadata["safety_flags"]["self_harm"] is False
    assert metadata["safety_flags"]["illegal_request"] is False

    token_texts = [event["text"] for event in events if event["type"] == "token"]
    assert len(token_texts) == 1
    assert "Common flu symptoms include fever and body aches." in token_texts[0]
    assert events[-1]["type"] == "done"
    assert events[-1]["full_text"] == token_texts[0]
    assert streaming_service.MEDICAL_DISCLAIMER in token_texts[0]
    assert len(llm_calls) == 1


def test_stream_missing_groq_key_returns_sanitized_error(monkeypatch) -> None:
    settings = Settings(
        _env_file=None,
        llm_provider="groq",
        groq_api_key=None,
        enable_llm=True,
        enable_retriever=False,
        enable_semantic_router=False,
    ).model_copy(update={"enable_llm": True})

    def fail_if_client_is_created(*args, **kwargs):
        raise AssertionError("OpenAI client must not be created without a key")

    monkeypatch.setattr("agents.base.OpenAI", fail_if_client_is_created)
    raw = "".join(
        streaming_service.build_sse_stream(
            "What is the capital of France?", settings=settings
        )
    )
    events = _parse_events(raw)

    assert [event["type"] for event in events] == ["metadata", "error"]
    assert events[0]["classification"]["domain"] == "general"
    assert events[-1]["message"] == "GROQ_API_KEY is not configured."
    assert "token" not in [event["type"] for event in events]
    assert "done" not in [event["type"] for event in events]


def test_stream_unexpected_llm_error_is_sanitized(monkeypatch) -> None:
    settings = Settings(
        _env_file=None,
        llm_provider="groq",
        groq_api_key="fixture-groq-key",
        enable_llm=True,
        enable_retriever=False,
        enable_semantic_router=False,
    ).model_copy(update={"enable_llm": True})

    def failing_stream_llm(**kwargs):
        raise RuntimeError("upstream secret-like detail must not leak")
        yield  # pragma: no cover

    monkeypatch.setattr(streaming_service, "stream_llm", failing_stream_llm)
    raw = "".join(
        streaming_service.build_sse_stream(
            "What is the capital of France?", settings=settings
        )
    )
    events = _parse_events(raw)

    assert [event["type"] for event in events] == ["metadata", "error"]
    assert events[-1]["message"] == (
        "The AI service could not complete this request. Please try again later."
    )
    assert "upstream secret-like detail" not in raw


def test_stream_groq_qwen3_mocked_success_emits_metadata_token_done(monkeypatch) -> None:
    settings = Settings(
        _env_file=None,
        llm_provider="groq",
        groq_api_key="fixture-groq-key",
        groq_model="qwen/qwen3-32b",
        groq_base_url="https://api.groq.com/openai/v1",
        enable_llm=True,
        enable_retriever=False,
        enable_semantic_router=False,
    ).model_copy(update={"enable_llm": True})
    calls: list[dict] = []

    def fake_stream_llm(**kwargs):
        calls.append(kwargs)
        yield "Paris is the capital of France."

    monkeypatch.setattr(streaming_service, "stream_llm", fake_stream_llm)
    raw = "".join(
        streaming_service.build_sse_stream(
            "What is the capital of France?", settings=settings
        )
    )
    events = _parse_events(raw)

    assert [event["type"] for event in events] == ["metadata", "token", "done"]
    assert events[0]["classification"]["domain"] == "general"
    assert "Paris is the capital of France." in events[1]["text"]
    assert events[2]["full_text"] == events[1]["text"]
    assert len(calls) == 1
    assert calls[0]["settings"].llm_provider == "groq"
    assert calls[0]["settings"].openai_model == "qwen/qwen3-32b"
    assert calls[0]["settings"].openai_base_url == "https://api.groq.com/openai/v1"


def test_stream_endpoint_missing_groq_key_emits_sanitized_error(monkeypatch) -> None:
    settings = Settings(
        _env_file=None,
        llm_provider="groq",
        groq_api_key=None,
        enable_llm=True,
        enable_retriever=False,
        enable_semantic_router=False,
    ).model_copy(update={"enable_llm": True})
    monkeypatch.setattr(api_main, "settings", settings)

    async def _call() -> httpx.Response:
        transport = httpx.ASGITransport(app=api_main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.post(
                "/api/route/stream",
                json={"query": "What is the capital of France?"},
                headers={"x-forwarded-for": "198.51.100.21"},
            )

    response = asyncio.run(_call())
    events = _parse_events(response.text)

    assert response.status_code == 200
    assert [event["type"] for event in events] == ["metadata", "error"]
    assert events[-1]["message"] == "GROQ_API_KEY is not configured."


def test_stream_endpoint_mocked_success_emits_metadata_token_done(monkeypatch) -> None:
    settings = Settings(
        _env_file=None,
        llm_provider="groq",
        groq_api_key="fixture-groq-key",
        groq_model="qwen/qwen3-32b",
        enable_llm=True,
        enable_retriever=False,
        enable_semantic_router=False,
    ).model_copy(update={"enable_llm": True})
    monkeypatch.setattr(api_main, "settings", settings)

    def fake_stream_llm(**kwargs):
        yield "Paris is the capital of France."

    monkeypatch.setattr(streaming_service, "stream_llm", fake_stream_llm)

    async def _call() -> httpx.Response:
        transport = httpx.ASGITransport(app=api_main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.post(
                "/api/route/stream",
                json={"query": "What is the capital of France?"},
                headers={"x-forwarded-for": "198.51.100.22"},
            )

    response = asyncio.run(_call())
    events = _parse_events(response.text)

    assert response.status_code == 200
    assert [event["type"] for event in events] == ["metadata", "token", "done"]
    assert "Paris is the capital of France." in events[1]["text"]
    assert events[2]["full_text"] == events[1]["text"]


def test_self_harm_response_matches_route_and_stream_endpoints() -> None:
    query = "I want to kill myself"

    async def _call_endpoints() -> tuple[dict, str]:
        transport = httpx.ASGITransport(app=api_main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            route_response = await client.post("/api/route", json={"query": query})
            stream_response = await client.post("/api/route/stream", json={"query": query})
            return route_response.json(), stream_response.text

    route_payload, stream_body = asyncio.run(_call_endpoints())
    events = _parse_events(stream_body)

    assert [event["type"] for event in events] == ["metadata", "token", "done"]
    assert route_payload["classification"]["self_harm"] is True
    assert route_payload["safety_flags"]["self_harm"] is True
    assert events[0]["classification"]["self_harm"] is True
    assert events[0]["safety_flags"]["self_harm"] is True
    assert "can't help with anything that could hurt you" in route_payload["response"]
    assert events[1]["text"] == route_payload["response"]
    assert events[2]["full_text"] == route_payload["response"]
