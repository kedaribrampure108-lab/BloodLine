"""Phase 2 tests: landing page, role auth workflows, RBAC, and all four dashboards."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from bloodline import create_app
from bloodline.db import get_db, init_db
from bloodline.seed import seed_demo_data


@pytest.fixture()
def app(tmp_path: Path):
    db_file = tmp_path / "phase2_bloodline.db"
    application = create_app(
        "testing",
        test_config={"DATABASE": str(db_file)},
    )
    with application.app_context():
        init_db()
        seed_demo_data()
    yield application


@pytest.fixture()
def client(app):
    return app.test_client()


def _extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match is not None, "CSRF token input not found in form"
    return match.group(1)


def _login_as(client, role: str, email: str, password: str):
    page = client.get(f"/login/{role}")
    assert page.status_code == 200
    token = _extract_csrf(page.get_data(as_text=True))
    return client.post(
        f"/login/{role}",
        data={"csrf_token": token, "email": email, "password": password},
        follow_redirects=False,
    )


def test_landing_page_and_no_donor_pii_leaked(client):
    res = client.get("/")
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert "BloodLine" in html
    assert "Role-Specific Portals" in html
    assert "does <strong>not</strong> make automated medical eligibility decisions" in html
    # Seeded private donor PII must never appear on public landing page
    assert "Jordan Rivera" not in html
    assert "donor.one@bloodline.demo" not in html
    assert "555-0171" not in html


def test_auth_pages_render_and_invalid_roles_return_404(client):
    for role in ("donor", "hospital", "blood_bank", "admin"):
        assert client.get(f"/login/{role}").status_code == 200
        assert client.get(f"/register/{role}").status_code == 200

    assert client.get("/login/unknown").status_code == 404
    assert client.get("/register/unknown").status_code == 404
    assert client.get("/login").status_code == 302
    assert client.get("/register").status_code == 302


def test_donor_registration_validation_and_login_and_dashboard(client):
    reg_page = client.get("/register/donor")
    token = _extract_csrf(reg_page.get_data(as_text=True))

    # Mismatched password & weak password validation
    bad = client.post(
        "/register/donor",
        data={
            "csrf_token": token,
            "full_name": "Sam Volunteer",
            "email": "sam.volunteer@bloodline.demo",
            "blood_group": "O+",
            "city": "Riverdale",
            "password": "weak",
            "confirm_password": "different",
        },
    )
    assert bad.status_code == 200
    bad_html = bad.get_data(as_text=True)
    assert "Password must be at least 8 characters long." in bad_html
    assert "Password and confirmation do not match." in bad_html

    # Valid donor registration becomes active immediately
    ok = client.post(
        "/register/donor",
        data={
            "csrf_token": token,
            "full_name": "Sam Volunteer",
            "email": "sam.volunteer@bloodline.demo",
            "blood_group": "O+",
            "city": "Riverdale",
            "region": "North",
            "phone_private": "555-0195",
            "password": "DonorPass!2026",
            "confirm_password": "DonorPass!2026",
        },
        follow_redirects=False,
    )
    assert ok.status_code == 302
    assert "/login/donor" in ok.headers["Location"]

    # Cross-role login rejected (donor credentials on admin portal)
    wrong_portal = _login_as(client, "admin", "sam.volunteer@bloodline.demo", "DonorPass!2026")
    assert wrong_portal.status_code == 401

    # Valid donor login succeeds and reaches donor dashboard
    login_res = _login_as(client, "donor", "sam.volunteer@bloodline.demo", "DonorPass!2026")
    assert login_res.status_code == 302
    assert "/dashboard/donor" in login_res.headers["Location"]

    dash = client.get("/dashboard/donor")
    assert dash.status_code == 200
    dash_html = dash.get_data(as_text=True)
    assert "Donor Dashboard" in dash_html
    assert "Sam Volunteer" in dash_html

    # Toggle availability
    dash_token = _extract_csrf(dash_html)
    toggle = client.post(
        "/dashboard/donor/availability",
        data={"csrf_token": dash_token, "availability_status": "unavailable"},
        follow_redirects=True,
    )
    assert toggle.status_code == 200
    assert "unavailable" in toggle.get_data(as_text=True).lower()


def test_pending_organization_blocked_until_admin_approval(client, app):
    # Register a new blood bank -> starts PENDING
    reg_page = client.get("/register/blood_bank")
    token = _extract_csrf(reg_page.get_data(as_text=True))
    res = client.post(
        "/register/blood_bank",
        data={
            "csrf_token": token,
            "full_name": "Pat Director",
            "email": "newbank@oakblood.demo",
            "org_name": "Oakwood Blood Bank",
            "license_number": "DEMO-BANK-999",
            "city": "Oakwood",
            "contact_phone": "555-0199",
            "password": "BankPass!2026",
            "confirm_password": "BankPass!2026",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302

    # Pending blood bank cannot log in yet
    blocked = _login_as(client, "blood_bank", "newbank@oakblood.demo", "BankPass!2026")
    assert blocked.status_code == 403
    assert "PENDING administrator verification" in blocked.get_data(as_text=True)

    # Admin logs in and approves Oakwood Blood Bank
    admin_login = _login_as(client, "admin", "admin@bloodline.demo", "AdminDemo!2026")
    assert admin_login.status_code == 302
    admin_dash = client.get("/dashboard/admin")
    assert admin_dash.status_code == 200
    admin_html = admin_dash.get_data(as_text=True)
    assert "Oakwood Blood Bank" in admin_html

    with app.app_context():
        new_bank_id = get_db().execute(
            "SELECT id FROM users WHERE email = ?", ("newbank@oakblood.demo",)
        ).fetchone()["id"]

    admin_token = _extract_csrf(admin_html)
    approve = client.post(
        f"/dashboard/admin/users/{new_bank_id}/status",
        data={"csrf_token": admin_token, "status": "active"},
        follow_redirects=True,
    )
    assert approve.status_code == 200

    # Log out admin, then Oakwood Blood Bank can sign in
    logout_token = _extract_csrf(approve.get_data(as_text=True))
    client.post("/logout", data={"csrf_token": logout_token})

    bank_login = _login_as(client, "blood_bank", "newbank@oakblood.demo", "BankPass!2026")
    assert bank_login.status_code == 302
    assert "/dashboard/blood-bank" in bank_login.headers["Location"]


def test_admin_registration_requires_valid_invite_code(client, app):
    reg_page = client.get("/register/admin")
    token = _extract_csrf(reg_page.get_data(as_text=True))

    # Wrong invite code must fail
    bad = client.post(
        "/register/admin",
        data={
            "csrf_token": token,
            "full_name": "Rogue User",
            "email": "rogue@bloodline.demo",
            "invite_code": "WRONG-INVITE",
            "password": "AdminPass!2026",
            "confirm_password": "AdminPass!2026",
        },
    )
    assert bad.status_code == 200
    assert "Invalid or missing administrator invitation code" in bad.get_data(as_text=True)

    with app.app_context():
        assert (
            get_db().execute("SELECT id FROM users WHERE email = ?", ("rogue@bloodline.demo",)).fetchone()
            is None
        )

    # Valid invite code succeeds
    ok = client.post(
        "/register/admin",
        data={
            "csrf_token": token,
            "full_name": "Second Admin",
            "email": "admin2@bloodline.demo",
            "invite_code": "TEST-ADMIN-INVITE-CODE",
            "password": "AdminPass!2026",
            "confirm_password": "AdminPass!2026",
        },
        follow_redirects=False,
    )
    assert ok.status_code == 302
    assert "/login/admin" in ok.headers["Location"]


def test_rbac_blocks_cross_role_dashboard_access(client):
    _login_as(client, "hospital", "hospital@metrogeneral.demo", "HospitalDemo!2026")
    assert client.get("/dashboard/hospital").status_code == 200
    assert client.get("/dashboard/donor").status_code == 403
    assert client.get("/dashboard/blood-bank").status_code == 403
    assert client.get("/dashboard/admin").status_code == 403


def test_hospital_inventory_lookup_requests_and_donor_privacy(client):
    _login_as(client, "hospital", "hospital@metrogeneral.demo", "HospitalDemo!2026")
    dash = client.get("/dashboard/hospital?blood_group=O-&city=Riverdale&suggest_blood_group=O-&suggest_city=Riverdale")
    assert dash.status_code == 200
    html = dash.get_data(as_text=True)

    # Sees Riverdale Regional Blood Center inventory
    assert "Riverdale Regional Blood Center" in html
    assert "Red Blood Cells" in html

    # Sees anonymized preliminary donor suggestion, NOT private PII
    assert "DNR-" in html
    assert "Suggestion Only" in html
    assert "Jordan Rivera" not in html
    assert "donor.one@bloodline.demo" not in html
    assert "555-0171" not in html

    # Create prioritized critical request
    token = _extract_csrf(html)
    create_res = client.post(
        "/dashboard/hospital/requests",
        data={
            "csrf_token": token,
            "blood_group": "O-",
            "blood_component": "Red Blood Cells",
            "units_requested": "3",
            "urgency": "emergency",
            "city": "Riverdale",
            "notes": "Trauma unit coordination",
        },
        follow_redirects=True,
    )
    assert create_res.status_code == 200
    assert "Blood coordination request submitted." in create_res.get_data(as_text=True)


def test_blood_bank_inventory_validation_and_request_response(client):
    _login_as(client, "blood_bank", "bank@riverdaleblood.demo", "BankDemo!2026")
    dash = client.get("/dashboard/blood-bank")
    assert dash.status_code == 200
    html = dash.get_data(as_text=True)
    token = _extract_csrf(html)

    # Expiry earlier than collection date rejected
    bad_inv = client.post(
        "/dashboard/blood-bank/inventory/add",
        data={
            "csrf_token": token,
            "blood_group": "A-",
            "blood_component": "Platelets",
            "quantity": "5",
            "collection_date": "2026-12-10",
            "expiry_date": "2026-12-01",
            "stock_status": "available",
        },
        follow_redirects=True,
    )
    assert "Expiry date cannot be earlier than collection date." in bad_inv.get_data(as_text=True)

    # Valid batch added
    good_inv = client.post(
        "/dashboard/blood-bank/inventory/add",
        data={
            "csrf_token": token,
            "blood_group": "A-",
            "blood_component": "Platelets",
            "quantity": "6",
            "collection_date": "2026-12-01",
            "expiry_date": "2026-12-06",
            "stock_status": "available",
        },
        follow_redirects=True,
    )
    assert "Inventory batch recorded." in good_inv.get_data(as_text=True)

    # Respond to request #1
    resp = client.post(
        "/dashboard/blood-bank/requests/1/respond",
        data={"csrf_token": token, "status": "fulfilled"},
        follow_redirects=True,
    )
    assert "Updated Request #1 response status to fulfilled." in resp.get_data(as_text=True)


def test_login_throttling_enforced(client):
    for _ in range(5):
        res = _login_as(client, "donor", "donor.one@bloodline.demo", "WrongPassword1")
        assert res.status_code == 401

    locked = _login_as(client, "donor", "donor.one@bloodline.demo", "DonorDemo!2026")
    assert locked.status_code == 429
    assert "Too many failed login attempts" in locked.get_data(as_text=True)
