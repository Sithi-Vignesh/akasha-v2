from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.auth import CurrentUser, get_current_user
from app.core.db import get_engine
from app.main import app
from app.repositories import ProfileEntryRepository, ProfileRepository


@pytest.fixture
def db():
    conn = get_engine().connect()
    outer = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        conn.close()


@pytest.fixture
def client(db: Session):
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


def as_user(uid: UUID) -> None:
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        id=str(uid), email=None
    )


@pytest.mark.parametrize(
    ("kind", "details"),
    [
        ("education", {"score": "3.9 GPA", "bullets": ["Dean's List"]}),
        ("experience", {"bullets": ["Built APIs", "Led team"]}),
        (
            "project",
            {
                "bullets": ["Open source"],
                "tech": ["Python", "FastAPI"],
                "url": "https://github.com/example/proj",
            },
        ),
        ("skill", {"items": ["Python", "SQL", "TypeScript"]}),
        ("achievement", {"bullets": ["1st place hackathon"]}),
    ],
)
def test_create_each_kind_increments_kb_version(
    client: TestClient, kind: str, details: dict
):
    as_user(uuid4())
    before_ver = client.get("/profile").json()["kb_version"]
    resp = client.post(
        "/profile/entries",
        json={"kind": kind, "title": f"My {kind}", "details": details},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["kind"] == kind
    assert data["title"] == f"My {kind}"
    assert "user_id" not in data
    after_ver = client.get("/profile").json()["kb_version"]
    assert after_ver == before_ver + 1


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "education", "title": "BS", "details": {"unknown": 1}},
        {"kind": "project", "title": "App", "details": {"url": "ftp://x"}},
        {
            "kind": "experience",
            "title": "Dev",
            "details": {"bullets": [f"b{i}" for i in range(9)]},
        },
        {
            "kind": "achievement",
            "title": "Award",
            "details": {"bullets": ["1", "2", "3", "4"]},
        },
        {"kind": "skill", "title": "   ", "details": {"items": ["Go"]}},
    ],
)
def test_create_invalid_details_or_title_returns_422(
    client: TestClient, payload: dict
):
    as_user(uuid4())
    resp = client.post("/profile/entries", json=payload)
    assert resp.status_code == 422


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "hobby", "title": "Chess"},
        {"kind": "skill", "title": "Langs", "user_id": str(uuid4())},
        {"kind": "skill", "title": "Langs", "id": str(uuid4())},
    ],
)
def test_create_unknown_kind_or_forbidden_fields_returns_422(
    client: TestClient, payload: dict
):
    as_user(uuid4())
    resp = client.post("/profile/entries", json=payload)
    assert resp.status_code == 422


def test_get_lists_and_filters_by_kind(client: TestClient):
    as_user(uuid4())
    client.post("/profile/entries", json={"kind": "skill", "title": "Python"})
    client.post("/profile/entries", json={"kind": "project", "title": "Akasha"})

    all_resp = client.get("/profile/entries")
    assert all_resp.status_code == 200
    assert len(all_resp.json()) == 2

    skill_resp = client.get("/profile/entries?kind=skill")
    assert skill_resp.status_code == 200
    assert len(skill_resp.json()) == 1
    assert skill_resp.json()[0]["kind"] == "skill"

    bad_resp = client.get("/profile/entries?kind=invalid")
    assert bad_resp.status_code == 422


def test_user_isolation_get_put_delete_404(client: TestClient):
    user_a = uuid4()
    user_b = uuid4()

    as_user(user_a)
    created = client.post(
        "/profile/entries",
        json={"kind": "experience", "title": "Engineer"},
    ).json()
    entry_id = created["id"]

    as_user(user_b)
    assert client.get("/profile/entries").json() == []
    assert (
        client.put(f"/profile/entries/{entry_id}", json={"title": "Hacked"}).status_code
        == 404
    )
    assert client.delete(f"/profile/entries/{entry_id}").status_code == 404

    as_user(user_a)
    entries = client.get("/profile/entries").json()
    assert len(entries) == 1
    assert entries[0]["title"] == "Engineer"


def test_put_unchanged_does_not_bump_changed_bumps_and_cannot_change_kind(
    client: TestClient,
):
    as_user(uuid4())
    created = client.post(
        "/profile/entries",
        json={"kind": "experience", "title": "Engineer", "details": {"bullets": ["A"]}},
    ).json()
    entry_id = created["id"]
    ver1 = client.get("/profile").json()["kb_version"]

    same_resp = client.put(
        f"/profile/entries/{entry_id}",
        json={"title": "Engineer", "details": {"bullets": ["A"]}},
    )
    assert same_resp.status_code == 200
    assert client.get("/profile").json()["kb_version"] == ver1

    changed_resp = client.put(
        f"/profile/entries/{entry_id}",
        json={"title": "Senior Engineer", "details": {"bullets": ["A"]}},
    )
    assert changed_resp.status_code == 200
    assert changed_resp.json()["title"] == "Senior Engineer"
    assert client.get("/profile").json()["kb_version"] == ver1 + 1

    kind_resp = client.put(
        f"/profile/entries/{entry_id}",
        json={"kind": "project", "title": "Senior Engineer"},
    )
    assert kind_resp.status_code == 422


def test_delete_returns_204_bumps_kb_version_and_second_delete_404(
    client: TestClient,
):
    as_user(uuid4())
    created = client.post(
        "/profile/entries",
        json={"kind": "skill", "title": "Core"},
    ).json()
    entry_id = created["id"]
    ver1 = client.get("/profile").json()["kb_version"]

    del1 = client.delete(f"/profile/entries/{entry_id}")
    assert del1.status_code == 204
    assert client.get("/profile/entries").json() == []
    assert client.get("/profile").json()["kb_version"] == ver1 + 1

    del2 = client.delete(f"/profile/entries/{entry_id}")
    assert del2.status_code == 404


def test_101st_post_returns_409(client: TestClient, db: Session):
    uid = uuid4()
    ProfileRepository(db).upsert(uid)
    entry_repo = ProfileEntryRepository(db)
    for i in range(100):
        entry_repo.add(uid, kind="skill", title=f"Skill {i}", details={"items": []})
    db.flush()

    as_user(uid)
    resp = client.post(
        "/profile/entries",
        json={"kind": "skill", "title": "Skill 100"},
    )
    assert resp.status_code == 409


def test_unauthenticated_returns_401(client: TestClient):
    app.dependency_overrides.pop(get_current_user, None)
    assert client.get("/profile/entries").status_code == 401


def test_put_invalid_details_returns_422(client: TestClient):
    as_user(uuid4())
    created = client.post(
        "/profile/entries", json={"kind": "project", "title": "P", "details": {}}
    ).json()
    resp = client.put(
        f"/profile/entries/{created['id']}",
        json={"title": "P", "details": {"url": "ftp://x"}},
    )
    assert resp.status_code == 422