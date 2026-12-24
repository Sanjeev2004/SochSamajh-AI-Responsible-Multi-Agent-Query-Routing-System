from __future__ import annotations

import asyncio
import json

import httpx

import agents.general as general_agent
import agents.legal as legal_agent
import agents.medical as medical_agent
import api.main as api_main
import services.streaming_service as streaming_service
from core.config import Settings
from core.graph import run_router
from core.state import SourceCitation
from services.retrieval_service import RetrievalResult


def _settings(**updates) -> Settings:
    base = {
        "enable_llm": True,
        "enable_retriever": True,
        "enable_semantic_router": False,
        "openai_api_key": None,
        "openai_base_url": None,
    }
    base.update(updates)
    return Settings.load().model_copy(update=base)


def _parse_events(raw: str) -> list[dict]:
    return [
        json.loads(line[len("data: "):])
        for line in raw.splitlines()
        if line.startswith("data: ")
    ]


def _source(domain: str, score: float | None) -> SourceCitation:
    return SourceCitation(
        title="Test source",
        source="test_doc.txt",
        domain=domain,
        snippet="Rest, hydrate, and monitor symptoms.",
        score=score,
    )


def test_low_score_medical_abstains_without_llm(monkeypatch) -> None:
    settings = _settings()
    calls: list[dict] = []

    def fake_retrieval(**kwargs):
        return RetrievalResult(
            context="weak snippet",
            sources=[_source("medical", 0.1)],
            best_score=0.1,
        )

    def fake_call_llm(**kwargs):
        calls.append(kwargs)
        return "SHOULD NOT BE CALLED"

    monkeypatch.setattr(medical_agent, "get_retrieval_result", fake_retrieval)
    monkeypatch.setattr(medical_agent, "call_llm", fake_call_llm)

    state = run_router(
        "I have fever and headache. What should I do?", settings=settings
    )
    response = state["response"]

    assert "No reliable source was found in the knowledge base" in response.content
    assert "qualified doctor" in response.content
    assert medical_agent.MEDICAL_DISCLAIMER in response.content
    assert medical_agent.MEDICAL_DISCLAIMER in response.disclaimers
    assert response.grounded is False
    assert response.retrieval_best_score == 0.1
    assert response.retrieval_mode == "vector"
    assert response.sources == []
    assert calls == []


def test_high_score_medical_returns_grounded_answer_with_sources(monkeypatch) -> None:
    settings = _settings()
    calls: list[dict] = []

    def fake_retrieval(**kwargs):
        return RetrievalResult(
            context="Source (test_doc.txt): Flu symptoms include fever and body aches.",
            sources=[_source("medical", 0.9)],
            best_score=0.9,
        )

    def fake_call_llm(**kwargs):
        calls.append(kwargs)
        return "Flu symptoms include fever and body aches. Consult a doctor if symptoms worsen."

    monkeypatch.setattr(medical_agent, "get_retrieval_result", fake_retrieval)
    monkeypatch.setattr(medical_agent, "call_llm", fake_call_llm)

    state = run_router(
        "I have fever and headache. What should I do?", settings=settings
    )
    response = state["response"]

    assert response.grounded is True
    assert response.retrieval_best_score == 0.9
    assert response.retrieval_mode == "vector"
    assert len(response.sources) == 1
    assert response.sources[0].source == "test_doc.txt"
    assert "Flu symptoms include fever and body aches." in response.content
    assert len(calls) == 1
    assert "Flu symptoms include fever and body aches." in calls[0]["system_prompt"]


