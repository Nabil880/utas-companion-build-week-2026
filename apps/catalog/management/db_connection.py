"""Shared helpers for catalog management commands."""

from __future__ import annotations

from django.core.management.base import BaseCommand


def check_database_connection(command: BaseCommand) -> bool:
    """Return False and print guidance if the DB is unreachable (e.g. host \"db\" from Windows)."""
    from django.db import connection
    from django.db.utils import OperationalError

    try:
        connection.ensure_connection()
    except OperationalError as exc:
        command.stderr.write(
            command.style.ERROR(
                "Could not connect to the database.\n"
                'If DATABASE_URL uses host "db" (Docker Compose), that hostname only works inside containers.\n'
                "  • Run: docker compose exec web python manage.py …\n"
                "  • Or set DATABASE_URL to postgres://USER:PASS@localhost:5432/DB (Compose maps db:5432 to the host).\n"
                f"Details: {exc}"
            )
        )
        return False
    return True
