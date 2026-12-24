from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_db, get_user_id
from app.main import app
from app.repositories import ProfileEntryRepository, ProfileRepository
from app.schemas.resume import GeneratedResume
from app.services import resume_service as svc


class FakeEmbedder:
    model_id = "fake"

    def __init__(self, *a, **k): pass
    def embed_query(self, text): return [1.0] + [0.0] * 767
    def close(self): pass


class FakeModel:
    fail = False

    def invoke(self, messages, config=None):
        if self.fail:
            raise RuntimeError("provider down")
        return GeneratedResume(items=[])


@pytest.fixture
def ctx(db, monkeypatch):
    uid, model = uuid4(), FakeModel()
    monkeypatch.setattr(svc, "GeminiEmbedder", FakeEmbedder)
    monkeypatch.setattr(svc, "get_structured_model", lambda *a, **k: model)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_user_id] = lambda: uid
    client = TestClient(app)
    job = client.post("/job-targets", json={"title": "Dev", "jd_text": "Python"}).json()
    yield SimpleNamespace(db=db, uid=uid, model=model, client=client, url=f"/job-targets/{job['id']}/generate")
    app.dependency_overrides.clear()


def _profile(c, *, experience=True):
    ProfileRepository(c.db).upsert(c.uid, full_name="Test")
    if experience:
        ProfileEntryRepository(c.db).add(c.uid, kind="experience", title="Work", details={"bullets": ["Built APIs"]})


def test_success_then_cached_even_at_limit(ctx, monkeypatch):
    _profile(ctx)
    first = ctx.client.post(ctx.url, json={})
    assert first.status_code == 200
    assert first.json()["cached"] is False
    monkeypatch.setattr(svc, "get_settings", lambda: SimpleNamespace(RESUME_DAILY_LLM_CALL_LIMIT=0, GEMINI_API_KEY="x"))
    assert ctx.client.post(ctx.url, json={}).json()["cached"] is True
    assert ctx.client.post(ctx.url, json={"regenerate": True}).status_code == 429


def test_not_found_and_missing_data(ctx):
    assert ctx.client.post(f"/job-targets/{uuid4()}/generate", json={}).status_code == 404
    assert ctx.client.post(ctx.url, json={}).status_code == 422
    _profile(ctx, experience=False)
    assert ctx.client.post(ctx.url, json={}).status_code == 422


def test_busy_then_failure_releases_guard(ctx):
    _profile(ctx)
    svc._active_users.add(ctx.uid)
    try:
        assert ctx.client.post(ctx.url, json={}).status_code == 409
    finally:
        svc._active_users.discard(ctx.uid)
    ctx.model.fail = True
    assert ctx.client.post(ctx.url, json={}).status_code == 502
    ctx.model.fail = False
    assert ctx.client.post(ctx.url, json={}).status_code == 200