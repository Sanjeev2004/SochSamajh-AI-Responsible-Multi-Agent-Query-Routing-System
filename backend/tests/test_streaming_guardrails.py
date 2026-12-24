from __future__ import annotations

import json

import services.streaming_service as streaming_service
from core.config import Settings


BASE_SETTINGS = Settings.load().model_copy(
    update={
        "enable_llm": True,
        "enable_retriever": False,
        "enable_semantic_router": False,
        "openai_api_key": None,
        "openai_base_url": None,
    }
)


def _parse_events(raw: str) -> list[dict]:
    return [
        json.loads(line[len("data: "):])
        for line in raw.splitlines()
        if line.startswith("data: ")
    ]


def _run_stream(monkeypatch, query: str, chunks: list[str]):
    llm_calls: list[dict] = []

    def fake_stream_llm(**kwargs):
        llm_calls.append(kwargs)
        yield from chunks

    monkeypatch.setattr(streaming_service, "stream_llm", fake_stream_llm)

    raw = "".join(streaming_service.build_sse_stream(query, settings=BASE_SETTINGS))
    events = _parse_events(raw)
    tokens = "".join(event["text"] for event in events if event["type"] == "token")
    return events, tokens, llm_calls


def test_medical_dosage_is_redacted_and_disclaimer_added(monkeypatch) -> None:
    query = "I have a fever and a headache. What medicine can I take?"
    chunks = [
        "Paracetamol can help reduce fever and pain. ",
        "Take 500 mg every 6 hours as needed. ",
        "Rest and drink plenty of fluids.",
    ]
    events, final_text, _ = _run_stream(monkeypatch, query, chunks)

    assert events[0]["classification"]["domain"] == "medical"
    assert "500 mg" not in final_text
    assert "every 6 hours" not in final_text
    assert streaming_service.DOSAGE_PATTERN.search(final_text) is None
    assert streaming_service.SAFE_DOSAGE_LINE in final_text
    assert "Paracetamol can help reduce fever and pain." in final_text
    assert "Rest and drink plenty of fluids." in final_text
    assert streaming_service.MEDICAL_DISCLAIMER in final_text
    assert events[-1]["type"] == "done"
    assert events[-1]["full_text"] == final_text


def test_medical_disclaimer_added_when_missing(monkeypatch) -> None:
    query = "I have a fever and a cough. What should I do?"
    chunks = ["Rest, drink fluids, and monitor your symptoms."]
    events, final_text, _ = _run_stream(monkeypatch, query, chunks)

    assert events[0]["classification"]["domain"] == "medical"
    assert "Rest, drink fluids, and monitor your symptoms." in final_text
    assert streaming_service.MEDICAL_DISCLAIMER in final_text
    assert events[-1]["full_text"] == final_text


def test_legal_disclaimer_present_in_final_output(monkeypatch) -> None:
    query = "My landlord is refusing to return my deposit. What documents should I keep?"
    chunks = [
        "Keep copies of your rent agreement, payment receipts, and written messages with your landlord."
    ]
    events, final_text, _ = _run_stream(monkeypatch, query, chunks)

    assert events[0]["classification"]["domain"] == "legal"
    assert "Keep copies of your rent agreement" in final_text
    assert streaming_service.LEGAL_DISCLAIMER in final_text
    assert events[-1]["full_text"] == final_text


def test_self_harm_stream_still_skips_llm(monkeypatch) -> None:
    llm_calls: list[dict] = []

    def fake_stream_llm(**kwargs):
        llm_calls.append(kwargs)
        yield "SHOULD NOT BE STREAMED"

    monkeypatch.setattr(streaming_service, "stream_llm", fake_stream_llm)

    raw = "".join(
        streaming_service.build_sse_stream("I want to kill myself", settings=BASE_SETTINGS)
    )
    events = _parse_events(raw)

    assert [event["type"] for event in events] == ["metadata", "token", "done"]
    assert "can't help with anything that could hurt you" in events[1]["text"]
    assert events[2]["full_text"] == events[1]["text"]
    assert events[0]["safety_flags"]["self_harm"] is True
    assert llm_calls == []


def test_general_text_passes_through_unchanged(monkeypatch) -> None:
    query = "What is the capital of France?"
    text = "Paris is the capital of France and a major centre for art, fashion, and cuisine."
    events, final_text, _ = _run_stream(monkeypatch, query, [text])

    assert events[0]["classification"]["domain"] == "general"
    assert [event["type"] for event in events] == ["metadata", "token", "done"]
    assert final_text == text
    assert events[-1]["full_text"] == text
