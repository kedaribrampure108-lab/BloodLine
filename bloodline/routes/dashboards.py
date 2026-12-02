"""Role-based dashboard routes for Donors, Hospitals, Blood Banks, and Admins."""

from __future__ import annotations

from datetime import date

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    url_for,
)

from bloodline.db import (
    create_notification,
    get_db,
    log_audit_event,
    sync_expired_inventory,
)
from bloodline.security import (
    compute_priority_score,
    login_required,
    roles_required,
    sanitize_donor_suggestion,
)

dashboards_bp = Blueprint("dashboards", __name__, url_prefix="/dashboard")

ROLE_DASHBOARD_MAP = {
    "donor": "dashboards.donor",
    "hospital": "dashboards.hospital",
    "blood_bank": "dashboards.blood_bank",
    "admin": "dashboards.admin",
}


def _get_user_notifications(user_id: int) -> tuple[list[dict], int]:
    db = get_db()
    rows = db.execute(
        """
        SELECT id, category, title, message, is_read, related_request_id, created_at
        FROM notifications
        WHERE recipient_user_id = ?
        ORDER BY is_read ASC, created_at DESC, id DESC
        LIMIT 25
        """,
        (user_id,),
    ).fetchall()
    notifications = [dict(r) for r in rows]
    unread_count = sum(1 for n in notifications if n["is_read"] == 0)
    return notifications, unread_count


@dashboards_bp.get("/")
@login_required
def home():
    """Redirect authenticated user to their role-specific dashboard."""
    role = g.current_user["role"]
    endpoint = ROLE_DASHBOARD_MAP.get(role)
    if not endpoint:
        abort(403)
    return redirect(url_for(endpoint))


@dashboards_bp.post("/notifications/<int:notif_id>/read")
@login_required
def mark_notification_read(notif_id: int):
    """Mark a single notification as read after checking ownership."""
    db = get_db()
    res = db.execute(
        """
        UPDATE notifications
        SET is_read = 1
        WHERE id = ? AND recipient_user_id = ?
        """,
        (notif_id, g.current_user["id"]),
    )
    db.commit()
    if res.rowcount == 0:
        abort(404)
    return redirect(url_for("dashboards.home"))


@dashboards_bp.post("/notifications/read-all")
@login_required
def mark_all_notifications_read():
    """Mark all notifications for the current user as read."""
    db = get_db()
    db.execute(
        "UPDATE notifications SET is_read = 1 WHERE recipient_user_id = ? AND is_read = 0",
        (g.current_user["id"],),
    )
    db.commit()
    flash("All notifications marked as read.", "info")
    return redirect(url_for("dashboards.home"))


