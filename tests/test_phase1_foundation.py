"""Phase 1 tests: foundation, SQLite schema constraints, and security controls."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from flask import g, jsonify, session

from bloodline import create_app
from bloodline.db import create_notification, get_db, init_db, log_audit_event
from bloodline.security import (
    clear_login_attempts,
    compute_priority_score,
    determine_initial_account_status,
    hash_password,
    is_login_locked,
    login_required,
    record_failed_login,
    roles_required,
    sanitize_donor_suggestion,
    validate_email,
    validate_password_strength,
    verify_admin_invite_code,
    verify_password,
)


@pytest.fixture()
def app(tmp_path: Path):
    db_file = tmp_path / "test_bloodline.db"
    application = create_app(
        "testing",
        test_config={
            "DATABASE": str(db_file),
        },
    )

    @application.get("/test/protected-donor")
    @roles_required("donor")
    def protected_donor():
        return jsonify({"user": g.current_user})

    @application.get("/test/protected-hospital")
    @roles_required("hospital")
    def protected_hospital():
        return jsonify({"user": g.current_user})

    @application.get("/test/auth-only")
    @login_required
    def auth_only():
        return jsonify({"user_id": g.current_user["id"]})

    @application.post("/test/csrf-check")
    def csrf_check():
        return jsonify({"ok": True}), 200

    with application.app_context():
        init_db()

    yield application


@pytest.fixture()
def client(app):
    return app.test_client()


def test_health_and_security_headers(client, app):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.get_json() == {"status": "ok", "app": "BloodLine"}
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in res.headers["Content-Security-Policy"]
    assert app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert app.config["SESSION_COOKIE_SAMESITE"] == "Lax"


def test_schema_tables_and_constraints(app):
    expected_tables = {
        "users",
        "donor_profiles",
        "organizations",
        "blood_inventory",
        "blood_requests",
        "notifications",
        "login_attempts",
        "audit_logs",
    }
    with app.app_context():
        db = get_db()
        rows = db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        found_tables = {row["name"] for row in rows}
        assert expected_tables.issubset(found_tables)

        # Foreign keys must be active
        fk_status = db.execute("PRAGMA foreign_keys").fetchone()[0]
        assert fk_status == 1

        # Invalid role rejected by CHECK constraint
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO users (email, password_hash, role, full_name, status) VALUES (?, ?, ?, ?, ?)",
                ("bad@example.com", "hash", "superuser", "Bad Role", "active"),
            )

        # Valid donor insert + invalid blood group rejected
        cur = db.execute(
            "INSERT INTO users (email, password_hash, role, full_name, status) VALUES (?, ?, ?, ?, ?)",
            ("donor1@example.com", hash_password("DonorPass1"), "donor", "Alex Donor", "active"),
        )
        donor_id = cur.lastrowid
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO donor_profiles (user_id, blood_group, city) VALUES (?, ?, ?)",
                (donor_id, "X+", "Metro City"),
            )

        # Valid blood bank + inventory check constraints (component, negative qty, stock_status)
        cur2 = db.execute(
            "INSERT INTO users (email, password_hash, role, full_name, status) VALUES (?, ?, ?, ?, ?)",
            ("bank1@example.com", hash_password("BankPass1"), "blood_bank", "Central Bank", "active"),
        )
        bank_id = cur2.lastrowid
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                """
                INSERT INTO blood_inventory
                (bank_user_id, blood_group, blood_component, quantity, collection_date, expiry_date, stock_status)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (bank_id, "O+", "Red Blood Cells", -5, "2026-11-01", "2026-12-10", "available"),
            )
        db.rollback()


def test_password_hashing_and_validation():
    pw = "StrongPass99"
    h1 = hash_password(pw)
    h2 = hash_password(pw)
    assert h1 != pw
    assert h1 != h2  # unique per-hash salt
    assert verify_password(h1, pw) is True
    assert verify_password(h1, "WrongPass99") is False

    ok, _ = validate_password_strength(pw)
    assert ok is True
    for weak in ("short1A", "alllowercase1", "ALLUPPERCASE1", "NoDigitsHere"):
        ok, msg = validate_password_strength(weak)
        assert ok is False
        assert msg

    assert validate_email("user@bloodline.org") is True
    assert validate_email("not-an-email") is False


def test_role_initial_status_and_admin_invite_gate(app):
    with app.app_context():
        assert determine_initial_account_status("donor") == "active"
        assert determine_initial_account_status("hospital") == "pending"
        assert determine_initial_account_status("blood_bank") == "pending"
        assert determine_initial_account_status("admin") == "active"

        assert verify_admin_invite_code("TEST-ADMIN-INVITE-CODE") is True
        assert verify_admin_invite_code("WRONG-CODE") is False
        assert verify_admin_invite_code("") is False


