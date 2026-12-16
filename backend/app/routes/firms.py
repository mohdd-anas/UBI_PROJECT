"""Firm-scoped routes. Every route depends on get_firm_context / require_firm_admin."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.authz import FirmContext, get_firm_context, require_firm_admin
from app.db import get_db

router = APIRouter(prefix="/api/firms/{firm_id}", tags=["firms"])


class ClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


@router.get("")
def get_firm(ctx: FirmContext = Depends(get_firm_context), db: Connection = Depends(get_db)) -> dict:
    name = db.execute(text("SELECT name FROM firms WHERE id = :f"), {"f": ctx.firm_id}).scalar_one()
    return {"id": str(ctx.firm_id), "name": name, "my_role": ctx.role}


@router.get("/clients")
def list_clients(ctx: FirmContext = Depends(get_firm_context), db: Connection = Depends(get_db)) -> dict:
    """Owners/admins see every client of the firm; everyone else only their assigned clients."""
    if ctx.is_admin:
        rows = db.execute(
            text("SELECT id, name FROM clients WHERE firm_id = :f ORDER BY lower(name)"), {"f": ctx.firm_id}
        ).all()
    else:
        rows = db.execute(
            text(
                "SELECT c.id, c.name FROM clients c JOIN client_assignments a ON a.client_id = c.id "
                "WHERE c.firm_id = :f AND a.firm_id = :f AND a.user_id = :u ORDER BY lower(c.name)"
            ),
            {"f": ctx.firm_id, "u": ctx.user_id},
        ).all()
    return {"clients": [{"id": str(r.id), "name": r.name} for r in rows]}


@router.post("/clients", status_code=201)
def create_client(
    body: ClientIn, ctx: FirmContext = Depends(require_firm_admin), db: Connection = Depends(get_db)
) -> dict:
    try:
        client_id = db.execute(
            text("INSERT INTO clients (firm_id, name, created_by) VALUES (:f, :n, :u) RETURNING id"),
            {"f": ctx.firm_id, "n": body.name.strip(), "u": ctx.user_id},
        ).scalar_one()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A client with this name already exists in the firm")
    db.commit()
    return {"id": str(client_id), "name": body.name.strip()}


@router.get("/members")
def list_members(ctx: FirmContext = Depends(require_firm_admin), db: Connection = Depends(get_db)) -> dict:
    rows = db.execute(
        text(
            """
            SELECT u.id, u.email, u.display_name, m.role,
                   COALESCE(array_agg(a.client_id) FILTER (WHERE a.client_id IS NOT NULL), '{}') AS client_ids
            FROM firm_memberships m
            JOIN users u ON u.id = m.user_id
            LEFT JOIN client_assignments a ON a.firm_id = m.firm_id AND a.user_id = m.user_id
            WHERE m.firm_id = :f
            GROUP BY u.id, u.email, u.display_name, m.role
            ORDER BY m.role, u.email
            """
        ),
        {"f": ctx.firm_id},
    ).all()
    return {
        "members": [
            {
                "user_id": str(r.id), "email": r.email, "display_name": r.display_name, "role": r.role,
                "client_ids": [str(c) for c in r.client_ids],
            }
            for r in rows
        ]
    }