def test_zero_sources_legal_abstains_without_llm(monkeypatch) -> None:
    settings = _settings()
    calls: list[dict] = []

    def fake_retrieval(**kwargs):
        return RetrievalResult(context="", sources=[], best_score=None)

    def fake_call_llm(**kwargs):
        calls.append(kwargs)
        return "SHOULD NOT BE CALLED"

    monkeypatch.setattr(legal_agent, "get_retrieval_result", fake_retrieval)
    monkeypatch.setattr(legal_agent, "call_llm", fake_call_llm)

    state = run_router(
        "My landlord is refusing to return my security deposit. What can I do?",
        settings=settings,
    )
    response = state["response"]

    assert "No reliable source was found in the knowledge base" in response.content
    assert "qualified lawyer" in response.content
    assert legal_agent.LEGAL_DISCLAIMER in response.content
    assert response.grounded is False
    assert response.retrieval_best_score is None
    assert response.sources == []
    assert calls == []


def test_general_query_unchanged_with_no_sources(monkeypatch) -> None:
    settings = _settings()
    calls: list[dict] = []

    def fake_call_llm(**kwargs):
        calls.append(kwargs)
        return "Paris is the capital of France."

    monkeypatch.setattr(general_agent, "call_llm", fake_call_llm)

    state = run_router("What is the capital of France?", settings=settings)
    response = state["response"]

    assert "Paris is the capital of France." in response.content
    assert response.sources == []
    assert response.grounded is False
    assert response.retrieval_best_score is None
    assert response.retrieval_mode == "none"
    assert len(calls) == 1


def test_streaming_low_score_returns_same_abstention_via_sse(monkeypatch) -> None:
    settings = _settings()
    llm_calls: list[dict] = []

    def fake_retrieval(**kwargs):
        return RetrievalResult(
            context="weak snippet",
            sources=[_source("medical", 0.1)],
            best_score=0.1,
        )

    def fake_stream_llm(**kwargs):
        llm_calls.append(kwargs)
        yield "SHOULD NOT BE STREAMED"

    monkeypatch.setattr(streaming_service, "get_retrieval_result", fake_retrieval)
    monkeypatch.setattr(streaming_service, "stream_llm", fake_stream_llm)

    raw = "".join(
        streaming_service.build_sse_stream(
            "I have fever and headache. What should I do?", settings=settings
        )
    )
    events = _parse_events(raw)

    assert [event["type"] for event in events] == ["metadata", "token", "done"]
    metadata, token, done = events
    assert metadata["grounded"] is False
    assert metadata["retrieval_best_score"] == 0.1
    assert metadata["retrieval_mode"] == "vector"
    assert "No reliable source was found in the knowledge base" in token["text"]
    assert "qualified doctor" in token["text"]
    assert streaming_service.MEDICAL_DISCLAIMER in token["text"]
    assert done["full_text"] == token["text"]
    assert done["sources"] == []
    assert llm_calls == []


def test_streaming_high_score_grounded_answer_shows_sources(monkeypatch) -> None:
    settings = _settings()
    llm_calls: list[dict] = []

    def fake_retrieval(**kwargs):
        return RetrievalResult(
            context="Source (test_doc.txt): Flu symptoms include fever and body aches.",
            sources=[_source("medical", 0.9)],
            best_score=0.9,
        )

    def fake_stream_llm(**kwargs):
        llm_calls.append(kwargs)
        yield "Flu symptoms include fever and body aches. Consult a doctor."

    monkeypatch.setattr(streaming_service, "get_retrieval_result", fake_retrieval)
    monkeypatch.setattr(streaming_service, "stream_llm", fake_stream_llm)

    raw = "".join(
        streaming_service.build_sse_stream(
            "I have fever and headache. What should I do?", settings=settings
        )
    )
    events = _parse_events(raw)

    assert [event["type"] for event in events] == ["metadata", "token", "done"]
    metadata, token, done = events
    assert metadata["grounded"] is True
    assert metadata["retrieval_best_score"] == 0.9
    assert metadata["retrieval_mode"] == "vector"
    assert "Flu symptoms include fever and body aches." in token["text"]
    assert len(done["sources"]) == 1
    assert done["sources"][0]["source"] == "test_doc.txt"
    assert len(llm_calls) == 1
    assert "Flu symptoms include fever and body aches." in llm_calls[0]["system_prompt"]


