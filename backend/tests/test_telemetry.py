from unittest.mock import MagicMock, patch
from uuid import UUID

import pytest

from app.core.telemetry import alog_llm_call, log_llm_call
from app.models.telemetry import LLMCall


def _make_mock_factory():
    session = MagicMock()
    factory = MagicMock(return_value=session)
    return factory, session


def test_log_llm_call_valid_inserts_and_commits():
    factory, session = _make_mock_factory()
    uid = UUID("11111111-1111-1111-1111-111111111111")

    with patch("app.core.telemetry.get_session_factory", return_value=factory):
        log_llm_call(
            user_id=uid,
            endpoint="POST /chat",
            model="gemini-2.5-flash",
            status="ok",
            key_source="server",
            tokens_in=120,
            tokens_out=45,
            latency_ms=320,
        )

    session.add.assert_called_once()
    row = session.add.call_args.args[0]
    assert isinstance(row, LLMCall)
    assert row.user_id == uid
    assert row.endpoint == "POST /chat"
    assert row.model == "gemini-2.5-flash"
    assert row.status == "ok"
    assert row.key_source == "server"
    assert row.tokens_in == 120
    assert row.tokens_out == 45
    assert row.latency_ms == 320
    session.commit.assert_called_once()
    session.close.assert_called_once()


def test_log_llm_call_converts_str_user_id_to_uuid():
    factory, session = _make_mock_factory()
    uid_str = "22222222-2222-2222-2222-222222222222"

    with patch("app.core.telemetry.get_session_factory", return_value=factory):
        log_llm_call(
            user_id=uid_str,
            endpoint="POST /chat",
            model="gemini-2.5-flash",
            status="ok",
        )

    session.add.assert_called_once()
    row = session.add.call_args.args[0]
    assert isinstance(row.user_id, UUID)
    assert row.user_id == UUID(uid_str)
    session.commit.assert_called_once()
    session.close.assert_called_once()


def test_log_llm_call_invalid_user_id_no_raise_no_insert():
    factory, session = _make_mock_factory()

    with patch("app.core.telemetry.get_session_factory", return_value=factory):
        log_llm_call(
            user_id="not-a-uuid",
            endpoint="POST /chat",
            model="gemini-2.5-flash",
            status="ok",
        )

    factory.assert_not_called()
    session.add.assert_not_called()
    session.commit.assert_not_called()


@pytest.mark.parametrize(
    ("status", "key_source"),
    [
        ("failed", "server"),
        ("ok", "client"),
    ],
)
def test_log_llm_call_invalid_status_or_key_source_no_raise_no_insert(
    status: str, key_source: str
):
    factory, session = _make_mock_factory()

    with patch("app.core.telemetry.get_session_factory", return_value=factory):
        log_llm_call(
            user_id="33333333-3333-3333-3333-333333333333",
            endpoint="POST /chat",
            model="gemini-2.5-flash",
            status=status,
            key_source=key_source,
        )

    factory.assert_not_called()
    session.add.assert_not_called()
    session.commit.assert_not_called()


def test_log_llm_call_commit_error_no_raise_and_closes_session():
    factory, session = _make_mock_factory()
    session.commit.side_effect = RuntimeError("db down")

    with patch("app.core.telemetry.get_session_factory", return_value=factory):
        log_llm_call(
            user_id="44444444-4444-4444-4444-444444444444",
            endpoint="POST /chat",
            model="gemini-2.5-flash",
            status="error",
            key_source="user",
        )

    session.add.assert_called_once()
    session.commit.assert_called_once()
    session.close.assert_called_once()


async def test_alog_llm_call_awaits_and_inserts_once():
    factory, session = _make_mock_factory()

    with patch("app.core.telemetry.get_session_factory", return_value=factory):
        await alog_llm_call(
            user_id="55555555-5555-5555-5555-555555555555",
            endpoint="POST /ingest",
            model="gemini-embedding-001",
            status="ok",
        )

    session.add.assert_called_once()
    session.commit.assert_called_once()
    session.close.assert_called_once()
