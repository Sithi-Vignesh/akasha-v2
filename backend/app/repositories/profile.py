from typing import Any
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.models.profile import Profile, ProfileEntry
from app.repositories.base import UserScopedRepository, _require_uuid


class ProfileRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, user_id: UUID) -> Profile | None:
        stmt = select(Profile).where(Profile.user_id == _require_uuid(user_id))
        return self.session.scalars(stmt).first()

    def upsert(self, user_id: UUID, **fields: Any) -> Profile:
        if "user_id" in fields or "kb_version" in fields:
            raise ValueError("user_id and kb_version cannot be set via upsert")
        uid = _require_uuid(user_id)
        profile = self.get(uid)
        if profile is None:
            profile = Profile(user_id=uid, **fields)
            self.session.add(profile)
        else:
            for key, value in fields.items():
                setattr(profile, key, value)
        self.session.flush()
        return profile

    def bump_kb_version(self, user_id: UUID) -> int:
        uid = _require_uuid(user_id)
        stmt = (
            update(Profile)
            .where(Profile.user_id == uid)
            .values(kb_version=Profile.kb_version + 1)
            .returning(Profile.kb_version)
        )
        new_version = self.session.scalar(stmt)
        if new_version is None:
            raise LookupError(f"Profile not found for user {uid}")
        return new_version

    def delete_all(self, user_id: UUID) -> int:
        stmt = delete(Profile).where(Profile.user_id == _require_uuid(user_id))
        return self.session.execute(stmt).rowcount


class ProfileEntryRepository(UserScopedRepository[ProfileEntry]):
    def __init__(self, session: Session) -> None:
        super().__init__(session, ProfileEntry)

    def list_by_kind(
        self,
        user_id: UUID,
        kind: str,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ProfileEntry]:
        stmt = (
            self._scoped(user_id)
            .where(ProfileEntry.kind == kind)
            .limit(limit)
            .offset(offset)
        )
        return list(self.session.scalars(stmt))

    def list_ordered(
        self,
        user_id: UUID,
        kind: str | None = None,
    ) -> list[ProfileEntry]:
        stmt = self._scoped(user_id)
        if kind is not None:
            stmt = stmt.where(ProfileEntry.kind == kind)
        stmt = stmt.order_by(ProfileEntry.created_at, ProfileEntry.id)
        return list(self.session.scalars(stmt))

    def update(self, user_id: UUID, id_: UUID, **fields: Any) -> ProfileEntry | None:
        forbidden = {"user_id", "id", "kind", "created_at"}
        if forbidden & fields.keys():
            raise ValueError("Cannot update immutable ProfileEntry fields")
        entry = self.get(user_id, id_)
        if entry is None:
            return None
        for key, value in fields.items():
            setattr(entry, key, value)
        self.session.flush()
        return entry
