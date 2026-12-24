from datetime import datetime, timedelta, timezone
from threading import Lock
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.telemetry import LLMCall
from app.repositories import JobTargetRepository, ProfileEntryRepository, ProfileRepository, RepoCardRepository, ResumeRepository
from app.schemas.resume import GeneratedResume
from app.services.embedder import GeminiEmbedder
from app.services.evidence import RepoCardInput
from app.services.llm import LlmCallLogger, get_structured_model
from app.services.resume_graph import generate_resume_content
from app.services.retrieval import retrieve_repos


class ResumeNotFound(LookupError):
    pass


class ResumeProfileMissing(Exception):
    pass


class ResumeEvidenceMissing(Exception):
    pass


class ResumeRateLimited(Exception):
    pass


class ResumeAlreadyGenerating(Exception):
    pass


_guard_lock = Lock()
_active_users: set[UUID] = set()


def _acquire_user(user_id: UUID) -> bool:
    with _guard_lock:
        if user_id in _active_users:
            return False
        _active_users.add(user_id)
        return True


def _release_user(user_id: UUID) -> None:
    with _guard_lock:
        _active_users.discard(user_id)


def _plain_entry(entry: Any) -> Any:
    return SimpleNamespace(
        id=entry.id, kind=entry.kind, title=entry.title, org=entry.org,
        start=entry.start, end=entry.end, details=dict(entry.details or {}),
    )


def generate_resume(session: Session, user_id: UUID, job_target_id: UUID, *, regenerate: bool = False, api_key: str | None = None, model: Any = None, embedder: Any = None):
    job = JobTargetRepository(session).get(user_id, job_target_id)
    if job is None:
        raise ResumeNotFound()
    profile = ProfileRepository(session).get(user_id)
    if profile is None:
        raise ResumeProfileMissing()
    repo = ResumeRepository(session)
    latest = repo.latest_for_job(user_id, job_target_id)
    if not regenerate and latest is not None and latest.kb_version == profile.kb_version:
        return latest, [], True

    if not _acquire_user(user_id):
        raise ResumeAlreadyGenerating()
    try:
        entries = [_plain_entry(e) for e in ProfileEntryRepository(session).list_ordered(user_id)]
        if not (api_key and api_key.strip()):
            cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
            count = session.scalar(select(func.count()).select_from(LLMCall).where(
                LLMCall.user_id == user_id,
                LLMCall.endpoint == "resume_generate",
                LLMCall.key_source == "server",
                LLMCall.created_at >= cutoff,
            )) or 0
            if count >= get_settings().RESUME_DAILY_LLM_CALL_LIMIT:
                raise ResumeRateLimited()

        owns_embedder = embedder is None
        if owns_embedder:
            embedder = GeminiEmbedder(get_settings().GEMINI_API_KEY, user_id=user_id)
        try:
            hits = retrieve_repos(session, user_id, embedder, job.jd_text, limit=15)
        finally:
            if owns_embedder:
                embedder.close()

        chunks = RepoCardRepository(session).get_for_user(user_id, [h.repo_id for h in hits])
        cards = [RepoCardInput(
            repo_id=h.repo_id, full_name=h.full_name, text=str(chunks[h.repo_id].content),
            url=(chunks[h.repo_id].meta or {}).get("html_url") or f"https://github.com/{h.full_name}",
            language=(chunks[h.repo_id].meta or {}).get("language"),
        ) for h in hits if h.repo_id in chunks]
        if not any(e.kind in {"experience", "project"} for e in entries) and not cards:
            raise ResumeEvidenceMissing()

        kb_version, title, company, jd_text = int(profile.kb_version), str(job.title), job.company, str(job.jd_text)
        session.commit()
        key_source = "user" if api_key and api_key.strip() else "server"
        llm = model or get_structured_model(GeneratedResume, api_key, callbacks=[LlmCallLogger(user_id=user_id, endpoint="resume_generate", key_source=key_source)])
        result = generate_resume_content(llm, jd_title=title, jd_company=company, jd_text=jd_text, entries=entries, repo_cards=cards)
        for attempt in range(2):
            try:
                if JobTargetRepository(session).get(user_id, job_target_id) is None:
                    raise ResumeNotFound()
                row = repo.add_resume(user_id, job_target_id=job_target_id, version=repo.next_version(user_id, job_target_id), kb_version=kb_version, origin="generated", content=result.content.model_dump(mode="json"), sources=result.sources, latex=None, model=getattr(llm, "model_name", None), parent_resume_id=None, fit_score=None, is_starred=False)
                session.commit()
                return row, result.notices, False
            except IntegrityError:
                session.rollback()
                if attempt:
                    raise
        raise AssertionError("unreachable")
    finally:
        _release_user(user_id)
