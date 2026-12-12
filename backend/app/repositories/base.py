from typing import Any
from uuid import UUID

from sqlalchemy import Select, delete, func, select
from sqlalchemy.orm import Session

from app.models.base import Base


class RepoNotOwned(LookupError):
    """repo_id does not exist or belongs to another user."""


def _require_uuid(user_id: object) -> UUID:
    if not isinstance(user_id, UUID):
        raise TypeError("user_id must be a UUID; convert at the route boundary")
    return user_id


class UserScopedRepository[T: Base]:
    """Every query is built by _scoped(); nothing else touches select(model)."""

    def __init__(self, session: Session, model: type[T]) -> None:
        self.session = session
        self.model = model

    def _scoped(self, user_id: UUID) -> Select[tuple[T]]:
        return select(self.model).where(
            self.model.user_id == _require_uuid(user_id)  # type: ignore[attr-defined]
        )

    def get(self, user_id: UUID, id_: UUID) -> T | None:
        stmt = self._scoped(user_id).where(self.model.id == id_)  # type: ignore[attr-defined]
        return self.session.scalars(stmt).first()

    def list_all(self, user_id: UUID, *, limit: int = 100, offset: int = 0) -> list[T]:
        stmt = self._scoped(user_id).limit(limit).offset(offset)
        return list(self.session.scalars(stmt))

    def count(self, user_id: UUID) -> int:
        stmt = select(func.count()).select_from(self._scoped(user_id).subquery())
        return self.session.scalar(stmt) or 0

    def add(self, user_id: UUID, **fields: Any) -> T:
        if "user_id" in fields:
            raise ValueError("user_id is set by the repository, not the caller")
        obj = self.model(user_id=_require_uuid(user_id), **fields)
        self.session.add(obj)
        self.session.flush()
        return obj

    def delete(self, user_id: UUID, id_: UUID) -> bool:
        stmt = delete(self.model).where(
            self.model.user_id == _require_uuid(user_id),  # type: ignore[attr-defined]
            self.model.id == id_,  # type: ignore[attr-defined]
        )
        return self.session.execute(stmt).rowcount > 0

    def delete_all(self, user_id: UUID) -> int:
        stmt = delete(self.model).where(
            self.model.user_id == _require_uuid(user_id)  # type: ignore[attr-defined]
        )
        return self.session.execute(stmt).rowcount
