import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.core.auth import CurrentUser, JWKSCache, get_current_user, verify_token

AUTH_ORIGIN = "https://auth.example.com"
JWKS_URL = f"{AUTH_ORIGIN}/neondb/auth/.well-known/jwks.json"
KID = "test-ed25519-kid"


def _make_settings() -> SimpleNamespace:
    return SimpleNamespace(
        NEON_AUTH_JWKS_URL=JWKS_URL,
        auth_origin=AUTH_ORIGIN,
    )


def _generate_ed25519_jwk_and_key(kid: str = KID) -> tuple[Ed25519PrivateKey, dict]:
    private_key = Ed25519PrivateKey.generate()
    public_jwk = json.loads(jwt.algorithms.OKPAlgorithm.to_jwk(private_key.public_key()))
    public_jwk["kid"] = kid
    public_jwk["use"] = "sig"
    public_jwk["alg"] = "EdDSA"
    return private_key, public_jwk


def _sign_token(
    private_key: Ed25519PrivateKey,
    *,
    kid: str = KID,
    sub: str | None = "user-123",
    iss: str = AUTH_ORIGIN,
    aud: str = AUTH_ORIGIN,
    exp_offset: int = 900,
    email: str | None = "user@example.com",
) -> str:
    now = int(time.time())
    payload: dict = {
        "iat": now,
        "exp": now + exp_offset,
        "iss": iss,
        "aud": aud,
    }
    if sub is not None:
        payload["sub"] = sub
    if email is not None:
        payload["email"] = email
    return jwt.encode(payload, private_key, algorithm="EdDSA", headers={"kid": kid})


def _mock_httpx_client(jwks_payload: dict | Exception) -> MagicMock:
    client = MagicMock()
    if isinstance(jwks_payload, Exception):
        client.get = AsyncMock(side_effect=jwks_payload)
    else:
        response = MagicMock()
        response.raise_for_status = MagicMock()
        response.json = MagicMock(return_value=jwks_payload)
        client.get = AsyncMock(return_value=response)

    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=client)
    cm.__aexit__ = AsyncMock(return_value=None)
    return cm


async def test_valid_token_and_get_current_user() -> None:
    private_key, jwk = _generate_ed25519_jwk_and_key()
    token = _sign_token(private_key)
    settings = _make_settings()
    cache = JWKSCache(JWKS_URL)

    cm = _mock_httpx_client({"keys": [jwk]})
    with patch("app.core.auth.httpx.AsyncClient", return_value=cm):
        payload = await verify_token(token, settings=settings, jwks_cache=cache)
        assert payload["sub"] == "user-123"

        with patch("app.core.auth.get_jwks_cache", return_value=cache):
            user = await get_current_user(
                credentials=HTTPAuthorizationCredentials(
                    scheme="Bearer", credentials=token
                ),
                settings=settings,
            )
            assert user == CurrentUser(id="user-123", email="user@example.com")


async def test_expired_token_rejected() -> None:
    private_key, jwk = _generate_ed25519_jwk_and_key()
    token = _sign_token(private_key, exp_offset=-60)
    settings = _make_settings()
    cache = JWKSCache(JWKS_URL)

    cm = _mock_httpx_client({"keys": [jwk]})
    with patch("app.core.auth.httpx.AsyncClient", return_value=cm):
        with pytest.raises(HTTPException) as exc_info:
            await verify_token(token, settings=settings, jwks_cache=cache)
        assert exc_info.value.status_code == 401


async def test_wrong_issuer_rejected() -> None:
    private_key, jwk = _generate_ed25519_jwk_and_key()
    token = _sign_token(private_key, iss="https://evil.example.com")
    settings = _make_settings()
    cache = JWKSCache(JWKS_URL)

    cm = _mock_httpx_client({"keys": [jwk]})
    with patch("app.core.auth.httpx.AsyncClient", return_value=cm):
        with pytest.raises(HTTPException) as exc_info:
            await verify_token(token, settings=settings, jwks_cache=cache)
        assert exc_info.value.status_code == 401


async def test_wrong_audience_rejected() -> None:
    private_key, jwk = _generate_ed25519_jwk_and_key()
    token = _sign_token(private_key, aud="https://other.example.com")
    settings = _make_settings()
    cache = JWKSCache(JWKS_URL)

    cm = _mock_httpx_client({"keys": [jwk]})
    with patch("app.core.auth.httpx.AsyncClient", return_value=cm):
        with pytest.raises(HTTPException) as exc_info:
            await verify_token(token, settings=settings, jwks_cache=cache)
        assert exc_info.value.status_code == 401


