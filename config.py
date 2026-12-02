"""Configuration settings for BloodLine."""

from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

DEV_INSECURE_SECRET = "dev-insecure-change-me-bloodline-2026"
TEST_INSECURE_SECRET = "test-secret-key-bloodline"
DEV_ADMIN_INVITE = "BLOODLINE-ADMIN-2026"
TEST_ADMIN_INVITE = "TEST-ADMIN-INVITE-CODE"


class Config:
    """Base configuration shared across environments."""

    ENV_NAME = "development"
    APP_NAME = "BloodLine"
    APP_TAGLINE = "Smart Blood Donation and Emergency Coordination System"

    SECRET_KEY = os.environ.get("BLOODLINE_SECRET_KEY", DEV_INSECURE_SECRET)
    ADMIN_INVITE_CODE = os.environ.get("BLOODLINE_ADMIN_INVITE_CODE", DEV_ADMIN_INVITE)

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

    ENV_NAME = "development"
    DEBUG = True


class TestingConfig(Config):
    """Automated testing configuration."""

    ENV_NAME = "testing"
    TESTING = True
    DEBUG = False
    SECRET_KEY = TEST_INSECURE_SECRET
    ADMIN_INVITE_CODE = TEST_ADMIN_INVITE
    CSRF_ENABLED = True


class ProductionConfig(Config):
    """Production configuration enforcing strict environment secrets."""

    ENV_NAME = "production"
    DEBUG = False
    TESTING = False
    SESSION_COOKIE_SECURE = True

    def __init__(self) -> None:
        secret = (os.environ.get("BLOODLINE_SECRET_KEY") or "").strip()
        if (
            not secret
            or len(secret) < 32
            or secret in (DEV_INSECURE_SECRET, TEST_INSECURE_SECRET)
            or len(set(secret)) < 8
        ):
            raise RuntimeError(
                "BLOODLINE_SECRET_KEY must be set in production (>= 32 chars, high entropy, non-default)."
            )
        self.SECRET_KEY = secret

        invite_code = (os.environ.get("BLOODLINE_ADMIN_INVITE_CODE") or "").strip()
        if invite_code:
            if invite_code in (DEV_ADMIN_INVITE, TEST_ADMIN_INVITE) or len(invite_code) < 16:
                raise RuntimeError(
                    "BLOODLINE_ADMIN_INVITE_CODE must be >= 16 characters and non-default in production."
                )
            self.ADMIN_INVITE_CODE = invite_code
        else:
            # Fail closed: /register/admin remains disabled unless a strong invite code is configured.
            self.ADMIN_INVITE_CODE = ""

        db_override = os.environ.get("BLOODLINE_DB_PATH")
        if db_override:
            self.DATABASE = str(Path(db_override))


CONFIG_MAP = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}
