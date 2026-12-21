from app.services.github import RepoInfo
from app.services.repo_card import build_repo_card


def _info(
    *,
    full_name: str = "octocat/hello",
    description: str | None = "A sample repo",
    language: str | None = "Python",
    topics: tuple[str, ...] = ("ai", "fastapi"),
) -> RepoInfo:
    return RepoInfo(
        id=1,
        full_name=full_name,
        description=description,
        language=language,
        default_branch="main",
        pushed_at=None,
        archived=False,
        fork=False,
        private=False,
        owner_id=42,
        topics=topics,
    )


def test_build_repo_card_truncates_readme_at_2000_and_collapses_blanks():
    long_readme = "  line1\n\n\n\n" + ("x" * 2500)
    title, text = build_repo_card(_info(), long_readme)

    assert title == "octocat/hello"
    assert "A sample repo" in text
    assert "Language: Python" in text
    assert "Topics: ai, fastapi" in text
    assert "\n\n\n" not in text
    readme_part = text.split("Topics: ai, fastapi\n\n", 1)[1]
    assert len(readme_part) == 2000


def test_build_repo_card_omits_missing_parts_and_none_readme():
    title, text = build_repo_card(
        _info(description=None, language=None, topics=()),
        None,
    )
    assert title == "octocat/hello"
    assert text == ""
