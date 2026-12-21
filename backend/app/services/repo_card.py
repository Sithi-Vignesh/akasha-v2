import re

from app.services.github import RepoInfo

_README_CHAR_LIMIT = 2000
_BLANK_LINES_RE = re.compile(r"\n{3,}")


def _clean_readme(readme: str) -> str:
    stripped = readme.replace("\r\n", "\n").strip()
    collapsed = _BLANK_LINES_RE.sub("\n\n", stripped)
    return collapsed[:_README_CHAR_LIMIT]


def build_repo_card(info: RepoInfo, readme: str | None) -> tuple[str, str]:
    title = info.full_name
    parts: list[str] = []

    if info.description:
        parts.append(info.description.strip())
    if info.language:
        parts.append(f"Language: {info.language}")
    if info.topics:
        parts.append(f"Topics: {', '.join(info.topics)}")
    if readme:
        cleaned = _clean_readme(readme)
        if cleaned:
            parts.append(cleaned)

    return title, "\n\n".join(parts)
