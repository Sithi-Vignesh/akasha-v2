import logging
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.repos import MAX_SELECTED_REPOS, get_github_account_id
from app.core.auth import CurrentUser, get_current_user
from app.main import app
from app.repositories import ChunkRepository, ProfileRepository, RepoRepository
from app.services.github import (
    GithubClient,
    GithubNotFound,
    GithubUnavailable,
    get_github_client,
)
from app.services.github_identity import GithubNotLinked, resolve_github_account_id


@pytest.fixture
def client(db: Session):
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


def as_user(uid: UUID, account_id: int = 12345) -> None:
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        id=str(uid), email=None
    )
    app.dependency_overrides[get_github_account_id] = lambda: account_id


def _make_github_client(
    handler,
    *,
    token: str | None = "test-token",
) -> GithubClient:
    transport = httpx.MockTransport(handler)
    return GithubClient(
        token=token,
        http=httpx.Client(base_url="https://api.github.com", transport=transport),
        sleep=lambda _s: None,
    )


def _sample_repo_payload(
    full_name: str = "octocat/Hello-World",
    *,
    owner_id: int = 12345,
    private: bool = False,
    fork: bool = False,
    repo_id: int = 1,
) -> dict:
    return {
        "id": repo_id,
        "full_name": full_name,
        "description": "Test repo",
        "language": "Python",
        "default_branch": "main",
        "pushed_at": "2026-01-01T00:00:00Z",
        "archived": False,
        "fork": fork,
        "private": private,
        "owner": {"id": owner_id},
    }


def test_github_client_retries_502_twice_then_succeeds():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls < 3:
            return httpx.Response(502)
        return httpx.Response(200, json={"login": "octocat"})

    gh = _make_github_client(handler)
    assert gh.get_login(12345) == "octocat"
    assert calls == 3


@pytest.mark.parametrize(
    ("status_code", "headers", "expected_retry"),
    [
        (429, {"Retry-After": "42"}, 42),
        (403, {"x-ratelimit-remaining": "0", "Retry-After": "15"}, 15),
    ],
)
def test_github_client_rate_limit_raises_unavailable_with_retry_after(
    status_code: int, headers: dict[str, str], expected_retry: int
):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, headers=headers)

    gh = _make_github_client(handler)
    with pytest.raises(GithubUnavailable) as exc_info:
        gh.get_login(12345)
    assert exc_info.value.retry_after == expected_retry


def test_github_client_404_raises_not_found():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    gh = _make_github_client(handler)
    with pytest.raises(GithubNotFound):
        gh.get_repo("octocat", "missing")


def test_github_client_caches_list_and_filters_private_and_forks():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json=[
                _sample_repo_payload("octocat/pub", repo_id=1),
                _sample_repo_payload("octocat/priv", private=True, repo_id=2),
                _sample_repo_payload("octocat/forked", fork=True, repo_id=3),
            ],
        )

    gh = _make_github_client(handler)
    first = gh.list_public_repos("octocat")
    second = gh.list_public_repos("octocat")
    assert [r.full_name for r in first] == ["octocat/pub"]
    assert [r.full_name for r in second] == ["octocat/pub"]
    assert calls == 1


@pytest.mark.parametrize("token", [None, ""])
def test_github_client_omits_auth_header_when_no_token(token: str | None):
    seen_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("Authorization"))
        return httpx.Response(200, json={"login": "octocat"})

    transport = httpx.MockTransport(handler)
    gh = GithubClient(token=token, sleep=lambda _s: None)
    gh._http = httpx.Client(
        base_url="https://api.github.com",
        transport=transport,
        headers=gh._http.headers,
    )
    gh.get_login(12345)
    assert seen_auth == [None]


