from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class JobTarget(Base):
    __tablename__ = "job_targets"
    __table_args__ = (
        Index("ix_job_targets_user_id_created_at", "user_id", "created_at"),
        UniqueConstraint("user_id", "jd_hash", name="uq_job_targets_user_id_jd_hash"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(index=True)
    title: Mapped[str] = mapped_column(Text)
    company: Mapped[str | None] = mapped_column(Text)
    jd_text: Mapped[str] = mapped_column(Text)
    jd_hash: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Resume(Base):
    __tablename__ = "resumes"
    __table_args__ = (
        UniqueConstraint(
            "job_target_id", "version", name="uq_resumes_job_target_id_version"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(index=True)
    job_target_id: Mapped[UUID] = mapped_column(
        ForeignKey("job_targets.id", ondelete="CASCADE")
    )
    version: Mapped[int] = mapped_column(Integer)
    latex: Mapped[str | None] = mapped_column(Text)
    kb_version: Mapped[int] = mapped_column(Integer)
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    model: Mapped[str | None] = mapped_column(Text)
    sources: Mapped[list[Any]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    fit_score: Mapped[float | None] = mapped_column(Float)
    origin: Mapped[str] = mapped_column(Text)
    parent_resume_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("resumes.id", ondelete="SET NULL")
    )
    is_starred: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
