"""Phase 3 tests: core workflows across Hospital, Blood Bank, Donor, Notifications, and Admin."""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from bloodline import create_app
from bloodline.db import get_db, init_db
from bloodline.seed import seed_demo_data


@pytest.fixture()
def app(tmp_path: Path):
    db_file = tmp_path / "phase3_bloodline.db"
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
    res = client.post(
        f"/login/{role}",
        data={"csrf_token": _csrf(page.get_data(as_text=True)), "email": email, "password": password},
        follow_redirects=False,
    )
    assert res.status_code == 302


def _logout(client):
    home = client.get("/")
    client.post("/logout", data={"csrf_token": _csrf(home.get_data(as_text=True))})


def test_expired_and_depleted_stock_prevented_from_appearing_available(client, app):
    today = date.today()
    past_collection = (today - timedelta(days=40)).isoformat()
    past_expiry = (today - timedelta(days=2)).isoformat()
    future_expiry = (today + timedelta(days=20)).isoformat()

    # Insert a past-expiry batch marked 'available' directly to test auto-expiry sync
    with app.app_context():
        db = get_db()
        bank_id = db.execute(
            "SELECT id FROM users WHERE email = ?", ("bank@riverdaleblood.demo",)
        ).fetchone()["id"]
        stale_id = db.execute(
            """
            INSERT INTO blood_inventory
            (bank_user_id, blood_group, blood_component, quantity, collection_date, expiry_date, stock_status)
            VALUES (?, 'AB+', 'Cryoprecipitate', 9, ?, ?, 'available')
            """,
            (bank_id, past_collection, past_expiry),
        ).lastrowid
        db.commit()

    # Blood bank cannot add past-expiry batch as available
    _login(client, "blood_bank", "bank@riverdaleblood.demo", "BankDemo!2026")
    bank_page = client.get("/dashboard/blood-bank")
    token = _csrf(bank_page.get_data(as_text=True))

    rejected_add = client.post(
        "/dashboard/blood-bank/inventory/add",
        data={
            "csrf_token": token,
            "blood_group": "B-",
            "blood_component": "Platelets",
            "quantity": "5",
            "collection_date": past_collection,
            "expiry_date": past_expiry,
            "stock_status": "available",
        },
        follow_redirects=True,
    )
    assert "Expired stock (expiry date in the past) cannot be marked as available" in rejected_add.get_data(as_text=True)

    # Attempting to flip synced expired batch back to 'available' is rejected
    rejected_upd = client.post(
        f"/dashboard/blood-bank/inventory/{stale_id}/update",
        data={"csrf_token": token, "quantity": "9", "stock_status": "available"},
        follow_redirects=True,
    )
    assert "Expired batch cannot be marked as available" in rejected_upd.get_data(as_text=True)

    # Adding a 0-quantity batch auto-marks it 'depleted'
    zero_add = client.post(
        "/dashboard/blood-bank/inventory/add",
        data={
            "csrf_token": token,
            "blood_group": "B-",
            "blood_component": "Fresh Frozen Plasma",
            "quantity": "0",
            "collection_date": today.isoformat(),
            "expiry_date": future_expiry,
            "stock_status": "available",
        },
        follow_redirects=True,
    )
    assert "Inventory batch recorded." in zero_add.get_data(as_text=True)
    _logout(client)

    # Hospital inventory lookup must NOT display expired AB+ Cryoprecipitate or depleted B- FFP
    _login(client, "hospital", "hospital@metrogeneral.demo", "HospitalDemo!2026")
    hosp_html = client.get("/dashboard/hospital").get_data(as_text=True)
    # Extract the Participating Blood Bank Inventory Lookup section specifically (not dropdown options)
    inv_section = hosp_html.split('id="inventory-lookup"')[1].split('id="donor-suggestions"')[0]
    inv_table = inv_section.split("<tbody>")[1].split("</tbody>")[0]
    assert "Cryoprecipitate" not in inv_table
    assert "<td><strong>AB+</strong></td>" not in inv_table
    assert "<td><strong>B-</strong></td>" not in inv_table