def test_get_github_repos_marks_selected(client: TestClient, db: Session):
    uid = uuid4()
    as_user(uid, 12345)
    RepoRepository(db).add(uid, full_name="octocat/Hello-World", default_branch="main")
    db.flush()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/user/12345":
            return httpx.Response(200, json={"login": "octocat"})
        if request.url.path == "/users/octocat/repos":
            return httpx.Response(
                200,
                json=[
                    _sample_repo_payload("octocat/Hello-World", repo_id=1),
                    _sample_repo_payload("octocat/Other", repo_id=2),
                ],
            )
        return httpx.Response(404)

    app.dependency_overrides[get_github_client] = lambda: _make_github_client(handler)
    resp = client.get("/github/repos")
    assert resp.status_code == 200
    data = resp.json()
    assert [(r["full_name"], r["selected"]) for r in data] == [
        ("octocat/Hello-World", True),
        ("octocat/Other", False),
    ]


def test_post_repo_201_then_200_idempotent(client: TestClient):
    as_user(uuid4(), 12345)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/octocat/Hello-World":
            return httpx.Response(
                200, json=_sample_repo_payload("octocat/Hello-World", owner_id=12345)
            )
        return httpx.Response(404)

    app.dependency_overrides[get_github_client] = lambda: _make_github_client(handler)
    first = client.post("/repos", json={"full_name": "octocat/Hello-World"})
    assert first.status_code == 201
    second = client.post("/repos", json={"full_name": "octocat/Hello-World"})
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert len(client.get("/repos").json()) == 1


@pytest.mark.parametrize(
    "repo_json",
    [
        _sample_repo_payload("other/Repo", owner_id=99999, private=False),
        _sample_repo_payload("octocat/Secret", owner_id=12345, private=True),
    ],
)
def test_post_foreign_or_private_repo_returns_403(
    client: TestClient, repo_json: dict
):
    as_user(uuid4(), 12345)
    owner, name = repo_json["full_name"].split("/")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"/repos/{owner}/{name}":
            return httpx.Response(200, json=repo_json)
        return httpx.Response(404)

    app.dependency_overrides[get_github_client] = lambda: _make_github_client(handler)
    resp = client.post("/repos", json={"full_name": repo_json["full_name"]})
    assert resp.status_code == 403


@pytest.mark.parametrize("bad_name", ["../x", "a/b/c", "x", "a/.."])
def test_post_invalid_full_name_returns_422(client: TestClient, bad_name: str):
    as_user(uuid4(), 12345)
    resp = client.post("/repos", json={"full_name": bad_name})
    assert resp.status_code == 422


def test_post_11th_repo_returns_409(client: TestClient, db: Session):
    uid = uuid4()
    as_user(uid, 12345)
    repo_store = RepoRepository(db)
    for i in range(MAX_SELECTED_REPOS):
        repo_store.add(uid, full_name=f"octocat/repo-{i}", default_branch="main")
    db.flush()

    over_cap_name = f"octocat/repo-{MAX_SELECTED_REPOS}"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json=_sample_repo_payload(over_cap_name, owner_id=12345)
        )

    app.dependency_overrides[get_github_client] = lambda: _make_github_client(handler)
    resp = client.post("/repos", json={"full_name": over_cap_name})
    assert resp.status_code == 409
    assert str(MAX_SELECTED_REPOS) in resp.json()["detail"]


def test_user_isolation_repos_and_delete(client: TestClient, db: Session):
    user_a = uuid4()
    user_b = uuid4()
    repo = RepoRepository(db).add(
        user_a, full_name="octocat/Hello-World", default_branch="main"
    )
    db.flush()

    as_user(user_b, 99999)
    assert client.get("/repos").json() == []
    assert client.delete(f"/repos/{repo.id}").status_code == 404

    as_user(user_a, 12345)
    assert len(client.get("/repos").json()) == 1


def test_delete_repo_removes_chunks_and_bumps_kb_version_only_when_chunks_existed(
    client: TestClient, db: Session
):
    uid = uuid4()
    as_user(uid, 12345)
    ProfileRepository(db).upsert(uid)
    repo_with_chunks = RepoRepository(db).add(
        uid, full_name="octocat/WithChunks", default_branch="main"
    )
    repo_empty = RepoRepository(db).add(
        uid, full_name="octocat/Empty", default_branch="main"
    )
    ChunkRepository(db).add(
        uid,
        source_type="repo_file",
        source_id=str(repo_with_chunks.id),
        content="print('hello')",
        embedding=[0.0] * 768,
    )
    db.flush()

    ver1 = client.get("/profile").json()["kb_version"]
    assert client.delete(f"/repos/{repo_empty.id}").status_code == 204
    assert client.get("/profile").json()["kb_version"] == ver1

    assert client.delete(f"/repos/{repo_with_chunks.id}").status_code == 204
    assert client.get("/profile").json()["kb_version"] == ver1 + 1
    assert ChunkRepository(db).count(uid) == 0


