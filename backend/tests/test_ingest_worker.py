import threading
from contextlib import nullcontext
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.main import app
from app.repositories import ChunkRepository, RepoRepository
from app.services.embedder import EmbedPermanentError
from app.services.github import GithubNotFound, RepoInfo
from app.services.ingest_worker import (
    claim_next_pending_repo,
    reset_running,
    run_one,
)


def _vec(val: float = 1.0) -> list[float]:
    return [val] + [0.0] * 767


class _FakeGithub:
    def __init__(self, *, fail_not_found: bool = False) -> None:
        self._fail_not_found = fail_not_found

    def get_repo(self, owner: str, name: str) -> RepoInfo:
        if self._fail_not_found:
            raise GithubNotFound("not found")
        return RepoInfo(
            id=1,
            full_name=f"{owner}/{name}",
            description="desc",
            language="Python",
            default_branch="main",
            pushed_at=None,
            archived=False,
            fork=False,
            private=False,
            owner_id=123,
            topics=("ml",),
        )

    def get_readme(self, owner: str, name: str) -> str | None:
        return "# Hello"


class _FakeEmbedder:
    model_id = "fake-embed@768"
    dim = 768

    def __init__(self, *, fail: bool = False, on_embed=None) -> None:
        self._fail = fail
        self._on_embed = on_embed

    def embed_documents(self, docs: list[tuple[str, str]]) -> list[list[float]]:
        if self._on_embed is not None:
            self._on_embed()
        if self._fail:
            raise EmbedPermanentError("bad key")
        return [_vec() for _ in docs]

    def embed_query(self, text: str) -> list[float]:
        return _vec()


def test_claim_only_takes_pending_and_marks_running(db: Session, quiet_queue):
    uid = uuid4()
    store = RepoRepository(db)
    r_ready = store.add(uid, full_name="octocat/ready", default_branch="main")
    r_ready.ingest_status = "ready"
    r_pending = store.add(uid, full_name="octocat/pending", default_branch="main")
    db.flush()

    claimed = claim_next_pending_repo(db)
    assert claimed is not None
    assert claimed.id == r_pending.id
    db.refresh(r_pending)
    assert r_pending.ingest_status == "running"
    assert claim_next_pending_repo(db) is None


def test_run_one_idempotent_and_stores_embedding_model(db: Session, quiet_queue):
    uid = uuid4()
    repo = RepoRepository(db).add(uid, full_name="octocat/demo", default_branch="main")
    db.flush()

    sf = lambda: nullcontext(db)
    assert run_one(sf, _FakeGithub(), _FakeEmbedder()) is True

    db.refresh(repo)
    assert repo.ingest_status == "ready"
    hits = ChunkRepository(db).search(
        uid, _vec(), k=10, embedding_model="fake-embed@768"
    )
    assert len(hits) == 1
    assert hits[0][0].embedding_model == "fake-embed@768"
    assert ChunkRepository(db).search(uid, _vec(), k=10, embedding_model="other") == []

    # Re-run ingest for the same repo -> still exactly one chunk
    repo.ingest_status = "pending"
    db.flush()
    assert run_one(sf, _FakeGithub(), _FakeEmbedder()) is True
    hits_after = ChunkRepository(db).search(
        uid, _vec(), k=10, embedding_model="fake-embed@768"
    )
    assert len(hits_after) == 1


def test_user_a_ingest_never_touches_user_b_chunks(db: Session, quiet_queue):
    user_a = uuid4()
    user_b = uuid4()
    RepoRepository(db).add(user_a, full_name="octocat/a", default_branch="main")
    ChunkRepository(db).add_many(
        user_b,
        [
            {
                "source_type": "repo_file",
                "source_id": "b-repo",
                "content": "B content",
                "embedding": _vec(),
                "embedding_model": "fake-embed@768",
            }
        ],
    )
    db.flush()

    run_one(lambda: nullcontext(db), _FakeGithub(), _FakeEmbedder())
    b_hits = ChunkRepository(db).search(
        user_b, _vec(), k=10, embedding_model="fake-embed@768"
    )
    assert [c.content for c, _ in b_hits] == ["B content"]


def test_failure_sets_failed_and_not_running(db: Session, quiet_queue):
    uid = uuid4()
    repo = RepoRepository(db).add(uid, full_name="octocat/missing", default_branch="main")
    db.flush()

    run_one(lambda: nullcontext(db), _FakeGithub(fail_not_found=True), _FakeEmbedder())
    db.refresh(repo)
    assert repo.ingest_status == "failed"


def test_startup_reset_turns_running_into_pending(db: Session, quiet_queue):
    uid = uuid4()
    repo = RepoRepository(db).add(uid, full_name="octocat/stuck", default_branch="main")
    repo.ingest_status = "running"
    db.flush()

    reset_running(db)
    db.refresh(repo)
    assert repo.ingest_status == "pending"


def test_repo_removed_between_claim_and_persist_leaves_zero_chunks(
    db: Session, quiet_queue
):
    uid = uuid4()
    repo = RepoRepository(db).add(uid, full_name="octocat/deleted", default_branch="main")
    db.flush()

    def delete_during_embed() -> None:
        RepoRepository(db).delete(uid, repo.id)
        db.flush()

    run_one(
        lambda: nullcontext(db),
        _FakeGithub(),
        _FakeEmbedder(on_embed=delete_during_embed),
    )
    assert (
        ChunkRepository(db).search(uid, _vec(), k=10, embedding_model="fake-embed@768")
        == []
    )


def test_lifespan_does_not_start_ingest_worker_in_tests():
    with TestClient(app):
        assert get_settings().INGEST_WORKER_ENABLED is False
        live_names = [t.name for t in threading.enumerate() if t.is_alive()]
        assert "akasha-ingest-worker" not in live_names


def test_unexpected_exception_in_embedder_marks_failed(db: Session, quiet_queue):
    uid = uuid4()
    repo = RepoRepository(db).add(uid, full_name="octocat/boom", default_branch="main")
    db.flush()

    def raise_runtime() -> None:
        raise RuntimeError("boom")

    assert (
        run_one(
            lambda: nullcontext(db),
            _FakeGithub(),
            _FakeEmbedder(on_embed=raise_runtime),
        )
        is True
    )
    db.refresh(repo)
    assert repo.ingest_status == "failed"
