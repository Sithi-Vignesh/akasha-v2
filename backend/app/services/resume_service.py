from types import SimpleNamespace
from typing import Any
from uuid import UUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.repositories import JobTargetRepository, ProfileEntryRepository, ProfileRepository, RepoCardRepository, ResumeRepository
from app.schemas.resume import GeneratedResume
from app.services.evidence import RepoCardInput
from app.services.llm import LlmCallLogger, get_structured_model
from app.services.resume_graph import generate_resume_content
from app.services.retrieval import retrieve_repos
from app.core.config import get_settings
from app.services.embedder import GeminiEmbedder

class ResumeNotFound(LookupError): pass

def _plain_entry(entry: Any) -> Any:
    return SimpleNamespace(id=entry.id, kind=entry.kind, title=entry.title, org=entry.org, start=entry.start, end=entry.end, details=dict(entry.details or {}))

def generate_resume(session: Session, user_id: UUID, job_target_id: UUID, *, regenerate: bool = False, api_key: str | None = None, model: Any = None, embedder: Any = None):
    job = JobTargetRepository(session).get(user_id, job_target_id)
    if job is None: raise ResumeNotFound("Job target not found")
    profile = ProfileRepository(session).get(user_id)
    if profile is None: raise LookupError("Profile not found; add a profile before generating a resume")
    repo = ResumeRepository(session)
    latest = repo.latest_for_job(user_id, job_target_id)
    if not regenerate and latest is not None and latest.kb_version == profile.kb_version: return latest, [], True
    entries = [_plain_entry(e) for e in ProfileEntryRepository(session).list_ordered(user_id)]

    owns_embedder = embedder is None
    if owns_embedder:
        embedder = GeminiEmbedder(get_settings().GEMINI_API_KEY, user_id=user_id)
    try:
        hits = retrieve_repos(session, user_id, embedder, job.jd_text, limit=15)
    finally:
        if owns_embedder:
            embedder.close()

    chunks = RepoCardRepository(session).get_for_user(user_id, [h.repo_id for h in hits])
    cards = [RepoCardInput(repo_id=h.repo_id, full_name=h.full_name, text=str(chunks[h.repo_id].content), url=(chunks[h.repo_id].meta or {}).get("html_url") or f"https://github.com/{h.full_name}", language=(chunks[h.repo_id].meta or {}).get("language")) for h in hits if h.repo_id in chunks]
    if not any(e.kind in {"experience", "project"} for e in entries) and not cards: raise ValueError("Resume generation needs an experience entry, project entry, or repository card")
    kb_version, title, company, jd_text = int(profile.kb_version), str(job.title), job.company, str(job.jd_text)
    session.commit()
    key_source = "user" if api_key and api_key.strip() else "server"
    llm = model or get_structured_model(GeneratedResume, api_key, callbacks=[LlmCallLogger(user_id=user_id, endpoint="resume_generate", key_source=key_source)])
    result = generate_resume_content(llm, jd_title=title, jd_company=company, jd_text=jd_text, entries=entries, repo_cards=cards)
    for attempt in range(2):
        try:
            if JobTargetRepository(session).get(user_id, job_target_id) is None: raise ResumeNotFound("Job target was deleted during resume generation")
            row = repo.add_resume(user_id, job_target_id=job_target_id, version=repo.next_version(user_id, job_target_id), kb_version=kb_version, origin="generated", content=result.content.model_dump(mode="json"), sources=result.sources, latex=None, model=getattr(llm, "model_name", None), parent_resume_id=None, fit_score=None, is_starred=False)
            session.commit(); return row, result.notices, False
        except IntegrityError:
            session.rollback()
            if attempt: raise
    raise AssertionError("unreachable")
