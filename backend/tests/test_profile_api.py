from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.auth import CurrentUser, get_current_user
from app.core.db import get_engine
from app.main import app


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


def test_get_empty_profile_returns_defaults(client: TestClient):
    as_user(uuid4())
    resp = client.get("/profile")
    assert resp.status_code == 200
    assert resp.json() == {
        "full_name": None,
        "headline": None,
        "email": None,
        "phone": None,
        "location": None,
        "github_url": None,
        "linkedin_url": None,
        "website_url": None,
        "summary": None,
        "kb_version": 1,
    }


def test_put_creates_and_get_returns_kb_version_1(client: TestClient):
    uid = uuid4()
    as_user(uid)
    payload = {
        "full_name": "Ada Lovelace",
        "headline": "Mathematician",
        "github_url": "https://github.com/ada",
    }
    put_resp = client.put("/profile", json=payload)
    assert put_resp.status_code == 200
    data = put_resp.json()
    assert data["full_name"] == "Ada Lovelace"
    assert data["headline"] == "Mathematician"
    assert data["github_url"] == "https://github.com/ada"
    assert data["kb_version"] == 1

    get_resp = client.get("/profile")
    assert get_resp.status_code == 200
    assert get_resp.json() == data


def test_put_identical_does_not_bump_changed_bumps(client: TestClient):
    uid = uuid4()
    as_user(uid)
    payload = {"full_name": "Grace Hopper", "location": "New York"}
    assert client.put("/profile", json=payload).json()["kb_version"] == 1
    assert client.put("/profile", json=payload).json()["kb_version"] == 1

    updated = {"full_name": "Grace Hopper", "location": "Arlington"}
    resp = client.put("/profile", json=updated)
    assert resp.status_code == 200
    assert resp.json()["kb_version"] == 2
    assert resp.json()["location"] == "Arlington"


def test_profile_isolated_between_users(client: TestClient):
    user_a = uuid4()
    user_b = uuid4()

    as_user(user_a)
    client.put("/profile", json={"full_name": "User A"})

    as_user(user_b)
    resp = client.get("/profile")
    assert resp.status_code == 200
    assert resp.json()["full_name"] is None


@pytest.mark.parametrize(
    "extra_field",
    [
        {"kb_version": 99},
        {"user_id": str(uuid4())},
    ],
)
def test_put_rejects_extra_fields(client: TestClient, extra_field: dict):
    as_user(uuid4())
    resp = client.put("/profile", json={"full_name": "Test", **extra_field})
    assert resp.status_code == 422


def test_put_validation_whitespace_url_and_summary_length(client: TestClient):
    as_user(uuid4())

    resp = client.put("/profile", json={"full_name": "   ", "headline": "  Dev  "})
    assert resp.status_code == 200
    assert resp.json()["full_name"] is None
    assert resp.json()["headline"] == "Dev"

    bad_url = client.put("/profile", json={"github_url": "ftp://x"})
    assert bad_url.status_code == 422

    too_long = client.put("/profile", json={"summary": "a" * 2001})
    assert too_long.status_code == 422


def test_unauthenticated_returns_401(client: TestClient):
    app.dependency_overrides.pop(get_current_user, None)
    resp = client.get("/profile")
    assert resp.status_code == 401
