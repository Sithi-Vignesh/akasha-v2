import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.repositories import ChunkRepository
from app.services.embedder import Embedder
from langsmith import traceable

_VECTOR_CANDIDATES = 30
_MAX_JD_CHARS = 6000
# Calibrated to cosine-distance spread for the current embedding model; revisit if the model changes.
_LEXICAL_BONUS = 0.03
_MAX_BONUS_TERMS = 2
_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9+#.\-]*")
_SUBTOKEN_SPLIT_RE = re.compile(r"[-./]")
_REPO_NAME_SPLIT_RE = re.compile(r"[-_.]")


@dataclass(frozen=True)
class RetrievedRepo:
    repo_id: UUID
    full_name: str
    score: float
    distance: float
    matched_terms: tuple[str, ...]


def _tokenize_jd(text: str) -> set[str]:
    tokens: set[str] = set()
    for match in _TOKEN_RE.findall(text.lower()):
        if len(match) >= 2:
            tokens.add(match)
        for sub in _SUBTOKEN_SPLIT_RE.split(match):
            if len(sub) >= 2:
                tokens.add(sub)
    return tokens


def _repo_terms(meta: dict[str, Any], full_name: str) -> set[str]:
    terms: set[str] = set()
    for topic in meta.get("topics") or ():
        if isinstance(topic, str) and topic.strip():
            terms.add(topic.strip().lower())
    # Language is coarse and already encoded in the card text.
    repo_part = full_name.split("/", 1)[-1]
    for part in _REPO_NAME_SPLIT_RE.split(repo_part.lower()):
        if part:
            terms.add(part)
    return terms


def _trace_inputs(inputs: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in inputs.items() if k not in {"session", "embedder"}}


@traceable(process_inputs=_trace_inputs)
def retrieve_repos(
    session: Session,
    user_id: UUID,
    embedder: Embedder,
    jd_text: str,
    *,
    limit: int = 15,
) -> list[RetrievedRepo]:
    """Retrieve the user's most relevant repositories for a job description.

    Results are ordered by cosine similarity plus a small capped keyword bonus,
    scoped to ``user_id`` by ``ChunkRepository``, and filtered by
    ``embedder.model_id``. LLM reranking is deferred to Phase 3.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")

    jd = jd_text.strip()
    if not jd:
        raise ValueError("job description is empty")
    jd = jd[:_MAX_JD_CHARS]

    query_vec = embedder.embed_query(jd)
    hits = ChunkRepository(session).search(
        user_id,
        query_vec,
        k=_VECTOR_CANDIDATES,
        embedding_model=embedder.model_id,
        source_type="repo_file",
    )

    jd_tokens = _tokenize_jd(jd)
    results: list[RetrievedRepo] = []

    for chunk, distance in hits:
        meta = chunk.meta if isinstance(chunk.meta, dict) else {}
        if meta.get("kind") != "repo_card":
            continue
        try:
            repo_id = UUID(str(chunk.source_id))
        except ValueError:
            continue

        full_name = str(meta.get("full_name") or "")
        matched = tuple(sorted(jd_tokens & _repo_terms(meta, full_name)))
        score = (1.0 - distance) + _LEXICAL_BONUS * min(
            len(matched), _MAX_BONUS_TERMS
        )
        results.append(
            RetrievedRepo(
                repo_id=repo_id,
                full_name=full_name,
                score=score,
                distance=distance,
                matched_terms=matched,
            )
        )

    results.sort(key=lambda r: (-r.score, r.distance, r.full_name))
    return results[:limit]
