import hashlib
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.resume import JobTarget
from app.repositories.base import UserScopedRepository, _require_uuid


def normalize_jd_hash(jd_text: str) -> str:
    collapsed = " ".join(jd_text.strip().split())
    return hashlib.sha256(collapsed.encode("utf-8")).hexdigest()


class JobTargetRepository(UserScopedRepository[JobTarget]):
    def __init__(self, session: Session) -> None:
        super().__init__(session, JobTarget)

    def create_or_get(
        self,
        user_id: UUID,
        *,
        title: str,
        company: str | None,
        jd_text: str,
    ) -> tuple[JobTarget, bool]:
        uid = _require_uuid(user_id)
        jd_hash = normalize_jd_hash(jd_text)
        existing = self.session.scalars(
            self._scoped(uid).where(JobTarget.jd_hash == jd_hash)
        ).first()
        if existing is not None:
            return existing, False

        try:
            with self.session.begin_nested():
                created = self.add(
                    uid,
                    title=title,
                    company=company,
                    jd_text=jd_text,
                    jd_hash=jd_hash,
                )
            return created, True
        except IntegrityError:
            existing = self.session.scalars(
                self._scoped(uid).where(JobTarget.jd_hash == jd_hash)
            ).first()
            if existing is not None:
                return existing, False
            raise

    def list_newest(
        self,
        user_id: UUID,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[JobTarget]:
        stmt = (
            self._scoped(user_id)
            .order_by(JobTarget.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(self.session.scalars(stmt))
