"""BloodLine application entry point and CLI management commands."""

from __future__ import annotations

import os

import click

from bloodline import create_app
from bloodline.db import init_db
from bloodline.seed import seed_demo_data

app = create_app(os.environ.get("BLOODLINE_ENV", "development"))


@app.cli.command("init-db")
def init_db_command() -> None:
    """Initialize the BloodLine SQLite database schema."""
    init_db()
    click.echo("Initialized the BloodLine database.")


@app.cli.command("seed-db")
def seed_db_command() -> None:
    """Populate the database with fictional demonstration data."""
    init_db()
    if seed_demo_data():
        click.echo("Seeded BloodLine with fictional demo accounts and inventory.")
    else:
        click.echo("Demo data already present; skipping seed.")


if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)
