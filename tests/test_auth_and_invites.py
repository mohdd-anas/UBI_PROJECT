"""Signup, login, sessions, CSRF and invites."""

import pytest
from sqlalchemy import text

from app.db import get_engine
from tests.conftest import TEST_PASSWORD


def signup(client, email, firm_name=None, invite_token=None, password=TEST_PASSWORD):
    body = {"email": email, "password": password, "display_name": email.split("@")[0]}
    if firm_name:
        body["firm_name"] = firm_name
    if invite_token:
        body["invite_token"] = invite_token
    return client.post("/api/auth/signup", json=body)


def test_signup_creates_a_new_one_person_practice(clean_db, new_client):
    c = new_client()
    r = signup(c, "Solo@Example.com", firm_name="Solo Practice")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["user"]["email"] == "solo@example.com"
    assert [(f["name"], f["role"]) for f in body["firms"]] == [("Solo Practice", "owner")]
    assert c.get("/api/auth/me").status_code == 200


def test_signup_never_joins_an_existing_firm(demo_world, new_client):
    """Same firm name as an existing firm => a separate new firm, no access to the existing one."""
    c = new_client()
    r = signup(c, "intruder@example.com", firm_name="Ledgerline Associates")
    assert r.status_code == 201
    my_firm = r.json()["firms"][0]["id"]
    assert my_firm != demo_world["firms"]["Ledgerline Associates"]
    assert c.get(f"/api/firms/{demo_world['firms']['Ledgerline Associates']}/clients").status_code == 403
    assert c.get(f"/api/clients/{demo_world['clients']['Juniper Transit']}").status_code == 403


@pytest.mark.parametrize("firm_name,invite_token", [(None, None), ("Firm", "token")])
def test_signup_requires_exactly_one_of_firm_or_invite(clean_db, new_client, firm_name, invite_token):
    assert signup(new_client(), "x@example.com", firm_name, invite_token).status_code == 422


def test_duplicate_email_and_weak_password(clean_db, new_client):
    assert signup(new_client(), "dup@example.com", firm_name="A").status_code == 201
    assert signup(new_client(), "DUP@example.com", firm_name="B").status_code == 409
    assert signup(new_client(), "weak@example.com", firm_name="C", password="short").status_code == 422


def test_login_failure_does_not_reveal_whether_email_exists(demo_world, new_client):
    wrong_pw = new_client().post("/api/auth/login", json={"email": "asha@ledgerline.demo", "password": "nope-nope"})
    no_user = new_client().post("/api/auth/login", json={"email": "ghost@ledgerline.demo", "password": "nope-nope"})
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json() == no_user.json()


def test_session_cookie_is_httponly_and_token_is_not_stored_raw(demo_world, new_client):
    c = new_client()
    r = c.post("/api/auth/login", json={"email": "asha@ledgerline.demo", "password": TEST_PASSWORD})
    set_cookie = r.headers["set-cookie"].lower()
    assert "httponly" in set_cookie and "samesite=lax" in set_cookie
    token = c.cookies.get("pd_session")
    with get_engine().connect() as conn:
        stored = conn.execute(text("SELECT token_hash FROM sessions")).scalars().all()
    assert token not in stored and len(stored) >= 1


def test_logout_revokes_the_session_server_side(demo_world, new_client):
    c = new_client()
    c.post("/api/auth/login", json={"email": "asha@ledgerline.demo", "password": TEST_PASSWORD})
    stolen_token = c.cookies.get("pd_session")
    assert c.post("/api/auth/logout").status_code == 204
    replay = new_client()
    replay.cookies.set("pd_session", stolen_token)
    assert replay.get("/api/auth/me").status_code == 401


def test_expired_session_is_rejected(demo_world, login_as):
    c = login_as("asha@ledgerline.demo")
    with get_engine().begin() as conn:
        conn.execute(text("UPDATE sessions SET expires_at = now() - interval '1 second'"))
    assert c.get("/api/auth/me").status_code == 401


