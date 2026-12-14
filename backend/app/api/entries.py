from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_user_id
from app.repositories import ProfileEntryRepository, ProfileRepository
from app.schemas.entry import (
    KINDS,
    EntryCreate,
    EntryOut,
    EntryUpdate,
    Kind,
    validate_details,
)

router = APIRouter(prefix="/profile/entries", tags=["profile"])


def ensure_profile(repo_profile: ProfileRepository, uid: UUID) -> None:
    if repo_profile.get(uid) is None:
        repo_profile.upsert(uid)


@router.get("", response_model=list[EntryOut])
def list_entries(
    db: Annotated[Session, Depends(get_db)],
    uid: Annotated[UUID, Depends(get_user_id)],
    kind: Annotated[Kind | None, Query()] = None,
) -> list[EntryOut]:
    if kind is not None and kind not in KINDS:
        raise HTTPException(status_code=422, detail="Invalid kind")
    entries = ProfileEntryRepository(db).list_ordered(uid, kind=kind)
    return [EntryOut.model_validate(e) for e in entries]


@router.post("", response_model=EntryOut, status_code=status.HTTP_201_CREATED)
def create_entry(
    body: EntryCreate,
    db: Annotated[Session, Depends(get_db)],
    uid: Annotated[UUID, Depends(get_user_id)],
) -> EntryOut:
    entry_repo = ProfileEntryRepository(db)
    if entry_repo.count(uid) >= 100:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Entry limit reached",
        )
    profile_repo = ProfileRepository(db)
    ensure_profile(profile_repo, uid)
    entry = entry_repo.add(uid, **body.model_dump())
    profile_repo.bump_kb_version(uid)
    db.commit()
    db.refresh(entry)
    return EntryOut.model_validate(entry)


@router.put("/{entry_id}", response_model=EntryOut)
def update_entry(
    entry_id: UUID,
    body: EntryUpdate,
    db: Annotated[Session, Depends(get_db)],
    uid: Annotated[UUID, Depends(get_user_id)],
) -> EntryOut:
    entry_repo = ProfileEntryRepository(db)
    entry = entry_repo.get(uid, entry_id)
    if entry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Entry not found",
        )
    try:
        details = validate_details(entry.kind, body.details)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=exc.errors(include_url=False, include_context=False),
        ) from exc

    fields = {
        "title": body.title,
        "org": body.org,
        "start": body.start,
        "end": body.end,
        "details": details,
    }
    changed = any(getattr(entry, k) != v for k, v in fields.items())
    if changed:
        entry_repo.update(uid, entry_id, **fields)
        ProfileRepository(db).bump_kb_version(uid)
    db.commit()
    db.refresh(entry)
    return EntryOut.model_validate(entry)


@router.delete("/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_entry(
    entry_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    uid: Annotated[UUID, Depends(get_user_id)],
) -> None:
    deleted = ProfileEntryRepository(db).delete(uid, entry_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Entry not found",
        )
    ProfileRepository(db).bump_kb_version(uid)
    db.commit()
