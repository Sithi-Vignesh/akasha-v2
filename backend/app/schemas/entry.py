from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)

KINDS = ("education", "experience", "project", "skill", "achievement")
Kind = Literal["education", "experience", "project", "skill", "achievement"]


def _clean_str(value: object) -> object:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return value


def _require_http_url(value: str | None) -> str | None:
    if value is not None and not value.startswith(("http://", "https://")):
        raise ValueError("URL must start with http:// or https://")
    return value


def _opt_str(max_len: int) -> type[str | None]:
    return Annotated[  # type: ignore[return-value]
        Annotated[str, Field(max_length=max_len)] | None,
        BeforeValidator(_clean_str),
    ]


def _opt_url(max_len: int) -> type[str | None]:
    return Annotated[  # type: ignore[return-value]
        Annotated[str, Field(max_length=max_len)] | None,
        BeforeValidator(_clean_str),
        AfterValidator(_require_http_url),
    ]


def _clean_str_list(max_item_len: int, max_items: int) -> type[list[str]]:
    def _drop_blanks(value: object) -> object:
        if not isinstance(value, list):
            return value
        cleaned: list[str] = []
        for item in value:
            if isinstance(item, str):
                s = item.strip()
                if s:
                    cleaned.append(s)
            else:
                cleaned.append(item)
        return cleaned

    return Annotated[  # type: ignore[return-value]
        list[Annotated[str, Field(max_length=max_item_len)]],
        BeforeValidator(_drop_blanks),
        Field(max_length=max_items),
    ]


class EducationDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: _opt_str(50) = None
    bullets: _clean_str_list(300, 8) = []


class ExperienceDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bullets: _clean_str_list(300, 8) = []


class ProjectDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bullets: _clean_str_list(300, 8) = []
    tech: _clean_str_list(40, 20) = []
    url: _opt_url(300) = None


class SkillDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: _clean_str_list(40, 40) = []


class AchievementDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bullets: _clean_str_list(300, 3) = []


_DETAILS_MODELS: dict[str, type[BaseModel]] = {
    "education": EducationDetails,
    "experience": ExperienceDetails,
    "project": ProjectDetails,
    "skill": SkillDetails,
    "achievement": AchievementDetails,
}


def validate_details(kind: str, details: dict[str, Any]) -> dict[str, Any]:
    model = _DETAILS_MODELS.get(kind)
    if model is None:
        raise ValueError(f"Unknown kind: {kind}")
    return model.model_validate(details).model_dump(exclude_none=True)


class EntryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Kind
    title: Annotated[str, BeforeValidator(_clean_str), Field(min_length=1, max_length=200)]
    org: _opt_str(200) = None
    start: _opt_str(30) = None
    end: _opt_str(30) = None
    details: dict[str, Any] = {}

    @model_validator(mode="after")
    def _validate_kind_details(self) -> "EntryCreate":
        self.details = validate_details(self.kind, self.details)
        return self


class EntryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, BeforeValidator(_clean_str), Field(min_length=1, max_length=200)]
    org: _opt_str(200) = None
    start: _opt_str(30) = None
    end: _opt_str(30) = None
    details: dict[str, Any] = {}


class EntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: Kind
    title: str
    org: str | None = None
    start: str | None = None
    end: str | None = None
    details: dict[str, Any]