def test_end_to_end_request_response_and_notifications_lifecycle(client, app):
    # 1. Hospital submits an urgent A+ request in Riverdale
    _login(client, "hospital", "hospital@metrogeneral.demo", "HospitalDemo!2026")
    hosp_dash = client.get("/dashboard/hospital")
    hosp_token = _csrf(hosp_dash.get_data(as_text=True))

    res_create = client.post(
        "/dashboard/hospital/requests",
        data={
            "csrf_token": hosp_token,
            "blood_group": "A+",
            "blood_component": "Whole Blood",
            "units_requested": "4",
            "urgency": "urgent",
            "city": "Riverdale",
            "notes": "Surgical standby",
        },
        follow_redirects=True,
    )
    assert "Blood coordination request submitted." in res_create.get_data(as_text=True)

    with app.app_context():
        db = get_db()
        req_row = db.execute(
            "SELECT id FROM blood_requests WHERE notes = 'Surgical standby'"
        ).fetchone()
        assert req_row is not None
        req_id = req_row["id"]

        # Both blood bank and matching A+ Riverdale donor (donor.two) received notification
        bank_notif = db.execute(
            """
            SELECT n.title FROM notifications n
            JOIN users u ON u.id = n.recipient_user_id
            WHERE u.email = 'bank@riverdaleblood.demo' AND n.related_request_id = ?
            """,
            (req_id,),
        ).fetchone()
        assert bank_notif is not None

        donor2_notif = db.execute(
            """
            SELECT n.title FROM notifications n
            JOIN users u ON u.id = n.recipient_user_id
            WHERE u.email = 'donor.two@bloodline.demo' AND n.related_request_id = ?
            """,
            (req_id,),
        ).fetchone()
        assert donor2_notif is not None
        assert "Riverdale" in donor2_notif["title"]
    _logout(client)

    # 2. Blood Bank responds 'in_progress' then 'fulfilled' with units and note
    _login(client, "blood_bank", "bank@riverdaleblood.demo", "BankDemo!2026")
    bank_html = client.get("/dashboard/blood-bank").get_data(as_text=True)
    bank_token = _csrf(bank_html)

    r1 = client.post(
        f"/dashboard/blood-bank/requests/{req_id}/respond",
        data={
            "csrf_token": bank_token,
            "status": "in_progress",
            "units_committed": "4",
            "notes": "Preparing crossmatch units",
        },
        follow_redirects=True,
    )
    assert f"Updated Request #{req_id} response status to in progress." in r1.get_data(as_text=True)

    r2 = client.post(
        f"/dashboard/blood-bank/requests/{req_id}/respond",
        data={
            "csrf_token": bank_token,
            "status": "fulfilled",
            "units_committed": "4",
            "notes": "Dispatched via courier",
        },
        follow_redirects=True,
    )
    assert f"Updated Request #{req_id} response status to fulfilled." in r2.get_data(as_text=True)
    _logout(client)

    # 3. Hospital sees response history and notifications
    _login(client, "hospital", "hospital@metrogeneral.demo", "HospitalDemo!2026")
    hosp_html2 = client.get("/dashboard/hospital").get_data(as_text=True)
    assert "Preparing crossmatch units" in hosp_html2
    assert "Dispatched via courier" in hosp_html2
    assert "Blood Bank Response on Request" in hosp_html2

    # Mark all notifications read
    mark_all = client.post(
        "/dashboard/notifications/read-all",
        data={"csrf_token": _csrf(hosp_html2)},
        follow_redirects=True,
    )
    assert "In-App Notifications (0 unread)" in mark_all.get_data(as_text=True)
    _logout(client)

    # 4. Donor sees fulfilled status notification and authorized donation centres (never pending clinics/banks)
    _login(client, "donor", "donor.two@bloodline.demo", "DonorDemo!2026")
    donor_html = client.get("/dashboard/donor").get_data(as_text=True)
    assert "Authorized Donation Centres" in donor_html
    assert "Riverdale Regional Blood Center" in donor_html
    assert "Crestview Blood Bank" in donor_html
    assert "Harbor Care Clinic" not in donor_html  # pending hospital must not appear
    assert f"Request #{req_id} Fulfilled" in donor_html


def test_admin_monitors_requests_inventory_and_stats(client):
    _login(client, "admin", "admin@bloodline.demo", "AdminDemo!2026")
    admin_html = client.get("/dashboard/admin").get_data(as_text=True)
    assert "Blood Requests Monitor" in admin_html
    assert "Blood Bank Inventory Monitor" in admin_html
    assert "Available (Non-Expired) Stock Units" in admin_html
    assert "Metro General Hospital" in admin_html
    assert "Riverdale Regional Blood Center" in admin_html
    assert "Recent Security &amp; Coordination Audit Log" in admin_html


