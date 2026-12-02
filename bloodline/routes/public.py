"""Public landing page blueprint for BloodLine."""

from __future__ import annotations

from flask import Blueprint, render_template

from bloodline.db import get_db, sync_expired_inventory

public_bp = Blueprint("public", __name__)


@public_bp.get("/")
def landing():
    """Render the public BloodLine landing page with non-PII aggregate stats."""
    sync_expired_inventory()
    db = get_db()
    active_hospitals = db.execute(
        "SELECT COUNT(*) AS cnt FROM users WHERE role = 'hospital' AND status = 'active'"
    ).fetchone()["cnt"]
    active_banks = db.execute(
        "SELECT COUNT(*) AS cnt FROM users WHERE role = 'blood_bank' AND status = 'active'"
    ).fetchone()["cnt"]
    available_units = db.execute(
        """
        SELECT COALESCE(SUM(quantity), 0) AS total
        FROM blood_inventory
        WHERE stock_status IN ('available', 'expiring_soon')
          AND quantity > 0
          AND expiry_date >= date('now')
        """
    ).fetchone()["total"]
    open_requests = db.execute(
        "SELECT COUNT(*) AS cnt FROM blood_requests WHERE status IN ('open', 'in_progress')"
    ).fetchone()["cnt"]

    stats = {
        "active_hospitals": active_hospitals,
        "active_banks": active_banks,
        "available_units": available_units,
        "open_requests": open_requests,
    }
    return render_template("landing.html", stats=stats)
