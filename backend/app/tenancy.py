"""Tenancy business rules shared by routes (invites, assignments, seed)."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Connection, text

from app.authz import ADMIN_ROLES


def assign_user_to_client(db: Connection, firm_id: UUID, client_id: UUID, user_id: UUID) -> None:
    """Assign a firm member to a client of the SAME firm. Caller commits.

    Rules:
      * the user must be a member of firm_id (the composite FK enforces this too)
      * owners/admins already see every client, so they are not assigned
      * a client_user belongs to exactly one client workspace
    """
    role = db.execute(
        text("SELECT role FROM firm_memberships WHERE firm_id = :f AND user_id = :u"),
        {"f": firm_id, "u": user_id},
    ).scalar()
    if role is None:
        raise HTTPException(status_code=400, detail="User is not a member of this firm")
    if role in ADMIN_ROLES:
        raise HTTPException(status_code=400, detail="Owners and admins already have access to every client")
    if role == "client_user":
        other = db.execute(
            text("SELECT 1 FROM client_assignments WHERE user_id = :u AND firm_id = :f AND client_id <> :c"),
            {"u": user_id, "f": firm_id, "c": client_id},
        ).first()
        if other:
            raise HTTPException(status_code=409, detail="A client user can belong to only one client workspace")
    db.execute(
        text(
            "INSERT INTO client_assignments (firm_id, client_id, user_id) VALUES (:f, :c, :u) "
            "ON CONFLICT (client_id, user_id) DO NOTHING"
        ),
        {"f": firm_id, "c": client_id, "u": user_id},
    )
