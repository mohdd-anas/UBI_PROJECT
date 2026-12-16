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

    # Query cache (Phase 6). The version strings are part of every cache key: bump one when
    # the corresponding logic changes and earlier cached answers are no longer reused.
    query_cache_enabled: bool = True
    query_cache_ttl_seconds: int = 24 * 3600
    query_cache_max_per_client: int = 500
    retrieval_version: str = "hybrid-rrf/1"
    answer_version: str = "extractive/1+grounding/1"

    # Where the built single-page app is served from (the Docker image copies it to app/static).
    static_dir: str | None = None

    # Sessions / auth
    session_cookie_name: str = "pd_session"
    session_ttl_hours: int = 12
    cookie_secure: bool = False  # set true when served over HTTPS; forced on when APP_ENV=production
    invite_ttl_days: int = 7

    # Upload limits (documented in README; all overridable by env)
    max_upload_bytes: int = 20 * 1024 * 1024  # per file
    max_files_per_upload: int = 20  # per request (batch)
    max_pdfs_per_client: int = 50  # assignment: "up to 50 PDFs per client workspace"
    max_documents_per_client: int = 200  # PDFs + images
    max_pdf_pages: int = 100
    max_image_pixels: int = 40_000_000

    # Job queue
    job_max_attempts: int = 3  # total attempts per job, then FAILED (no infinite retry)
    job_lease_seconds: int = 300  # a crashed worker's job is reclaimable after this
    job_retry_base_seconds: float = 15.0  # backoff = base * 2^(attempt-1)
    per_firm_max_running: int = 1  # fairness: one busy firm cannot take every worker slot
    enable_fault_injection: bool = False  # demo/test only: simulated stage failures

    # Extraction (Phase 3). Thresholds are on Tesseract's 0-100 word confidence.
    ocr_dpi: int = 300  # PDF pages are rendered at this resolution before OCR
    ocr_target_long_side_px: int = 3300  # small scans are upscaled towards ~300 dpi A4
    ocr_max_upscale: float = 2.5
    ocr_clear_confidence: float = 80.0  # >= this: clear
    ocr_illegible_confidence: float = 40.0  # < this: illegible (between: uncertain)
    ocr_page_min_mean_confidence: float = 90.0  # below this an OCR page is "low" quality
    ocr_page_max_flagged_fraction: float = 0.25  # or when this share of its lines is flagged
    text_layer_min_chars: int = 20  # fewer selectable chars than this -> OCR the page
    mixed_min_image_fraction: float = 0.05  # image regions this large without text get OCR
    vision_max_regions_per_page: int = 8  # cap on external vision calls per page
    page_image_max_px: int = 2000  # longest side of /pages/{n}/image

    # Worker
    worker_concurrency: int = 2
    worker_poll_seconds: float = 1.0
    worker_heartbeat_seconds: float = 5.0
    worker_stale_after_seconds: float = 30.0


    @property
    def session_cookie_secure(self) -> bool:
        """Production always uses Secure cookies (HTTPS); development may opt in."""
        return self.cookie_secure or self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
