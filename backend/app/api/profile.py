from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_user_id
from app.repositories import ProfileRepository
from app.schemas.profile import ProfileIn, ProfileOut

router = APIRouter(prefix="/profile", tags=["profile"])


@router.get("", response_model=ProfileOut)
def get_profile(
    db: Annotated[Session, Depends(get_db)],
    uid: Annotated[UUID, Depends(get_user_id)],
) -> ProfileOut:
    profile = ProfileRepository(db).get(uid)
    if profile is None:
        return ProfileOut()
    return ProfileOut.model_validate(profile)


@router.put("", response_model=ProfileOut)
def put_profile(
    body: ProfileIn,
    db: Annotated[Session, Depends(get_db)],
    uid: Annotated[UUID, Depends(get_user_id)],
) -> ProfileOut:
    repo = ProfileRepository(db)
    fields = body.model_dump()
    for attempt in (1, 2):
        try:
            existing = repo.get(uid)
            if existing is None:
                repo.upsert(uid, **fields)
            elif any(getattr(existing, k) != v for k, v in fields.items()):
                repo.upsert(uid, **fields)
                repo.bump_kb_version(uid)
            db.commit()
            break
        except IntegrityError:
            db.rollback()
            if attempt == 2:
                raise
    profile = repo.get(uid)
    db.refresh(profile)
    return ProfileOut.model_validate(profile)
