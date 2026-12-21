import json
import math
from unittest.mock import patch

import httpx
import pytest

from app.services.embedder import (
    EmbedPermanentError,
    EmbedTransientError,
    GeminiEmbedder,
)


def _unit_vec(val: float = 3.0) -> list[float]:
    return [val] + [0.0] * 767


def test_embed_documents_format_order_and_normalization():
    captured_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == "secret-key"
        body = json.loads(request.content)
        captured_payloads.append(body)
        return httpx.Response(
            200,
            json={
                "embeddings": [
                    {"values": _unit_vec(3.0)},
                    {"values": _unit_vec(5.0)},
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    embedder = GeminiEmbedder("secret-key", http=client)

    with patch("app.services.embedder.log_llm_call"):
        vecs = embedder.embed_documents([("repo/a", "hello"), ("repo/b", "world")])

    assert len(captured_payloads) == 1
    reqs = captured_payloads[0]["requests"]
    assert len(reqs) == 2
    assert reqs[0]["content"]["parts"][0]["text"] == "title: repo/a | text: hello"
    assert reqs[1]["content"]["parts"][0]["text"] == "title: repo/b | text: world"
    assert "task_type" not in reqs[0]
    assert "taskType" not in reqs[0]
    assert len(vecs) == 2
    assert math.isclose(math.sqrt(sum(x * x for x in vecs[0])), 1.0, rel_tol=1e-6)
    assert math.isclose(vecs[0][0], 1.0, rel_tol=1e-6)
    assert math.isclose(vecs[1][0], 1.0, rel_tol=1e-6)


def test_wrong_dimension_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"embeddings": [{"values": [1.0, 2.0]}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    embedder = GeminiEmbedder("secret-key", http=client)

    with (
        patch("app.services.embedder.log_llm_call"),
        pytest.raises(EmbedPermanentError),
    ):
        embedder.embed_documents([("a", "b")])


def test_429_retries_and_honors_retry_after():
    attempts = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return httpx.Response(200, json={"embedding": {"values": _unit_vec(2.0)}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    embedder = GeminiEmbedder("secret-key", http=client, sleep=sleeps.append)

    with patch("app.services.embedder.log_llm_call"):
        vec = embedder.embed_query("search term")

    assert attempts == 3
    assert sleeps == [2.0, 2.0]
    assert len(vec) == 768


def test_429_exhausted_raises_transient():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    embedder = GeminiEmbedder("secret-key", http=client, sleep=lambda _: None)

    with (
        patch("app.services.embedder.log_llm_call"),
        pytest.raises(EmbedTransientError),
    ):
        embedder.embed_query("q")


def test_400_is_not_retried():
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(400, json={"error": "bad request"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    embedder = GeminiEmbedder("secret-key", http=client, sleep=lambda _: None)

    with (
        patch("app.services.embedder.log_llm_call"),
        pytest.raises(EmbedPermanentError),
    ):
        embedder.embed_query("q")

    assert attempts == 1


def test_missing_api_key_raises():
    embedder = GeminiEmbedder("")
    with pytest.raises(EmbedPermanentError):
        embedder.embed_query("q")


def test_429_caps_retry_after_at_60_seconds():
    attempts = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "3600"})
        return httpx.Response(200, json={"embedding": {"values": _unit_vec(2.0)}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    embedder = GeminiEmbedder("secret-key", http=client, sleep=sleeps.append)

    with patch("app.services.embedder.log_llm_call"):
        vec = embedder.embed_query("search term")

    assert attempts == 2
    assert sleeps == [60.0]
    assert len(vec) == 768
