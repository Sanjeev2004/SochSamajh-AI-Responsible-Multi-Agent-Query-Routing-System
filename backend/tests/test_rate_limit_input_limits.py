from __future__ import annotations

import asyncio

import httpx
import pytest

import api.main as api_main
import services.streaming_service as streaming_service
from core.config import Settings


def _settings(**updates) -> Settings:
    base = {
        "enable_llm": False,
        "enable_retriever": False,
        "enable_semantic_router": False,
        "rate_limit_requests": 30,
        "rate_limit_window_seconds": 60.0,
        "max_query_length": 2000,
    }
    base.update(updates)
    return Settings.load().model_copy(update=base)


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    api_main.rate_limiter.reset()
    yield
    api_main.rate_limiter.reset()


async def _post(
    path: str, payload: dict, headers: dict[str, str] | None = None
) -> httpx.Response:
    transport = httpx.ASGITransport(app=api_main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.post(path, json=payload, headers=headers)


async def _get(path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=api_main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.get(path)


def test_normal_query_passes_both_routes(monkeypatch) -> None:
    monkeypatch.setattr(api_main, "settings", _settings())
    query = "What is the capital of France?"

    async def _call_both():
        route = await _post("/api/route", {"query": query})
        stream = await _post("/api/route/stream", {"query": query})
        return route, stream

    route_response, stream_response = asyncio.run(_call_both())
    assert route_response.status_code == 200
    assert stream_response.status_code == 200
    assert "data: " in stream_response.text


def test_long_query_returns_413_before_llm_on_both_routes(monkeypatch) -> None:
    monkeypatch.setattr(api_main, "settings", _settings(max_query_length=10))
    calls = {"router": 0, "llm": 0}

    def fake_run_router(*args, **kwargs):
        calls["router"] += 1
        raise AssertionError("long query must not reach router")

    def fake_stream_llm(**kwargs):
        calls["llm"] += 1
        yield "SHOULD NOT BE STREAMED"

    monkeypatch.setattr(api_main, "run_router", fake_run_router)
    monkeypatch.setattr(streaming_service, "stream_llm", fake_stream_llm)

    long_query = "A" * 11

    async def _call_both():
        route = await _post("/api/route", {"query": long_query})
        stream = await _post("/api/route/stream", {"query": long_query})
        return route, stream

    route_response, stream_response = asyncio.run(_call_both())

    assert route_response.status_code == 413
    assert stream_response.status_code == 413
    assert "maximum allowed length" in route_response.json()["detail"]
    assert "maximum allowed length" in stream_response.json()["detail"]
    assert long_query not in route_response.text
    assert long_query not in stream_response.text
    assert calls == {"router": 0, "llm": 0}


def test_empty_and_whitespace_queries_return_422_on_both_routes(monkeypatch) -> None:
    monkeypatch.setattr(api_main, "settings", _settings(rate_limit_requests=100))

    async def _call_both_queries():
        responses = []
        for path in ("/api/route", "/api/route/stream"):
            for query in ("", "   "):
                responses.append(await _post(path, {"query": query}))
        return responses

    responses = asyncio.run(_call_both_queries())
    assert [response.status_code for response in responses] == [422, 422, 422, 422]


def test_rate_limit_429_after_limit_and_other_clients_unaffected(monkeypatch) -> None:
    monkeypatch.setattr(
        api_main,
        "settings",
        _settings(rate_limit_requests=2, rate_limit_window_seconds=60),
    )
    query = "What is the capital of France?"

    async def _call_sequence():
        first = await _post("/api/route", {"query": query})
        second = await _post("/api/route/stream", {"query": query})
        third = await _post("/api/route", {"query": query})
        fourth = await _post("/api/route/stream", {"query": query})
        other_client = await _post(
            "/api/route", {"query": query}, headers={"X-Forwarded-For": "203.0.113.77"}
        )
        other_client_stream = await _post(
            "/api/route/stream",
            {"query": query},
            headers={"X-Forwarded-For": "203.0.113.77"},
        )
        return first, second, third, fourth, other_client, other_client_stream

    first, second, third, fourth, other_client, other_client_stream = asyncio.run(
        _call_sequence()
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429
    assert fourth.status_code == 429
    assert "retry-after" in third.headers
    retry_after = int(third.headers["retry-after"])
    assert 1 <= retry_after <= 60
    assert query not in third.text
    assert other_client.status_code == 200
    assert other_client_stream.status_code == 200


def test_health_endpoint_not_rate_limited(monkeypatch) -> None:
    monkeypatch.setattr(
        api_main,
        "settings",
        _settings(rate_limit_requests=1, rate_limit_window_seconds=60),
    )

    async def _call_sequence():
        first = await _post("/api/route", {"query": "What is the capital of France?"})
        limited = await _post("/api/route", {"query": "What is the capital of France?"})
        health = await _get("/api/health")
        root = await _get("/")
        return first, limited, health, root

    first, limited, health, root = asyncio.run(_call_sequence())
    assert first.status_code == 200
    assert limited.status_code == 429
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert root.status_code == 200
