from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_user_id
from app.repositories import JobTargetRepository
from app.schemas.job_target import JobTargetCreate, JobTargetOut, JobTargetSummaryOut

router = APIRouter(prefix="/job-targets", tags=["job-targets"])


@router.post("", response_model=JobTargetOut, status_code=status.HTTP_201_CREATED)
def create_job_target(
    body: JobTargetCreate,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    uid: Annotated[UUID, Depends(get_user_id)],
) -> JobTargetOut:
    repo = JobTargetRepository(db)
    job_target, created = repo.create_or_get(
        uid,
        title=body.title,
        company=body.company,
        jd_text=body.jd_text,
    )
    if created:
        db.commit()
        db.refresh(job_target)
    else:
        response.status_code = status.HTTP_200_OK
    return JobTargetOut.model_validate(job_target)


@router.get("", response_model=list[JobTargetSummaryOut])
def list_job_targets(
    db: Annotated[Session, Depends(get_db)],
    uid: Annotated[UUID, Depends(get_user_id)],
) -> list[JobTargetSummaryOut]:
    items = JobTargetRepository(db).list_newest(uid)
    return [JobTargetSummaryOut.model_validate(item) for item in items]


@router.get("/{job_target_id}", response_model=JobTargetOut)
def get_job_target(
    job_target_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    uid: Annotated[UUID, Depends(get_user_id)],
) -> JobTargetOut:
    item = JobTargetRepository(db).get(uid, job_target_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job target not found")
    return JobTargetOut.model_validate(item)


@router.delete("/{job_target_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_job_target(
    job_target_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    uid: Annotated[UUID, Depends(get_user_id)],
) -> None:
    deleted = JobTargetRepository(db).delete(uid, job_target_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job target not found")
    db.commit()
