from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from pydantic_settings import BaseSettings, SettingsConfigDict

# repo root .env, regardless of where uvicorn is started from
ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    DATABASE_URL: str          # pooled, used by the app
    DATABASE_URL_DIRECT: str   # direct, used by Alembic and the LangGraph checkpointer
    NEON_AUTH_URL: str
    NEON_AUTH_JWKS_URL: str
    CORS_ORIGINS: str = "http://localhost:5173"
    GITHUB_TOKEN: str | None = None
    GEMINI_API_KEY: str = ""
    INGEST_WORKER_ENABLED: bool = True

    LLM_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    LLM_API_KEY: str = ""
    LLM_MODEL: str = "gemini-3.5-flash"
    LLM_FALLBACK_MODEL: str = "gemini-3.5-flash-lite"
    LLM_TIMEOUT_S: int = 60
    LLM_MAX_RETRIES: int = 2
    RESUME_DAILY_LLM_CALL_LIMIT: int = 20

    @property
    def llm_api_key(self) -> str:
        return self.LLM_API_KEY or self.GEMINI_API_KEY

    @property
    def auth_origin(self) -> str:
        # used later as iss and aud when verifying the JWT
        p = urlparse(self.NEON_AUTH_URL)
        return f"{p.scheme}://{p.netloc}"

    @property
    def cors_origins(self) -> list[str]:
        return [
            origin.strip().rstrip("/")
            for origin in self.CORS_ORIGINS.split(",")
            if origin.strip().rstrip("/")
        ]


@lru_cache
def get_settings() -> Settings:
    return Settings()
