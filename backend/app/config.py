"""Application settings, read from environment variables (see .env.example).

Nothing provider- or host-specific is hard-coded here: model names, the LLM
provider and the database URL all come from configuration.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    database_url: str = "postgresql+psycopg://practicedesk:practicedesk@localhost:5433/practicedesk"

    # Local embedding model (FastEmbed / ONNX). Cache dir is baked into the Docker image.
    embed_model: str = "BAAI/bge-small-en-v1.5"
    embed_cache_dir: str | None = None

    # External LLM: provider and model names are configuration, never code.
    # "fake" is deterministic and needs no credentials (used by tests and local dev).
    llm_provider: str = "fake"
    llm_model_vision: str = ""
    llm_model_extraction: str = ""
    llm_model_answer: str = ""

    # Sessions / auth
    session_cookie_name: str = "pd_session"
    session_ttl_hours: int = 12
    cookie_secure: bool = False  # set true when served over HTTPS
    invite_ttl_days: int = 7

    # Worker
    worker_heartbeat_seconds: float = 5.0
    worker_stale_after_seconds: float = 30.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
