import os

import pytest

# Tests run against a real Postgres + pgvector (docker compose up -d db).
os.environ.setdefault(
    "DATABASE_URL", "postgresql+psycopg://practicedesk:practicedesk@localhost:5433/practicedesk"
)
os.environ.setdefault("LLM_PROVIDER", "fake")


@pytest.fixture(scope="session", autouse=True)
def migrated_db():
    from alembic import command
    from alembic.config import Config

    backend = os.path.join(os.path.dirname(__file__), "..", "backend")
    cfg = Config(os.path.join(backend, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend, "migrations"))
    command.upgrade(cfg, "head")
