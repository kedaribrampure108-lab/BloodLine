"""Role-specific authentication routes for Donors, Hospitals, Blood Banks, and Admins."""

from __future__ import annotations

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from bloodline.db import create_notification, get_db, log_audit_event
from bloodline.security import (
    clear_login_attempts,
    determine_initial_account_status,
    generate_csrf_token,
    hash_password,
    is_login_locked,
    record_failed_login,
    validate_email,
    validate_password_strength,
    verify_admin_invite_code,
    verify_password,
)

auth_bp = Blueprint("auth", __name__)

ROLE_META = {
    "donor": {
        "label": "Donor",
        "login_subtitle": "Sign in to manage your private donor profile and self-reported availability.",
        "register_subtitle": "Create a voluntary donor profile. Your account activates immediately in this prototype.",
        "dashboard_endpoint": "dashboards.donor",
    },
    "hospital": {
        "label": "Hospital",
        "login_subtitle": "Sign in to submit emergency blood requests and check participating bank stock.",
        "register_subtitle": "Apply for a verified hospital portal. Accounts remain PENDING until administrator approval.",
        "dashboard_endpoint": "dashboards.hospital",
    },
    "blood_bank": {
        "label": "Blood Bank",
        "login_subtitle": "Sign in to manage blood component inventory and respond to hospital requests.",
        "register_subtitle": "Apply for a verified blood bank portal. Accounts remain PENDING until administrator approval.",
        "dashboard_endpoint": "dashboards.blood_bank",
    },
    "admin": {
        "label": "Administrator",
        "login_subtitle": "Restricted system administration gateway.",
        "register_subtitle": "Invitation-only administrator setup. Requires a valid system invitation code.",
        "dashboard_endpoint": "dashboards.admin",
    },
}


def _validate_role_or_404(role: str) -> str:
    if role not in ROLE_META:
        abort(404)
    return role


@auth_bp.get("/login")
def login_default():
    return redirect(url_for("auth.login", role="donor"))


@auth_bp.get("/register")
def register_default():
    return redirect(url_for("auth.register", role="donor"))


@auth_bp.route("/login/<role>", methods=["GET", "POST"])
def login(role: str):
    """Role-specific login endpoint enforcing role separation and throttling."""
    role = _validate_role_or_404(role)
    if g.get("current_user") is not None:
        return redirect(url_for("dashboards.home"))

    error = None
    email_val = ""

    if request.method == "POST":
        email_val = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        throttle_key = f"{role}:{email_val or 'anonymous'}"

        locked, remaining = is_login_locked(throttle_key)
        if locked:
            error = f"Too many failed login attempts. Please wait {remaining} seconds before trying again."
            return (
                render_template(
                    "auth/login.html",
                    role=role,
                    role_meta=ROLE_META[role],
                    all_roles=ROLE_META,
                    error=error,
                    email_val=email_val,
                ),
                429,
            )

        if not validate_email(email_val) or not password:
            error = "Please enter a valid email address and password."
        else:
            db = get_db()
            user = db.execute(
                "SELECT * FROM users WHERE email = ? AND role = ?",
                (email_val, role),
            ).fetchone()

            if user is None or not verify_password(user["password_hash"], password):
                _, now_locked = record_failed_login(throttle_key)
                log_audit_event(
                    actor_user_id=user["id"] if user else None,
                    action="LOGIN_FAILED",
                    target_type="auth",
                    target_id=f"{role}:{email_val}",
                    details="Invalid credentials or wrong role portal",
                    ip_address=request.remote_addr or "",
                )
                error = (
                    "Too many failed attempts; account login temporarily locked."
                    if now_locked
                    else f"Invalid {ROLE_META[role]['label']} credentials."
                )
                return (
                    render_template(
                        "auth/login.html",
                        role=role,
                        role_meta=ROLE_META[role],
                        all_roles=ROLE_META,
                        error=error,
                        email_val=email_val,
                    ),
                    401,
                )

            if user["status"] == "pending":
                log_audit_event(
                    actor_user_id=user["id"],
                    action="LOGIN_BLOCKED_PENDING",
                    target_type="user",
                    target_id=user["id"],
                    details="Attempted login before admin verification",
                    ip_address=request.remote_addr or "",
                )
                error = (
                    "Your organization account is currently PENDING administrator verification. "
                    "You will be able to sign in once an administrator approves your registration."
                )
                return (
                    render_template(
                        "auth/login.html",
                        role=role,
                        role_meta=ROLE_META[role],
                        all_roles=ROLE_META,
                        error=error,
                        email_val=email_val,
                    ),
                    403,
                )

            if user["status"] == "suspended":
                log_audit_event(
                    actor_user_id=user["id"],
                    action="LOGIN_BLOCKED_SUSPENDED",
                    target_type="user",
                    target_id=user["id"],
                    details="Suspended account login attempt",
                    ip_address=request.remote_addr or "",
                )
                error = "Your account has been suspended. Please contact a system administrator."
                return (
                    render_template(
                        "auth/login.html",
                        role=role,
                        role_meta=ROLE_META[role],
                        all_roles=ROLE_META,
                        error=error,
                        email_val=email_val,
                    ),
                    403,
                )

            clear_login_attempts(throttle_key)
            session.clear()
            session["user_id"] = user["id"]
            session["user_role"] = user["role"]
            session.permanent = True
            generate_csrf_token()

            log_audit_event(
                actor_user_id=user["id"],
                action="LOGIN_SUCCESS",
                target_type="user",
                target_id=user["id"],
                details=f"Signed in via {role} portal",
                ip_address=request.remote_addr or "",
            )
            flash(f"Welcome back, {user['full_name']}.", "success")
            return redirect(url_for(ROLE_META[role]["dashboard_endpoint"]))

    return render_template(
        "auth/login.html",
        role=role,
        role_meta=ROLE_META[role],
        all_roles=ROLE_META,
        error=error,
        email_val=email_val,
    )