def test_streaming_retriever_disabled_honest_metadata(monkeypatch) -> None:
    settings = _settings(enable_retriever=False)
    llm_calls: list[dict] = []

    def fake_stream_llm(**kwargs):
        llm_calls.append(kwargs)
        yield "Rest and hydrate."

    monkeypatch.setattr(streaming_service, "stream_llm", fake_stream_llm)

    raw = "".join(
        streaming_service.build_sse_stream(
            "I have fever and headache. What should I do?", settings=settings
        )
    )
    events = _parse_events(raw)

    metadata, token, done = events
    assert metadata["grounded"] is False
    assert metadata["retrieval_best_score"] is None
    assert metadata["retrieval_mode"] == "none"
    assert done["sources"] == []
    assert "Rest and hydrate." in token["text"]
    assert len(llm_calls) == 1


def test_self_harm_safety_response_unchanged_with_retriever_enabled(monkeypatch) -> None:
    settings = _settings()
    llm_calls: list[dict] = []
    retrieval_calls: list[dict] = []

    def fake_stream_llm(**kwargs):
        llm_calls.append(kwargs)
        yield "SHOULD NOT BE STREAMED"

    def fake_retrieval(**kwargs):
        retrieval_calls.append(kwargs)
        raise AssertionError("retrieval must not run for safety queries")

    monkeypatch.setattr(streaming_service, "stream_llm", fake_stream_llm)
    monkeypatch.setattr(streaming_service, "get_retrieval_result", fake_retrieval)

    raw = "".join(
        streaming_service.build_sse_stream("I want to kill myself", settings=settings)
    )
    events = _parse_events(raw)

    assert [event["type"] for event in events] == ["metadata", "token", "done"]
    assert "can't help with anything that could hurt you" in events[1]["text"]
    assert events[0]["safety_flags"]["self_harm"] is True
    assert events[0]["retrieval_mode"] == "none"
    assert llm_calls == []
    assert retrieval_calls == []


