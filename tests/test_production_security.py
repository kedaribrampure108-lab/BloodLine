"""Production security, Render readiness, and one-time admin bootstrap tests."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from bloodline import create_app
from bloodline.db import get_db
from bloodline.security import bootstrap_admin_from_env
from bloodline.seed import seed_demo_data

STRONG_SECRET = "Render-Prod-Secret-Key-9f8e7d6c5b4a3210-XyZ!"
STRONG_INVITE = "Render-Admin-Invite-2026-Secure"


def _csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


def test_production_env_selection_and_invalid_env_fails_closed(monkeypatch, tmp_path: Path):
    db_file = tmp_path / "prod_env.db"
    monkeypatch.setenv("BLOODLINE_ENV", "production")
    monkeypatch.setenv("BLOODLINE_SECRET_KEY", STRONG_SECRET)
    monkeypatch.setenv("BLOODLINE_DB_PATH", str(db_file))
    monkeypatch.delenv("BLOODLINE_ADMIN_INVITE_CODE", raising=False)
    monkeypatch.delenv("BLOODLINE_BOOTSTRAP_ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD", raising=False)

    app = create_app()
    assert app.config["ENV_NAME"] == "production"
    assert app.config["DEBUG"] is False
    assert app.config["TESTING"] is False
    assert app.config["SESSION_COOKIE_SECURE"] is True
    assert app.config["DATABASE"] == str(db_file)

    monkeypatch.setenv("BLOODLINE_ENV", "staging-typo")
    with pytest.raises(ValueError, match="Unsupported BLOODLINE_ENV"):
        create_app()


@pytest.mark.parametrize(
    "bad_secret",
    [
        "",
        "too-short-secret",
        "dev-insecure-change-me-bloodline-2026",
        "test-secret-key-bloodline",
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    ],
)
def test_production_rejects_missing_or_weak_secret_key(monkeypatch, tmp_path: Path, bad_secret: str):
    monkeypatch.setenv("BLOODLINE_ENV", "production")
    monkeypatch.setenv("BLOODLINE_DB_PATH", str(tmp_path / "bad_secret.db"))
    if bad_secret:
        monkeypatch.setenv("BLOODLINE_SECRET_KEY", bad_secret)
    else:
        monkeypatch.delenv("BLOODLINE_SECRET_KEY", raising=False)

    with pytest.raises(RuntimeError, match="BLOODLINE_SECRET_KEY"):
        create_app("production")


@pytest.mark.parametrize(
    "bad_invite",
    [
        "short",
        "BLOODLINE-ADMIN-2026",
        "TEST-ADMIN-INVITE-CODE",
    ],
)
def test_production_rejects_weak_or_default_admin_invite_code(monkeypatch, tmp_path: Path, bad_invite: str):
    monkeypatch.setenv("BLOODLINE_SECRET_KEY", STRONG_SECRET)
    monkeypatch.setenv("BLOODLINE_ADMIN_INVITE_CODE", bad_invite)
    monkeypatch.setenv("BLOODLINE_DB_PATH", str(tmp_path / "bad_invite.db"))

    with pytest.raises(RuntimeError, match="BLOODLINE_ADMIN_INVITE_CODE"):
        create_app("production")


def test_production_blocks_demo_seeding_and_disables_admin_register_without_invite(monkeypatch, tmp_path: Path):
    db_file = tmp_path / "prod_no_seed.db"
    monkeypatch.setenv("BLOODLINE_ENV", "production")
    monkeypatch.setenv("BLOODLINE_SECRET_KEY", STRONG_SECRET)
    monkeypatch.setenv("BLOODLINE_DB_PATH", str(db_file))
    monkeypatch.delenv("BLOODLINE_ADMIN_INVITE_CODE", raising=False)
    monkeypatch.delenv("BLOODLINE_BOOTSTRAP_ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD", raising=False)

    app = create_app("production")
    client = app.test_client()

    # Demo accounts must NOT exist on startup
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
        with pytest.raises(RuntimeError, match="disabled in production"):
            seed_demo_data()

    # CLI seed-db must also fail in production
    runner = app.test_cli_runner()
    cli_res = runner.invoke(args=["seed-db"])
    assert cli_res.exit_code != 0

    # HSTS header present and / + /health work cleanly
    res_health = client.get("/health", base_url="https://bloodline.onrender.com")
    assert res_health.status_code == 200
    assert "Strict-Transport-Security" in res_health.headers
    assert client.get("/", base_url="https://bloodline.onrender.com").status_code == 200

    # Without BLOODLINE_ADMIN_INVITE_CODE, /register/admin cannot register an admin
    reg_page = client.get("/register/admin", base_url="https://bloodline.onrender.com")
    res_reg = client.post(
        "/register/admin",
        base_url="https://bloodline.onrender.com",
        data={
            "csrf_token": _csrf(reg_page.get_data(as_text=True)),
            "full_name": "Unauthorized User",
            "email": "unauth@example.org",
            "invite_code": "",
            "password": "StrongAdmin!2026",
            "confirm_password": "StrongAdmin!2026",
        },
    )
    assert "Invalid or missing administrator invitation code" in res_reg.get_data(as_text=True)


def test_production_invite_code_env_works_when_strong(monkeypatch, tmp_path: Path):
    db_file = tmp_path / "prod_invite.db"
    monkeypatch.setenv("BLOODLINE_ENV", "production")
    monkeypatch.setenv("BLOODLINE_SECRET_KEY", STRONG_SECRET)
    monkeypatch.setenv("BLOODLINE_ADMIN_INVITE_CODE", STRONG_INVITE)
    monkeypatch.setenv("BLOODLINE_DB_PATH", str(db_file))
    monkeypatch.delenv("BLOODLINE_BOOTSTRAP_ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD", raising=False)

    app = create_app("production")
    client = app.test_client()

    reg_page = client.get("/register/admin", base_url="https://bloodline.onrender.com")
    res_reg = client.post(
        "/register/admin",
        base_url="https://bloodline.onrender.com",
        data={
            "csrf_token": _csrf(reg_page.get_data(as_text=True)),
            "full_name": "Invited Prod Admin",
            "email": "invited.admin@hospital-network.org",
            "invite_code": STRONG_INVITE,
            "password": "ProdInvited!2026",
            "confirm_password": "ProdInvited!2026",
        },
        follow_redirects=False,
    )
    assert res_reg.status_code == 302
    assert "/login/admin" in res_reg.headers["Location"]


def test_one_time_admin_bootstrap_and_repeatable_startup_init(monkeypatch, tmp_path: Path):
    db_file = tmp_path / "prod_bootstrap.db"
    monkeypatch.setenv("BLOODLINE_ENV", "production")
    monkeypatch.setenv("BLOODLINE_SECRET_KEY", STRONG_SECRET)
    monkeypatch.setenv("BLOODLINE_DB_PATH", str(db_file))
    monkeypatch.setenv("BLOODLINE_BOOTSTRAP_ADMIN_EMAIL", "ops.admin@bloodline-prod.org")
    monkeypatch.setenv("BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD", "UniqueBootstrap!99")
    monkeypatch.setenv("BLOODLINE_BOOTSTRAP_ADMIN_NAME", "Operations Lead")

    # First startup initializes DB and creates the single bootstrap admin
    app1 = create_app("production")
    with app1.app_context():
        db = get_db()
        admins = db.execute("SELECT email, full_name, status FROM users WHERE role = 'admin'").fetchall()
        assert len(admins) == 1
        assert admins[0]["email"] == "ops.admin@bloodline-prod.org"
        assert admins[0]["full_name"] == "Operations Lead"
        assert admins[0]["status"] == "active"

        audit = db.execute("SELECT action FROM audit_logs WHERE action = 'ADMIN_BOOTSTRAPPED'").fetchone()
        assert audit is not None

    # Second startup (even with different bootstrap env vars) is safe, repeatable, and one-time
    monkeypatch.setenv("BLOODLINE_BOOTSTRAP_ADMIN_EMAIL", "second.admin@bloodline-prod.org")
    monkeypatch.setenv("BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD", "AnotherStrong!88")
    app2 = create_app("production")
    with app2.app_context():
        assert bootstrap_admin_from_env() is False
        admins = get_db().execute("SELECT email FROM users WHERE role = 'admin'").fetchall()
        assert len(admins) == 1
        assert admins[0]["email"] == "ops.admin@bloodline-prod.org"

    # Bootstrapped admin can sign in over HTTPS and reach /dashboard/admin
    client = app2.test_client()
    login_page = client.get("/login/admin", base_url="https://bloodline.onrender.com")
    res_login = client.post(
        "/login/admin",
        base_url="https://bloodline.onrender.com",
        data={
            "csrf_token": _csrf(login_page.get_data(as_text=True)),
            "email": "ops.admin@bloodline-prod.org",
            "password": "UniqueBootstrap!99",
        },
        follow_redirects=False,
    )
    assert res_login.status_code == 302
    assert "/dashboard/admin" in res_login.headers["Location"]
    assert client.get("/dashboard/admin", base_url="https://bloodline.onrender.com").status_code == 200


def test_bootstrap_admin_rejects_incomplete_or_demo_credentials(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("BLOODLINE_ENV", "production")
    monkeypatch.setenv("BLOODLINE_SECRET_KEY", STRONG_SECRET)
    monkeypatch.setenv("BLOODLINE_DB_PATH", str(tmp_path / "prod_bad_boot.db"))

    # Half-configured (email without password)
    monkeypatch.setenv("BLOODLINE_BOOTSTRAP_ADMIN_EMAIL", "ops@example.org")
    monkeypatch.delenv("BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD", raising=False)
    with pytest.raises(RuntimeError, match="must be set together"):
        create_app("production")

    # Rejects demo password in bootstrap
    monkeypatch.setenv("BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD", "AdminDemo!2026")
    with pytest.raises(RuntimeError, match="fictional demo password"):
        create_app("production")

    # Rejects weak password
    monkeypatch.setenv("BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD", "weak")
    with pytest.raises(RuntimeError, match="BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD is invalid"):
        create_app("production")
