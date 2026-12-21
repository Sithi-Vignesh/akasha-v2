import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any
from urllib.parse import quote

import httpx

from app.core.config import get_settings

logger = logging.getLogger("akasha.github")


class GithubError(Exception):
    pass


class GithubNotFound(GithubError):
    pass


class GithubUnavailable(GithubError):
    def __init__(
        self, message: str = "GitHub is temporarily unavailable", retry_after: int | None = None
    ) -> None:
        super().__init__(message)
        self.retry_after = retry_after


@dataclass(frozen=True)
class RepoInfo:
    id: int
    full_name: str
    description: str | None
    language: str | None
    default_branch: str
    pushed_at: str | None
    archived: bool
    fork: bool
    private: bool
    owner_id: int
    topics: tuple[str, ...] = ()


class TTLCache:
    def __init__(
        self,
        *,
        max_size: int = 500,
        ttl: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_size = max_size
        self._ttl = ttl
        self._clock = clock
        self._lock = threading.Lock()
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    def get(self, key: str) -> Any | None:
        now = self._clock()
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if now >= expires_at:
                del self._data[key]
                return None
            self._data.move_to_end(key)
            return value

    def set(self, key: str, value: Any) -> None:
        expires_at = self._clock() + self._ttl
        with self._lock:
            if key in self._data:
                del self._data[key]
            elif len(self._data) >= self._max_size:
                self._data.popitem(last=False)
            self._data[key] = (expires_at, value)


def _clamp_retry_after(raw_seconds: int) -> int:
    return max(1, min(3600, raw_seconds))


def _parse_retry_after(response: httpx.Response) -> int | None:
    retry_after_hdr = response.headers.get("Retry-After")
    if retry_after_hdr is not None:
        try:
            return _clamp_retry_after(int(retry_after_hdr))
        except ValueError:
            pass
    reset_hdr = response.headers.get("x-ratelimit-reset")
    if reset_hdr is not None:
        try:
            delta = int(reset_hdr) - int(time.time())
            return _clamp_retry_after(delta)
        except ValueError:
            pass
    return None


def _to_repo_info(item: dict[str, Any]) -> RepoInfo:
    raw_desc = item.get("description")
    desc = raw_desc[:300] if isinstance(raw_desc, str) else None
    owner = item.get("owner") or {}
    return RepoInfo(
        id=int(item["id"]),
        full_name=str(item["full_name"]),
        description=desc,
        language=item.get("language"),
        default_branch=str(item.get("default_branch") or "main"),
        pushed_at=item.get("pushed_at"),
        archived=bool(item.get("archived", False)),
        fork=bool(item.get("fork", False)),
        private=bool(item.get("private", False)),
        owner_id=int(owner["id"]),
        topics=tuple(str(t) for t in (item.get("topics") or [])),
    )


class GithubClient:
    def __init__(
        self,
        token: str | None,
        *,
        http: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        cache_ttl: float = 300.0,
    ) -> None:
        headers: dict[str, str] = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "akasha-v2",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"

        self._http = http or httpx.Client(
            base_url="https://api.github.com",
            timeout=httpx.Timeout(10.0, connect=5.0),
            headers=headers,
        )
        self._sleep = sleep
        self._cache = TTLCache(max_size=500, ttl=cache_ttl, clock=clock)

    def _request(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        accept: str | None = None,
        raw_text: bool = False,
    ) -> Any:
        delays = (0.5, 1.0)
        last_status: int | str = "error"
        headers = {"Accept": accept} if accept is not None else None

        for attempt in range(3):
            start = time.monotonic()
            try:
                response = self._http.get(path, params=params, headers=headers)
            except httpx.TransportError as exc:
                elapsed_ms = int((time.monotonic() - start) * 1000)
                logger.info(
                    "GitHub GET %s -> %s (%dms)",
                    path,
                    type(exc).__name__,
                    elapsed_ms,
                )
                if attempt < 2:
                    self._sleep(delays[attempt])
                    continue
                raise GithubUnavailable(retry_after=None) from exc

            elapsed_ms = int((time.monotonic() - start) * 1000)
            remaining = response.headers.get("x-ratelimit-remaining", "-")
            last_status = response.status_code
            logger.info(
                "GitHub GET %s -> %s (%dms, remaining=%s)",
                path,
                last_status,
                elapsed_ms,
                remaining,
            )

            if response.status_code in (500, 502, 503, 504):
                if attempt < 2:
                    self._sleep(delays[attempt])
                    continue
                raise GithubUnavailable(retry_after=None)

            if response.status_code == 404:
                raise GithubNotFound("GitHub user or repository not found")

            if response.status_code == 401:
                logger.error(
                    "GitHub rejected the configured token (401); rotate GITHUB_TOKEN"
                )
                raise GithubUnavailable(retry_after=None)

            if response.status_code == 429 or (
                response.status_code == 403
                and (
                    response.headers.get("x-ratelimit-remaining") == "0"
                    or "Retry-After" in response.headers
                )
            ):
                raise GithubUnavailable(retry_after=_parse_retry_after(response))

            if not 200 <= response.status_code < 300:
                raise GithubUnavailable(retry_after=None)

            if raw_text:
                return response.text

            try:
                return response.json()
            except ValueError as exc:
                raise GithubUnavailable(retry_after=None) from exc

        raise GithubUnavailable(retry_after=None)

    def get_login(self, account_id: int) -> str:
        cache_key = f"login:{account_id}"
        cached = self._cache.get(cache_key)
        if isinstance(cached, str):
            return cached

        data = self._request(f"/user/{quote(str(account_id), safe='')}")
        if not isinstance(data, dict) or not isinstance(data.get("login"), str):
            raise GithubUnavailable(retry_after=None)
        login = data["login"]
        self._cache.set(cache_key, login)
        return login

    def list_public_repos(self, login: str) -> list[RepoInfo]:
        cache_key = f"repos:{login.lower()}"
        cached = self._cache.get(cache_key)
        if isinstance(cached, list):
            return cached

        quoted_login = quote(login, safe="")
        repos: list[RepoInfo] = []
        for page in range(1, 4):
            data = self._request(
                f"/users/{quoted_login}/repos",
                params={
                    "type": "owner",
                    "sort": "pushed",
                    "per_page": 100,
                    "page": page,
                },
            )
            if not isinstance(data, list):
                raise GithubUnavailable(retry_after=None)
            for item in data:
                if not isinstance(item, dict):
                    continue
                info = _to_repo_info(item)
                if not info.private and not info.fork:
                    repos.append(info)
            if len(data) < 100:
                break

        self._cache.set(cache_key, repos)
        return repos

    def get_repo(self, owner: str, name: str) -> RepoInfo:
        quoted_owner = quote(owner, safe="")
        quoted_name = quote(name, safe="")
        data = self._request(f"/repos/{quoted_owner}/{quoted_name}")
        if not isinstance(data, dict):
            raise GithubUnavailable(retry_after=None)
        return _to_repo_info(data)

    def get_readme(self, owner: str, name: str) -> str | None:
        quoted_owner = quote(owner, safe="")
        quoted_name = quote(name, safe="")
        try:
            text = self._request(
                f"/repos/{quoted_owner}/{quoted_name}/readme",
                accept="application/vnd.github.raw+json",
                raw_text=True,
            )
        except GithubNotFound:
            return None
        if not isinstance(text, str):
            raise GithubUnavailable(retry_after=None)
        return text


@lru_cache
def get_github_client() -> GithubClient:
    token = get_settings().GITHUB_TOKEN
    if not token:
        logger.warning(
            "GITHUB_TOKEN is not set; unauthenticated GitHub access is limited to 60 requests per hour"
        )
    return GithubClient(token)