def test_csrf_protection(client):
    # Missing CSRF token must be rejected
    res = client.post("/test/csrf-check", data={})
    assert res.status_code == 403

    # Valid CSRF token in session succeeds
    with client.session_transaction() as sess:
        sess["_csrf_token"] = "valid-test-csrf-token"

    res_ok = client.post(
        "/test/csrf-check",
        data={"csrf_token": "valid-test-csrf-token"},
    )
    assert res_ok.status_code == 200
    assert res_ok.get_json() == {"ok": True}


def test_rbac_and_active_status_enforcement(client, app):
    # Unauthenticated requests redirect to role login once auth blueprint is active
    res_auth = client.get("/test/auth-only")
    assert res_auth.status_code == 302
    assert "/login/" in res_auth.headers["Location"]
    res_donor_unauth = client.get("/test/protected-donor")
    assert res_donor_unauth.status_code == 302
    assert "/login/donor" in res_donor_unauth.headers["Location"]

    with app.app_context():
        db = get_db()
        cur_donor = db.execute(
            "INSERT INTO users (email, password_hash, role, full_name, status) VALUES (?, ?, ?, ?, ?)",
            ("d@example.com", hash_password("DonorPass1"), "donor", "Dina Donor", "active"),
        )
        donor_id = cur_donor.lastrowid
        cur_pending_hosp = db.execute(
            "INSERT INTO users (email, password_hash, role, full_name, status) VALUES (?, ?, ?, ?, ?)",
            ("h@example.com", hash_password("HospPass1"), "hospital", "Pending Hosp", "pending"),
        )
        pending_hosp_id = cur_pending_hosp.lastrowid
        db.commit()

    # Active donor can access donor route, cannot access hospital route, password_hash never exposed
    with client.session_transaction() as sess:
        sess["user_id"] = donor_id
        sess["user_role"] = "donor"

    res_donor = client.get("/test/protected-donor")
    assert res_donor.status_code == 200
    user_payload = res_donor.get_json()["user"]
    assert user_payload["role"] == "donor"
    assert "password_hash" not in user_payload

    res_cross = client.get("/test/protected-hospital")
    assert res_cross.status_code == 403

    with app.app_context():
        audit = get_db().execute(
            "SELECT action, actor_user_id FROM audit_logs WHERE action = 'ACCESS_DENIED'"
        ).fetchone()
        assert audit is not None
        assert audit["actor_user_id"] == donor_id

    # Pending hospital with forged session must be rejected and session cleared
    with client.session_transaction() as sess:
        sess["user_id"] = pending_hosp_id
        sess["user_role"] = "hospital"

    res_pending = client.get("/test/protected-hospital")
    assert res_pending.status_code == 302
    assert "/login/hospital" in res_pending.headers["Location"]


def test_login_throttling_and_privacy_and_notifications(app):
    with app.app_context():
        ident = "donor:victim@example.com"
        locked, _ = is_login_locked(ident)
        assert locked is False

        for i in range(4):
            attempts, now_locked = record_failed_login(ident)
            assert attempts == i + 1
            assert now_locked is False

        attempts, now_locked = record_failed_login(ident)
        assert attempts == 5
        assert now_locked is True

        locked, remaining = is_login_locked(ident)
        assert locked is True
        assert remaining > 0

        clear_login_attempts(ident)
        locked, _ = is_login_locked(ident)
        assert locked is False

        # Priority score mapping
        assert compute_priority_score("routine") == 1
        assert compute_priority_score("urgent") == 2
        assert compute_priority_score("emergency") == 3
        assert compute_priority_score("critical") == 4

        # Privacy sanitization for donor suggestions
        raw_donor = {
            "user_id": 42,
            "full_name": "Jane Private",
            "email": "jane.private@example.com",
            "phone_private": "555-0199",
            "blood_group": "O-",
            "city": "Riverdale",
            "availability_status": "available",
        }
        suggestion = sanitize_donor_suggestion(raw_donor)
        assert suggestion["suggestion_ref"] == "DNR-0042"
        assert "email" not in suggestion
        assert "full_name" not in suggestion
        assert "phone_private" not in suggestion
        assert "not a medical eligibility" in suggestion["notice"].lower()

        # Audit + notification helpers
        cur = get_db().execute(
            "INSERT INTO users (email, password_hash, role, full_name, status) VALUES (?, ?, ?, ?, ?)",
            ("notify@example.com", hash_password("NotifyPass1"), "donor", "Nora Notify", "active"),
        )
        uid = cur.lastrowid
        get_db().commit()
        nid = create_notification(uid, "emergency", "Urgent O- Needed", "Metro Hospital needs O- units.")
        assert nid > 0
        log_audit_event(uid, "TEST_EVENT", "user", uid, "Created test notification", "127.0.0.1")
