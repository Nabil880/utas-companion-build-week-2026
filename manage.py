#!/usr/bin/env python
import os
import sys


def _running_inside_container() -> bool:
    return bool(os.environ.get("RUNNING_IN_DOCKER")) or os.path.exists("/.dockerenv")


def main():
    # Host `manage.py test`: .env often uses DATABASE_URL with hostname `db` (Docker-only).
    # Use SQLite test settings unless --settings= is passed or we are inside a container.
    argv_text = " ".join(sys.argv)
    if (
        len(sys.argv) >= 2
        and sys.argv[1] == "test"
        and "--settings=" not in argv_text
        and not _running_inside_container()
    ):
        os.environ["DJANGO_SETTINGS_MODULE"] = "utascompanion.test_settings"
    else:
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "utascompanion.settings")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError("Couldn't import Django.") from exc
    execute_from_command_line(sys.argv)

if __name__ == '__main__':
    main()
