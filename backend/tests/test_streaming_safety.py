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
