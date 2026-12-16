"""Client-workspace routes. Every route depends on get_client_context / require_client_admin.

Later phases (documents, search, chat, exports, citations) add their routes under
the same /api/clients/{client_id} prefix and the same dependency.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, Response
from sqlalchemy import Connection, text

from app.authz import ClientContext, get_client_context, require_client_admin
from app.db import get_db
from app.tenancy import assign_user_to_client

router = APIRouter(prefix="/api/clients/{client_id}", tags=["clients"])


@router.get("")
def get_client(ctx: ClientContext = Depends(get_client_context), db: Connection = Depends(get_db)) -> dict:
    row = db.execute(
        text(
            "SELECT c.name, f.name AS firm_name FROM clients c JOIN firms f ON f.id = c.firm_id "
            "WHERE c.id = :c AND c.firm_id = :f"
        ),
        {"c": ctx.client_id, "f": ctx.firm_id},
    ).one()
    return {
        "id": str(ctx.client_id),
        "name": row.name,
        "firm": {"id": str(ctx.firm_id), "name": row.firm_name},
        "my_role": ctx.role,
        "access": ctx.access,
    }


@router.get("/assignments")
def list_assignments(ctx: ClientContext = Depends(require_client_admin), db: Connection = Depends(get_db)) -> dict:
    rows = db.execute(
        text(
            "SELECT u.id, u.email, u.display_name, m.role FROM client_assignments a "
            "JOIN users u ON u.id = a.user_id "
            "JOIN firm_memberships m ON m.firm_id = a.firm_id AND m.user_id = a.user_id "
            "WHERE a.client_id = :c AND a.firm_id = :f ORDER BY u.email"
        ),
        {"c": ctx.client_id, "f": ctx.firm_id},
    ).all()
    return {
        "assignments": [
            {"user_id": str(r.id), "email": r.email, "display_name": r.display_name, "role": r.role} for r in rows
        ]
    }


@router.put("/assignments/{user_id}", status_code=204)
def assign(user_id: UUID, ctx: ClientContext = Depends(require_client_admin), db: Connection = Depends(get_db)):
    assign_user_to_client(db, ctx.firm_id, ctx.client_id, user_id)
    db.commit()
    return Response(status_code=204)


@router.delete("/assignments/{user_id}", status_code=204)
def unassign(user_id: UUID, ctx: ClientContext = Depends(require_client_admin), db: Connection = Depends(get_db)):
    db.execute(
        text("DELETE FROM client_assignments WHERE client_id = :c AND firm_id = :f AND user_id = :u"),
        {"c": ctx.client_id, "f": ctx.firm_id, "u": user_id},
    )
    db.commit()
    return Response(status_code=204)
