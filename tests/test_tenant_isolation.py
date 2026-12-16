"""Cross-firm isolation and client-level access control (assignment requirement 5).

World (from app.seed):
  Ledgerline Associates: owner, asha (Juniper + Cedar), ravi (Meridian), Juniper client user
  Northstar Tax & Advisory: owner, omar (OCR and Recovery Lab)
"""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db import get_engine

JUNIPER, MERIDIAN, CEDAR, OCR_LAB = "Juniper Transit", "Meridian Venue Works", "Cedar Fulfilment", "OCR and Recovery Lab"
LEDGERLINE, NORTHSTAR = "Ledgerline Associates", "Northstar Tax & Advisory"

# (user, client, expected status) for GET /api/clients/{id}  -- the "client link"
ACCESS_MATRIX = [
    ("owner@ledgerline.demo", JUNIPER, 200),
    ("owner@ledgerline.demo", MERIDIAN, 200),
    ("owner@ledgerline.demo", CEDAR, 200),
    ("owner@ledgerline.demo", OCR_LAB, 403),  # other firm
    ("asha@ledgerline.demo", JUNIPER, 200),  # assigned
    ("asha@ledgerline.demo", CEDAR, 200),  # assigned
    ("asha@ledgerline.demo", MERIDIAN, 403),  # same firm, NOT assigned
    ("asha@ledgerline.demo", OCR_LAB, 403),  # other firm
    ("ravi@ledgerline.demo", MERIDIAN, 200),
    ("ravi@ledgerline.demo", JUNIPER, 403),  # same firm, NOT assigned
    ("accounts@juniper.demo", JUNIPER, 200),  # client user, own workspace
    ("accounts@juniper.demo", MERIDIAN, 403),
    ("owner@northstar.demo", JUNIPER, 403),  # other firm's owner
    ("owner@northstar.demo", MERIDIAN, 403),
    ("owner@northstar.demo", OCR_LAB, 200),
    ("omar@northstar.demo", OCR_LAB, 200),
    ("omar@northstar.demo", JUNIPER, 403),
]


@pytest.mark.parametrize("email,client_name,expected", ACCESS_MATRIX)
def test_client_link_access_matrix(demo_world, login_as, email, client_name, expected):
    r = login_as(email).get(f"/api/clients/{demo_world['clients'][client_name]}")
    assert r.status_code == expected, r.text


def test_denials_are_indistinguishable_from_nonexistent_client(demo_world, login_as):
    asha = login_as("asha@ledgerline.demo")
    unassigned = asha.get(f"/api/clients/{demo_world['clients'][MERIDIAN]}")
    other_firm = asha.get(f"/api/clients/{demo_world['clients'][OCR_LAB]}")
    missing = asha.get(f"/api/clients/{uuid.uuid4()}")
    assert unassigned.status_code == other_firm.status_code == missing.status_code == 403
    assert unassigned.json() == other_firm.json() == missing.json()


def test_unauthenticated_requests_are_rejected(demo_world, new_client):
    anon = new_client()
    assert anon.get(f"/api/clients/{demo_world['clients'][JUNIPER]}").status_code == 401
    assert anon.get(f"/api/firms/{demo_world['firms'][LEDGERLINE]}/clients").status_code == 401


def test_client_list_shows_only_accessible_clients(demo_world, login_as):
    firm = demo_world["firms"][LEDGERLINE]

    def names(email):
        return sorted(c["name"] for c in login_as(email).get(f"/api/firms/{firm}/clients").json()["clients"])

    assert names("owner@ledgerline.demo") == sorted([JUNIPER, MERIDIAN, CEDAR])
    assert names("asha@ledgerline.demo") == sorted([JUNIPER, CEDAR])
    assert names("ravi@ledgerline.demo") == [MERIDIAN]
    assert names("accounts@juniper.demo") == [JUNIPER]


