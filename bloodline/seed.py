"""Fictional demonstration data seeder for BloodLine."""

from __future__ import annotations

import os
from datetime import date, timedelta

from flask import current_app

from bloodline.db import create_notification, get_db, log_audit_event
from bloodline.security import compute_priority_score, hash_password


def seed_demo_data() -> bool:
    """Populate fictional sample data if not already seeded. Returns True if seeded."""
    if (
        os.environ.get("BLOODLINE_ENV", "").strip().lower() == "production"
        or current_app.config.get("ENV_NAME") == "production"
    ):
        raise RuntimeError("Fictional demo data seeding is disabled in production mode.")

    db = get_db()
    existing = db.execute(
        "SELECT id FROM users WHERE email = ?",
        ("admin@bloodline.demo",),
    ).fetchone()
    if existing is not None:
        return False

    # 1. Seed Administrator
    admin_id = db.execute(
        """
        INSERT INTO users (email, password_hash, role, full_name, status)
        VALUES (?, ?, 'admin', ?, 'active')
        """,
        ("admin@bloodline.demo", hash_password("AdminDemo!2026"), "Morgan Vance"),
    ).lastrowid

    # 2. Seed Verified & Pending Hospitals
    hosp_active_id = db.execute(
        """
        INSERT INTO users (email, password_hash, role, full_name, status)
        VALUES (?, ?, 'hospital', ?, 'active')
        """,
        ("hospital@metrogeneral.demo", hash_password("HospitalDemo!2026"), "Dr. Elena Reyes"),
    ).lastrowid
    db.execute(
        """
        INSERT INTO organizations
        (user_id, org_type, org_name, license_number, city, region, address, contact_phone, verified_by, verified_at)
        VALUES (?, 'hospital', ?, ?, ?, ?, ?, ?, ?, datetime('now'))
        """,
        (
            hosp_active_id,
            "Metro General Hospital",
            "DEMO-HOSP-101",
            "Riverdale",
            "North District",
            "410 Civic Center Ave",
            "555-0101",
            admin_id,
        ),
    )

    hosp_pending_id = db.execute(
        """
        INSERT INTO users (email, password_hash, role, full_name, status)
        VALUES (?, ?, 'hospital', ?, 'pending')
        """,
        ("pending.hospital@harborcare.demo", hash_password("HospitalDemo!2026"), "Dr. Samira Patel"),
    ).lastrowid
    db.execute(
        """
        INSERT INTO organizations
        (user_id, org_type, org_name, license_number, city, region, address, contact_phone)
        VALUES (?, 'hospital', ?, ?, ?, ?, ?, ?)
        """,
        (
            hosp_pending_id,
            "Harbor Care Clinic",
            "DEMO-HOSP-209",
            "Brookside",
            "East Bay",
            "88 Harbor Rd",
            "555-0188",
        ),
    )

    # 3. Seed Verified Blood Banks
    bank1_id = db.execute(
        """
        INSERT INTO users (email, password_hash, role, full_name, status)
        VALUES (?, ?, 'blood_bank', ?, 'active')
        """,
        ("bank@riverdaleblood.demo", hash_password("BankDemo!2026"), "Marcus Thorne"),
    ).lastrowid
    db.execute(
        """
        INSERT INTO organizations
        (user_id, org_type, org_name, license_number, city, region, address, contact_phone, verified_by, verified_at)
        VALUES (?, 'blood_bank', ?, ?, ?, ?, ?, ?, ?, datetime('now'))
        """,
        (
            bank1_id,
            "Riverdale Regional Blood Center",
            "DEMO-BANK-301",
            "Riverdale",
            "North District",
            "120 Oakwood Blvd",
            "555-0130",
            admin_id,
        ),
    )

    bank2_id = db.execute(
        """
        INSERT INTO users (email, password_hash, role, full_name, status)
        VALUES (?, ?, 'blood_bank', ?, 'active')
        """,
        ("bank@crestviewblood.demo", hash_password("BankDemo!2026"), "Claire Okafor"),
    ).lastrowid
    db.execute(
        """
        INSERT INTO organizations
        (user_id, org_type, org_name, license_number, city, region, address, contact_phone, verified_by, verified_at)
        VALUES (?, 'blood_bank', ?, ?, ?, ?, ?, ?, ?, datetime('now'))
        """,
        (
            bank2_id,
            "Crestview Blood Bank",
            "DEMO-BANK-412",
            "Brookside",
            "East Bay",
            "215 Summit Way",
            "555-0142",
            admin_id,
        ),
    )

    # 4. Seed Donors (Fictional)
    donors = [
        ("donor.one@bloodline.demo", "Jordan Rivera", "O-", "Riverdale", "North District", "555-0171", "available"),
        ("donor.two@bloodline.demo", "Avery Chen", "A+", "Riverdale", "North District", "555-0172", "available"),
        ("donor.three@bloodline.demo", "Taylor Brooks", "B+", "Brookside", "East Bay", "555-0173", "unavailable"),
    ]
    donor_ids: list[int] = []
    for email, name, bg, city, region, phone, avail in donors:
        did = db.execute(
            """
            INSERT INTO users (email, password_hash, role, full_name, status)
            VALUES (?, ?, 'donor', ?, 'active')
            """,
            (email, hash_password("DonorDemo!2026"), name),
        ).lastrowid
        db.execute(
            """
            INSERT INTO donor_profiles (user_id, blood_group, city, region, phone_private, availability_status)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (did, bg, city, region, phone, avail),
        )
        donor_ids.append(int(did))

    # 5. Seed Blood Inventory Batches
    today = date.today()
    batches = [
        (bank1_id, "O-", "Red Blood Cells", 14, (today - timedelta(days=5)).isoformat(), (today + timedelta(days=30)).isoformat(), "available"),
        (bank1_id, "A+", "Whole Blood", 22, (today - timedelta(days=8)).isoformat(), (today + timedelta(days=25)).isoformat(), "available"),
        (bank1_id, "AB-", "Platelets", 4, (today - timedelta(days=3)).isoformat(), (today + timedelta(days=2)).isoformat(), "expiring_soon"),
        (bank2_id, "B+", "Fresh Frozen Plasma", 18, (today - timedelta(days=12)).isoformat(), (today + timedelta(days=180)).isoformat(), "available"),
        (bank2_id, "O+", "Red Blood Cells", 10, (today - timedelta(days=6)).isoformat(), (today + timedelta(days=28)).isoformat(), "reserved"),
    ]
    for b in batches:
        db.execute(
            """
            INSERT INTO blood_inventory
            (bank_user_id, blood_group, blood_component, quantity, collection_date, expiry_date, stock_status)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            b,
        )

    # 6. Seed Prioritized Blood Requests
    req1_id = db.execute(
        """
        INSERT INTO blood_requests
        (hospital_user_id, blood_group, blood_component, units_requested, urgency, priority_score, status, city, notes)
        VALUES (?, 'O-', 'Red Blood Cells', 4, 'critical', ?, 'open', 'Riverdale', 'Emergency department trauma reserve')
        """,
        (hosp_active_id, compute_priority_score("critical")),
    ).lastrowid

    db.execute(
        """
        INSERT INTO blood_requests
        (hospital_user_id, blood_group, blood_component, units_requested, urgency, priority_score, status, city, notes)
        VALUES (?, 'A+', 'Whole Blood', 3, 'routine', ?, 'open', 'Riverdale', 'Scheduled surgical reserve')
        """,
        (hosp_active_id, compute_priority_score("routine")),
    )
    db.commit()

    # 7. Seed Initial In-App Notifications & Audit Trail
    create_notification(
        admin_id,
        "account",
        "Pending Hospital Verification",
        "Harbor Care Clinic (Brookside) is awaiting administrator approval.",
    )
    create_notification(
        bank1_id,
        "emergency",
        "[CRITICAL] O- Red Blood Cells Needed",
        "Metro General Hospital in Riverdale requested 4 unit(s) of O- (Red Blood Cells).",
        related_request_id=int(req1_id),
    )
    create_notification(
        donor_ids[0],
        "emergency",
        "Emergency Coordination Notice (Riverdale)",
        "Metro General Hospital reported a critical request for O- (Red Blood Cells).",
        related_request_id=int(req1_id),
    )
    log_audit_event(
        admin_id,
        "DEMO_SEED_COMPLETED",
        "system",
        "seed",
        "Initialized fictional BloodLine demo dataset",
        "127.0.0.1",
    )
    return True
