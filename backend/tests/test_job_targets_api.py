from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_user_id
from app.main import app
from app.models.resume import Resume


def _client_for(db: Session, user_id: UUID) -> TestClient:
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_user_id] = lambda: user_id
    return TestClient(app)


def test_job_targets_crud_for_owner(db: Session):
    uid = uuid4()
    client = _client_for(db, uid)
    try:
        create_resp = client.post(
            "/job-targets",
            json={
                "title": "Senior Backend Engineer",
                "company": "Acme Corp",
                "jd_text": "Build distributed systems in Python and Postgres.",
            },
        )
        assert create_resp.status_code == 201
        created = create_resp.json()
        assert created["title"] == "Senior Backend Engineer"
        assert created["company"] == "Acme Corp"
        assert created["jd_text"] == "Build distributed systems in Python and Postgres."
        job_id = created["id"]

        list_resp = client.get("/job-targets")
        assert list_resp.status_code == 200
        items = list_resp.json()
        assert len(items) == 1
        assert items[0]["id"] == job_id
        assert "jd_text" not in items[0]

        get_resp = client.get(f"/job-targets/{job_id}")
        assert get_resp.status_code == 200
        assert get_resp.json()["jd_text"] == "Build distributed systems in Python and Postgres."

        del_resp = client.delete(f"/job-targets/{job_id}")
        assert del_resp.status_code == 204

        assert client.get(f"/job-targets/{job_id}").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_duplicate_jd_returns_existing_row(db: Session):
    uid = uuid4()
    client = _client_for(db, uid)
    try:
        first = client.post(
            "/job-targets",
            json={"title": "Role A", "jd_text": "  Python   FastAPI  Postgres  "},
        )
        assert first.status_code == 201
        second = client.post(
            "/job-targets",
            json={"title": "Role B", "jd_text": "Python FastAPI\nPostgres"},
        )
        assert second.status_code == 200
        assert second.json()["id"] == first.json()["id"]
        assert len(client.get("/job-targets").json()) == 1
    finally:
        app.dependency_overrides.clear()


def test_job_targets_user_isolation(db: Session):
    user_a = uuid4()
    user_b = uuid4()

    client_a = _client_for(db, user_a)
    try:
        created = client_a.post(
            "/job-targets",
            json={"title": "Secret Job", "jd_text": "Confidential JD"},
        ).json()
        job_id = created["id"]
    finally:
        app.dependency_overrides.clear()

    client_b = _client_for(db, user_b)
    try:
        assert client_b.get("/job-targets").json() == []
        assert client_b.get(f"/job-targets/{job_id}").status_code == 404
        assert client_b.delete(f"/job-targets/{job_id}").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_delete_job_target_cascades_to_resumes(db: Session):
    uid = uuid4()
    client = _client_for(db, uid)
    try:
        job_id = client.post(
            "/job-targets",
            json={"title": "Cascade Job", "jd_text": "JD for cascade test"},
        ).json()["id"]

        resume = Resume(
            user_id=uid,
            job_target_id=UUID(job_id),
            version=1,
            kb_version=1,
            content={"sections": []},
            origin="generated",
        )
        db.add(resume)
        db.flush()

        del_resp = client.delete(f"/job-targets/{job_id}")
        assert del_resp.status_code == 204

        remaining = db.scalars(
            select(Resume).where(Resume.job_target_id == UUID(job_id))
        ).all()
        assert remaining == []
    finally:
        app.dependency_overrides.clear()


def test_job_targets_validation(db: Session):
    uid = uuid4()
    client = _client_for(db, uid)
    try:
        assert client.post("/job-targets", json={"title": "Role", "jd_text": "   "}).status_code == 422
        assert client.post("/job-targets", json={"title": "Role", "jd_text": "x" * 20001}).status_code == 422
        assert client.post("/job-targets", json={"jd_text": "Valid JD"}).status_code == 422
    finally:
        app.dependency_overrides.clear()
