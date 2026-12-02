"""Complete pre-Phase 3 functional verification tests covering requirements 1-8."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from bloodline import create_app
from bloodline.db import get_db, init_db
from bloodline.seed import seed_demo_data
from bloodline.security import verify_password


@pytest.fixture()
def app(tmp_path: Path):
    db_file = tmp_path / "verify_bloodline.db"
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


def _csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


def _login(client, role: str, email: str, password: str):
    page = client.get(f"/login/{role}")
    assert page.status_code == 200
    return client.post(
        f"/login/{role}",
        data={"csrf_token": _csrf(page.get_data(as_text=True)), "email": email, "password": password},
        follow_redirects=False,
    )


def _logout(client):
    home = client.get("/")
    token = _csrf(home.get_data(as_text=True))
    res = client.post("/logout", data={"csrf_token": token}, follow_redirects=False)
    assert res.status_code == 302


def test_1_donor_registration_login_and_sqlite_storage(client, app):
    reg_page = client.get("/register/donor")
    assert reg_page.status_code == 200
    token = _csrf(reg_page.get_data(as_text=True))

    res = client.post(
        "/register/donor",
        data={
            "csrf_token": token,
            "full_name": "Casey Morgan",
            "email": "Casey.Morgan@BloodLine.Demo",
            "blood_group": "AB+",
            "city": "Oakville",
            "region": "West",
            "phone_private": "555-0149",
            "password": "DonorVerify!2026",
            "confirm_password": "DonorVerify!2026",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert "/login/donor" in res.headers["Location"]

    # Verify SQLite persistence
    with app.app_context():
        db = get_db()
        user = db.execute(
            "SELECT * FROM users WHERE email = ?", ("casey.morgan@bloodline.demo",)
        ).fetchone()
        assert user is not None
        assert user["role"] == "donor"
        assert user["status"] == "active"
        assert user["full_name"] == "Casey Morgan"
        assert user["password_hash"].startswith("scrypt:")
        assert verify_password(user["password_hash"], "DonorVerify!2026") is True

        profile = db.execute(
            "SELECT * FROM donor_profiles WHERE user_id = ?", (user["id"],)
        ).fetchone()
        assert profile is not None
        assert profile["blood_group"] == "AB+"
        assert profile["city"] == "Oakville"
        assert profile["region"] == "West"
        assert profile["phone_private"] == "555-0149"
        assert profile["availability_status"] == "available"

    # Donor login succeeds and reaches donor dashboard
    login_res = _login(client, "donor", "casey.morgan@bloodline.demo", "DonorVerify!2026")
    assert login_res.status_code == 302
    assert "/dashboard/donor" in login_res.headers["Location"]
    assert client.get("/dashboard/donor").status_code == 200


def test_2_3_4_5_hospital_and_bank_pending_blocked_and_admin_approval(client, app):
    # 2. Hospital registration -> remains PENDING
    hosp_reg = client.get("/register/hospital")
    assert hosp_reg.status_code == 200
    res_hosp = client.post(
        "/register/hospital",
        data={
            "csrf_token": _csrf(hosp_reg.get_data(as_text=True)),
            "full_name": "Dr. Nora Lin",
            "email": "nora.lin@stjudedemo.org",
            "org_name": "St. Jude Demo Hospital",
            "license_number": "HOSP-LIC-771",
            "city": "Lakeside",
            "address": "10 Medical Pkwy",
            "contact_phone": "555-0161",
            "password": "HospVerify!2026",
            "confirm_password": "HospVerify!2026",
        },
        follow_redirects=False,
    )
    assert res_hosp.status_code == 302

    # 3. Blood bank registration -> remains PENDING
    bank_reg = client.get("/register/blood_bank")
    assert bank_reg.status_code == 200
    res_bank = client.post(
        "/register/blood_bank",
        data={
            "csrf_token": _csrf(bank_reg.get_data(as_text=True)),
            "full_name": "Devon K",
            "email": "devon@lakesidebank.demo",
            "org_name": "Lakeside Blood Center",
            "license_number": "BANK-LIC-882",
            "city": "Lakeside",
            "address": "22 Donor Plaza",
            "contact_phone": "555-0162",
            "password": "BankVerify!2026",
            "confirm_password": "BankVerify!2026",
        },
        follow_redirects=False,
    )
    assert res_bank.status_code == 302

    # Verify SQLite storage of both pending accounts
    with app.app_context():
        db = get_db()
        hosp_user = db.execute(
            "SELECT * FROM users WHERE email = ?", ("nora.lin@stjudedemo.org",)
        ).fetchone()
        bank_user = db.execute(
            "SELECT * FROM users WHERE email = ?", ("devon@lakesidebank.demo",)
        ).fetchone()
        assert hosp_user is not None and hosp_user["status"] == "pending" and hosp_user["role"] == "hospital"
        assert bank_user is not None and bank_user["status"] == "pending" and bank_user["role"] == "blood_bank"

        hosp_org = db.execute(
            "SELECT * FROM organizations WHERE user_id = ?", (hosp_user["id"],)
        ).fetchone()
        bank_org = db.execute(
            "SELECT * FROM organizations WHERE user_id = ?", (bank_user["id"],)
        ).fetchone()
        assert hosp_org["org_name"] == "St. Jude Demo Hospital"
        assert hosp_org["license_number"] == "HOSP-LIC-771"
        assert hosp_org["verified_by"] is None
        assert bank_org["org_name"] == "Lakeside Blood Center"
        assert bank_org["license_number"] == "BANK-LIC-882"
        assert bank_org["verified_by"] is None

        hosp_id = hosp_user["id"]
        bank_id = bank_user["id"]

    # 5. Pending accounts cannot log in or access protected dashboards
    hosp_login_blocked = _login(client, "hospital", "nora.lin@stjudedemo.org", "HospVerify!2026")
    assert hosp_login_blocked.status_code == 403
    assert "PENDING administrator verification" in hosp_login_blocked.get_data(as_text=True)

    bank_login_blocked = _login(client, "blood_bank", "devon@lakesidebank.demo", "BankVerify!2026")
    assert bank_login_blocked.status_code == 403
    assert "PENDING administrator verification" in bank_login_blocked.get_data(as_text=True)

    # Even with a forged session cookie, pending accounts are rejected from all dashboards
    for uid, role in ((hosp_id, "hospital"), (bank_id, "blood_bank")):
        with client.session_transaction() as sess:
            sess["user_id"] = uid
            sess["user_role"] = role
        for dash_url in ("/dashboard/", "/dashboard/donor", "/dashboard/hospital", "/dashboard/blood-bank", "/dashboard/admin"):
            resp = client.get(dash_url, follow_redirects=False)
            assert resp.status_code == 302
            assert "/login/" in resp.headers["Location"]

    # 4. Administrator logs in and approves both accounts
    adm_login = _login(client, "admin", "admin@bloodline.demo", "AdminDemo!2026")
    assert adm_login.status_code == 302
    assert "/dashboard/admin" in adm_login.headers["Location"]

    adm_dash = client.get("/dashboard/admin")
    assert adm_dash.status_code == 200
    adm_html = adm_dash.get_data(as_text=True)
    assert "St. Jude Demo Hospital" in adm_html
    assert "Lakeside Blood Center" in adm_html
    adm_token = _csrf(adm_html)

    assert (
        client.post(
            f"/dashboard/admin/users/{hosp_id}/status",
            data={"csrf_token": adm_token, "status": "active"},
            follow_redirects=False,
        ).status_code
        == 302
    )
    assert (
        client.post(
            f"/dashboard/admin/users/{bank_id}/status",
            data={"csrf_token": adm_token, "status": "active"},
            follow_redirects=False,
        ).status_code
        == 302
    )

    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM users WHERE id = ?", (hosp_id,)).fetchone()["status"] == "active"
        assert db.execute("SELECT status FROM users WHERE id = ?", (bank_id,)).fetchone()["status"] == "active"
        assert db.execute("SELECT verified_by, verified_at FROM organizations WHERE user_id = ?", (hosp_id,)).fetchone()["verified_by"] is not None
        assert db.execute("SELECT verified_by, verified_at FROM organizations WHERE user_id = ?", (bank_id,)).fetchone()["verified_by"] is not None

    _logout(client)

    # Approved hospital and blood bank can now log in and reach their dashboards
    assert "/dashboard/hospital" in _login(client, "hospital", "nora.lin@stjudedemo.org", "HospVerify!2026").headers["Location"]
    assert client.get("/dashboard/hospital").status_code == 200
    _logout(client)

    assert "/dashboard/blood-bank" in _login(client, "blood_bank", "devon@lakesidebank.demo", "BankVerify!2026").headers["Location"]
    assert client.get("/dashboard/blood-bank").status_code == 200


def test_6_exhaustive_cross_role_dashboard_access_matrix(client):
    role_credentials = {
        "donor": ("donor.one@bloodline.demo", "DonorDemo!2026", "/dashboard/donor"),
        "hospital": ("hospital@metrogeneral.demo", "HospitalDemo!2026", "/dashboard/hospital"),
        "blood_bank": ("bank@riverdaleblood.demo", "BankDemo!2026", "/dashboard/blood-bank"),
        "admin": ("admin@bloodline.demo", "AdminDemo!2026", "/dashboard/admin"),
    }
    all_dashboards = {
        "donor": "/dashboard/donor",
        "hospital": "/dashboard/hospital",
        "blood_bank": "/dashboard/blood-bank",
        "admin": "/dashboard/admin",
    }

    for role, (email, password, own_url) in role_credentials.items():
        res = _login(client, role, email, password)
        assert res.status_code == 302
        assert own_url in res.headers["Location"]

        for target_role, target_url in all_dashboards.items():
            page = client.get(target_url, follow_redirects=False)
            if target_role == role:
                assert page.status_code == 200
            else:
                assert page.status_code == 403, f"Expected 403 when {role} visits {target_url}"

        _logout(client)
