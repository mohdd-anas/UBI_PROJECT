from functools import lru_cache

from sqlalchemy import Engine, create_engine

from app.config import get_settings


@lru_cache
def get_engine() -> Engine:
    # pool_pre_ping: hosted Postgres (e.g. Neon) closes idle connections.
    return create_engine(get_settings().database_url, pool_pre_ping=True, pool_size=5, max_overflow=5)
