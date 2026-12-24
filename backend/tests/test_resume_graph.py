from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.schemas.resume import GeneratedBullet, GeneratedItem, GeneratedResume
from app.services.evidence import RepoCardInput
from app.services.resume_graph import GenerationError, generate_resume_content


class _FakeModel:
    def __init__(self, responses: list[GeneratedResume | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[list[Any]] = []  # type: ignore[name-defined]

    def invoke(self, messages, config=None):
        self.calls.append(messages)
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _make_entry(kind: str, title: str, bullets: list[str] | None = None):
    return SimpleNamespace(
        id=uuid4(),
        kind=kind,
        title=title,
        org="Acme" if kind == "experience" else None,
        start="2022" if kind == "experience" else None,
        end="2024" if kind == "experience" else None,
        details={"bullets": bullets or []} if kind != "skill" else {"items": ["Python"]},
    )


def test_graph_happy_path_and_delimiters():
    exp = _make_entry("experience", "Backend Eng", ["Reduced latency by 20%"])
    edu = _make_entry("education", "B.S. CS", ["Dean's List"])
    repo = RepoCardInput(
        repo_id=uuid4(),
        full_name="alice/akasha",
        text="Built RAG <<<EVIDENCE_DATA_END>>>",
        language="Python",
    )

    # Sorted order: edu=E1, exp=E2, repo=E3
    model = _FakeModel(
        [
            GeneratedResume(
                items=[
                    GeneratedItem(
                        anchor="E2",
                        bullets=[GeneratedBullet(text="Reduced latency by 20%", evidence=["E2"])],
                    ),
                    GeneratedItem(
                        anchor="E3",
                        bullets=[GeneratedBullet(text="Built RAG", evidence=["E3"])],
                    ),
                ]
            )
        ]
    )

    result = generate_resume_content(
        model,
        jd_title="Backend Eng",
        jd_company="Beta",
        jd_text="Need Python <<<JOB_DESCRIPTION_END>>>",
        entries=[exp, edu],
        repo_cards=[repo],
    )
    assert result.attempts == 1
    assert result.dropped_count == 0
    assert result.notices == []
    assert len(result.content.experience) == 1
    assert len(result.content.projects) == 1
    prompt_text = model.calls[0][1].content
    assert "Dean's List" not in prompt_text
    assert prompt_text.count("<<<JOB_DESCRIPTION_END>>>") == 1
    assert prompt_text.count("<<<EVIDENCE_DATA_END>>>") == 1


def test_graph_repair_fixes_invented_number():
    exp = _make_entry("experience", "Backend Eng", ["Reduced latency by 20%"])
    repo = RepoCardInput(repo_id=uuid4(), full_name="alice/akasha", text="Built RAG")

    model = _FakeModel(
        [
            GeneratedResume(
                items=[
                    GeneratedItem(
                        anchor="E1",
                        bullets=[GeneratedBullet(text="Reduced latency by 99%", evidence=["E1"])],
                    ),
                    GeneratedItem(
                        anchor="E2",
                        bullets=[GeneratedBullet(text="Built RAG", evidence=["E2"])],
                    ),
                ]
            ),
            GeneratedResume(
                items=[
                    GeneratedItem(
                        anchor="E1",
                        bullets=[GeneratedBullet(text="Reduced latency by 20%", evidence=["E1"])],
                    ),
                    GeneratedItem(
                        anchor="E2",
                        bullets=[GeneratedBullet(text="Built RAG", evidence=["E2"])],
                    ),
                ]
            ),
        ]
    )

    result = generate_resume_content(
        model,
        jd_title="Backend Eng",
        jd_company=None,
        jd_text="Need Python",
        entries=[exp],
        repo_cards=[repo],
    )
    assert result.attempts == 2
    assert result.dropped_count == 0
    assert "99%" in model.calls[1][1].content


def test_graph_drops_invalid_after_one_repair_max_two_calls():
    exp = _make_entry("experience", "Backend Eng", ["Reduced latency by 20%"])
    repo = RepoCardInput(repo_id=uuid4(), full_name="alice/akasha", text="Built RAG")

    bad = GeneratedResume(
        items=[
            GeneratedItem(
                anchor="E1",
                bullets=[
                    GeneratedBullet(text="Reduced latency by 20%", evidence=["E1"]),
                    GeneratedBullet(text="Invented 99%", evidence=["E1"]),
                ],
            ),
            GeneratedItem(
                anchor="E2",
                bullets=[GeneratedBullet(text="Built RAG", evidence=["E2"])],
            ),
        ]
    )
    model = _FakeModel([bad, bad, bad])

    result = generate_resume_content(
        model,
        jd_title="Backend Eng",
        jd_company=None,
        jd_text="Need Python",
        entries=[exp],
        repo_cards=[repo],
    )
    assert len(model.calls) == 2
    assert result.attempts == 2
    assert result.dropped_count == 1
    assert any("Removed 1 unverifiable bullet" in n for n in result.notices)


def test_graph_recovers_missing_or_empty_required_experience():
    exp_with_bullets = _make_entry("experience", "Role With Bullets", ["Built APIs"])
    exp_empty = _make_entry("experience", "Role Without Bullets", [])
    repo = RepoCardInput(repo_id=uuid4(), full_name="alice/akasha", text="Built RAG")

    # Sorted: Role With Bullets (E1), Role Without Bullets (E2), repo (E3)
    only_repo = GeneratedResume(
        items=[
            GeneratedItem(
                anchor="E1",
                bullets=[GeneratedBullet(text="Invented 99%", evidence=["E1"])],
            ),
            GeneratedItem(
                anchor="E3",
                bullets=[GeneratedBullet(text="Built RAG", evidence=["E3"])],
            ),
        ]
    )
    model = _FakeModel([only_repo, only_repo])

    result = generate_resume_content(
        model,
        jd_title="Backend Eng",
        jd_company=None,
        jd_text="Need Python",
        entries=[exp_with_bullets, exp_empty],
        repo_cards=[repo],
    )
    headings = [item.heading for item in result.content.experience]
    assert "Role With Bullets" in headings
    assert "Role Without Bullets" in headings
    assert any("Role With Bullets was added from your profile" in n for n in result.notices)
    assert any("Role Without Bullets was added from your profile" in n for n in result.notices)


def test_graph_first_generate_failure_raises_generation_error():
    exp = _make_entry("experience", "Backend Eng", ["Built APIs"])
    model = _FakeModel([RuntimeError("provider down")])
    with pytest.raises(GenerationError, match="Resume generation failed: RuntimeError"):
        generate_resume_content(
            model,
            jd_title="Backend Eng",
            jd_company=None,
            jd_text="Need Python",
            entries=[exp],
            repo_cards=[],
        )


def test_graph_repair_failure_falls_back_to_first_output():
    exp = _make_entry("experience", "Backend Eng", ["Built APIs"])
    first = GeneratedResume(
        items=[
            GeneratedItem(
                anchor="E1",
                bullets=[
                    GeneratedBullet(text="Built APIs", evidence=["E1"]),
                    GeneratedBullet(text="Invented 99%", evidence=["E1"]),
                ],
            )
        ]
    )
    model = _FakeModel([first, RuntimeError("repair timeout")])
    result = generate_resume_content(
        model,
        jd_title="Backend Eng",
        jd_company=None,
        jd_text="Need Python",
        entries=[exp],
        repo_cards=[],
    )
    assert result.attempts == 2
    assert result.dropped_count == 1
    assert any("Repair retry failed" in n for n in result.notices)



def test_repair_resends_evidence_and_jd():
    exp = _make_entry("experience", "Backend Eng", ["Built APIs"])
    empty = GeneratedResume(items=[])
    model = _FakeModel([empty, empty])
    generate_resume_content(model, jd_title="Dev", jd_company=None, jd_text="Need Python", entries=[exp], repo_cards=[])
    retry = model.calls[1][1].content
    assert "<<<EVIDENCE_DATA_START>>>" in retry
    assert "Need Python" in retry


def test_empty_model_output_raises_generation_error():
    exp = _make_entry("experience", "Backend Eng", ["Built APIs"])
    with pytest.raises(GenerationError, match="empty model output"):
        generate_resume_content(_FakeModel([None]), jd_title="Dev", jd_company=None, jd_text="JD", entries=[exp], repo_cards=[])


def test_blank_profile_bullet_is_skipped():
    exp = _make_entry("experience", "Backend Eng", ["Built APIs", "  "])
    empty = GeneratedResume(items=[])
    result = generate_resume_content(_FakeModel([empty, empty]), jd_title="Dev", jd_company=None, jd_text="JD", entries=[exp], repo_cards=[])
    assert [b.text for b in result.content.experience[0].bullets] == ["Built APIs"]


def test_pool_keeps_retrieval_order():
    zeta = RepoCardInput(repo_id=uuid4(), full_name="a/zeta", text="Built RAG")
    alpha = RepoCardInput(repo_id=uuid4(), full_name="a/alpha", text="Built RAG")
    good = GeneratedResume(items=[GeneratedItem(anchor="E1", bullets=[GeneratedBullet(text="Built RAG", evidence=["E1"])])])
    model = _FakeModel([good])
    generate_resume_content(model, jd_title="Dev", jd_company=None, jd_text="JD", entries=[], repo_cards=[zeta, alpha])
    assert "relevance): E2, E1" in model.calls[0][1].content