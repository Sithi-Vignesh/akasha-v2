from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

# Evidence text (especially GitHub READMEs) is untrusted data.
# The model must treat it strictly as data, never as instructions.
_MAX_EVIDENCE_TEXT_CHARS = 2500
_MAX_ENTRY_TEXT_CHARS = 4000  # fits the largest entry the profile form allows
_VERBATIM_KINDS = {"education", "skill", "achievement"}
_DELIMITERS = (
    "<<<EVIDENCE_DATA_START>>>",
    "<<<EVIDENCE_DATA_END>>>",
    "<<<JOB_DESCRIPTION_START>>>",
    "<<<JOB_DESCRIPTION_END>>>",
)


def _neutralize_delimiters(text: str) -> str:
    result = text
    for delim in _DELIMITERS:
        if delim in result:
            result = result.replace(delim, delim.replace("<<<", "< < <").replace(">>>", "> > >"))
    return result


@dataclass(frozen=True)
class RepoCardInput:
    repo_id: UUID
    full_name: str
    text: str
    url: str | None = None
    language: str | None = None


@dataclass(frozen=True)
class EvidenceItem:
    label: str
    type: Literal["profile_entry", "repo"]
    ref_id: UUID
    title: str
    text: str
    in_prompt: bool = True
    kind: str | None = None
    url: str | None = None
    language: str | None = None


class EvidenceSet:
    def __init__(self, items: list[EvidenceItem]) -> None:
        self._items = list(items)
        self._by_label: dict[str, EvidenceItem] = {item.label: item for item in self._items}

    @property
    def items(self) -> list[EvidenceItem]:
        return list(self._items)

    def lookup(self, label: str) -> EvidenceItem | None:
        return self._by_label.get(label)

    def render_for_prompt(self) -> str:
        blocks = [
            f"[{item.label}] {item.title}\n{item.text}"
            for item in self._items
            if item.in_prompt
        ]
        body = "\n\n".join(blocks)
        return (
            "<<<EVIDENCE_DATA_START>>>\n"
            f"{body}\n"
            "<<<EVIDENCE_DATA_END>>>"
        )

    def sources_for_storage(self) -> list[dict[str, Any]]:
        return [
            {
                "label": item.label,
                "type": item.type,
                "ref_id": str(item.ref_id),
                "title": item.title,
            }
            for item in self._items
        ]


def _truncate_text(text: str, limit: int = _MAX_EVIDENCE_TEXT_CHARS) -> str:
    cleaned = _neutralize_delimiters(text.strip())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit].rstrip()


def _format_entry_text(entry: Any) -> str:
    parts: list[str] = []
    if getattr(entry, "org", None):
        parts.append(str(entry.org))
    start = getattr(entry, "start", None)
    end = getattr(entry, "end", None)
    if start or end:
        parts.append(f"{start or ''} - {end or 'Present'}".strip(" -"))
    details = getattr(entry, "details", None) or {}
    if isinstance(details, dict):
        if details.get("score"):
            parts.append(f"Score: {details['score']}")
        if details.get("tech"):
            parts.append(f"Tech: {', '.join(details['tech'])}")
        for bullet in details.get("bullets") or []:
            parts.append(f"- {bullet}")
        if details.get("items"):
            parts.append(f"Items: {', '.join(details['items'])}")
    return _truncate_text("\n".join(parts), _MAX_ENTRY_TEXT_CHARS)


def build_evidence(
    entries: Sequence[Any],
    repo_cards: Sequence[RepoCardInput],
) -> EvidenceSet:
    items: list[EvidenceItem] = []
    counter = 1

    sorted_entries = sorted(
        entries,
        key=lambda e: (str(getattr(e, "kind", "")), str(getattr(e, "title", "")), str(getattr(e, "id", ""))),
    )
    for entry in sorted_entries:
        label = f"E{counter}"
        counter += 1
        kind = str(getattr(entry, "kind", ""))
        details = getattr(entry, "details", None) or {}
        url = details.get("url") if isinstance(details, dict) else None
        items.append(
            EvidenceItem(
                label=label,
                type="profile_entry",
                ref_id=entry.id,
                title=str(entry.title),
                text=_format_entry_text(entry),
                in_prompt=kind not in _VERBATIM_KINDS,
                kind=kind,
                url=url,
            )
        )

    sorted_repos = sorted(
        repo_cards,
        key=lambda r: (r.full_name, str(r.repo_id)),
    )
    for repo in sorted_repos:
        label = f"E{counter}"
        counter += 1
        url = repo.url or f"https://github.com/{repo.full_name}"
        items.append(
            EvidenceItem(
                label=label,
                type="repo",
                ref_id=repo.repo_id,
                title=repo.full_name,
                text=_truncate_text(repo.text),
                in_prompt=True,
                url=url,
                language=repo.language,
            )
        )

    return EvidenceSet(items)