async def test_missing_sub_rejected() -> None:
    private_key, jwk = _generate_ed25519_jwk_and_key()
    token = _sign_token(private_key, sub=None)
    settings = _make_settings()
    cache = JWKSCache(JWKS_URL)

    cm = _mock_httpx_client({"keys": [jwk]})
    with patch("app.core.auth.httpx.AsyncClient", return_value=cm):
        with pytest.raises(HTTPException) as exc_info:
            await verify_token(token, settings=settings, jwks_cache=cache)
        assert exc_info.value.status_code == 401


async def test_hs256_token_rejected() -> None:
    _, jwk = _generate_ed25519_jwk_and_key()
    now = int(time.time())
    token = jwt.encode(
        {
            "sub": "user-123",
            "iat": now,
            "exp": now + 900,
            "iss": AUTH_ORIGIN,
            "aud": AUTH_ORIGIN,
        },
        "super-secret-hs256-key-at-least-32-bytes",
        algorithm="HS256",
        headers={"kid": KID},
    )
    settings = _make_settings()
    cache = JWKSCache(JWKS_URL)

    cm = _mock_httpx_client({"keys": [jwk]})
    with patch("app.core.auth.httpx.AsyncClient", return_value=cm):
        with pytest.raises(HTTPException) as exc_info:
            await verify_token(token, settings=settings, jwks_cache=cache)
        assert exc_info.value.status_code == 401


async def test_unknown_kid_refreshes_once_and_rate_limits_second_within_30s() -> None:
    private_key, jwk = _generate_ed25519_jwk_and_key()
    token_unknown_1 = _sign_token(private_key, kid="unknown-kid-1")
    token_unknown_2 = _sign_token(private_key, kid="unknown-kid-2")
    settings = _make_settings()
    cache = JWKSCache(JWKS_URL, refresh_cooldown=30.0)

    cm = _mock_httpx_client({"keys": [jwk]})
    with patch("app.core.auth.httpx.AsyncClient", return_value=cm) as client_cls:
        with pytest.raises(HTTPException) as exc_1:
            await verify_token(token_unknown_1, settings=settings, jwks_cache=cache)
        assert exc_1.value.status_code == 401
        assert client_cls.call_count == 1

        with pytest.raises(HTTPException) as exc_2:
            await verify_token(token_unknown_2, settings=settings, jwks_cache=cache)
        assert exc_2.value.status_code == 401
        assert client_cls.call_count == 1


async def test_jwks_fetch_failure_returns_503() -> None:
    private_key, _ = _generate_ed25519_jwk_and_key()
    token = _sign_token(private_key)
    settings = _make_settings()
    cache = JWKSCache(JWKS_URL)

    cm = _mock_httpx_client(httpx.ConnectError("connection failed"))
    with patch("app.core.auth.httpx.AsyncClient", return_value=cm):
        with pytest.raises(HTTPException) as exc_info:
            await verify_token(token, settings=settings, jwks_cache=cache)
        assert exc_info.value.status_code == 503


async def test_missing_credentials_returns_401_with_bearer_header() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await get_current_user(credentials=None, settings=_make_settings())
    assert exc_info.value.status_code == 401
    assert exc_info.value.headers == {"WWW-Authenticate": "Bearer"}


async def test_failed_jwks_fetch_starts_cooldown() -> None:
    private_key, _ = _generate_ed25519_jwk_and_key()
    token = _sign_token(private_key)
    settings = _make_settings()
    cache = JWKSCache(JWKS_URL, refresh_cooldown=30.0)

    cm = _mock_httpx_client(httpx.ConnectError("connection failed"))
    with patch("app.core.auth.httpx.AsyncClient", return_value=cm) as client_cls:
        with pytest.raises(HTTPException) as exc_1:
            await verify_token(token, settings=settings, jwks_cache=cache)
        assert exc_1.value.status_code == 503
        assert client_cls.call_count == 1

        with pytest.raises(HTTPException) as exc_2:
            await verify_token(token, settings=settings, jwks_cache=cache)
        assert exc_2.value.status_code == 401
        assert client_cls.call_count == 1


async def test_jwks_skips_unparseable_key_entry() -> None:
    private_key, jwk = _generate_ed25519_jwk_and_key()
    token = _sign_token(private_key)
    settings = _make_settings()
    cache = JWKSCache(JWKS_URL)

    cm = _mock_httpx_client({"keys": [{"kid": "bad", "kty": "XYZ"}, jwk]})
    with patch("app.core.auth.httpx.AsyncClient", return_value=cm):
        payload = await verify_token(token, settings=settings, jwks_cache=cache)
        assert payload["sub"] == "user-123"
