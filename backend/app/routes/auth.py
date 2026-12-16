"""Signup, login, logout, current user.

Signup either creates a NEW practice (caller becomes its owner) or, with an invite
token, joins the firm that issued the invite. There is no other way to gain a
firm membership, so signing up can never grant access to someone else's firm.
"""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.authz import CurrentUser, get_current_user
from app.config import get_settings
from app.db import get_db
from app.routes.invites import accept_invite_for_user, load_valid_invite
from app.security import hash_password, new_token, token_hash, verify_password
from app.validation import normalize_email

router = APIRouter(prefix="/api/auth", tags=["auth"])

class SignupIn(BaseModel):
    email: str
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(min_length=1, max_length=100)
    firm_name: str | None = Field(default=None, max_length=200)
    invite_token: str | None = None

    _email = field_validator("email")(normalize_email)

    @model_validator(mode="after")
    def firm_or_invite(self):
        if bool(self.invite_token) == bool(self.firm_name and self.firm_name.strip()):
            raise ValueError("provide exactly one of firm_name (new practice) or invite_token (join a firm)")
        return self


class LoginIn(BaseModel):
    email: str
    password: str

    _email = field_validator("email")(normalize_email)


def start_session(db: Connection, response: Response, user_id) -> None:
    settings = get_settings()
    token = new_token()
    expires = datetime.now(UTC) + timedelta(hours=settings.session_ttl_hours)
    db.execute(
        text("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (:h, :u, :e)"),
        {"h": token_hash(token), "u": user_id, "e": expires},
    )
    response.set_cookie(
        settings.session_cookie_name,
        token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        path="/",
    )


def me_payload(db: Connection, user_id) -> dict:
    user = db.execute(text("SELECT id, email, display_name FROM users WHERE id = :u"), {"u": user_id}).one()
    firms = db.execute(
        text(
            "SELECT f.id, f.name, m.role FROM firm_memberships m JOIN firms f ON f.id = m.firm_id "
            "WHERE m.user_id = :u ORDER BY f.name"
        ),
        {"u": user_id},
    ).all()
    return {
        "user": {"id": str(user.id), "email": user.email, "display_name": user.display_name},
        "firms": [{"id": str(f.id), "name": f.name, "role": f.role} for f in firms],
    }


@router.post("/signup", status_code=201)
def signup(body: SignupIn, response: Response, db: Connection = Depends(get_db)) -> dict:
    invite = None
    if body.invite_token:
        invite = load_valid_invite(db, body.invite_token)
        if invite.email != body.email:
            raise HTTPException(status_code=400, detail="Invite was issued to a different email address")
    try:
        user_id = db.execute(
            text(
                "INSERT INTO users (email, password_hash, display_name) VALUES (:e, :p, :n) RETURNING id"
            ),
            {"e": body.email, "p": hash_password(body.password), "n": body.display_name.strip()},
        ).scalar_one()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="An account with this email already exists")

    if invite is not None:
        accept_invite_for_user(db, invite, user_id)
    else:
        firm_id = db.execute(
            text("INSERT INTO firms (name) VALUES (:n) RETURNING id"), {"n": body.firm_name.strip()}
        ).scalar_one()
        db.execute(
            text("INSERT INTO firm_memberships (firm_id, user_id, role) VALUES (:f, :u, 'owner')"),
            {"f": firm_id, "u": user_id},
        )
    start_session(db, response, user_id)
    payload = me_payload(db, user_id)
    db.commit()
    return payload


@router.post("/login")
def login(body: LoginIn, response: Response, db: Connection = Depends(get_db)) -> dict:
    row = db.execute(text("SELECT id, password_hash FROM users WHERE email = :e"), {"e": body.email}).first()
    if not verify_password(row.password_hash if row else None, body.password):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    start_session(db, response, row.id)
    payload = me_payload(db, row.id)
    db.commit()
    return payload


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    user: CurrentUser = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> None:
    """Revoke the presented session server-side (the token stops working even if copied)."""
    name = get_settings().session_cookie_name
    db.execute(
        text("DELETE FROM sessions WHERE token_hash = :h AND user_id = :u"),
        {"h": token_hash(request.cookies[name]), "u": user.id},
    )
    db.commit()
    response.delete_cookie(name, path="/", secure=get_settings().session_cookie_secure, httponly=True, samesite="lax")


@router.get("/me")
def me(user: CurrentUser = Depends(get_current_user), db: Connection = Depends(get_db)) -> dict:
    return me_payload(db, user.id)
