import logging
import time
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.outputs import LLMResult
from langchain_openai import ChatOpenAI

from app.core.config import get_settings
from app.core.telemetry import log_llm_call

logger = logging.getLogger("akasha.llm")


def _build_chat_model(
    *,
    model: str,
    api_key: str,
    callbacks: Any = None,
) -> ChatOpenAI:
    settings = get_settings()
    return ChatOpenAI(
        base_url=settings.LLM_BASE_URL,
        api_key=api_key,
        model=model,
        temperature=0,
        timeout=settings.LLM_TIMEOUT_S,
        max_retries=settings.LLM_MAX_RETRIES,
        callbacks=callbacks,
    )


def get_chat_model(
    api_key: str | None = None,
    callbacks: Any = None,
) -> BaseChatModel:
    settings = get_settings()
    resolved_key = api_key or settings.llm_api_key
    primary = _build_chat_model(
        model=settings.LLM_MODEL,
        api_key=resolved_key,
        callbacks=callbacks,
    )
    fallback_model = settings.LLM_FALLBACK_MODEL.strip()
    if fallback_model:
        fallback = _build_chat_model(
            model=fallback_model,
            api_key=resolved_key,
            callbacks=callbacks,
        )
        return primary.with_fallbacks([fallback])
    return primary


def get_structured_model(
    schema: Any,
    api_key: str | None = None,
    callbacks: Any = None,
) -> Any:
    settings = get_settings()
    resolved_key = api_key or settings.llm_api_key
    primary = _build_chat_model(
        model=settings.LLM_MODEL,
        api_key=resolved_key,
        callbacks=callbacks,
    ).with_structured_output(schema, method="function_calling")

    fallback_model = settings.LLM_FALLBACK_MODEL.strip()
    if fallback_model:
        fallback = _build_chat_model(
            model=fallback_model,
            api_key=resolved_key,
            callbacks=callbacks,
        ).with_structured_output(schema, method="function_calling")
        return primary.with_fallbacks([fallback])
    return primary


def _extract_model_name(response: LLMResult, default: str) -> str:
    if response.llm_output and isinstance(response.llm_output, dict):
        model_name = response.llm_output.get("model_name") or response.llm_output.get("model")
        if model_name:
            return str(model_name)
    if response.generations and response.generations[0]:
        gen = response.generations[0][0]
        msg = getattr(gen, "message", None)
        if msg is not None:
            meta = getattr(msg, "response_metadata", None) or {}
            model_name = meta.get("model_name") or meta.get("model")
            if model_name:
                return str(model_name)
    return default


def _extract_usage(response: LLMResult) -> tuple[int | None, int | None]:
    if response.generations and response.generations[0]:
        gen = response.generations[0][0]
        msg = getattr(gen, "message", None)
        if msg is not None:
            usage = getattr(msg, "usage_metadata", None)
            if isinstance(usage, dict):
                return usage.get("input_tokens"), usage.get("output_tokens")
    return None, None


class LlmCallLogger(BaseCallbackHandler):
    def __init__(
        self,
        *,
        user_id: UUID | str,
        endpoint: str,
        key_source: str = "server",
    ) -> None:
        super().__init__()
        self._user_id = user_id
        self._endpoint = endpoint
        self._key_source = key_source
        # Entries are removed in on_llm_end / on_llm_error.
        self._runs: dict[UUID, tuple[float, str]] = {}

    def _record_start(self, run_id: UUID, serialized: dict[str, Any] | None, **kwargs: Any) -> None:
        inv_params = kwargs.get("invocation_params") or {}
        model = (
            inv_params.get("model")
            or inv_params.get("model_name")
            or (serialized or {}).get("kwargs", {}).get("model")
            or get_settings().LLM_MODEL
        )
        self._runs[run_id] = (time.monotonic(), str(model))

    def on_llm_start(
        self,
        serialized: dict[str, Any],
        prompts: list[str],
        *,
        run_id: UUID,
        **kwargs: Any,
    ) -> None:
        self._record_start(run_id, serialized, **kwargs)

    def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[Any]],
        *,
        run_id: UUID,
        **kwargs: Any,
    ) -> None:
        self._record_start(run_id, serialized, **kwargs)

    def on_llm_end(
        self,
        response: LLMResult,
        *,
        run_id: UUID,
        **kwargs: Any,
    ) -> None:
        start, default_model = self._runs.pop(run_id, (time.monotonic(), get_settings().LLM_MODEL))
        latency_ms = int((time.monotonic() - start) * 1000)
        model = _extract_model_name(response, default_model)
        tokens_in, tokens_out = _extract_usage(response)
        try:
            log_llm_call(
                user_id=self._user_id,
                endpoint=self._endpoint,
                model=model,
                status="ok",
                key_source=self._key_source,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                latency_ms=latency_ms,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to log LLM call: %s", type(exc).__name__)

    def on_llm_error(
        self,
        error: BaseException,
        *,
        run_id: UUID,
        **kwargs: Any,
    ) -> None:
        start, model = self._runs.pop(run_id, (time.monotonic(), get_settings().LLM_MODEL))
        latency_ms = int((time.monotonic() - start) * 1000)
        short_msg = str(error).splitlines()[0][:200] if str(error) else ""
        logger.warning("LLM call error (%s): %s", type(error).__name__, short_msg)
        try:
            log_llm_call(
                user_id=self._user_id,
                endpoint=self._endpoint,
                model=model,
                status="error",
                key_source=self._key_source,
                latency_ms=latency_ms,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to log LLM error: %s", type(exc).__name__)
