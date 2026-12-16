from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Connection, Engine, create_engine

from app.config import get_settings


@lru_cache
def get_engine() -> Engine:
    # pool_pre_ping: hosted Postgres (e.g. Neon) closes idle connections.
    return create_engine(get_settings().database_url, pool_pre_ping=True, pool_size=5, max_overflow=5)


def get_db() -> Iterator[Connection]:
    """FastAPI dependency: one connection per request.

    Writes must call conn.commit() explicitly before returning, so a response is
    never sent for work that was not committed. Anything uncommitted is rolled
    back when the connection closes.
    """
    with get_engine().connect() as conn:
        yield conn
