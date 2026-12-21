import logging
import math
import random
import time
from collections.abc import Callable
from typing import Any, Protocol
from uuid import UUID

import httpx

from app.core.telemetry import log_llm_call

logger = logging.getLogger("akasha.embedder")

_EMBED_DIM = 768
_MODEL_NAME = "gemini-embedding-2"
_MODEL_ID = f"{_MODEL_NAME}@{_EMBED_DIM}"
_BATCH_LIMIT = 100
_MAX_ATTEMPTS = 4
_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
_SYSTEM_USER_ID = UUID(int=0)

# TODO: Verify this query prefix against Google's gemini-embedding-2 documentation.
_QUERY_PREFIX = "task: search result | query: "


class EmbedError(Exception):
    pass


class EmbedTransientError(EmbedError):
    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class EmbedPermanentError(EmbedError):
    pass


class Embedder(Protocol):
    model_id: str
    dim: int

    def embed_documents(self, docs: list[tuple[str, str]]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def _l2_normalize(vec: list[float]) -> list[float]:
    if len(vec) != _EMBED_DIM:
        raise EmbedPermanentError(
            f"Expected {_EMBED_DIM} embedding dimensions, got {len(vec)}"
        )
    norm = math.sqrt(sum(x * x for x in vec))
    if norm == 0.0:
        return [0.0] * _EMBED_DIM
    return [x / norm for x in vec]


def _parse_retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        return None


class GeminiEmbedder:
    model_id: str = _MODEL_ID
    dim: int = _EMBED_DIM

    def __init__(
        self,
        api_key: str,
        *,
        http: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        user_id: UUID | str = _SYSTEM_USER_ID,
    ) -> None:
        self._api_key = api_key.strip()
        self._owns_http = http is None
        self._http = http or httpx.Client(timeout=httpx.Timeout(30.0, connect=5.0))
        self._sleep = sleep
        self._user_id = user_id

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def _post_with_retry(self, url: str, payload: dict[str, Any], endpoint: str) -> dict[str, Any]:
        if not self._api_key:
            raise EmbedPermanentError("GEMINI_API_KEY is missing")

        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }
        start = time.monotonic()
        status_label = "error"
        try:
            for attempt in range(_MAX_ATTEMPTS):
                try:
                    response = self._http.post(url, json=payload, headers=headers)
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    if attempt < _MAX_ATTEMPTS - 1:
                        delay = (2**attempt) * 0.5 + random.uniform(0.0, 0.25)
                        self._sleep(delay)
                        continue
                    raise EmbedTransientError(
                        f"Embedder network error: {type(exc).__name__}"
                    ) from exc

                if response.status_code == 429 or response.status_code >= 500:
                    retry_after = _parse_retry_after(response)
                    if attempt < _MAX_ATTEMPTS - 1:
                        delay = (
                            min(retry_after, 60.0)
                            if retry_after is not None
                            else (2**attempt) * 0.5 + random.uniform(0.0, 0.25)
                        )
                        self._sleep(delay)
                        continue
                    raise EmbedTransientError(
                        f"Embedder transient HTTP {response.status_code}",
                        retry_after=retry_after,
                    )

                if 400 <= response.status_code < 500:
                    raise EmbedPermanentError(
                        f"Embedder permanent HTTP {response.status_code}"
                    )

                try:
                    data = response.json()
                except ValueError as exc:
                    raise EmbedPermanentError("Malformed JSON from embedder") from exc

                if not isinstance(data, dict):
                    raise EmbedPermanentError("Unexpected embedder response shape")

                status_label = "ok"
                return data

            raise EmbedTransientError("Embedder retries exhausted")
        finally:
            latency_ms = int((time.monotonic() - start) * 1000)
            try:
                log_llm_call(
                    user_id=self._user_id,
                    endpoint=endpoint,
                    model=self.model_id,
                    status=status_label,
                    key_source="server",
                    latency_ms=latency_ms,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to log embed call: %s", type(exc).__name__)

    def embed_documents(self, docs: list[tuple[str, str]]) -> list[list[float]]:
        if not docs:
            return []
        url = f"{_BASE_URL}/{_MODEL_NAME}:batchEmbedContents"
        results: list[list[float]] = []

        for i in range(0, len(docs), _BATCH_LIMIT):
            batch = docs[i : i + _BATCH_LIMIT]
            requests_payload = [
                {
                    "model": f"models/{_MODEL_NAME}",
                    "content": {"parts": [{"text": f"title: {title} | text: {text}"}]},
                    "outputDimensionality": _EMBED_DIM,
                }
                for title, text in batch
            ]
            data = self._post_with_retry(
                url, {"requests": requests_payload}, endpoint="embed_documents"
            )
            embeddings = data.get("embeddings")
            if not isinstance(embeddings, list) or len(embeddings) != len(batch):
                raise EmbedPermanentError("Mismatched embeddings count in batch response")
            for item in embeddings:
                if not isinstance(item, dict) or not isinstance(item.get("values"), list):
                    raise EmbedPermanentError("Malformed embedding item in batch response")
                results.append(_l2_normalize([float(v) for v in item["values"]]))

        return results

    def embed_query(self, text: str) -> list[float]:
        url = f"{_BASE_URL}/{_MODEL_NAME}:embedContent"
        payload = {
            "model": f"models/{_MODEL_NAME}",
            "content": {"parts": [{"text": f"{_QUERY_PREFIX}{text}"}]},
            "outputDimensionality": _EMBED_DIM,
        }
        data = self._post_with_retry(url, payload, endpoint="embed_query")
        embedding = data.get("embedding")
        if not isinstance(embedding, dict) or not isinstance(embedding.get("values"), list):
            raise EmbedPermanentError("Malformed embedding in query response")
        return _l2_normalize([float(v) for v in embedding["values"]])
