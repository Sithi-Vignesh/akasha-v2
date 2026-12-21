import math
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.repositories import ChunkRepository
from app.services.retrieval import retrieve_repos


def _basis(idx: int, weight: float = 1.0, secondary_idx: int | None = None, secondary_weight: float = 0.0) -> list[float]:
    vec = [0.0] * 768
    vec[idx] = weight
    if secondary_idx is not None:
        vec[secondary_idx] = secondary_weight
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec]


class _FakeEmbedder:
    def __init__(self, model_id: str = "fake-embed@768", query_vec: list[float] | None = None) -> None:
        self.model_id = model_id
        self.dim = 768
        self._query_vec = query_vec or _basis(0)
        self.seen_queries: list[str] = []

    def embed_documents(self, docs: list[tuple[str, str]]) -> list[list[float]]:
        return [_basis(0) for _ in docs]

    def embed_query(self, text: str) -> list[float]:
        self.seen_queries.append(text)
        return self._query_vec


def _add_repo_card(
    db: Session,
    user_id: UUID,
    *,
    repo_id: UUID | None = None,
    full_name: str,
    embedding: list[float],
    embedding_model: str = "fake-embed@768",
    language: str | None = "Python",
    topics: list[str] | None = None,
) -> UUID:
    rid = repo_id or uuid4()
    meta: dict = {"kind": "repo_card", "full_name": full_name, "language": language}
    if topics is not None:
        meta["topics"] = topics
    ChunkRepository(db).add_many(
        user_id,
        [
            {
                "source_type": "repo_file",
                "source_id": str(rid),
                "content": f"{full_name} card",
                "embedding": embedding,
                "embedding_model": embedding_model,
                "meta": meta,
            }
        ],
    )
    return rid


def test_user_isolation_and_model_filter(db: Session):
    user_a = uuid4()
    user_b = uuid4()
    repo_a = _add_repo_card(db, user_a, full_name="octocat/a", embedding=_basis(0))
    _add_repo_card(db, user_b, full_name="octocat/b", embedding=_basis(0))
    _add_repo_card(
        db,
        user_a,
        full_name="octocat/other-model",
        embedding=_basis(0),
        embedding_model="other-model@768",
    )
    db.flush()

    hits = retrieve_repos(db, user_a, _FakeEmbedder(), "python developer")
    assert [h.repo_id for h in hits] == [repo_a]


def test_lexical_boost_breaks_near_tie(db: Session):
    uid = uuid4()
    # Slightly closer vector, no matching terms
    no_match = _add_repo_card(
        db,
        uid,
        full_name="octocat/alpha",
        embedding=_basis(0, 0.99, 1, 0.14),
        language="Rust",
        topics=["cli"],
    )
    # Slightly farther vector, matches "fastapi"
    match = _add_repo_card(
        db,
        uid,
        full_name="octocat/beta",
        embedding=_basis(0, 0.98, 2, 0.20),
        language="Python",
        topics=["fastapi"],
    )
    db.flush()

    hits = retrieve_repos(db, uid, _FakeEmbedder(), "Looking for FastAPI engineer")
    assert [h.repo_id for h in hits] == [match, no_match]
    assert "fastapi" in hits[0].matched_terms


def test_no_repo_cards_returns_empty(db: Session):
    assert retrieve_repos(db, uuid4(), _FakeEmbedder(), "backend engineer") == []


def test_limit_and_validation(db: Session):
    uid = uuid4()
    for i in range(4):
        _add_repo_card(db, uid, full_name=f"octocat/r{i}", embedding=_basis(i))
    db.flush()

    hits = retrieve_repos(db, uid, _FakeEmbedder(), "engineer", limit=2)
    assert len(hits) == 2

    with pytest.raises(ValueError):
        retrieve_repos(db, uid, _FakeEmbedder(), "engineer", limit=0)

    with pytest.raises(ValueError):
        retrieve_repos(db, uid, _FakeEmbedder(), "   \n  ")


def test_jd_truncated_to_6000_chars(db: Session):
    embedder = _FakeEmbedder()
    long_jd = "a" * 7500
    retrieve_repos(db, uuid4(), embedder, long_jd)
    assert len(embedder.seen_queries) == 1
    assert len(embedder.seen_queries[0]) == 6000


def test_non_uuid_source_id_is_skipped(db: Session):
    uid = uuid4()
    ChunkRepository(db).add_many(
        uid,
        [
            {
                "source_type": "repo_file",
                "source_id": "not-a-uuid",
                "content": "bad",
                "embedding": _basis(0),
                "embedding_model": "fake-embed@768",
                "meta": {"kind": "repo_card", "full_name": "octocat/bad"},
            }
        ],
    )
    good = _add_repo_card(db, uid, full_name="octocat/good", embedding=_basis(0))
    db.flush()

    hits = retrieve_repos(db, uid, _FakeEmbedder(), "good")
    assert [h.repo_id for h in hits] == [good]


def test_deterministic_ordering(db: Session):
    uid = uuid4()
    for i in range(3):
        _add_repo_card(db, uid, full_name=f"octocat/repo-{i}", embedding=_basis(i))
    db.flush()

    embedder = _FakeEmbedder()
    first = retrieve_repos(db, uid, embedder, "repo")
    second = retrieve_repos(db, uid, embedder, "repo")
    assert first == second


def test_language_alone_gives_no_boost(db: Session):
    uid = uuid4()
    closer = _add_repo_card(
        db,
        uid,
        full_name="octocat/alpha",
        embedding=_basis(0, 0.99, 1, 0.14),
        language="Python",
        topics=[],
    )
    farther = _add_repo_card(
        db,
        uid,
        full_name="octocat/beta",
        embedding=_basis(0, 0.90, 2, 0.43),
        language="Python",
        topics=[],
    )
    db.flush()

    hits = retrieve_repos(db, uid, _FakeEmbedder(), "python developer")
    assert [h.repo_id for h in hits] == [closer, farther]
    assert hits[0].matched_terms == ()
    assert hits[1].matched_terms == ()


def test_keyword_match_cannot_beat_much_closer_vector(db: Session):
    uid = uuid4()
    closer = _add_repo_card(
        db,
        uid,
        full_name="octocat/alpha",
        embedding=_basis(0),
        topics=[],
    )
    farther = _add_repo_card(
        db,
        uid,
        full_name="octocat/beta",
        embedding=_basis(1),
        topics=["fastapi"],
    )
    db.flush()

    hits = retrieve_repos(db, uid, _FakeEmbedder(), "fastapi engineer")
    assert [h.repo_id for h in hits] == [closer, farther]


def test_bonus_is_capped(db: Session):
    uid = uuid4()
    two_matches = _add_repo_card(
        db,
        uid,
        full_name="octocat/two",
        embedding=_basis(0),
        topics=["fastapi", "postgres"],
    )
    four_matches = _add_repo_card(
        db,
        uid,
        full_name="octocat/four",
        embedding=_basis(0),
        topics=["fastapi", "postgres", "docker", "redis"],
    )
    db.flush()

    hits = retrieve_repos(
        db, uid, _FakeEmbedder(), "fastapi postgres docker redis"
    )
    by_id = {h.repo_id: h for h in hits}
    bonus_two = by_id[two_matches].score - (1.0 - by_id[two_matches].distance)
    bonus_four = by_id[four_matches].score - (1.0 - by_id[four_matches].distance)
    assert bonus_two == pytest.approx(bonus_four)
