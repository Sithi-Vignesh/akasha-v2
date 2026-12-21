from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models.base import Base
from app.models.repo import CommitSummary, DocJob, Document, Repo
from app.repositories.base import RepoNotOwned, UserScopedRepository, _require_uuid

T = TypeVar("T", bound=Base)


class RepoRepository(UserScopedRepository[Repo]):
    def __init__(self, session: Session) -> None:
        super().__init__(session, Repo)

    def get_by_full_name(self, user_id: UUID, full_name: str) -> Repo | None:
        stmt = self._scoped(user_id).where(Repo.full_name == full_name)
        return self.session.scalars(stmt).first()

    def requeue_failed(self, user_id: UUID, repo_id: UUID) -> bool:
        stmt = (
            update(Repo)
            .where(
                Repo.user_id == _require_uuid(user_id),
                Repo.id == _require_uuid(repo_id),
                Repo.ingest_status == "failed",
            )
            .values(ingest_status="pending")
        )
        return (self.session.execute(stmt).rowcount or 0) > 0


class RepoOwnedRepository(UserScopedRepository[T]):
    def add(self, user_id: UUID, **fields: Any) -> T:
        if "repo_id" not in fields:
            raise ValueError("repo_id is required")
        repo_id = fields["repo_id"]
        if RepoRepository(self.session).get(user_id, repo_id) is None:
            raise RepoNotOwned(f"Repo {repo_id} not found for user")
        return super().add(user_id, **fields)

    def list_for_repo(
        self,
        user_id: UUID,
        repo_id: UUID,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[T]:
        stmt = (
            self._scoped(user_id)
            .where(self.model.repo_id == repo_id)  # type: ignore[attr-defined]
            .limit(limit)
            .offset(offset)
        )
        return list(self.session.scalars(stmt))


class CommitSummaryRepository(RepoOwnedRepository[CommitSummary]):
    def __init__(self, session: Session) -> None:
        super().__init__(session, CommitSummary)


class DocJobRepository(RepoOwnedRepository[DocJob]):
    def __init__(self, session: Session) -> None:
        super().__init__(session, DocJob)


class DocumentRepository(RepoOwnedRepository[Document]):
    def __init__(self, session: Session) -> None:
        super().__init__(session, Document)
