"""Security primitives, RBAC decorators, CSRF protection, and privacy helpers."""

from __future__ import annotations

import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from functools import wraps
from typing import Any, Callable

from flask import abort, current_app, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from bloodline.db import get_db, log_audit_event

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def hash_password(password: str) -> str:
    """Hash a plaintext password with salted scrypt."""
    return generate_password_hash(password, method="scrypt")


def verify_password(password_hash: str, password: str) -> bool:
    """Verify a plaintext password against a stored hash."""
    if not password_hash or not password:
        return False
    return check_password_hash(password_hash, password)


def validate_password_strength(password: str) -> tuple[bool, str]:
    """Enforce baseline password complexity rules."""
    if not password or len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if len(password) > 128:
        return False, "Password must not exceed 128 characters."
    if not any(ch.isupper() for ch in password):
        return False, "Password must include at least one uppercase letter."
    if not any(ch.islower() for ch in password):
        return False, "Password must include at least one lowercase letter."
    if not any(ch.isdigit() for ch in password):
        return False, "Password must include at least one number."
    return True, ""


def validate_email(email: str) -> bool:
    """Validate email format and reasonable length."""
    if not email or len(email) > 254:
        return False
    return bool(EMAIL_REGEX.match(email.strip()))


def generate_csrf_token() -> str:
    """Return or create a per-session cryptographic CSRF token."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def validate_csrf_token(submitted_token: str | None) -> bool:
    """Constant-time validation of a submitted CSRF token."""
    session_token = session.get("_csrf_token")
    if not session_token or not submitted_token:
        return False
    return secrets.compare_digest(str(session_token), str(submitted_token))


def enforce_csrf() -> None:
    """Reject state-changing requests missing a valid CSRF token."""
    if not current_app.config.get("CSRF_ENABLED", True):
        return
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        token = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
        if not validate_csrf_token(token):
            abort(403, description="Invalid or missing CSRF token.")


def verify_admin_invite_code(submitted_code: str) -> bool:
    """Verify administrator invitation code using constant-time comparison."""
    expected_code = current_app.config.get("ADMIN_INVITE_CODE", "")
    if not expected_code or not submitted_code:
        return False
    return secrets.compare_digest(expected_code, submitted_code.strip())


def determine_initial_account_status(role: str) -> str:
    """Return initial account status according to BloodLine governance rules.

    - Donors become 'active' immediately in the prototype.
    - Hospitals and Blood Banks start as 'pending' until administrator verification.
    - Admin accounts require invite verification and start 'active' once verified.
    """
    if role == "donor":
        return "active"
    if role in ("hospital", "blood_bank"):
        return "pending"
    if role == "admin":
        return "active"
    raise ValueError(f"Unsupported role: {role}")


def compute_priority_score(urgency: str) -> int:
    """Map request urgency to numeric priority score (1=routine .. 4=critical)."""
    priority_map: dict[str, int] = current_app.config["URGENCY_PRIORITY"]
    if urgency not in priority_map:
        raise ValueError(f"Unsupported urgency level: {urgency}")
    return priority_map[urgency]


def load_current_user() -> None:
    """Load the authenticated, active user into flask.g without password_hash."""
    g.current_user = None
    user_id = session.get("user_id")
    session_role = session.get("user_role")
    if not user_id or not session_role:
        return

    db = get_db()
    row = db.execute(
        """
        SELECT id, email, role, full_name, status, created_at, updated_at
        FROM users
        WHERE id = ?
        """,
        (user_id,),
    ).fetchone()

    if row is None or row["status"] != "active" or row["role"] != session_role:
        session.clear()
        return

    g.current_user = dict(row)


def login_required(view: Callable[..., Any]) -> Callable[..., Any]:
    """Require an active authenticated user session."""

    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if g.get("current_user") is None:
            if "auth.login" in current_app.view_functions:
                return redirect(url_for("auth.login", role="donor"))
            abort(401, description="Authentication required.")
        return view(*args, **kwargs)

    return wrapped


def roles_required(*allowed_roles: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Enforce strict role-based access control on a route."""

    def decorator(view: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(view)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            user = g.get("current_user")
            if user is None:
                if "auth.login" in current_app.view_functions:
                    return redirect(url_for("auth.login", role=allowed_roles[0] if allowed_roles else "donor"))
                abort(401, description="Authentication required.")
            if user["role"] not in allowed_roles or user["status"] != "active":
                log_audit_event(
                    actor_user_id=user["id"],
                    action="ACCESS_DENIED",
                    target_type="route",
                    target_id=request.path,
                    details=f"Role {user['role']} attempted access requiring {allowed_roles}",
                    ip_address=request.remote_addr or "",
                )
                abort(403, description="You do not have permission to access this resource.")
            return view(*args, **kwargs)

        return wrapped

    return decorator


def sanitize_donor_suggestion(donor_row: dict[str, Any] | Any) -> dict[str, Any]:
    """Return a privacy-preserving preliminary donor suggestion record.

    Strips private PII (email, full_name, phone_private, street address) and
    explicitly marks the output as a preliminary coordination suggestion only.
    """
    user_id = int(donor_row["user_id"] if "user_id" in donor_row.keys() else donor_row["id"])
    return {
        "suggestion_ref": f"DNR-{user_id:04d}",
        "blood_group": donor_row["blood_group"],
        "city": donor_row["city"],
        "availability_status": donor_row["availability_status"],
        "notice": (
            "Preliminary coordination suggestion based on self-reported blood group, "
            "city, and availability. Not a medical eligibility or blood compatibility decision."
        ),
    }


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def is_login_locked(identifier: str) -> tuple[bool, int]:
    """Check whether login attempts for identifier are currently throttled."""
    db = get_db()
    row = db.execute(
        "SELECT attempt_count, locked_until FROM login_attempts WHERE identifier = ?",
        (identifier,),
    ).fetchone()
    if row is None or not row["locked_until"]:
        return False, 0

    locked_until = datetime.fromisoformat(row["locked_until"])
    now = _utcnow()
    if locked_until > now:
        remaining = int((locked_until - now).total_seconds()) + 1
        return True, remaining

    db.execute("DELETE FROM login_attempts WHERE identifier = ?", (identifier,))
    db.commit()
    return False, 0


def record_failed_login(identifier: str) -> tuple[int, bool]:
    """Increment failed login attempts and lock out if threshold is reached."""
    db = get_db()
    max_attempts = int(current_app.config.get("LOGIN_MAX_ATTEMPTS", 5))
    lockout_seconds = int(current_app.config.get("LOGIN_LOCKOUT_SECONDS", 300))

    row = db.execute(
        "SELECT attempt_count FROM login_attempts WHERE identifier = ?",
        (identifier,),
    ).fetchone()
    attempts = (int(row["attempt_count"]) + 1) if row else 1
    locked_until_str: str | None = None
    is_now_locked = attempts >= max_attempts
    if is_now_locked:
        locked_until_str = (_utcnow() + timedelta(seconds=lockout_seconds)).isoformat()

    db.execute(
        """
        INSERT INTO login_attempts (identifier, attempt_count, locked_until, last_attempt_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(identifier) DO UPDATE SET
            attempt_count = excluded.attempt_count,
            locked_until = excluded.locked_until,
            last_attempt_at = excluded.last_attempt_at
        """,
        (identifier, attempts, locked_until_str, _utcnow().isoformat()),
    )
    db.commit()
    return attempts, is_now_locked


def clear_login_attempts(identifier: str) -> None:
    """Clear login throttling counter upon successful authentication."""
    db = get_db()
    db.execute("DELETE FROM login_attempts WHERE identifier = ?", (identifier,))
    db.commit()


def bootstrap_admin_from_env() -> bool:
    """Create a single initial administrator from environment variables if none exists.

    Returns True if a new admin was created, False if an admin already existed or
    bootstrap environment variables were not provided. Raises RuntimeError on
    incomplete or invalid credentials.
    """
    db = get_db()
    existing_admin = db.execute(
        "SELECT id FROM users WHERE role = 'admin' LIMIT 1"
    ).fetchone()
    if existing_admin is not None:
        return False

    email = (os.environ.get("BLOODLINE_BOOTSTRAP_ADMIN_EMAIL") or "").strip().lower()
    password = os.environ.get("BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD") or ""
    full_name = (os.environ.get("BLOODLINE_BOOTSTRAP_ADMIN_NAME") or "System Administrator").strip()

    if not email and not password:
        return False
    if not email or not password:
        raise RuntimeError(
            "Both BLOODLINE_BOOTSTRAP_ADMIN_EMAIL and BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD must be set together."
        )
    if not validate_email(email):
        raise RuntimeError("BLOODLINE_BOOTSTRAP_ADMIN_EMAIL is not a valid email address.")
    if len(full_name) < 2 or len(full_name) > 120:
        raise RuntimeError("BLOODLINE_BOOTSTRAP_ADMIN_NAME must be between 2 and 120 characters.")
    pw_ok, pw_msg = validate_password_strength(password)
    if not pw_ok:
        raise RuntimeError(f"BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD is invalid: {pw_msg}")
    if password == "AdminDemo!2026":
        raise RuntimeError("BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD must not use the fictional demo password.")

    existing_email = db.execute(
        "SELECT id FROM users WHERE email = ?",
        (email,),
    ).fetchone()
    if existing_email is not None:
        raise RuntimeError("BLOODLINE_BOOTSTRAP_ADMIN_EMAIL is already registered to a non-admin user.")

    cur = db.execute(
        """
        INSERT INTO users (email, password_hash, role, full_name, status)
        VALUES (?, ?, 'admin', ?, 'active')
        """,
        (email, hash_password(password), full_name),
    )
    admin_id = int(cur.lastrowid)
    db.commit()

    log_audit_event(
        actor_user_id=admin_id,
        action="ADMIN_BOOTSTRAPPED",
        target_type="user",
        target_id=admin_id,
        details=f"Initial admin created via environment bootstrap ({email})",
        ip_address="127.0.0.1",
    )
    return True
