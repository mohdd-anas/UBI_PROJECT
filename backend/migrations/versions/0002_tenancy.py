"""Tenancy: firms, users, memberships, clients, assignments, sessions, invites.

Boundary enforcement in the schema itself:
  * clients has UNIQUE(firm_id, id) so other tables can reference (firm_id, client_id) together.
  * client_assignments references BOTH clients(firm_id, id) AND firm_memberships(firm_id, user_id)
    with the same firm_id column, so a user can never be assigned to another firm's client.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-16
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TYPE firm_role AS ENUM ('owner', 'admin', 'accountant', 'client_user')")
    op.execute(
        """
        CREATE TABLE firms (
            id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            name        TEXT NOT NULL CHECK (length(trim(name)) > 0),
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        );

        CREATE TABLE users (
            id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            email          TEXT NOT NULL CHECK (email = lower(email)),
            password_hash  TEXT NOT NULL,
            display_name   TEXT NOT NULL,
            created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (email)
        );

        CREATE TABLE firm_memberships (
            firm_id     UUID NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
            user_id     UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            role        firm_role NOT NULL,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (firm_id, user_id)
        );
        CREATE INDEX firm_memberships_user_idx ON firm_memberships(user_id);

        CREATE TABLE clients (
            id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            firm_id        UUID NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
            name           TEXT NOT NULL CHECK (length(trim(name)) > 0),
            index_version  BIGINT NOT NULL DEFAULT 0,
            created_by     UUID REFERENCES users(id) ON DELETE SET NULL,
            created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (firm_id, id)
        );
        CREATE UNIQUE INDEX clients_firm_name_uq ON clients(firm_id, lower(name));

        CREATE TABLE client_assignments (
            firm_id     UUID NOT NULL,
            client_id   UUID NOT NULL,
            user_id     UUID NOT NULL,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (client_id, user_id),
            FOREIGN KEY (firm_id, client_id) REFERENCES clients(firm_id, id) ON DELETE CASCADE,
            FOREIGN KEY (firm_id, user_id) REFERENCES firm_memberships(firm_id, user_id) ON DELETE CASCADE
        );
        CREATE INDEX client_assignments_user_idx ON client_assignments(user_id);

        CREATE TABLE sessions (
            token_hash  TEXT PRIMARY KEY,           -- sha256 of the cookie value; raw token never stored
            user_id     UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            expires_at  TIMESTAMPTZ NOT NULL
        );
        CREATE INDEX sessions_user_idx ON sessions(user_id);

        CREATE TABLE invites (
            id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            firm_id      UUID NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
            email        TEXT NOT NULL CHECK (email = lower(email)),
            role         firm_role NOT NULL CHECK (role <> 'owner'),
            client_id    UUID,
            token_hash   TEXT NOT NULL UNIQUE,
            created_by   UUID REFERENCES users(id) ON DELETE SET NULL,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
            expires_at   TIMESTAMPTZ NOT NULL,
            accepted_at  TIMESTAMPTZ,
            accepted_by  UUID REFERENCES users(id) ON DELETE SET NULL,
            FOREIGN KEY (firm_id, client_id) REFERENCES clients(firm_id, id) ON DELETE CASCADE,
            CHECK (role <> 'client_user' OR client_id IS NOT NULL)
        );
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE invites, sessions, client_assignments, clients, firm_memberships, users, firms;
        DROP TYPE firm_role;
        """
    )
