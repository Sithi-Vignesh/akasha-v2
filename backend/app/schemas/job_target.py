from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class JobTargetCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    company: str | None = Field(default=None, max_length=200)
    jd_text: str = Field(min_length=1, max_length=20000)

    @field_validator("title", "jd_text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be empty or whitespace-only")
        return value.strip()

    @field_validator("company")
    @classmethod
    def _strip_company(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class JobTargetSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    company: str | None
    jd_hash: str
    created_at: datetime


class JobTargetOut(JobTargetSummaryOut):
    jd_text: str