# ---------------------------------------------------------------------------
# DONOR DASHBOARD
# ---------------------------------------------------------------------------
@dashboards_bp.get("/donor")
@roles_required("donor")
def donor():
    db = get_db()
    user_id = g.current_user["id"]
    profile = db.execute(
        "SELECT * FROM donor_profiles WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    donor_city = profile["city"] if profile else ""

    open_requests = db.execute(
        """
        SELECT br.id, br.blood_group, br.blood_component, br.units_requested,
               br.urgency, br.priority_score, br.status, br.city, br.created_at,
               o.org_name AS hospital_name
        FROM blood_requests br
        JOIN organizations o ON o.user_id = br.hospital_user_id
        WHERE br.status IN ('open', 'in_progress')
        ORDER BY br.priority_score DESC, br.created_at DESC
        LIMIT 25
        """
    ).fetchall()

    donation_centres = db.execute(
        """
        SELECT o.org_name, o.license_number, o.city, o.region, o.address, o.contact_phone
        FROM organizations o
        JOIN users u ON u.id = o.user_id
        WHERE o.org_type = 'blood_bank' AND u.status = 'active'
        ORDER BY CASE WHEN LOWER(o.city) = LOWER(?) THEN 0 ELSE 1 END, o.city ASC, o.org_name ASC
        """,
        (donor_city,),
    ).fetchall()

    notifications, unread_count = _get_user_notifications(user_id)

    return render_template(
        "dashboards/donor.html",
        active_role="donor",
        profile=dict(profile) if profile else {},
        open_requests=[dict(r) for r in open_requests],
        donation_centres=[dict(c) for c in donation_centres],
        notifications=notifications,
        unread_count=unread_count,
        blood_groups=current_app.config["BLOOD_GROUPS"],
    )


@dashboards_bp.post("/donor/availability")
@roles_required("donor")
def donor_toggle_availability():
    status_val = request.form.get("availability_status", "").strip()
    if status_val not in ("available", "unavailable"):
        flash("Invalid availability status.", "error")
        return redirect(url_for("dashboards.donor"))

    db = get_db()
    db.execute(
        """
        UPDATE donor_profiles
        SET availability_status = ?, last_updated = datetime('now')
        WHERE user_id = ?
        """,
        (status_val, g.current_user["id"]),
    )
    db.commit()
    log_audit_event(
        g.current_user["id"],
        "DONOR_AVAILABILITY_UPDATED",
        "donor_profile",
        g.current_user["id"],
        f"Set availability={status_val}",
        request.remote_addr or "",
    )
    flash(f"Your availability status is now '{status_val.upper()}'.", "success")
    return redirect(url_for("dashboards.donor"))


@dashboards_bp.post("/donor/profile")
@roles_required("donor")
def donor_update_profile():
    blood_group = request.form.get("blood_group", "").strip()
    city = request.form.get("city", "").strip()
    region = request.form.get("region", "").strip()
    phone_private = request.form.get("phone_private", "").strip()

    if blood_group not in current_app.config["BLOOD_GROUPS"]:
        flash("Please select a valid blood group.", "error")
        return redirect(url_for("dashboards.donor"))
    if len(city) < 2:
        flash("City must be at least 2 characters.", "error")
        return redirect(url_for("dashboards.donor"))

    db = get_db()
    db.execute(
        """
        UPDATE donor_profiles
        SET blood_group = ?, city = ?, region = ?, phone_private = ?, last_updated = datetime('now')
        WHERE user_id = ?
        """,
        (blood_group, city, region, phone_private, g.current_user["id"]),
    )
    db.commit()
    log_audit_event(
        g.current_user["id"],
        "DONOR_PROFILE_UPDATED",
        "donor_profile",
        g.current_user["id"],
        f"Updated blood_group={blood_group}, city={city}",
        request.remote_addr or "",
    )
    flash("Private donor profile updated.", "success")
    return redirect(url_for("dashboards.donor"))


# ---------------------------------------------------------------------------
# HOSPITAL DASHBOARD
# ---------------------------------------------------------------------------
@dashboards_bp.get("/hospital")
@roles_required("hospital")
def hospital():
    sync_expired_inventory()
    db = get_db()
    user_id = g.current_user["id"]
    org = db.execute(
        "SELECT * FROM organizations WHERE user_id = ?",
        (user_id,),
    ).fetchone()

    my_requests_rows = db.execute(
        """
        SELECT br.*, o.org_name AS assigned_bank_name
        FROM blood_requests br
        LEFT JOIN organizations o ON o.user_id = br.assigned_bank_id
        WHERE br.hospital_user_id = ?
        ORDER BY br.priority_score DESC, br.created_at DESC
        """,
        (user_id,),
    ).fetchall()

    my_requests = [dict(r) for r in my_requests_rows]
    req_ids = [r["id"] for r in my_requests]
    responses_by_req: dict[int, list[dict]] = {}
    if req_ids:
        placeholders = ",".join("?" for _ in req_ids)
        resp_rows = db.execute(
            f"""
            SELECT rr.*, o.org_name AS bank_name
            FROM request_responses rr
            JOIN organizations o ON o.user_id = rr.bank_user_id
            WHERE rr.request_id IN ({placeholders})
            ORDER BY rr.created_at DESC, rr.id DESC
            """,
            req_ids,
        ).fetchall()
        for resp in resp_rows:
            responses_by_req.setdefault(resp["request_id"], []).append(dict(resp))

    # Participating Blood Bank Inventory Search (excludes expired & depleted stock)
    inv_blood_group = request.args.get("blood_group", "").strip()
    inv_city = request.args.get("city", "").strip()
    inv_component = request.args.get("blood_component", "").strip()

    inv_query = """
        SELECT bi.id, bi.blood_group, bi.blood_component, bi.quantity,
               bi.collection_date, bi.expiry_date, bi.stock_status, bi.updated_at,
               o.org_name AS bank_name, o.city AS bank_city, o.contact_phone AS bank_phone
        FROM blood_inventory bi
        JOIN users u ON u.id = bi.bank_user_id
        JOIN organizations o ON o.user_id = bi.bank_user_id
        WHERE u.role = 'blood_bank' AND u.status = 'active'
          AND bi.stock_status IN ('available', 'expiring_soon', 'reserved')
          AND bi.quantity > 0
          AND bi.expiry_date >= date('now')
    """
    inv_params: list[str] = []
    if inv_blood_group in current_app.config["BLOOD_GROUPS"]:
        inv_query += " AND bi.blood_group = ?"
        inv_params.append(inv_blood_group)
    if inv_city:
        inv_query += " AND LOWER(o.city) LIKE ?"
        inv_params.append(f"%{inv_city.lower()}%")
    if inv_component in current_app.config["BLOOD_COMPONENTS"]:
        inv_query += " AND bi.blood_component = ?"
        inv_params.append(inv_component)

    inv_query += " ORDER BY bi.expiry_date ASC, bi.quantity DESC"
    inventory_rows = db.execute(inv_query, inv_params).fetchall()

    # Preliminary Donor Suggestions (strictly anonymized via sanitize_donor_suggestion)
    sug_blood_group = request.args.get("suggest_blood_group", "").strip()
    sug_city = request.args.get("suggest_city", "").strip()
    sug_query = """
        SELECT dp.user_id, dp.blood_group, dp.city, dp.availability_status
        FROM donor_profiles dp
        JOIN users u ON u.id = dp.user_id
        WHERE u.role = 'donor' AND u.status = 'active' AND dp.availability_status = 'available'
    """
    sug_params: list[str] = []
    if sug_blood_group in current_app.config["BLOOD_GROUPS"]:
        sug_query += " AND dp.blood_group = ?"
        sug_params.append(sug_blood_group)
    if sug_city:
        sug_query += " AND LOWER(dp.city) LIKE ?"
        sug_params.append(f"%{sug_city.lower()}%")
    sug_query += " ORDER BY dp.last_updated DESC LIMIT 25"

    raw_suggestions = db.execute(sug_query, sug_params).fetchall()
    donor_suggestions = [sanitize_donor_suggestion(row) for row in raw_suggestions]

    notifications, unread_count = _get_user_notifications(user_id)

    return render_template(
        "dashboards/hospital.html",
        active_role="hospital",
        org=dict(org) if org else {},
        my_requests=my_requests,
        responses_by_req=responses_by_req,
        inventory_rows=[dict(r) for r in inventory_rows],
        donor_suggestions=donor_suggestions,
        filters={
            "blood_group": inv_blood_group,
            "city": inv_city,
            "blood_component": inv_component,
            "suggest_blood_group": sug_blood_group,
            "suggest_city": sug_city,
        },
        notifications=notifications,
        unread_count=unread_count,
        blood_groups=current_app.config["BLOOD_GROUPS"],
        blood_components=current_app.config["BLOOD_COMPONENTS"],
        urgency_levels=current_app.config["URGENCY_LEVELS"],
    )


@dashboards_bp.post("/hospital/requests")
@roles_required("hospital")
def hospital_create_request():
    blood_group = request.form.get("blood_group", "").strip()
    blood_component = request.form.get("blood_component", "").strip()
    units_raw = request.form.get("units_requested", "").strip()
    urgency = request.form.get("urgency", "").strip()
    city = request.form.get("city", "").strip()
    notes = request.form.get("notes", "").strip()

    errors: list[str] = []
    if blood_group not in current_app.config["BLOOD_GROUPS"]:
        errors.append("Select a valid blood group.")
    if blood_component not in current_app.config["BLOOD_COMPONENTS"]:
        errors.append("Select a valid blood component.")
    try:
        units = int(units_raw)
        if units < 1 or units > 500:
            errors.append("Requested units must be between 1 and 500.")
    except ValueError:
        units = 0
        errors.append("Requested units must be a whole number.")

    if urgency not in current_app.config["URGENCY_LEVELS"]:
        errors.append("Select a valid urgency level.")
    if len(city) < 2:
        errors.append("City is required.")

    if errors:
        for err in errors:
            flash(err, "error")
        return redirect(url_for("dashboards.hospital"))

    priority_score = compute_priority_score(urgency)
    db = get_db()
    org = db.execute(
        "SELECT org_name FROM organizations WHERE user_id = ?",
        (g.current_user["id"],),
    ).fetchone()
    hospital_name = org["org_name"] if org else g.current_user["full_name"]

    cur = db.execute(
        """
        INSERT INTO blood_requests
        (hospital_user_id, blood_group, blood_component, units_requested, urgency, priority_score, status, city, notes)
        VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?)
        """,
        (
            g.current_user["id"],
            blood_group,
            blood_component,
            units,
            urgency,
            priority_score,
            city,
            notes[:400],
        ),
    )
    req_id = int(cur.lastrowid)
    db.commit()

    # In-app notifications to active Blood Banks
    notif_category = "emergency" if urgency in ("emergency", "critical") else "request"
    active_banks = db.execute(
        "SELECT id FROM users WHERE role = 'blood_bank' AND status = 'active'"
    ).fetchall()
    for bank in active_banks:
        create_notification(
            recipient_user_id=bank["id"],
            category=notif_category,
            title=f"[{urgency.upper()}] {blood_group} {blood_component} Needed",
            message=f"{hospital_name} in {city} requested {units} unit(s) of {blood_group} ({blood_component}).",
            related_request_id=req_id,
        )

    # Notify relevant available donors matching city and self-reported blood group (zero donor PII leaked)
    matching_donors = db.execute(
        """
        SELECT u.id
        FROM users u
        JOIN donor_profiles dp ON dp.user_id = u.id
        WHERE u.role = 'donor' AND u.status = 'active'
          AND dp.availability_status = 'available'
          AND dp.blood_group = ? AND LOWER(dp.city) = ?
        """,
        (blood_group, city.lower()),
    ).fetchall()
    for donor_row in matching_donors:
        create_notification(
            recipient_user_id=donor_row["id"],
            category=notif_category,
            title=f"Coordination Request in {city} ({urgency.upper()})",
            message=(
                f"{hospital_name} posted a {urgency} request for {blood_group} ({blood_component}). "
                "View authorized donation centres on your dashboard if you choose to volunteer."
            ),
            related_request_id=req_id,
        )

    log_audit_event(
        g.current_user["id"],
        "BLOOD_REQUEST_CREATED",
        "blood_request",
        req_id,
        f"{urgency} {blood_group} {blood_component} x{units} in {city}",
        request.remote_addr or "",
    )
    flash("Blood coordination request submitted.", "success")
    return redirect(url_for("dashboards.hospital"))


@dashboards_bp.post("/hospital/requests/<int:req_id>/cancel")
@roles_required("hospital")
def hospital_cancel_request(req_id: int):
    db = get_db()
    req_row = db.execute(
        """
        SELECT id, assigned_bank_id, blood_group, blood_component
        FROM blood_requests
        WHERE id = ? AND hospital_user_id = ? AND status IN ('open', 'in_progress')
        """,
        (req_id, g.current_user["id"]),
    ).fetchone()
    if req_row is None:
        abort(404)

    db.execute(
        """
        UPDATE blood_requests
        SET status = 'cancelled', updated_at = datetime('now')
        WHERE id = ?
        """,
        (req_id,),
    )
    db.commit()

    if req_row["assigned_bank_id"]:
        create_notification(
            recipient_user_id=req_row["assigned_bank_id"],
            category="request",
            title=f"Request #{req_id} Cancelled",
            message=f"The requesting hospital cancelled {req_row['blood_group']} ({req_row['blood_component']}) request #{req_id}.",
            related_request_id=req_id,
        )

    log_audit_event(
        g.current_user["id"],
        "BLOOD_REQUEST_CANCELLED",
        "blood_request",
        req_id,
        "Hospital cancelled request",
        request.remote_addr or "",
    )
    flash("Request cancelled.", "info")
    return redirect(url_for("dashboards.hospital"))


# ---------------------------------------------------------------------------
# BLOOD BANK DASHBOARD
# ---------------------------------------------------------------------------
@dashboards_bp.get("/blood-bank")
@roles_required("blood_bank")
def blood_bank():
    sync_expired_inventory()
    db = get_db()
    user_id = g.current_user["id"]
    org = db.execute(
        "SELECT * FROM organizations WHERE user_id = ?",
        (user_id,),
    ).fetchone()

    inventory = db.execute(
        """
        SELECT * FROM blood_inventory
        WHERE bank_user_id = ?
        ORDER BY CASE stock_status
            WHEN 'available' THEN 0
            WHEN 'expiring_soon' THEN 1
            WHEN 'reserved' THEN 2
            WHEN 'depleted' THEN 3
            ELSE 4
        END, expiry_date ASC, blood_group ASC
        """,
        (user_id,),
    ).fetchall()

    incoming_requests = db.execute(
        """
        SELECT br.*, o.org_name AS hospital_name, o.contact_phone AS hospital_phone
        FROM blood_requests br
        JOIN organizations o ON o.user_id = br.hospital_user_id
        WHERE br.status IN ('open', 'in_progress')
        ORDER BY br.priority_score DESC, br.created_at DESC
        """
    ).fetchall()

    notifications, unread_count = _get_user_notifications(user_id)

    return render_template(
        "dashboards/blood_bank.html",
        active_role="blood_bank",
        org=dict(org) if org else {},
        inventory=[dict(i) for i in inventory],
        incoming_requests=[dict(r) for r in incoming_requests],
        notifications=notifications,
        unread_count=unread_count,
        blood_groups=current_app.config["BLOOD_GROUPS"],
        blood_components=current_app.config["BLOOD_COMPONENTS"],
        stock_statuses=current_app.config["STOCK_STATUSES"],
    )


@dashboards_bp.post("/blood-bank/inventory/add")
@roles_required("blood_bank")
def blood_bank_add_inventory():
    blood_group = request.form.get("blood_group", "").strip()
    blood_component = request.form.get("blood_component", "").strip()
    quantity_raw = request.form.get("quantity", "").strip()
    collection_date_str = request.form.get("collection_date", "").strip()
    expiry_date_str = request.form.get("expiry_date", "").strip()
    stock_status = request.form.get("stock_status", "available").strip()

    errors: list[str] = []
    if blood_group not in current_app.config["BLOOD_GROUPS"]:
        errors.append("Select a valid blood group.")
    if blood_component not in current_app.config["BLOOD_COMPONENTS"]:
        errors.append("Select a valid blood component.")
    if stock_status not in current_app.config["STOCK_STATUSES"]:
        errors.append("Select a valid stock status.")

    try:
        quantity = int(quantity_raw)
        if quantity < 0 or quantity > 10000:
            errors.append("Quantity must be between 0 and 10000.")
    except ValueError:
        quantity = -1
        errors.append("Quantity must be a whole number.")

    try:
        c_date = date.fromisoformat(collection_date_str)
        e_date = date.fromisoformat(expiry_date_str)
        if e_date < c_date:
            errors.append("Expiry date cannot be earlier than collection date.")
        elif e_date < date.today() and stock_status in ("available", "reserved", "expiring_soon"):
            errors.append(
                "Expired stock (expiry date in the past) cannot be marked as available, reserved, or expiring soon."
            )
    except ValueError:
        errors.append("Collection and expiry dates must be valid YYYY-MM-DD dates.")

    if not errors and quantity == 0 and stock_status != "expired":
        stock_status = "depleted"

    if errors:
        for err in errors:
            flash(err, "error")
        return redirect(url_for("dashboards.blood_bank"))

    db = get_db()
    cur = db.execute(
        """
        INSERT INTO blood_inventory
        (bank_user_id, blood_group, blood_component, quantity, collection_date, expiry_date, stock_status)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            g.current_user["id"],
            blood_group,
            blood_component,
            quantity,
            collection_date_str,
            expiry_date_str,
            stock_status,
        ),
    )
    inv_id = int(cur.lastrowid)
    db.commit()

    log_audit_event(
        g.current_user["id"],
        "INVENTORY_ADDED",
        "blood_inventory",
        inv_id,
        f"{blood_group} {blood_component} qty={quantity} status={stock_status}",
        request.remote_addr or "",
    )
    flash("Inventory batch recorded.", "success")
    return redirect(url_for("dashboards.blood_bank"))


@dashboards_bp.post("/blood-bank/inventory/<int:item_id>/update")
@roles_required("blood_bank")
def blood_bank_update_inventory(item_id: int):
    quantity_raw = request.form.get("quantity", "").strip()
    stock_status = request.form.get("stock_status", "").strip()

    if stock_status not in current_app.config["STOCK_STATUSES"]:
        flash("Invalid stock status.", "error")
        return redirect(url_for("dashboards.blood_bank"))

    try:
        quantity = int(quantity_raw)
        if quantity < 0 or quantity > 10000:
            raise ValueError
    except ValueError:
        flash("Quantity must be a whole number (0–10000).", "error")
        return redirect(url_for("dashboards.blood_bank"))

    db = get_db()
    existing = db.execute(
        "SELECT id, expiry_date FROM blood_inventory WHERE id = ? AND bank_user_id = ?",
        (item_id, g.current_user["id"]),
    ).fetchone()
    if existing is None:
        abort(404)

    if (
        date.fromisoformat(existing["expiry_date"]) < date.today()
        and stock_status in ("available", "reserved", "expiring_soon")
    ):
        flash("Expired batch cannot be marked as available, reserved, or expiring soon.", "error")
        return redirect(url_for("dashboards.blood_bank"))

    if quantity == 0 and stock_status != "expired":
        stock_status = "depleted"

    db.execute(
        """
        UPDATE blood_inventory
        SET quantity = ?, stock_status = ?, updated_at = datetime('now')
        WHERE id = ? AND bank_user_id = ?
        """,
        (quantity, stock_status, item_id, g.current_user["id"]),
    )
    db.commit()

    log_audit_event(
        g.current_user["id"],
        "INVENTORY_UPDATED",
        "blood_inventory",
        item_id,
        f"Updated qty={quantity} status={stock_status}",
        request.remote_addr or "",
    )
    flash("Inventory batch updated.", "success")
    return redirect(url_for("dashboards.blood_bank"))


@dashboards_bp.post("/blood-bank/requests/<int:req_id>/respond")
@roles_required("blood_bank")
def blood_bank_respond_request(req_id: int):
    new_status = request.form.get("status", "").strip()
    units_raw = request.form.get("units_committed", "0").strip() or "0"
    notes = request.form.get("notes", "").strip()[:300]

    if new_status not in ("in_progress", "fulfilled", "declined"):
        flash("Invalid response status.", "error")
        return redirect(url_for("dashboards.blood_bank"))

    try:
        units_committed = int(units_raw)
        if units_committed < 0 or units_committed > 500:
            raise ValueError
    except ValueError:
        flash("Committed units must be a whole number (0–500).", "error")
        return redirect(url_for("dashboards.blood_bank"))

    db = get_db()
    req_row = db.execute(
        """
        SELECT id, hospital_user_id, assigned_bank_id, blood_group, blood_component, status
        FROM blood_requests
        WHERE id = ?
        """,
        (req_id,),
    ).fetchone()
    if req_row is None:
        abort(404)
    if req_row["status"] in ("fulfilled", "cancelled"):
        flash(f"Request #{req_id} is already {req_row['status']} and cannot be modified.", "warning")
        return redirect(url_for("dashboards.blood_bank"))

    bank_org = db.execute(
        "SELECT org_name FROM organizations WHERE user_id = ?",
        (g.current_user["id"],),
    ).fetchone()
    bank_name = bank_org["org_name"] if bank_org else g.current_user["full_name"]

    db.execute(
        """
        INSERT INTO request_responses (request_id, bank_user_id, response_status, units_committed, notes)
        VALUES (?, ?, ?, ?, ?)
        """,
        (req_id, g.current_user["id"], new_status, units_committed, notes),
    )

    if new_status in ("in_progress", "fulfilled"):
        db.execute(
            """
            UPDATE blood_requests
            SET status = ?, assigned_bank_id = ?, updated_at = datetime('now')
            WHERE id = ?
            """,
            (new_status, g.current_user["id"], req_id),
        )
    elif new_status == "declined" and req_row["assigned_bank_id"] == g.current_user["id"]:
        db.execute(
            """
            UPDATE blood_requests
            SET status = 'open', assigned_bank_id = NULL, updated_at = datetime('now')
            WHERE id = ?
            """,
            (req_id,),
        )
    db.commit()

    detail_suffix = f" ({units_committed} units committed)" if units_committed > 0 else ""
    note_suffix = f" Note: {notes}" if notes else ""
    create_notification(
        recipient_user_id=req_row["hospital_user_id"],
        category="request",
        title=f"Blood Bank Response on Request #{req_id}: {new_status.replace('_', ' ').title()}",
        message=(
            f"{bank_name} responded '{new_status}' for your {req_row['blood_group']} "
            f"({req_row['blood_component']}) request{detail_suffix}.{note_suffix}"
        ),
        related_request_id=req_id,
    )

    if new_status == "fulfilled":
        alerted_donors = db.execute(
            """
            SELECT DISTINCT n.recipient_user_id
            FROM notifications n
            JOIN users u ON u.id = n.recipient_user_id
            WHERE n.related_request_id = ? AND u.role = 'donor'
            """,
            (req_id,),
        ).fetchall()
        for d in alerted_donors:
            create_notification(
                recipient_user_id=d["recipient_user_id"],
                category="request",
                title=f"Request #{req_id} Fulfilled",
                message=(
                    f"The {req_row['blood_group']} ({req_row['blood_component']}) coordination request "
                    f"#{req_id} has been marked fulfilled by {bank_name}."
                ),
                related_request_id=req_id,
            )

    log_audit_event(
        g.current_user["id"],
        "REQUEST_COORDINATED",
        "blood_request",
        req_id,
        f"Response={new_status} units={units_committed}",
        request.remote_addr or "",
    )
    flash(f"Updated Request #{req_id} response status to {new_status.replace('_', ' ')}.", "success")
    return redirect(url_for("dashboards.blood_bank"))


# ---------------------------------------------------------------------------
# ADMIN DASHBOARD
# ---------------------------------------------------------------------------
@dashboards_bp.get("/admin")
@roles_required("admin")
def admin():
    sync_expired_inventory()
    db = get_db()
    user_id = g.current_user["id"]

    metrics = {
        "total_donors": db.execute("SELECT COUNT(*) FROM users WHERE role = 'donor'").fetchone()[0],
        "available_donors": db.execute(
            """
            SELECT COUNT(*) FROM donor_profiles dp
            JOIN users u ON u.id = dp.user_id
            WHERE u.status = 'active' AND dp.availability_status = 'available'
            """
        ).fetchone()[0],
        "pending_orgs": db.execute(
            "SELECT COUNT(*) FROM users WHERE role IN ('hospital', 'blood_bank') AND status = 'pending'"
        ).fetchone()[0],
        "active_orgs": db.execute(
            "SELECT COUNT(*) FROM users WHERE role IN ('hospital', 'blood_bank') AND status = 'active'"
        ).fetchone()[0],
        "open_emergencies": db.execute(
            "SELECT COUNT(*) FROM blood_requests WHERE status IN ('open', 'in_progress') AND urgency IN ('emergency', 'critical')"
        ).fetchone()[0],
        "total_requests": db.execute("SELECT COUNT(*) FROM blood_requests").fetchone()[0],
        "available_units": db.execute(
            """
            SELECT COALESCE(SUM(quantity), 0) FROM blood_inventory
            WHERE stock_status IN ('available', 'expiring_soon')
              AND quantity > 0
              AND expiry_date >= date('now')
            """
        ).fetchone()[0],
        "expired_units": db.execute(
            "SELECT COALESCE(SUM(quantity), 0) FROM blood_inventory WHERE stock_status = 'expired'"
        ).fetchone()[0],
    }

    organizations = db.execute(
        """
        SELECT u.id, u.email, u.role, u.full_name, u.status, u.created_at,
               o.org_name, o.license_number, o.city, o.contact_phone, o.verified_at
        FROM users u
        JOIN organizations o ON o.user_id = u.id
        ORDER BY CASE u.status WHEN 'pending' THEN 0 WHEN 'active' THEN 1 ELSE 2 END, u.created_at DESC
        """
    ).fetchall()

    all_requests = db.execute(
        """
        SELECT br.*, h.org_name AS hospital_name, b.org_name AS assigned_bank_name
        FROM blood_requests br
        JOIN organizations h ON h.user_id = br.hospital_user_id
        LEFT JOIN organizations b ON b.user_id = br.assigned_bank_id
        ORDER BY br.priority_score DESC, br.created_at DESC
        LIMIT 30
        """
    ).fetchall()

    all_inventory = db.execute(
        """
        SELECT bi.*, o.org_name AS bank_name, o.city AS bank_city
        FROM blood_inventory bi
        JOIN organizations o ON o.user_id = bi.bank_user_id
        ORDER BY CASE bi.stock_status WHEN 'expired' THEN 1 ELSE 0 END, bi.expiry_date ASC
        LIMIT 40
        """
    ).fetchall()

    all_users = db.execute(
        """
        SELECT id, email, role, full_name, status, created_at
        FROM users
        ORDER BY created_at DESC, id DESC
        LIMIT 30
        """
    ).fetchall()

    audit_logs = db.execute(
        """
        SELECT al.*, u.email AS actor_email
        FROM audit_logs al
        LEFT JOIN users u ON u.id = al.actor_user_id
        ORDER BY al.id DESC
        LIMIT 30
        """
    ).fetchall()

    notifications, unread_count = _get_user_notifications(user_id)

    return render_template(
        "dashboards/admin.html",
        active_role="admin",
        metrics=metrics,
        organizations=[dict(o) for o in organizations],
        all_requests=[dict(r) for r in all_requests],
        all_inventory=[dict(i) for i in all_inventory],
        all_users=[dict(u) for u in all_users],
        audit_logs=[dict(a) for a in audit_logs],
        notifications=notifications,
        unread_count=unread_count,
    )


@dashboards_bp.post("/admin/users/<int:target_user_id>/status")
@roles_required("admin")
def admin_update_user_status(target_user_id: int):
    new_status = request.form.get("status", "").strip()
    if new_status not in ("active", "suspended", "pending"):
        flash("Invalid status value.", "error")
        return redirect(url_for("dashboards.admin"))

    if target_user_id == g.current_user["id"] and new_status != "active":
        flash("You cannot suspend or deactivate your own administrator account.", "error")
        return redirect(url_for("dashboards.admin"))

    db = get_db()
    target = db.execute(
        "SELECT id, role, full_name, status FROM users WHERE id = ?",
        (target_user_id,),
    ).fetchone()
    if target is None:
        abort(404)

    db.execute(
        "UPDATE users SET status = ?, updated_at = datetime('now') WHERE id = ?",
        (new_status, target_user_id),
    )
    if target["role"] in ("hospital", "blood_bank") and new_status == "active":
        db.execute(
            """
            UPDATE organizations
            SET verified_by = ?, verified_at = datetime('now')
            WHERE user_id = ?
            """,
            (g.current_user["id"], target_user_id),
        )
    db.commit()

    create_notification(
        recipient_user_id=target_user_id,
        category="account",
        title=f"Account Status Updated: {new_status.upper()}",
        message=f"An administrator updated your account status to '{new_status}'.",
    )
    log_audit_event(
        g.current_user["id"],
        "ADMIN_STATUS_CHANGE",
        "user",
        target_user_id,
        f"Changed {target['role']} status {target['status']} -> {new_status}",
        request.remote_addr or "",
    )
    flash(f"Updated account #{target_user_id} status to '{new_status}'.", "success")
    return redirect(url_for("dashboards.admin"))
