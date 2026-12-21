import logging
import threading
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.entries import ensure_profile
from app.core.config import get_settings
from app.core.db import get_session_factory
from app.repositories import ChunkRepository, ProfileRepository, RepoRepository
from app.services.embedder import Embedder, EmbedError, GeminiEmbedder
from app.services.github import GithubClient, GithubError, RepoInfo, get_github_client
from app.services.repo_card import build_repo_card

logger = logging.getLogger("akasha.ingest_worker")

_MIN_EMBED_INTERVAL_S = 0.7
_last_embed_at: float = 0.0
_embed_pace_lock = threading.Lock()


@dataclass(frozen=True)
class ClaimedRepo:
    id: UUID
    user_id: UUID
    full_name: str


def reset_running(session: Session) -> int:
    # Assumes a single worker instance; a lease column is a Phase 4 item.
    result = session.execute(
        text(
            "UPDATE repos SET ingest_status = 'pending' "
            "WHERE ingest_status = 'running'"
        )
    )
    session.commit()
    return result.rowcount or 0


def claim_next_pending_repo(session: Session) -> ClaimedRepo | None:
    """Atomically claim the oldest pending repo across all users.

    This is deliberately the only cross-user query in the codebase: the
    background worker serves all users from a single queue. Once claimed,
    all subsequent operations use user-scoped repositories with the claimed
    user_id.
    """
    row = session.execute(
        text(
            "UPDATE repos SET ingest_status = 'running' "
            "WHERE id = ("
            "  SELECT id FROM repos "
            "  WHERE ingest_status = 'pending' "
            "  ORDER BY created_at "
            "  FOR UPDATE SKIP LOCKED "
            "  LIMIT 1"
            ") "
            "RETURNING id, user_id, full_name"
        )
    ).first()
    session.commit()
    if row is None:
        return None
    return ClaimedRepo(id=row.id, user_id=row.user_id, full_name=row.full_name)


def persist_result(
    session: Session,
    user_id: UUID,
    repo_id: UUID,
    info: RepoInfo,
    card_text: str,
    embedding: list[float],
    embedding_model: str,
) -> bool:
    repo_store = RepoRepository(session)
    repo = repo_store.get(user_id, repo_id)
    if repo is None:
        return False

    chunk_store = ChunkRepository(session)
    chunk_store.delete_by_source(user_id, "repo_file", str(repo.id))
    chunk_store.add_many(
        user_id,
        [
            {
                "source_type": "repo_file",
                "source_id": str(repo.id),
                "content": card_text,
                "embedding": embedding,
                "embedding_model": embedding_model,
                "meta": {
                    "kind": "repo_card",
                    "full_name": info.full_name,
                    "language": info.language,
                    "topics": list(info.topics),
                },
            }
        ],
    )
    repo.ingest_status = "ready"
    profile_repo = ProfileRepository(session)
    ensure_profile(profile_repo, user_id)
    profile_repo.bump_kb_version(user_id)
    session.commit()
    return True


def mark_failed(session: Session, user_id: UUID, repo_id: UUID) -> None:
    session.rollback()
    repo = RepoRepository(session).get(user_id, repo_id)
    if repo is None:
        return
    repo.ingest_status = "failed"
    session.commit()


def _pace_embed_call() -> None:
    global _last_embed_at
    with _embed_pace_lock:
        now = time.monotonic()
        elapsed = now - _last_embed_at
        if _last_embed_at > 0 and elapsed < _MIN_EMBED_INTERVAL_S:
            time.sleep(_MIN_EMBED_INTERVAL_S - elapsed)
        _last_embed_at = time.monotonic()


def run_one(
    session_factory: Callable[[], AbstractContextManager[Session]],
    github: GithubClient,
    embedder: Embedder,
) -> bool:
    with session_factory() as s:
        claimed = claim_next_pending_repo(s)
    if claimed is None:
        return False

    try:
        owner, name = claimed.full_name.split("/", 1)
        info = github.get_repo(owner, name)
        readme = github.get_readme(owner, name)
        title, card_text = build_repo_card(info, readme)
        _pace_embed_call()
        vectors = embedder.embed_documents([(title, card_text)])
        vector = vectors[0]
    except (GithubError, EmbedError) as exc:
        logger.warning(
            "Repo ingest failed for repo_id=%s (%s): %s",
            claimed.id,
            type(exc).__name__,
            exc,
        )
        with session_factory() as s:
            mark_failed(s, claimed.user_id, claimed.id)
        return True
    except Exception:
        logger.exception("Unexpected error ingesting repo_id=%s", claimed.id)
        with session_factory() as s:
            mark_failed(s, claimed.user_id, claimed.id)
        return True

    try:
        with session_factory() as s:
            persist_result(
                s,
                claimed.user_id,
                claimed.id,
                info,
                card_text,
                vector,
                embedder.model_id,
            )
    except Exception:
        logger.exception("Failed persisting ingest result for repo_id=%s", claimed.id)
        with session_factory() as s:
            mark_failed(s, claimed.user_id, claimed.id)
    return True


_lock = threading.Lock()
_stop_event = threading.Event()
_wake_event = threading.Event()
_thread: threading.Thread | None = None


def _worker_loop() -> None:
    session_factory = get_session_factory()
    try:
        with session_factory() as s:
            reset_running(s)
    except Exception:
        logger.exception("Failed to reset running repos on worker startup")

    wake()

    github = get_github_client()
    embedder = GeminiEmbedder(get_settings().GEMINI_API_KEY)
    try:
        while not _stop_event.is_set():
            _wake_event.clear()
            try:
                processed = run_one(session_factory, github, embedder)
            except Exception:
                logger.exception("Unhandled error in ingest worker loop")
                processed = False

            if processed:
                continue
            if _stop_event.is_set():
                break
            _wake_event.wait()
    finally:
        embedder.close()


def start() -> None:
    global _thread
    with _lock:
        if _thread is not None and _thread.is_alive():
            return
        if not get_settings().GEMINI_API_KEY.strip():
            logger.warning(
                "GEMINI_API_KEY is not set; repo ingestion will mark claimed repos as failed"
            )
        _stop_event.clear()
        _wake_event.clear()
        _thread = threading.Thread(
            target=_worker_loop,
            name="akasha-ingest-worker",
            daemon=True,
        )
        _thread.start()


def stop(timeout: float = 5.0) -> None:
    global _thread
    with _lock:
        thread = _thread
        if thread is None:
            return
        _stop_event.set()
        _wake_event.set()
    thread.join(timeout=timeout)
    with _lock:
        if _thread is thread:
            _thread = None


def wake() -> None:
    with _lock:
        if _thread is None or not _thread.is_alive():
            return
        _wake_event.set()
