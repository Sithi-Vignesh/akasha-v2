from types import SimpleNamespace
from uuid import uuid4

from app.schemas.resume import GeneratedBullet, GeneratedItem, GeneratedResume
from app.services.evidence import RepoCardInput, build_evidence
from app.services.resume_validate import drop_invalid, validate


def _sample_evidence():
    exp = SimpleNamespace(
        id=uuid4(),
        kind="experience",
        title="Backend Engineer",
        org="Acme",
        start="2023",
        end="2024",
        details={"bullets": ["Reduced p95 latency by 35% using Python 3.11 and 1,500 req/s"]},
    )
    other = RepoCardInput(
        repo_id=uuid4(),
        full_name="alice/other",
        text="Handled 99.9% uptime with React 19",
    )
    return build_evidence([exp], [other])


def test_validate_passes_supported_numbers_and_tech_names():
    ev = _sample_evidence()
    generated = GeneratedResume(
        items=[
            GeneratedItem(
                anchor="E1",
                bullets=[
                    GeneratedBullet(
                        text="Cut latency by 35 % in 2024 using Python 3.11 at 1500 req/s",
                        evidence=["E1"],
                    )
                ],
            ),
            GeneratedItem(
                anchor="E2",
                bullets=[
                    GeneratedBullet(
                        text="Maintained 99.9% uptime in React 19",
                        evidence=["E2"],
                    )
                ],
            ),
        ]
    )
    assert validate(generated, ev) == []


def test_validate_flags_invented_other_evidence_and_tech_version_mismatch():
    ev = _sample_evidence()
    generated = GeneratedResume(
        items=[
            GeneratedItem(
                anchor="E99",
                bullets=[
                    GeneratedBullet(text="No evidence cited", evidence=[]),
                    GeneratedBullet(text="Unknown label", evidence=["E42"]),
                    GeneratedBullet(text="Invented 50% speedup", evidence=["E1"]),
                    GeneratedBullet(text="Achieved 99.9% uptime", evidence=["E1"]),
                    GeneratedBullet(text="Upgraded to Python 3.13", evidence=["E1"]),
                    GeneratedBullet(text="1.5K req/s", evidence=["E1"]),
                ],
            )
        ]
    )
    errors = validate(generated, ev)
    codes = [e.code for e in errors]
    assert "unknown_anchor" in codes
    assert "no_evidence" in codes
    assert "unknown_evidence" in codes
    assert codes.count("unsupported_number") == 4


def test_drop_invalid_removes_bad_bullets_and_empty_items():
    ev = _sample_evidence()
    generated = GeneratedResume(
        items=[
            GeneratedItem(
                anchor="E1",
                bullets=[
                    GeneratedBullet(text="Reduced latency by 35%", evidence=["E1"]),
                    GeneratedBullet(text="Invented 99% speedup", evidence=["E1"]),
                ],
            ),
            GeneratedItem(
                anchor="E2",
                bullets=[
                    GeneratedBullet(text="Invented 10x", evidence=["E2"]),
                ],
            ),
        ]
    )
    errors = validate(generated, ev)
    cleaned, dropped = drop_invalid(generated, errors)
    assert dropped == 2
    assert len(cleaned.items) == 1
    assert len(cleaned.items[0].bullets) == 1
    assert cleaned.items[0].bullets[0].text == "Reduced latency by 35%"


def test_validate_non_prompt_anchor_citation_duplicate_empty_and_percent():
    edu = SimpleNamespace(
        id=uuid4(),
        kind="education",
        title="B.S. CS",
        org="State U",
        start="2018",
        end="2022",
        details={"bullets": ["35 users"]},
    )
    exp = SimpleNamespace(
        id=uuid4(),
        kind="experience",
        title="Engineer",
        org="Acme",
        start="2022",
        end="2024",
        details={"bullets": ["Served 35 users"]},
    )
    ev = build_evidence([edu, exp], [])
    edu_label = next(i.label for i in ev.items if i.ref_id == edu.id)
    exp_label = next(i.label for i in ev.items if i.ref_id == exp.id)

    generated = GeneratedResume(
        items=[
            GeneratedItem(
                anchor=edu_label,
                bullets=[GeneratedBullet(text="Graduated", evidence=[edu_label])],
            ),
            GeneratedItem(
                anchor=exp_label,
                bullets=[
                    GeneratedBullet(text="   ", evidence=[exp_label]),
                    GeneratedBullet(text="Citing edu", evidence=[edu_label]),
                    GeneratedBullet(text="Improved by 35%", evidence=[exp_label]),
                ],
            ),
            GeneratedItem(
                anchor=exp_label,
                bullets=[GeneratedBullet(text="Duplicate item", evidence=[exp_label])],
            ),
        ]
    )
    errors = validate(generated, ev)
    codes = [e.code for e in errors]
    assert "unknown_anchor" in codes
    assert "empty_bullet" in codes
    assert "unknown_evidence" in codes
    assert "unsupported_number" in codes
    assert "duplicate_anchor" in codes

    cleaned, dropped = drop_invalid(generated, errors)
    assert dropped == 5
    assert cleaned.items == []