def test_other_firm_cannot_list_or_manage_firm(demo_world, login_as):
    firm_a = demo_world["firms"][LEDGERLINE]
    nadia = login_as("owner@northstar.demo")
    assert nadia.get(f"/api/firms/{firm_a}").status_code == 403
    assert nadia.get(f"/api/firms/{firm_a}/clients").status_code == 403
    assert nadia.get(f"/api/firms/{firm_a}/members").status_code == 403
    assert nadia.post(f"/api/firms/{firm_a}/clients", json={"name": "Intruder"}).status_code == 403
    juniper = demo_world["clients"][JUNIPER]
    assert nadia.get(f"/api/clients/{juniper}/assignments").status_code == 403
    omar = demo_world["users"]["omar@northstar.demo"]
    assert nadia.put(f"/api/clients/{juniper}/assignments/{omar}").status_code == 403


def test_only_owner_or_admin_manages_clients_and_members(demo_world, login_as):
    firm_a = demo_world["firms"][LEDGERLINE]
    asha = login_as("asha@ledgerline.demo")
    assert asha.post(f"/api/firms/{firm_a}/clients", json={"name": "New Co"}).status_code == 403
    assert asha.get(f"/api/firms/{firm_a}/members").status_code == 403
    juniper = demo_world["clients"][JUNIPER]
    assert asha.get(f"/api/clients/{juniper}/assignments").status_code == 403

    owner = login_as("owner@ledgerline.demo")
    created = owner.post(f"/api/firms/{firm_a}/clients", json={"name": "New Co"})
    assert created.status_code == 201
    assert owner.post(f"/api/firms/{firm_a}/clients", json={"name": "new co"}).status_code == 409


def test_assignment_grants_and_revocation_removes_access_immediately(demo_world, login_as):
    juniper = demo_world["clients"][JUNIPER]
    ravi_id = demo_world["users"]["ravi@ledgerline.demo"]
    owner = login_as("owner@ledgerline.demo")
    ravi = login_as("ravi@ledgerline.demo")

    assert ravi.get(f"/api/clients/{juniper}").status_code == 403
    assert owner.put(f"/api/clients/{juniper}/assignments/{ravi_id}").status_code == 204
    assert ravi.get(f"/api/clients/{juniper}").status_code == 200  # same session, no re-login needed
    assert owner.delete(f"/api/clients/{juniper}/assignments/{ravi_id}").status_code == 204
    assert ravi.get(f"/api/clients/{juniper}").status_code == 403


def test_cannot_assign_member_of_another_firm(demo_world, login_as):
    juniper = demo_world["clients"][JUNIPER]
    omar_id = demo_world["users"]["omar@northstar.demo"]
    r = login_as("owner@ledgerline.demo").put(f"/api/clients/{juniper}/assignments/{omar_id}")
    assert r.status_code == 400
    assert login_as("omar@northstar.demo").get(f"/api/clients/{juniper}").status_code == 403


def test_database_rejects_cross_firm_assignment_even_without_the_api(demo_world):
    """Defence in depth: the composite foreign keys make the bad row impossible."""
    with pytest.raises(IntegrityError):
        with get_engine().begin() as conn:
            conn.execute(
                text("INSERT INTO client_assignments (firm_id, client_id, user_id) VALUES (:f, :c, :u)"),
                {
                    "f": demo_world["firms"][NORTHSTAR],
                    "c": demo_world["clients"][JUNIPER],
                    "u": demo_world["users"]["omar@northstar.demo"],
                },
            )


def test_client_user_belongs_to_one_workspace(demo_world, login_as):
    meridian = demo_world["clients"][MERIDIAN]
    client_user = demo_world["users"]["accounts@juniper.demo"]
    r = login_as("owner@ledgerline.demo").put(f"/api/clients/{meridian}/assignments/{client_user}")
    assert r.status_code == 409


def test_firm_id_in_request_body_is_ignored_for_client_creation(demo_world, login_as):
    """The firm comes from the authorized URL context, never from client-supplied fields."""
    firm_a, firm_b = demo_world["firms"][LEDGERLINE], demo_world["firms"][NORTHSTAR]
    owner = login_as("owner@ledgerline.demo")
    r = owner.post(f"/api/firms/{firm_a}/clients", json={"name": "Sneaky", "firm_id": firm_b})
    assert r.status_code == 201
    with get_engine().connect() as conn:
        firm = conn.execute(text("SELECT firm_id FROM clients WHERE name = 'Sneaky'")).scalar_one()
    assert str(firm) == firm_a
