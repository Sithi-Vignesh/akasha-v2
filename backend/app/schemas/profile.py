from typing import Annotated

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field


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


class ProfileIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: _opt_str(100) = None
    headline: _opt_str(200) = None
    email: _opt_str(254) = None
    phone: _opt_str(30) = None
    location: _opt_str(100) = None
    github_url: _opt_url(300) = None
    linkedin_url: _opt_url(300) = None
    website_url: _opt_url(300) = None
    summary: _opt_str(2000) = None


class ProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    full_name: str | None = None
    headline: str | None = None
    email: str | None = None
    phone: str | None = None
    location: str | None = None
    github_url: str | None = None
    linkedin_url: str | None = None
    website_url: str | None = None
    summary: str | None = None
    kb_version: int = 1
