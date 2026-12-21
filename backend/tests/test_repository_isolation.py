from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.core.db import get_session_factory
from app.models.base import Base
from app.repositories import (
    ChunkRepository,
    CommitSummaryRepository,
    DocJobRepository,
    DocumentRepository,
    ProfileEntryRepository,
    ProfileRepository,
    RepoNotOwned,
    RepoRepository,
)

# Tables with a user_id that have no repository yet. Remove each as its phase lands.
PENDING_TABLES = {
    "job_targets",
    "resumes",
    "chat_threads",
    "llm_calls",
    "api_usage_daily",
}
COVERED_MODELS = [
    "profiles",
    "profile_entries",
    "repos",
    "commit_summaries",
    "doc_jobs",
    "documents",
    "chunks",
]


@pytest.fixture
def db():
    """Real dev DB, everything rolled back at teardown (repositories only flush)."""
    probe = get_session_factory()()
    engine = probe.get_bind()
    probe.close()
    conn = engine.connect()
    outer = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        conn.close()


@pytest.fixture
def a() -> UUID:
    return uuid4()


@pytest.fixture
def b() -> UUID:
    return uuid4()


def vec(i: int) -> list[float]:
    v = [0.0] * 768
    v[i] = 1.0
    return v


def make_repo(db, uid, name="a/proj"):
    return RepoRepository(db).add(uid, full_name=name, default_branch="main")


# --- generic scoped repos (id-based) ---
def _repo(db, uid):
    return RepoRepository(db), {"full_name": "a/x", "default_branch": "main"}


def _entry(db, uid):
    return ProfileEntryRepository(db), {"kind": "project", "title": "T"}


def _chunk(db, uid):
    return ChunkRepository(db), {
        "source_type": "readme",
        "source_id": "s1",
        "content": "c",
        "embedding": vec(0),
    }


@pytest.mark.parametrize("build", [_repo, _entry, _chunk])
def test_scoped_repo_isolation(db, a, b, build):
    repo, fields = build(db, a)
    row = repo.add(a, **fields)

    assert repo.get(a, row.id) is not None
    assert repo.get(b, row.id) is None
    assert repo.list_all(b) == []
    assert repo.count(b) == 0
    assert repo.delete(b, row.id) is False
    assert repo.delete_all(b) == 0
    assert repo.get(a, row.id) is not None  # A's data survived B's deletes


def test_user_id_must_be_uuid(db):
    with pytest.raises(TypeError):
        RepoRepository(db).list_all("not-a-uuid")  # type: ignore[arg-type]


def test_add_rejects_user_id_override(db, a, b):
    with pytest.raises(TypeError):
        RepoRepository(db).add(a, user_id=b, full_name="x/y", default_branch="main")


# --- repo-owned child tables ---
@pytest.mark.parametrize(
    ("cls", "fields"),
    [
        (CommitSummaryRepository, {"sha": "abc", "summary": "s"}),
        (DocJobRepository, {"doc_type": "architecture"}),
        (
            DocumentRepository,
            {"doc_type": "architecture", "content_md": "m", "built_at_sha": "abc"},
        ),
    ],
)
def test_child_cannot_attach_to_other_users_repo(db, a, b, cls, fields):
    repo_a = make_repo(db, a)
    child = cls(db)

    with pytest.raises(RepoNotOwned):
        child.add(b, repo_id=repo_a.id, **fields)

    row = child.add(a, repo_id=repo_a.id, **fields)
    assert child.list_for_repo(a, repo_a.id) == [row]
    assert child.list_for_repo(b, repo_a.id) == []


def test_child_add_requires_repo_id(db, a):
    with pytest.raises(ValueError):
        CommitSummaryRepository(db).add(a, sha="x", summary="s")


# --- profile ---
def test_profile_isolation(db, a, b):
    p = ProfileRepository(db)
    p.upsert(a, full_name="Alice")

    assert p.get(b) is None
    with pytest.raises(LookupError):
        p.bump_kb_version(b)
    assert p.delete_all(b) == 0

    assert p.get(a).full_name == "Alice"
    assert p.bump_kb_version(a) == 2


def test_profile_upsert_rejects_protected_fields(db, a):
    with pytest.raises(ValueError):
        ProfileRepository(db).upsert(a, kb_version=99)


# --- chunk search ---
def test_chunk_search_never_crosses_users(db, a, b):
    c = ChunkRepository(db)
    c.add_many(
        a,
        [
            {
                "source_type": "readme",
                "source_id": "1",
                "content": "A",
                "embedding": vec(0),
            }
        ],
    )
    c.add_many(
        b,
        [
            {
                "source_type": "readme",
                "source_id": "2",
                "content": "B",
                "embedding": vec(0),
            }
        ],
    )

    hits_a = c.search(a, vec(0), k=10, embedding_model="unknown")
    assert [h.content for h, _ in hits_a] == ["A"]
    assert hits_a[0][1] == pytest.approx(0.0, abs=1e-6)
    assert [h.content for h, _ in c.search(b, vec(0), k=10, embedding_model="unknown")] == ["B"]
    assert c.search(uuid4(), vec(0), embedding_model="unknown") == []


def test_chunk_delete_by_source_is_scoped(db, a, b):
    c = ChunkRepository(db)
    row = {
        "source_type": "readme",
        "source_id": "same",
        "content": "x",
        "embedding": vec(1),
    }
    c.add_many(a, [row])
    c.add_many(b, [row])

    assert c.delete_by_source(a, "readme", "same") == 1
    assert c.count(a) == 0
    assert c.count(b) == 1


@pytest.mark.parametrize(("emb", "k"), [([0.0] * 10, 5), (vec(0), 0), (vec(0), 51)])
def test_chunk_search_validation(db, a, emb, k):
    with pytest.raises(ValueError):
        ChunkRepository(db).search(a, emb, k=k, embedding_model="unknown")


def test_chunk_add_many_rejects_user_id(db, a, b):
    with pytest.raises(ValueError):
        ChunkRepository(db).add_many(
            a,
            [
                {
                    "user_id": b,
                    "source_type": "r",
                    "source_id": "1",
                    "content": "x",
                    "embedding": vec(0),
                }
            ],
        )


# --- coverage guard ---
def test_every_user_id_table_has_a_repository_or_is_pending():
    with_user_id = {t.name for t in Base.metadata.sorted_tables if "user_id" in t.c}
    uncovered = with_user_id - set(COVERED_MODELS) - PENDING_TABLES
    assert not uncovered, f"tables with user_id and no repository: {uncovered}"
