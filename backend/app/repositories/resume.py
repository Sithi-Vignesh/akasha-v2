from typing import Any
from uuid import UUID
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.models.chunk import Chunk
from app.models.resume import Resume
from app.repositories.base import UserScopedRepository, _require_uuid

class ResumeRepository(UserScopedRepository[Resume]):
    def __init__(self, session: Session) -> None: super().__init__(session, Resume)
    def latest_for_job(self, user_id: UUID, job_target_id: UUID) -> Resume | None:
        return self.session.scalars(self._scoped(user_id).where(Resume.job_target_id == job_target_id).order_by(Resume.version.desc()).limit(1)).first()
    def next_version(self, user_id: UUID, job_target_id: UUID) -> int:
        value = self.session.scalar(select(func.max(Resume.version)).where(Resume.user_id == _require_uuid(user_id), Resume.job_target_id == job_target_id))
        return int(value or 0) + 1
    def add_resume(self, user_id: UUID, **fields: Any) -> Resume: return self.add(user_id, **fields)

class RepoCardRepository:
    def __init__(self, session: Session) -> None: self.session = session
    def get_for_user(self, user_id: UUID, repo_ids: list[UUID]) -> dict[UUID, Chunk]:
        if not repo_ids: return {}
        rows = self.session.scalars(select(Chunk).where(Chunk.user_id == _require_uuid(user_id), Chunk.source_type == "repo_file", Chunk.source_id.in_([str(x) for x in repo_ids]), Chunk.meta["kind"].as_string() == "repo_card"))
        return {UUID(str(row.source_id)): row for row in rows}
