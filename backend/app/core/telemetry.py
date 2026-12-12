import asyncio
import logging
from typing import Any
from uuid import UUID

from app.core.db import get_session_factory
from app.models.telemetry import LLMCall

logger = logging.getLogger("akasha.telemetry")

_VALID_STATUSES = {"ok", "error"}
_VALID_KEY_SOURCES = {"server", "user"}


def log_llm_call(
    *,
    user_id: UUID | str,
    endpoint: str,
    model: str,
    status: str,
    key_source: str = "server",
    tokens_in: int | None = None,
    tokens_out: int | None = None,
    latency_ms: int | None = None,
) -> None:
    if status not in _VALID_STATUSES:
        logger.warning("Skipping llm_calls insert: invalid status")
        return
    if key_source not in _VALID_KEY_SOURCES:
        logger.warning("Skipping llm_calls insert: invalid key_source")
        return

    session = None
    try:
        parsed_user_id = UUID(str(user_id))
        session = get_session_factory()()
        row = LLMCall(
            user_id=parsed_user_id,
            endpoint=endpoint,
            model=model,
            status=status,
            key_source=key_source,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=latency_ms,
        )
        session.add(row)
        session.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to log llm_call: %s", type(exc).__name__)
    finally:
        if session is not None:
            try:
                session.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to close telemetry session: %s", type(exc).__name__)


async def alog_llm_call(**kwargs: Any) -> None:
    await asyncio.to_thread(log_llm_call, **kwargs)
