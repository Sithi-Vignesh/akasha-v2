import re
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator

_FULL_NAME_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}$"
)


class RepoSelectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str

    @field_validator("full_name", mode="before")
    @classmethod
    def _validate_full_name(cls, value: object) -> str:
        if not isinstance(value, str):
            raise TypeError("full_name must be a string")
        cleaned = value.strip()
        if not _FULL_NAME_RE.match(cleaned):
            raise ValueError("Invalid repository full_name")
        _, name = cleaned.split("/", 1)
        if name in (".", ".."):
            raise ValueError("Invalid repository name")
        return cleaned


class GithubRepoOut(BaseModel):
    full_name: str
    description: str | None = None
    language: str | None = None
    default_branch: str
    pushed_at: str | None = None
    archived: bool
    selected: bool


class RepoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    default_branch: str
    last_commit_sha: str | None = None
    ingest_status: str
