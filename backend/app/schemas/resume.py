from collections.abc import Sequence
from typing import Any
from uuid import UUID

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

from app.services.evidence import EvidenceSet


class GeneratedBullet(BaseModel):
    text: str
    evidence: list[str] = Field(default_factory=list)


class GeneratedItem(BaseModel):
    anchor: str
    bullets: list[GeneratedBullet] = Field(default_factory=list)


class GeneratedResume(BaseModel):
    items: list[GeneratedItem] = Field(default_factory=list)


class ResumeBullet(BaseModel):
    text: str
    evidence: list[str]


class ResumeItem(BaseModel):
    heading: str
    subheading: str | None = None
    dates: str | None = None
    link: str | None = None
    bullets: list[ResumeBullet] = Field(default_factory=list)


class ResumeContent(BaseModel):
    education: list[ResumeItem] = Field(default_factory=list)
    experience: list[ResumeItem] = Field(default_factory=list)
    projects: list[ResumeItem] = Field(default_factory=list)
    skills: list[ResumeItem] = Field(default_factory=list)
    achievements: list[ResumeItem] = Field(default_factory=list)


class GenerateResumeRequest(BaseModel):
    regenerate: bool = False


class GenerateResumeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    job_target_id: UUID
    version: int
    kb_version: int
    content: dict[str, Any]
    sources: list[Any]
    created_at: datetime
    notices: list[str]
    cached: bool


def _format_dates(start: str | None, end: str | None) -> str | None:
    if start and end:
        return f"{start} - {end}"
    if start:
        return f"{start} - Present"
    if end:
        return end
    return None


def assemble_resume(
    generated: GeneratedResume,
    evidence_set: EvidenceSet,
    entries: Sequence[Any],
) -> ResumeContent:
    entries_by_id: dict[UUID, Any] = {e.id: e for e in entries}
    label_by_entry_id: dict[UUID, str] = {
        item.ref_id: item.label
        for item in evidence_set.items
        if item.type == "profile_entry"
    }

    education: list[ResumeItem] = []
    skills: list[ResumeItem] = []
    achievements: list[ResumeItem] = []

    for entry in entries:
        kind = str(getattr(entry, "kind", ""))
        if kind not in {"education", "skill", "achievement"}:
            continue
        label = label_by_entry_id.get(entry.id)
        if label is None:
            raise ValueError(f"Missing evidence label for {kind} entry {entry.id}")
        details = getattr(entry, "details", None) or {}
        dates = _format_dates(getattr(entry, "start", None), getattr(entry, "end", None))

        if kind == "education":
            raw_bullets = list(details.get("bullets") or [])
            if details.get("score"):
                raw_bullets.append(f"Score: {details['score']}")
            education.append(
                ResumeItem(
                    heading=str(entry.title),
                    subheading=getattr(entry, "org", None),
                    dates=dates,
                    bullets=[ResumeBullet(text=b, evidence=[label]) for b in raw_bullets],
                )
            )
        elif kind == "skill":
            raw_items = list(details.get("items") or [])
            bullets = (
                [ResumeBullet(text=", ".join(raw_items), evidence=[label])]
                if raw_items
                else []
            )
            skills.append(
                ResumeItem(
                    heading=str(entry.title),
                    bullets=bullets,
                )
            )
        elif kind == "achievement":
            raw_bullets = list(details.get("bullets") or [])
            achievements.append(
                ResumeItem(
                    heading=str(entry.title),
                    subheading=getattr(entry, "org", None),
                    dates=dates,
                    bullets=[ResumeBullet(text=b, evidence=[label]) for b in raw_bullets],
                )
            )

    experience: list[ResumeItem] = []
    projects: list[ResumeItem] = []

    for gen_item in generated.items:
        ev = evidence_set.lookup(gen_item.anchor)
        if ev is None:
            raise ValueError(f"Unknown anchor label: {gen_item.anchor}")

        bullets = [
            ResumeBullet(text=b.text, evidence=list(b.evidence))
            for b in gen_item.bullets
        ]

        if ev.type == "repo":
            projects.append(
                ResumeItem(
                    heading=ev.title,
                    subheading=ev.language,
                    link=ev.url,
                    bullets=bullets,
                )
            )
            continue

        entry = entries_by_id.get(ev.ref_id)
        if entry is None:
            raise ValueError(f"Entry {ev.ref_id} for anchor {gen_item.anchor} not found")

        kind = str(getattr(entry, "kind", ""))
        if kind not in {"experience", "project"}:
            raise ValueError(
                f"Anchor {gen_item.anchor} points to non-generatable kind '{kind}'"
            )
        details = getattr(entry, "details", None) or {}
        item = ResumeItem(
            heading=str(entry.title),
            subheading=getattr(entry, "org", None),
            dates=_format_dates(getattr(entry, "start", None), getattr(entry, "end", None)),
            link=details.get("url") if isinstance(details, dict) else None,
            bullets=bullets,
        )
        if kind == "experience":
            experience.append(item)
        else:
            projects.append(item)

    return ResumeContent(
        education=education,
        experience=experience,
        projects=projects,
        skills=skills,
        achievements=achievements,
    )
