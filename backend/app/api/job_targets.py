from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_user_id
from app.repositories import JobTargetRepository
from app.schemas.job_target import JobTargetCreate, JobTargetOut, JobTargetSummaryOut
from app.schemas.resume import GenerateResumeRequest, GenerateResumeResponse
import logging

from app.services.embedder import EmbedError
from app.services.resume_graph import GenerationError
from app.services.resume_service import (
    ResumeAlreadyGenerating, ResumeEvidenceMissing, ResumeNotFound,
    ResumeProfileMissing, ResumeRateLimited, generate_resume,
)

logger = logging.getLogger("akasha.resume")

router = APIRouter(prefix="/job-targets", tags=["job-targets"])


@router.post("/{job_target_id}/generate", response_model=GenerateResumeResponse)
def generate_job_resume(
    job_target_id: UUID,
    body: GenerateResumeRequest,
    db: Annotated[Session, Depends(get_db)],
    uid: Annotated[UUID, Depends(get_user_id)],
) -> GenerateResumeResponse:
    try:
        row, notices, cached = generate_resume(db, uid, job_target_id, regenerate=body.regenerate)
    except ResumeNotFound:
        raise HTTPException(status_code=404, detail="Job target not found") from None
    except ResumeProfileMissing:
        raise HTTPException(status_code=422, detail="Profile not found") from None
    except ResumeEvidenceMissing:
        raise HTTPException(status_code=422, detail="Add experience, a project, or a repository before generating") from None
    except ResumeRateLimited:
        raise HTTPException(status_code=429, detail="Daily resume generation limit reached") from None
    except ResumeAlreadyGenerating:
        raise HTTPException(status_code=409, detail="A resume is already being generated") from None
    except (GenerationError, EmbedError) as exc:
        logger.warning("Resume generation failed: %s", exc)
        raise HTTPException(status_code=502, detail="Resume generation failed") from None
    fields = ("id", "job_target_id", "version", "kb_version", "content", "sources", "created_at")
    return GenerateResumeResponse(**{f: getattr(row, f) for f in fields}, notices=notices, cached=cached)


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