@auth_bp.route("/register/<role>", methods=["GET", "POST"])
def register(role: str):
    """Role-specific registration endpoint with pending & invite-code enforcement."""
    role = _validate_role_or_404(role)
    if g.get("current_user") is not None:
        return redirect(url_for("dashboards.home"))

    errors: list[str] = []
    form_data: dict[str, str] = {}

    if request.method == "POST":
        form_data = {k: v.strip() for k, v in request.form.items()}
        full_name = form_data.get("full_name", "")
        email = form_data.get("email", "").lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if len(full_name) < 2 or len(full_name) > 120:
            errors.append("Full name must be between 2 and 120 characters.")
        if not validate_email(email):
            errors.append("Please enter a valid email address.")
        pw_ok, pw_msg = validate_password_strength(password)
        if not pw_ok:
            errors.append(pw_msg)
        if password != confirm_password:
            errors.append("Password and confirmation do not match.")

        # Role-specific validation
        if role == "donor":
            blood_group = form_data.get("blood_group", "")
            city = form_data.get("city", "")
            if blood_group not in current_app.config["BLOOD_GROUPS"]:
                errors.append("Please select a valid blood group.")
            if len(city) < 2:
                errors.append("Please provide your city or locality.")

        elif role in ("hospital", "blood_bank"):
            org_name = form_data.get("org_name", "")
            license_number = form_data.get("license_number", "")
            city = form_data.get("city", "")
            contact_phone = form_data.get("contact_phone", "")
            if len(org_name) < 2:
                errors.append("Organization name is required.")
            if len(license_number) < 3:
                errors.append("Facility license or registration reference is required.")
            if len(city) < 2:
                errors.append("Facility city is required.")
            if len(contact_phone) < 6:
                errors.append("Facility contact phone is required.")

        elif role == "admin":
            invite_code = form_data.get("invite_code", "")
            if not verify_admin_invite_code(invite_code):
                errors.append(
                    "Invalid or missing administrator invitation code. Public admin registration is disabled."
                )
                log_audit_event(
                    actor_user_id=None,
                    action="ADMIN_REGISTER_BLOCKED",
                    target_type="auth",
                    target_id=email or "unknown",
                    details="Invalid invitation code during admin registration attempt",
                    ip_address=request.remote_addr or "",
                )

        db = get_db()
        if not errors:
            existing = db.execute(
                "SELECT id FROM users WHERE email = ?",
                (email,),
            ).fetchone()
            if existing is not None:
                errors.append("An account with this email address is already registered.")

        if not errors:
            initial_status = determine_initial_account_status(role)
            pw_hash = hash_password(password)

            cur = db.execute(
                """
                INSERT INTO users (email, password_hash, role, full_name, status)
                VALUES (?, ?, ?, ?, ?)
                """,
                (email, pw_hash, role, full_name, initial_status),
            )
            new_user_id = int(cur.lastrowid)

            if role == "donor":
                db.execute(
                    """
                    INSERT INTO donor_profiles (user_id, blood_group, city, region, phone_private, availability_status)
                    VALUES (?, ?, ?, ?, ?, 'available')
                    """,
                    (
                        new_user_id,
                        form_data["blood_group"],
                        form_data["city"],
                        form_data.get("region", ""),
                        form_data.get("phone_private", ""),
                    ),
                )
            elif role in ("hospital", "blood_bank"):
                db.execute(
                    """
                    INSERT INTO organizations
                    (user_id, org_type, org_name, license_number, city, region, address, contact_phone)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_user_id,
                        role,
                        form_data["org_name"],
                        form_data["license_number"],
                        form_data["city"],
                        form_data.get("region", ""),
                        form_data.get("address", ""),
                        form_data["contact_phone"],
                    ),
                )

            db.commit()

            log_audit_event(
                actor_user_id=new_user_id,
                action="USER_REGISTERED",
                target_type="user",
                target_id=new_user_id,
                details=f"Registered role={role} status={initial_status}",
                ip_address=request.remote_addr or "",
            )

            if role in ("hospital", "blood_bank"):
                admins = db.execute(
                    "SELECT id FROM users WHERE role = 'admin' AND status = 'active'"
                ).fetchall()
                for adm in admins:
                    create_notification(
                        recipient_user_id=adm["id"],
                        category="account",
                        title=f"Pending {ROLE_META[role]['label']} Verification",
                        message=(
                            f"{form_data['org_name']} ({form_data['city']}) registered and requires "
                            f"administrator verification."
                        ),
                    )
                flash(
                    f"Registration submitted for {form_data['org_name']}. Your account is PENDING administrator verification.",
                    "warning",
                )
            elif role == "donor":
                flash("Donor account created and activated. You may sign in now.", "success")
            else:
                flash("Administrator account created via invitation code. You may sign in now.", "success")

            return redirect(url_for("auth.login", role=role))

    return render_template(
        "auth/register.html",
        role=role,
        role_meta=ROLE_META[role],
        all_roles=ROLE_META,
        errors=errors,
        form_data=form_data,
        blood_groups=current_app.config["BLOOD_GROUPS"],
    )


@auth_bp.post("/logout")
def logout():
    """Terminate the current authenticated session safely."""
    user = g.get("current_user")
    if user is not None:
        log_audit_event(
            actor_user_id=user["id"],
            action="LOGOUT",
            target_type="user",
            target_id=user["id"],
            details="User signed out",
            ip_address=request.remote_addr or "",
        )
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("public.landing"))
