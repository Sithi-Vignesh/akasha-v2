import asyncio
import time
from dataclasses import dataclass
from typing import Annotated, Any

import httpx
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import Settings, get_settings

_BEARER_HEADER = {"WWW-Authenticate": "Bearer"}
_security = HTTPBearer(auto_error=False)


def _unauthorized(detail: str = "Invalid or missing token") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers=_BEARER_HEADER,
    )


@dataclass(frozen=True)
class CurrentUser:
    id: str
    email: str | None = None


class JWKSCache:
    def __init__(self, jwks_url: str, refresh_cooldown: float = 30.0) -> None:
        self._jwks_url = jwks_url
        self._refresh_cooldown = refresh_cooldown
        self._keys: dict[str, Any] = {}
        self._last_refresh: float | None = None
        self._lock = asyncio.Lock()

    async def _fetch_jwks(self) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(self._jwks_url)
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Authentication service unavailable",
            ) from exc

        if not isinstance(data, dict):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Authentication service unavailable",
            )

        keys: dict[str, Any] = {}
        for jwk_dict in data.get("keys", []):
            if not isinstance(jwk_dict, dict):
                continue
            kid = jwk_dict.get("kid")
            if not isinstance(kid, str) or not kid:
                continue
            try:
                keys[kid] = jwt.PyJWK.from_dict(jwk_dict).key
            except jwt.PyJWTError:
                continue
        return keys

    async def get_key(self, kid: str) -> Any:
        if kid in self._keys:
            return self._keys[kid]

        async with self._lock:
            if kid in self._keys:
                return self._keys[kid]

            now = time.monotonic()
            if (
                self._last_refresh is not None
                and (now - self._last_refresh) < self._refresh_cooldown
            ):
                raise _unauthorized()

            self._last_refresh = now
            self._keys = await self._fetch_jwks()

            if kid in self._keys:
                return self._keys[kid]

        raise _unauthorized()


_jwks_cache: JWKSCache | None = None


def get_jwks_cache(settings: Settings) -> JWKSCache:
    global _jwks_cache
    if _jwks_cache is None:
        _jwks_cache = JWKSCache(settings.NEON_AUTH_JWKS_URL)
    return _jwks_cache


async def verify_token(
    token: str,
    settings: Settings | None = None,
    jwks_cache: JWKSCache | None = None,
) -> dict[str, Any]:
    resolved_settings = settings or get_settings()
    resolved_cache = jwks_cache or get_jwks_cache(resolved_settings)

    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError as exc:
        raise _unauthorized() from exc

    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise _unauthorized()

    key = await resolved_cache.get_key(kid)

    try:
        payload = jwt.decode(
            token,
            key=key,
            algorithms=["EdDSA"],
            audience=resolved_settings.auth_origin,
            issuer=resolved_settings.auth_origin,
            leeway=10,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except jwt.InvalidTokenError as exc:
        raise _unauthorized() from exc

    return payload


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_security)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CurrentUser:
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not credentials.credentials
    ):
        raise _unauthorized()

    payload = await verify_token(credentials.credentials, settings=settings)
    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub:
        raise _unauthorized()

    email = payload.get("email")
    if not isinstance(email, str):
        email = None

    return CurrentUser(id=sub, email=email)
