"""BloodLine application entry point and CLI management commands."""

from __future__ import annotations

import os

import click

from bloodline import create_app
from bloodline.db import ensure_database_ready
from bloodline.security import bootstrap_admin_from_env
from bloodline.seed import seed_demo_data

app = create_app(os.environ.get("BLOODLINE_ENV", "development"))


@app.cli.command("init-db")
def init_db_command() -> None:
    """Initialize the BloodLine SQLite database schema safely."""
    ensure_database_ready()
    click.echo("Initialized the BloodLine database.")


@app.cli.command("bootstrap-admin")
def bootstrap_admin_command() -> None:
    """Create the one-time initial administrator from environment variables."""
    ensure_database_ready()
    email = (os.environ.get("BLOODLINE_BOOTSTRAP_ADMIN_EMAIL") or "").strip()
    password = os.environ.get("BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD") or ""
    if not email or not password:
        raise click.ClickException(
            "Set BLOODLINE_BOOTSTRAP_ADMIN_EMAIL and BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD before running bootstrap-admin."
        )
    try:
        created = bootstrap_admin_from_env()
    except RuntimeError as exc:
        raise click.ClickException(str(exc)) from exc

    if created:
        click.echo(f"Created initial administrator account for {email}.")
    else:
        click.echo("An administrator account already exists; bootstrap skipped.")


@app.cli.command("seed-db")
def seed_db_command() -> None:
    """Populate the database with fictional demonstration data (dev/test only)."""
    if os.environ.get("BLOODLINE_ENV", "development").strip().lower() == "production":
        raise click.ClickException("Demo seeding is disabled in production mode.")
    ensure_database_ready()
    try:
        seeded = seed_demo_data()
    except RuntimeError as exc:
        raise click.ClickException(str(exc)) from exc

    if seeded:
        click.echo("Seeded BloodLine with fictional demo accounts and inventory.")
    else:
        click.echo("Demo data already present; skipping seed.")


if __name__ == "__main__":
    is_dev = os.environ.get("BLOODLINE_ENV", "development").strip().lower() == "development"
    app.run(debug=is_dev, host="127.0.0.1", port=5000)
