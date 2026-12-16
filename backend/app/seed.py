"""Seed demo tenancy: two independent firms, users, clients and assignments.

Only tenancy is seeded. Documents are always uploaded through the real pipeline.

    DEMO_PASSWORD='...' python -m app.seed

The password is read from the environment (never stored in the repository) and is
shared privately with reviewers. Safe to re-run: existing rows are left alone.
"""

import os
import sys

from sqlalchemy import Connection, text

from app.db import get_engine
from app.security import hash_password
from app.tenancy import assign_user_to_client

FIRMS = {
    "Ledgerline Associates": {
        "clients": ["Juniper Transit", "Meridian Venue Works", "Cedar Fulfilment"],
        "users": [
            # email, display name, role, assigned clients
            ("owner@ledgerline.demo", "Lena Owner", "owner", []),
            ("asha@ledgerline.demo", "Asha Accountant", "accountant", ["Juniper Transit", "Cedar Fulfilment"]),
            ("ravi@ledgerline.demo", "Ravi Accountant", "accountant", ["Meridian Venue Works"]),
            ("accounts@juniper.demo", "Juniper Client User", "client_user", ["Juniper Transit"]),
        ],
    },
    "Northstar Tax & Advisory": {
        "clients": ["OCR and Recovery Lab"],
        "users": [
            ("owner@northstar.demo", "Nadia Owner", "owner", []),
            ("omar@northstar.demo", "Omar Accountant", "accountant", ["OCR and Recovery Lab"]),
        ],
    },
}


def _get_or_create(db: Connection, select_sql: str, insert_sql: str, params: dict):
    existing = db.execute(text(select_sql), params).scalar()
    return existing if existing is not None else db.execute(text(insert_sql), params).scalar_one()


def seed(db: Connection, password: str) -> list[tuple[str, str, str, str]]:
    pw_hash = hash_password(password)
    summary = []
    for firm_name, spec in FIRMS.items():
        firm_id = _get_or_create(
            db,
            "SELECT id FROM firms WHERE name = :n",
            "INSERT INTO firms (name) VALUES (:n) RETURNING id",
            {"n": firm_name},
        )
        client_ids = {
            name: _get_or_create(
                db,
                "SELECT id FROM clients WHERE firm_id = :f AND lower(name) = lower(:n)",
                "INSERT INTO clients (firm_id, name) VALUES (:f, :n) RETURNING id",
                {"f": firm_id, "n": name},
            )
            for name in spec["clients"]
        }
        for email, display, role, assigned in spec["users"]:
            user_id = _get_or_create(
                db,
                "SELECT id FROM users WHERE email = :e",
                "INSERT INTO users (email, password_hash, display_name) VALUES (:e, :p, :d) RETURNING id",
                {"e": email, "p": pw_hash, "d": display},
            )
            db.execute(
                text(
                    "INSERT INTO firm_memberships (firm_id, user_id, role) VALUES (:f, :u, :r) "
                    "ON CONFLICT (firm_id, user_id) DO NOTHING"
                ),
                {"f": firm_id, "u": user_id, "r": role},
            )
            for client_name in assigned:
                assign_user_to_client(db, firm_id, client_ids[client_name], user_id)
            access = "(all clients)" if role == "owner" else ", ".join(assigned)
            summary.append((firm_name, email, role, access))
    return summary


def main() -> None:
    password = os.environ.get("DEMO_PASSWORD", "")
    if len(password) < 8:
        sys.exit("Set DEMO_PASSWORD (at least 8 characters) to seed demo accounts.")
    with get_engine().begin() as db:
        rows = seed(db, password)
    for firm, email, role, clients in rows:
        print(f"{firm:28} {email:28} {role:12} {clients}")


if __name__ == "__main__":
    main()
