"""Server-side authentication and authorization.

Every tenant-scoped route depends on exactly one of:
  get_firm_context(firm_id)     -> caller must be a member of that firm
  get_client_context(client_id) -> caller must be a member of the client's firm AND
                                   (owner/admin of that firm OR assigned to the client)

The firm is always derived from the database row, never from request input.
A client/firm that does not exist and one the caller may not access produce the
same 403, so IDs cannot be probed for existence.
"""

from dataclasses import dataclass
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from sqlalchemy import Connection, text

from app.config import get_settings
from app.db import get_db
from app.security import token_hash

ADMIN_ROLES = frozenset({"owner", "admin"})


def forbidden() -> HTTPException:
    return HTTPException(status_code=403, detail="Not found or access denied")


@dataclass(frozen=True)
class CurrentUser:
    id: UUID
    email: str
    display_name: str


@dataclass(frozen=True)
class FirmContext:
    firm_id: UUID
    user_id: UUID
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role in ADMIN_ROLES


@dataclass(frozen=True)
class ClientContext:
    firm_id: UUID
    client_id: UUID
    user_id: UUID
    role: str
    access: str  # "firm_admin" (implicit, all clients) or "assigned"

    @property
    def is_admin(self) -> bool:
        return self.role in ADMIN_ROLES


def get_current_user(request: Request, db: Connection = Depends(get_db)) -> CurrentUser:
    token = request.cookies.get(get_settings().session_cookie_name)
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    row = db.execute(
        text(
            "SELECT u.id, u.email, u.display_name FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = :h AND s.expires_at > now()"
        ),
        {"h": token_hash(token)},
    ).first()
    if row is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return CurrentUser(id=row.id, email=row.email, display_name=row.display_name)


def get_firm_context(
    firm_id: UUID, user: CurrentUser = Depends(get_current_user), db: Connection = Depends(get_db)
) -> FirmContext:
    role = db.execute(
        text("SELECT role FROM firm_memberships WHERE firm_id = :f AND user_id = :u"),
        {"f": firm_id, "u": user.id},
    ).scalar()
    if role is None:
        raise forbidden()
    return FirmContext(firm_id=firm_id, user_id=user.id, role=role)


def get_client_context(
    client_id: UUID, user: CurrentUser = Depends(get_current_user), db: Connection = Depends(get_db)
) -> ClientContext:
    # One query: the client's firm, the caller's role in THAT firm, and whether they are assigned.
    row = db.execute(
        text(
            """
            SELECT c.firm_id, m.role,
                   EXISTS (SELECT 1 FROM client_assignments a
                           WHERE a.client_id = c.id AND a.user_id = m.user_id) AS assigned
            FROM clients c
            JOIN firm_memberships m ON m.firm_id = c.firm_id AND m.user_id = :u
            WHERE c.id = :c
            """
        ),
        {"c": client_id, "u": user.id},
    ).first()
    if row is None:  # no such client, or caller is not in its firm
        raise forbidden()
    if row.role in ADMIN_ROLES:
        access = "firm_admin"
    elif row.assigned:
        access = "assigned"
    else:  # same firm, but not assigned to this client
        raise forbidden()
    return ClientContext(firm_id=row.firm_id, client_id=client_id, user_id=user.id, role=row.role, access=access)


def require_firm_admin(ctx: FirmContext = Depends(get_firm_context)) -> FirmContext:
    if not ctx.is_admin:
        raise forbidden()
    return ctx


def require_client_admin(ctx: ClientContext = Depends(get_client_context)) -> ClientContext:
    if not ctx.is_admin:
        raise forbidden()
    return ctx