def test_post_github_rate_limit_returns_503_with_retry_after(client: TestClient):
    as_user(uuid4(), 12345)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "30"})

    app.dependency_overrides[get_github_client] = lambda: _make_github_client(handler)
    resp = client.post("/repos", json={"full_name": "octocat/Hello-World"})
    assert resp.status_code == 503
    assert resp.headers.get("Retry-After") == "30"


def test_github_not_linked_returns_409(client: TestClient):
    uid = uuid4()
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        id=str(uid), email=None
    )
    app.dependency_overrides.pop(get_github_account_id, None)

    with patch(
        "app.api.repos.resolve_github_account_id",
        side_effect=GithubNotLinked("GitHub account is not linked"),
    ):
        resp = client.get("/github/repos")
    assert resp.status_code == 409


def test_unauthenticated_returns_401(client: TestClient):
    app.dependency_overrides.pop(get_current_user, None)
    assert client.get("/repos").status_code == 401


def test_resolve_github_account_id_schema_drift_guard():
    with pytest.raises(GithubNotLinked):
        resolve_github_account_id(uuid4())


def test_401_is_unavailable_and_logged(caplog):
    transport = httpx.MockTransport(lambda request: httpx.Response(401, json={}))
    client = GithubClient(
        "tok",
        http=httpx.Client(transport=transport, base_url="https://api.github.com"),
        sleep=lambda s: None,
    )
    with (
        caplog.at_level(logging.ERROR, logger="akasha.github"),
        pytest.raises(GithubUnavailable),
    ):
        client.get_login(1)
    assert "401" in caplog.text


def test_retry_failed_repo_requeues_and_wakes(client: TestClient, db: Session):
    uid = uuid4()
    repo = RepoRepository(db).add(uid, full_name="octocat/fail", default_branch="main")
    repo.ingest_status = "failed"
    db.flush()

    as_user(uid, 12345)
    with patch("app.api.repos.ingest_worker.wake") as mock_wake:
        resp = client.post(f"/repos/{repo.id}/retry")

    assert resp.status_code == 200
    assert resp.json()["ingest_status"] == "pending"
    mock_wake.assert_called_once()


def test_retry_non_failed_repo_is_noop(client: TestClient, db: Session):
    uid = uuid4()
    repo = RepoRepository(db).add(uid, full_name="octocat/ready", default_branch="main")
    repo.ingest_status = "ready"
    db.flush()

    as_user(uid, 12345)
    with patch("app.api.repos.ingest_worker.wake") as mock_wake:
        resp = client.post(f"/repos/{repo.id}/retry")

    assert resp.status_code == 200
    assert resp.json()["ingest_status"] == "ready"
    mock_wake.assert_not_called()


def test_retry_other_users_repo_returns_404(client: TestClient, db: Session):
    user_a = uuid4()
    user_b = uuid4()
    repo = RepoRepository(db).add(
        user_a, full_name="octocat/a-fail", default_branch="main"
    )
    repo.ingest_status = "failed"
    db.flush()

    as_user(user_b, 99999)
    with patch("app.api.repos.ingest_worker.wake") as mock_wake:
        resp = client.post(f"/repos/{repo.id}/retry")

    assert resp.status_code == 404
    mock_wake.assert_not_called()
    db.refresh(repo)
    assert repo.ingest_status == "failed"


def test_retry_unknown_repo_returns_404(client: TestClient):
    as_user(uuid4(), 12345)
    resp = client.post(f"/repos/{uuid4()}/retry")
    assert resp.status_code == 404