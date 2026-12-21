from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_user_id
from app.api.entries import ensure_profile
from app.repositories import ChunkRepository, ProfileRepository, RepoRepository
from app.schemas.repo import GithubRepoOut, RepoOut, RepoSelectIn
from app.services import ingest_worker
from app.services.github import (
    GithubClient,
    GithubError,
    GithubNotFound,
    GithubUnavailable,
    get_github_client,
)
from app.services.github_identity import (
    GithubIdentityUnavailable,
    GithubNotLinked,
    resolve_github_account_id,
)

MAX_SELECTED_REPOS = 100

router = APIRouter(tags=["repos"])


def get_github_account_id(uid: Annotated[UUID, Depends(get_user_id)]) -> int:
    try:
        return resolve_github_account_id(uid)
    except (GithubNotLinked, GithubIdentityUnavailable) as exc:
        raise to_http(exc) from exc


def to_http(exc: Exception) -> HTTPException:
    if isinstance(exc, GithubNotLinked):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="GitHub account is not linked",
        )
    if isinstance(exc, GithubIdentityUnavailable):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify your GitHub account",
        )
    if isinstance(exc, GithubNotFound):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="GitHub user or repository not found",
        )
    if isinstance(exc, GithubUnavailable):
        headers = (
            {"Retry-After": str(exc.retry_after)}
            if exc.retry_after is not None
            else None
        )
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GitHub is temporarily unavailable",
            headers=headers,
        )
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="GitHub is temporarily unavailable",
    )


@router.get("/github/repos", response_model=list[GithubRepoOut])
def list_github_repos(
    db: Annotated[Session, Depends(get_db)],
    uid: Annotated[UUID, Depends(get_user_id)],
    account_id: Annotated[int, Depends(get_github_account_id)],
    client: Annotated[GithubClient, Depends(get_github_client)],
) -> list[GithubRepoOut]:
    try:
        login = client.get_login(account_id)
        repos = client.list_public_repos(login)
    except GithubError as exc:
        raise to_http(exc) from exc

    stored = RepoRepository(db).list_all(uid, limit=MAX_SELECTED_REPOS)
    selected_names = {r.full_name.lower() for r in stored}

    return [
        GithubRepoOut(
            full_name=r.full_name,
            description=r.description,
            language=r.language,
            default_branch=r.default_branch,
            pushed_at=r.pushed_at,
            archived=r.archived,
            selected=r.full_name.lower() in selected_names,
        )
        for r in repos
    ]


@router.get("/repos", response_model=list[RepoOut])
def list_selected_repos(
    db: Annotated[Session, Depends(get_db)],
    uid: Annotated[UUID, Depends(get_user_id)],
) -> list[RepoOut]:
    repos = RepoRepository(db).list_all(uid, limit=MAX_SELECTED_REPOS)
    repos.sort(key=lambda r: (r.created_at, r.full_name))
    return [RepoOut.model_validate(r) for r in repos]


@router.post("/repos", response_model=RepoOut)
def select_repo(
    body: RepoSelectIn,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    uid: Annotated[UUID, Depends(get_user_id)],
    account_id: Annotated[int, Depends(get_github_account_id)],
    client: Annotated[GithubClient, Depends(get_github_client)],
) -> RepoOut:
    owner, name = body.full_name.split("/", 1)
    try:
        info = client.get_repo(owner, name)
    except GithubError as exc:
        raise to_http(exc) from exc

    if info.owner_id != account_id or info.private:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only add your own public repositories",
        )

    db.execute(
        text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"repos:{uid}"},
    )

    repo_store = RepoRepository(db)
    existing = repo_store.get_by_full_name(uid, info.full_name)
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return RepoOut.model_validate(existing)

    if repo_store.count(uid) >= MAX_SELECTED_REPOS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Repository limit reached ({MAX_SELECTED_REPOS})",
        )

    try:
        created = repo_store.add(
            uid,
            full_name=info.full_name,
            default_branch=info.default_branch,
        )
        db.commit()
        db.refresh(created)
        ingest_worker.wake()
        response.status_code = status.HTTP_201_CREATED
        return RepoOut.model_validate(created)
    except IntegrityError:
        db.rollback()
        existing = repo_store.get_by_full_name(uid, info.full_name)
        if existing is None:
            raise
        response.status_code = status.HTTP_200_OK
        return RepoOut.model_validate(existing)


@router.delete("/repos/{repo_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_repo(
    repo_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    uid: Annotated[UUID, Depends(get_user_id)],
) -> None:
    repo_store = RepoRepository(db)
    repo = repo_store.get(uid, repo_id)
    if repo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repository not found",
        )

    removed = ChunkRepository(db).delete_by_source(uid, "repo_file", str(repo_id))
    repo_store.delete(uid, repo_id)
    if removed > 0:
        profile_repo = ProfileRepository(db)
        ensure_profile(profile_repo, uid)
        profile_repo.bump_kb_version(uid)
    db.commit()


@router.post("/repos/{repo_id}/retry", response_model=RepoOut)
def retry_repo(
    repo_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    uid: Annotated[UUID, Depends(get_user_id)],
) -> RepoOut:
    repo_store = RepoRepository(db)
    repo = repo_store.get(uid, repo_id)
    if repo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repository not found",
        )

    changed = repo_store.requeue_failed(uid, repo_id)
    db.commit()
    if changed:
        ingest_worker.wake()

    repo = repo_store.get(uid, repo_id)
    if repo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repository not found",
        )
    return RepoOut.model_validate(repo)