def test_phase3_cross_role_and_ownership_permissions(client, app):
    # Donor cannot post hospital requests, blood bank inventory, or admin status updates
    _login(client, "donor", "donor.one@bloodline.demo", "DonorDemo!2026")
    donor_html = client.get("/dashboard/donor").get_data(as_text=True)
    token = _csrf(donor_html)

    assert (
        client.post(
            "/dashboard/hospital/requests",
            data={
                "csrf_token": token,
                "blood_group": "O-",
                "blood_component": "Whole Blood",
                "units_requested": "1",
                "urgency": "routine",
                "city": "Riverdale",
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/dashboard/blood-bank/inventory/add",
            data={"csrf_token": token, "blood_group": "O-", "blood_component": "Whole Blood", "quantity": "1"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/dashboard/admin/users/2/status",
            data={"csrf_token": token, "status": "suspended"},
        ).status_code
        == 403
    )
    _logout(client)

    # Blood Bank 2 cannot update Blood Bank 1's inventory batch (404)
    with app.app_context():
        bank1_item_id = get_db().execute(
            """
            SELECT bi.id FROM blood_inventory bi
            JOIN users u ON u.id = bi.bank_user_id
            WHERE u.email = 'bank@riverdaleblood.demo'
            LIMIT 1
            """
        ).fetchone()["id"]

    _login(client, "blood_bank", "bank@crestviewblood.demo", "BankDemo!2026")
    b2_token = _csrf(client.get("/dashboard/blood-bank").get_data(as_text=True))
    res_other_inv = client.post(
        f"/dashboard/blood-bank/inventory/{bank1_item_id}/update",
        data={"csrf_token": b2_token, "quantity": "1", "stock_status": "available"},
    )
    assert res_other_inv.status_code == 404


def test_request_cancellation_notifies_assigned_bank_and_decline_keeps_open(client, app):
    # Bank 1 takes request #1 in_progress; Bank 2 declines; request remains in_progress
    _login(client, "blood_bank", "bank@riverdaleblood.demo", "BankDemo!2026")
    t1 = _csrf(client.get("/dashboard/blood-bank").get_data(as_text=True))
    client.post(
        "/dashboard/blood-bank/requests/1/respond",
        data={"csrf_token": t1, "status": "in_progress", "units_committed": "4", "notes": "Crossmatching"},
    )
    _logout(client)

    _login(client, "blood_bank", "bank@crestviewblood.demo", "BankDemo!2026")
    t2 = _csrf(client.get("/dashboard/blood-bank").get_data(as_text=True))
    dec = client.post(
        "/dashboard/blood-bank/requests/1/respond",
        data={"csrf_token": t2, "status": "declined", "units_committed": "0", "notes": "Out of region"},
        follow_redirects=True,
    )
    assert "Updated Request #1 response status to declined." in dec.get_data(as_text=True)
    _logout(client)

    # Hospital cancels request #1 -> notifies assigned Bank 1
    _login(client, "hospital", "hospital@metrogeneral.demo", "HospitalDemo!2026")
    th = _csrf(client.get("/dashboard/hospital").get_data(as_text=True))
    cancel_res = client.post(
        "/dashboard/hospital/requests/1/cancel",
        data={"csrf_token": th},
        follow_redirects=True,
    )
    assert "Request cancelled." in cancel_res.get_data(as_text=True)
    _logout(client)

    with app.app_context():
        db = get_db()
        req = db.execute("SELECT status FROM blood_requests WHERE id = 1").fetchone()
        assert req["status"] == "cancelled"
        notif = db.execute(
            """
            SELECT n.title FROM notifications n
            JOIN users u ON u.id = n.recipient_user_id
            WHERE u.email = 'bank@riverdaleblood.demo' AND n.title = 'Request #1 Cancelled'
            """
        ).fetchone()
        assert notif is not None

    # Bank 1 cannot fulfill an already-cancelled request
    _login(client, "blood_bank", "bank@riverdaleblood.demo", "BankDemo!2026")
    t1_after = _csrf(client.get("/dashboard/blood-bank").get_data(as_text=True))
    blocked_resp = client.post(
        "/dashboard/blood-bank/requests/1/respond",
        data={"csrf_token": t1_after, "status": "fulfilled"},
        follow_redirects=True,
    )
    assert "already cancelled and cannot be modified" in blocked_resp.get_data(as_text=True)


def test_cross_user_notification_and_admin_self_suspension_guards(client, app):
    with app.app_context():
        db = get_db()
        admin_row = db.execute("SELECT id FROM users WHERE email = 'admin@bloodline.demo'").fetchone()
        admin_id = admin_row["id"]
        admin_notif_id = db.execute(
            "SELECT id FROM notifications WHERE recipient_user_id = ? LIMIT 1",
            (admin_id,),
        ).fetchone()["id"]
        hosp_id = db.execute("SELECT id FROM users WHERE email = 'hospital@metrogeneral.demo'").fetchone()["id"]

    # Donor cannot mark admin's notification as read (404)
    _login(client, "donor", "donor.one@bloodline.demo", "DonorDemo!2026")
    td = _csrf(client.get("/dashboard/donor").get_data(as_text=True))
    assert (
        client.post(f"/dashboard/notifications/{admin_notif_id}/read", data={"csrf_token": td}).status_code
        == 404
    )
    _logout(client)

    # Admin cannot suspend own account, but can suspend hospital
    _login(client, "admin", "admin@bloodline.demo", "AdminDemo!2026")
    ta = _csrf(client.get("/dashboard/admin").get_data(as_text=True))
    self_susp = client.post(
        f"/dashboard/admin/users/{admin_id}/status",
        data={"csrf_token": ta, "status": "suspended"},
        follow_redirects=True,
    )
    assert "cannot suspend or deactivate your own administrator account" in self_susp.get_data(as_text=True)

    susp_hosp = client.post(
        f"/dashboard/admin/users/{hosp_id}/status",
        data={"csrf_token": ta, "status": "suspended"},
        follow_redirects=True,
    )
    assert f"Updated account #{hosp_id} status" in susp_hosp.get_data(as_text=True)
    _logout(client)

    # Suspended hospital cannot sign in
    page = client.get("/login/hospital")
    resp = client.post(
        "/login/hospital",
        data={
            "csrf_token": _csrf(page.get_data(as_text=True)),
            "email": "hospital@metrogeneral.demo",
            "password": "HospitalDemo!2026",
        },
    )
    assert resp.status_code == 403
    assert "suspended" in resp.get_data(as_text=True).lower()

