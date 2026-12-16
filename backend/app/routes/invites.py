"""Invites: the only way to join an existing firm.

An owner/admin creates an invite for an email + role (+ client for client users).
The response contains a one-time token, shown once; only its hash is stored. The
invitee accepts it either while signing up or, if they already have an account,
via POST /api/invites/accept. The invite email must match the accepting account.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy import Connection, Row, text

from app.authz import CurrentUser, FirmContext, get_current_user, require_firm_admin
from app.config import get_settings
from app.db import get_db
from app.security import new_token, token_hash
from app.tenancy import assign_user_to_client
from app.validation import normalize_email

router = APIRouter(tags=["invites"])

INVITABLE_ROLES = {"admin", "accountant", "client_user"}


class InviteIn(BaseModel):
    email: str
    role: str
    client_id: UUID | None = None

    _email = field_validator("email")(normalize_email)

    @field_validator("role")
    @classmethod
    def _role(cls, v: str) -> str:
        if v not in INVITABLE_ROLES:
            raise ValueError(f"role must be one of {sorted(INVITABLE_ROLES)}")
        return v


class AcceptIn(BaseModel):
    token: str


def load_valid_invite(db: Connection, token: str) -> Row:
    invite = db.execute(
        text(
            "SELECT id, firm_id, email, role, client_id FROM invites "
            "WHERE token_hash = :h AND accepted_at IS NULL AND expires_at > now() FOR UPDATE"
        ),
        {"h": token_hash(token)},
    ).first()
    if invite is None:
        raise HTTPException(status_code=404, detail="Invalid or expired invite")
    return invite


def accept_invite_for_user(db: Connection, invite: Row, user_id: UUID) -> None:
    """Caller commits. Existing members keep their current role."""
    claimed = db.execute(
        text("UPDATE invites SET accepted_at = now(), accepted_by = :u WHERE id = :i AND accepted_at IS NULL"),
        {"u": user_id, "i": invite.id},
    ).rowcount
    if claimed != 1:
        raise HTTPException(status_code=404, detail="Invalid or expired invite")
    db.execute(
        text(
            "INSERT INTO firm_memberships (firm_id, user_id, role) VALUES (:f, :u, :r) "
            "ON CONFLICT (firm_id, user_id) DO NOTHING"
        ),
        {"f": invite.firm_id, "u": user_id, "r": invite.role},
    )
    if invite.client_id is not None:
        assign_user_to_client(db, invite.firm_id, invite.client_id, user_id)


@router.post("/api/firms/{firm_id}/invites", status_code=201)
def create_invite(
    body: InviteIn, ctx: FirmContext = Depends(require_firm_admin), db: Connection = Depends(get_db)
) -> dict:
    if body.role == "client_user" and body.client_id is None:
        raise HTTPException(status_code=422, detail="client_user invites must name a client")
    if body.client_id is not None:
        in_firm = db.execute(
            text("SELECT 1 FROM clients WHERE id = :c AND firm_id = :f"), {"c": body.client_id, "f": ctx.firm_id}
        ).first()
        if in_firm is None:
            raise HTTPException(status_code=400, detail="Unknown client for this firm")
    already = db.execute(
        text(
            "SELECT 1 FROM firm_memberships m JOIN users u ON u.id = m.user_id "
            "WHERE m.firm_id = :f AND u.email = :e"
        ),
        {"f": ctx.firm_id, "e": body.email},
    ).first()
    if already:
        raise HTTPException(status_code=409, detail="That person is already a member of this firm")

    token = new_token()
    expires = datetime.now(UTC) + timedelta(days=get_settings().invite_ttl_days)
    invite_id = db.execute(
        text(
            "INSERT INTO invites (firm_id, email, role, client_id, token_hash, created_by, expires_at) "
            "VALUES (:f, :e, :r, :c, :h, :u, :x) RETURNING id"
        ),
        {
            "f": ctx.firm_id, "e": body.email, "r": body.role, "c": body.client_id,
            "h": token_hash(token), "u": ctx.user_id, "x": expires,
        },
    ).scalar_one()
    db.commit()
    return {
        "invite_id": str(invite_id),
        "email": body.email,
        "role": body.role,
        "client_id": str(body.client_id) if body.client_id else None,
        "token": token,  # shown once; share the link with the invitee
        "accept_path": f"/invite/{token}",
        "expires_at": expires.isoformat(),
    }


@router.post("/api/invites/accept")
def accept_invite(
    body: AcceptIn, user: CurrentUser = Depends(get_current_user), db: Connection = Depends(get_db)
) -> dict:
    invite = load_valid_invite(db, body.token)
    if invite.email != user.email:
        raise HTTPException(status_code=400, detail="Invite was issued to a different email address")
    accept_invite_for_user(db, invite, user.id)
    db.commit()
    return {"firm_id": str(invite.firm_id), "role": invite.role}
