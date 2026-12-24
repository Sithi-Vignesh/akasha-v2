from types import SimpleNamespace
from uuid import uuid4
import pytest

from app.services import resume_service as svc


class FakeSession:
    def __init__(self): self.commits = 0; self.in_transaction = False
    def commit(self): self.commits += 1; self.in_transaction = False
    def rollback(self): self.in_transaction = False
    def scalar(self, *a, **k): return 0


def _setup(monkeypatch, *, entries=None, kb=1, latest=None, model=None, fail=False):
    uid, jid = uuid4(), uuid4(); db = FakeSession(); job = SimpleNamespace(id=jid, title="Dev", company=None, jd_text="Python")
    profile = SimpleNamespace(kb_version=kb); entries = [SimpleNamespace(id=uuid4(), kind="experience", title="Work", org=None, start=None, end=None, details={})] if entries is None else entries
    class J:
        def __init__(self, s): pass
        def get(self, u, i): return job if i == jid else None
    class P:
        def __init__(self, s): pass
        def get(self, u): return profile
    class E:
        def __init__(self, s): pass
        def list_ordered(self, u): return entries
    class R:
        def __init__(self, s): pass
        def latest_for_job(self, u, j): return latest
        def next_version(self, u, j): return 1
        def add_resume(self, u, **kw): return SimpleNamespace(**kw)
    monkeypatch.setattr(svc, "JobTargetRepository", J); monkeypatch.setattr(svc, "ProfileRepository", P)
    monkeypatch.setattr(svc, "ProfileEntryRepository", E); monkeypatch.setattr(svc, "ResumeRepository", R)
    class C:
        def __init__(self, s): pass
        def get_for_user(self, u, ids): return {}
    monkeypatch.setattr(svc, "RepoCardRepository", C)
    monkeypatch.setattr(svc, "retrieve_repos", lambda *a, **k: [])
    content = SimpleNamespace(model_dump=lambda **k: {"experience": []})
    monkeypatch.setattr(svc, "generate_resume_content", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")) if fail else SimpleNamespace(content=content, sources=[], notices=[]))
    return db, uid, jid, job


def test_cache_hit(monkeypatch):
    latest = SimpleNamespace(kb_version=1); db, u, j, _ = _setup(monkeypatch, latest=latest)
    assert svc.generate_resume(db, u, j) == (latest, [], True)


def test_regenerate_and_kb_change(monkeypatch):
    old = SimpleNamespace(kb_version=1)
    db, u, j, _ = _setup(monkeypatch, latest=old, kb=2)
    assert svc.generate_resume(db, u, j)[2] is False
    db, u, j, _ = _setup(monkeypatch, latest=old)
    assert svc.generate_resume(db, u, j, regenerate=True)[2] is False


def test_cross_user_access_is_not_found(monkeypatch):
    db, u, j, _ = _setup(monkeypatch)
    with pytest.raises(svc.ResumeNotFound): svc.generate_resume(db, u, uuid4())


def test_empty_profile(monkeypatch):
    db, u, j, _ = _setup(monkeypatch, entries=[])
    with pytest.raises(svc.ResumeEvidenceMissing): svc.generate_resume(db, u, j)


def test_generation_failure_saves_nothing(monkeypatch):
    db, u, j, _ = _setup(monkeypatch, fail=True)
    with pytest.raises(RuntimeError): svc.generate_resume(db, u, j)
    assert db.commits == 1


def test_model_call_has_no_open_transaction(monkeypatch):
    db, u, j, _ = _setup(monkeypatch)
    observed = []
    monkeypatch.setattr(svc, "generate_resume_content", lambda *a, **k: (observed.append(db.in_transaction) or SimpleNamespace(content=SimpleNamespace(model_dump=lambda **x: {}), sources=[], notices=[])))
    svc.generate_resume(db, u, j)
    assert observed == [False]


def test_repo_cards_reach_the_generator(monkeypatch):
    db, u, j, _ = _setup(monkeypatch, entries=[])
    rid, seen = uuid4(), {}

    class Cards:
        def __init__(self, s): pass
        def get_for_user(self, u, ids):
            return {rid: SimpleNamespace(content="Card text", meta={"language": "Python"})}

    def fake_generate(*a, **k):
        seen.update(k)
        return SimpleNamespace(content=SimpleNamespace(model_dump=lambda **x: {}), sources=[], notices=[])

    monkeypatch.setattr(svc, "RepoCardRepository", Cards)
    monkeypatch.setattr(svc, "retrieve_repos", lambda *a, **k: [SimpleNamespace(repo_id=rid, full_name="a/b")])
    monkeypatch.setattr(svc, "generate_resume_content", fake_generate)
    svc.generate_resume(db, u, j)
    assert seen["repo_cards"][0].text == "Card text"
    assert seen["repo_cards"][0].url == "https://github.com/a/b"