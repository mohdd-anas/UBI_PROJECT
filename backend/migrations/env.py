from alembic import context

from app.db import get_engine

# Migrations are plain SQL-oriented scripts; no ORM metadata autogenerate in Phase 0.
target_metadata = None


def run_migrations_online() -> None:
    with get_engine().connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