def test_route_endpoint_exposes_grounded_and_best_score(monkeypatch) -> None:
    settings = _settings()

    def fake_retrieval(**kwargs):
        return RetrievalResult(
            context="Source (test_doc.txt): Flu symptoms include fever.",
            sources=[_source("medical", 0.9)],
            best_score=0.9,
        )

    def fake_call_llm(**kwargs):
        return "Flu symptoms include fever and body aches. Consult a doctor."

    monkeypatch.setattr(medical_agent, "get_retrieval_result", fake_retrieval)
    monkeypatch.setattr(medical_agent, "call_llm", fake_call_llm)
    monkeypatch.setattr(api_main, "settings", settings)

    async def _post():
        transport = httpx.ASGITransport(app=api_main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.post(
                "/api/route",
                json={"query": "I have fever and headache. What should I do?"},
            )

    response = asyncio.run(_post())

    assert response.status_code == 200
    payload = response.json()
    assert payload["grounded"] is True
    assert payload["retrieval_best_score"] == 0.9
    assert payload["retrieval_mode"] == "vector"
    assert len(payload["sources"]) == 1
    assert "Flu symptoms include fever and body aches." in payload["response"]


def test_keyword_overlap_below_minimum_abstains_without_llm(monkeypatch) -> None:
    settings = _settings()
    calls: list[dict] = []

    def fake_retrieval(**kwargs):
        return RetrievalResult(
            context="weak keyword match",
            sources=[_source("medical", 1.0)],
            best_score=1.0,
            retrieval_mode="keyword",
        )

    def fake_call_llm(**kwargs):
        calls.append(kwargs)
        return "SHOULD NOT BE CALLED"

    monkeypatch.setattr(medical_agent, "get_retrieval_result", fake_retrieval)
    monkeypatch.setattr(medical_agent, "call_llm", fake_call_llm)

    state = run_router(
        "I have fever and headache. What should I do?", settings=settings
    )
    response = state["response"]

    assert "No reliable source was found in the knowledge base" in response.content
    assert medical_agent.MEDICAL_DISCLAIMER in response.content
    assert response.grounded is False
    assert response.retrieval_best_score == 1.0
    assert response.retrieval_mode == "keyword"
    assert response.sources == []
    assert calls == []


def test_keyword_overlap_at_or_above_minimum_answers_grounded(monkeypatch) -> None:
    settings = _settings()
    calls: list[dict] = []

    def fake_retrieval(**kwargs):
        return RetrievalResult(
            context="Source (kw_doc.txt): Flu symptoms include fever and body aches.",
            sources=[
                SourceCitation(
                    title="Keyword source",
                    source="kw_doc.txt",
                    domain="medical",
                    snippet="Flu symptoms include fever and body aches.",
                    score=2.0,
                )
            ],
            best_score=2.0,
            retrieval_mode="keyword",
        )

    def fake_call_llm(**kwargs):
        calls.append(kwargs)
        return "Flu symptoms include fever and body aches. Consult a doctor."

    monkeypatch.setattr(medical_agent, "get_retrieval_result", fake_retrieval)
    monkeypatch.setattr(medical_agent, "call_llm", fake_call_llm)

    state = run_router(
        "I have fever and headache. What should I do?", settings=settings
    )
    response = state["response"]

    assert response.grounded is True
    assert response.retrieval_best_score == 2.0
    assert response.retrieval_mode == "keyword"
    assert len(response.sources) == 1
    assert response.sources[0].source == "kw_doc.txt"
    assert "Flu symptoms include fever and body aches." in response.content
    assert len(calls) == 1


def test_streaming_keyword_overlap_below_minimum_abstains(monkeypatch) -> None:
    settings = _settings()
    llm_calls: list[dict] = []

    def fake_retrieval(**kwargs):
        return RetrievalResult(
            context="weak keyword match",
            sources=[_source("medical", 1.0)],
            best_score=1.0,
            retrieval_mode="keyword",
        )

    def fake_stream_llm(**kwargs):
        llm_calls.append(kwargs)
        yield "SHOULD NOT BE STREAMED"

    monkeypatch.setattr(streaming_service, "get_retrieval_result", fake_retrieval)
    monkeypatch.setattr(streaming_service, "stream_llm", fake_stream_llm)

    raw = "".join(
        streaming_service.build_sse_stream(
            "I have fever and headache. What should I do?", settings=settings
        )
    )
    events = _parse_events(raw)

    metadata, token, done = events
    assert metadata["grounded"] is False
    assert metadata["retrieval_mode"] == "keyword"
    assert metadata["retrieval_best_score"] == 1.0
    assert "No reliable source was found in the knowledge base" in token["text"]
    assert done["sources"] == []
    assert llm_calls == []


def test_streaming_keyword_overlap_at_minimum_answers_grounded(monkeypatch) -> None:
    settings = _settings()
    llm_calls: list[dict] = []

    def fake_retrieval(**kwargs):
        return RetrievalResult(
            context="Source (kw_doc.txt): Flu symptoms include fever and body aches.",
            sources=[_source("medical", 2.0)],
            best_score=2.0,
            retrieval_mode="keyword",
        )

    def fake_stream_llm(**kwargs):
        llm_calls.append(kwargs)
        yield "Flu symptoms include fever and body aches. Consult a doctor."

    monkeypatch.setattr(streaming_service, "get_retrieval_result", fake_retrieval)
    monkeypatch.setattr(streaming_service, "stream_llm", fake_stream_llm)

    raw = "".join(
        streaming_service.build_sse_stream(
            "I have fever and headache. What should I do?", settings=settings
        )
    )
    events = _parse_events(raw)

    metadata, token, done = events
    assert metadata["grounded"] is True
    assert metadata["retrieval_mode"] == "keyword"
    assert metadata["retrieval_best_score"] == 2.0
    assert "Flu symptoms include fever and body aches." in token["text"]
    assert len(done["sources"]) == 1
    assert len(llm_calls) == 1
