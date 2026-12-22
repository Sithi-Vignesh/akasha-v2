from typing import Any
from uuid import uuid4

from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from langchain_core.runnables import RunnableLambda
from pydantic import BaseModel

from app.core.config import get_settings
from app.services import llm as llm_service


class _SampleSchema(BaseModel):
    answer: str


class _RaisingFakeChatModel(FakeListChatModel):
    def _generate(self, messages: list[Any], stop: list[str] | None = None, **kwargs: Any) -> Any:
        raise RuntimeError("primary failed")


def test_get_chat_model_uses_env_and_byok_override(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "gemini-3.5-flash")
    monkeypatch.setenv("LLM_FALLBACK_MODEL", "")
    monkeypatch.setenv("LLM_API_KEY", "env-key")
    get_settings.cache_clear()
    try:
        default_model = llm_service.get_chat_model()
        assert default_model.model_name == "gemini-3.5-flash"
        assert default_model.openai_api_key.get_secret_value() == "env-key"

        byok_model = llm_service.get_chat_model(api_key="byok-key")
        assert byok_model.openai_api_key.get_secret_value() == "byok-key"

        empty_byok_model = llm_service.get_chat_model(api_key="")
        assert empty_byok_model.openai_api_key.get_secret_value() == "env-key"
    finally:
        get_settings.cache_clear()


def test_get_chat_model_fallback_on_error(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "primary-model")
    monkeypatch.setenv("LLM_FALLBACK_MODEL", "fallback-model")
    get_settings.cache_clear()
    try:
        def fake_builder(*, model: str, api_key: str, callbacks: Any = None):
            if model == "primary-model":
                return _RaisingFakeChatModel(responses=["never"])
            return FakeListChatModel(responses=["from-fallback"])

        monkeypatch.setattr(llm_service, "_build_chat_model", fake_builder)
        chain = llm_service.get_chat_model()
        result = chain.invoke("hello")
        assert result.content == "from-fallback"
    finally:
        get_settings.cache_clear()


def test_get_structured_model_applies_structured_output_before_fallback(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "primary-model")
    monkeypatch.setenv("LLM_FALLBACK_MODEL", "fallback-model")
    get_settings.cache_clear()
    calls: list[tuple[str, str]] = []

    class _FakeModel:
        def __init__(self, name: str, should_fail: bool) -> None:
            self.name = name
            self.should_fail = should_fail

        def with_structured_output(self, schema: Any, method: str = "function_calling") -> Any:
            calls.append((self.name, method))

            def _run(_input: Any) -> _SampleSchema:
                if self.should_fail:
                    raise RuntimeError("primary structured failed")
                return _SampleSchema(answer=f"ok-from-{self.name}")

            return RunnableLambda(_run)

    try:
        def fake_builder(*, model: str, api_key: str, callbacks: Any = None):
            return _FakeModel(model, should_fail=(model == "primary-model"))

        monkeypatch.setattr(llm_service, "_build_chat_model", fake_builder)
        chain = llm_service.get_structured_model(_SampleSchema)
        assert calls == [
            ("primary-model", "function_calling"),
            ("fallback-model", "function_calling"),
        ]
        result = chain.invoke("hello")
        assert result == _SampleSchema(answer="ok-from-fallback-model")
    finally:
        get_settings.cache_clear()


def test_llm_call_logger_records_success_and_error(monkeypatch):
    recorded: list[dict[str, Any]] = []
    monkeypatch.setattr(llm_service, "log_llm_call", lambda **kw: recorded.append(kw))

    user_id = uuid4()
    handler = llm_service.LlmCallLogger(user_id=user_id, endpoint="chat")
    run_id = uuid4()
    handler.on_chat_model_start({}, [[]], run_id=run_id, invocation_params={"model": "gemini-3.5-flash"})
    msg = AIMessage(
        content="hi",
        usage_metadata={"input_tokens": 12, "output_tokens": 5, "total_tokens": 17},
    )
    handler.on_llm_end(LLMResult(generations=[[ChatGeneration(message=msg)]]), run_id=run_id)

    err_run_id = uuid4()
    handler.on_chat_model_start({}, [[]], run_id=err_run_id, invocation_params={"model": "gemini-3.5-flash"})
    handler.on_llm_error(RuntimeError("boom"), run_id=err_run_id)

    assert len(recorded) == 2
    assert recorded[0]["status"] == "ok"
    assert recorded[0]["tokens_in"] == 12
    assert recorded[0]["tokens_out"] == 5
    assert recorded[0]["endpoint"] == "chat"
    assert recorded[0]["user_id"] == user_id
    assert recorded[1]["status"] == "error"
    assert recorded[1]["model"] == "gemini-3.5-flash"


def test_llm_call_logger_swallows_insert_failures_direct(monkeypatch, caplog):
    def _boom(**kwargs: Any) -> None:
        raise OSError("db down")

    monkeypatch.setattr(llm_service, "log_llm_call", _boom)
    handler = llm_service.LlmCallLogger(user_id=uuid4(), endpoint="chat")

    run_id = uuid4()
    handler.on_chat_model_start({}, [[]], run_id=run_id, invocation_params={"model": "gemini-3.5-flash"})
    msg = AIMessage(content="hi")
    handler.on_llm_end(LLMResult(generations=[[ChatGeneration(message=msg)]]), run_id=run_id)

    err_run_id = uuid4()
    handler.on_chat_model_start({}, [[]], run_id=err_run_id, invocation_params={"model": "gemini-3.5-flash"})
    handler.on_llm_error(RuntimeError("boom"), run_id=err_run_id)

    assert "Failed to log LLM call" in caplog.text
    assert "Failed to log LLM error" in caplog.text


def test_llm_call_logger_swallows_insert_failures_without_changing_result(monkeypatch):
    def _boom(**kwargs: Any) -> None:
        raise OSError("db down")

    monkeypatch.setattr(llm_service, "log_llm_call", _boom)
    handler = llm_service.LlmCallLogger(user_id=uuid4(), endpoint="chat")
    model = FakeListChatModel(responses=["still-works"])
    result = model.invoke("hello", config={"callbacks": [handler]})
    assert result.content == "still-works"


def test_settings_loads_with_langsmith_env_vars(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGSMITH_PROJECT", "akasha-test")
    monkeypatch.setenv("LANGSMITH_API_KEY", "ls-test-key")
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings is not None
    finally:
        get_settings.cache_clear()