def test_state_changing_requests_require_csrf_header(demo_world, login_as):
    c = login_as("owner@ledgerline.demo")
    firm = demo_world["firms"]["Ledgerline Associates"]
    del c.headers["x-practicedesk-csrf"]
    assert c.post(f"/api/firms/{firm}/clients", json={"name": "No CSRF"}).status_code == 403
    assert c.get(f"/api/firms/{firm}/clients").status_code == 200  # reads unaffected


# ---------------------------------------------------------------- invites


def invite(owner, firm_id, email, role, client_id=None):
    return owner.post(f"/api/firms/{firm_id}/invites", json={"email": email, "role": role, "client_id": client_id})


def test_invited_accountant_signs_up_into_the_inviting_firm(demo_world, login_as, new_client):
    firm = demo_world["firms"]["Ledgerline Associates"]
    juniper = demo_world["clients"]["Juniper Transit"]
    owner = login_as("owner@ledgerline.demo")
    inv = invite(owner, firm, "new.hire@example.com", "accountant", juniper)
    assert inv.status_code == 201
    token = inv.json()["token"]

    c = new_client()
    r = signup(c, "new.hire@example.com", invite_token=token)
    assert r.status_code == 201, r.text
    assert [(f["id"], f["role"]) for f in r.json()["firms"]] == [(firm, "accountant")]  # no extra firm created
    assert c.get(f"/api/clients/{juniper}").status_code == 200
    assert c.get(f"/api/clients/{demo_world['clients']['Meridian Venue Works']}").status_code == 403

    # one-time token
    assert signup(new_client(), "someone.else@example.com", invite_token=token).status_code == 404


def test_invite_email_must_match_and_expired_invites_fail(demo_world, login_as, new_client):
    firm = demo_world["firms"]["Ledgerline Associates"]
    owner = login_as("owner@ledgerline.demo")
    token = invite(owner, firm, "right@example.com", "accountant").json()["token"]
    assert signup(new_client(), "wrong@example.com", invite_token=token).status_code == 400

    token2 = invite(owner, firm, "late@example.com", "accountant").json()["token"]
    with get_engine().begin() as conn:
        conn.execute(text("UPDATE invites SET expires_at = now() - interval '1 second' WHERE email = 'late@example.com'"))
    assert signup(new_client(), "late@example.com", invite_token=token2).status_code == 404


def test_existing_user_accepts_invite_to_second_firm(demo_world, login_as):
    """A person can belong to several firms; each membership is checked independently."""
    firm_b = demo_world["firms"]["Northstar Tax & Advisory"]
    token = invite(login_as("owner@northstar.demo"), firm_b, "asha@ledgerline.demo", "accountant").json()["token"]
    asha = login_as("asha@ledgerline.demo")
    assert asha.get(f"/api/clients/{demo_world['clients']['OCR and Recovery Lab']}").status_code == 403
    assert asha.post("/api/invites/accept", json={"token": token}).status_code == 200
    # Member of firm B now, but still NOT assigned to its client:
    assert asha.get(f"/api/firms/{firm_b}").status_code == 200
    assert asha.get(f"/api/clients/{demo_world['clients']['OCR and Recovery Lab']}").status_code == 403


def test_invite_rules(demo_world, login_as):
    firm = demo_world["firms"]["Ledgerline Associates"]
    owner = login_as("owner@ledgerline.demo")
    assert invite(owner, firm, "cu@example.com", "client_user").status_code == 422  # needs a client
    assert invite(owner, firm, "o2@example.com", "owner").status_code == 422  # owners are not invitable
    assert invite(owner, firm, "asha@ledgerline.demo", "accountant").status_code == 409  # already member
    other_firm_client = demo_world["clients"]["OCR and Recovery Lab"]
    assert invite(owner, firm, "x@example.com", "accountant", other_firm_client).status_code == 400
    assert invite(login_as("asha@ledgerline.demo"), firm, "y@example.com", "accountant").status_code == 403
