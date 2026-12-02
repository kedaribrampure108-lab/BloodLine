"""Configuration settings for BloodLine."""

from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


class Config:
    """Base configuration shared across environments."""

    APP_NAME = "BloodLine"
    APP_TAGLINE = "Smart Blood Donation and Emergency Coordination System"

    SECRET_KEY = os.environ.get("BLOODLINE_SECRET_KEY", "dev-insecure-change-me-bloodline-2026")
    ADMIN_INVITE_CODE = os.environ.get("BLOODLINE_ADMIN_INVITE_CODE", "BLOODLINE-ADMIN-2026")

    DATABASE = str(
        Path(os.environ.get("BLOODLINE_DB_PATH", BASE_DIR / "instance" / "bloodline.db"))
    )

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = False
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)

    CSRF_ENABLED = True
    LOGIN_MAX_ATTEMPTS = 5
    LOGIN_LOCKOUT_SECONDS = 300

    VALID_ROLES = ("donor", "hospital", "blood_bank", "admin")
    BLOOD_GROUPS = ("A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-")
    BLOOD_COMPONENTS = (
        "Whole Blood",
        "Red Blood Cells",
        "Platelets",
        "Fresh Frozen Plasma",
        "Cryoprecipitate",
    )
    STOCK_STATUSES = (
        "available",
        "reserved",
        "expiring_soon",
        "expired",
        "depleted",
    )
    URGENCY_LEVELS = ("routine", "urgent", "emergency", "critical")
    URGENCY_PRIORITY = {
        "routine": 1,
        "urgent": 2,
        "emergency": 3,
        "critical": 4,
    }
    REQUEST_STATUSES = ("open", "in_progress", "fulfilled", "cancelled")


class DevelopmentConfig(Config):
    """Local development configuration."""

    DEBUG = True


class TestingConfig(Config):
    """Automated testing configuration."""

    TESTING = True
    DEBUG = False
    SECRET_KEY = "test-secret-key-bloodline"
    ADMIN_INVITE_CODE = "TEST-ADMIN-INVITE-CODE"
    CSRF_ENABLED = True


class ProductionConfig(Config):
    """Production configuration enforcing strict environment secrets."""

    DEBUG = False
    SESSION_COOKIE_SECURE = True

    def __init__(self) -> None:
        secret = os.environ.get("BLOODLINE_SECRET_KEY")
        if not secret or len(secret) < 32:
            raise RuntimeError(
                "BLOODLINE_SECRET_KEY must be set (>= 32 chars) in production."
            )
        self.SECRET_KEY = secret
        self.ADMIN_INVITE_CODE = os.environ.get("BLOODLINE_ADMIN_INVITE_CODE", "")


CONFIG_MAP = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}
