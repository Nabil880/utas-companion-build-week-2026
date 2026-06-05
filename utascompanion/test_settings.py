"""
Test settings: use SQLite so `manage.py test` runs without Docker Postgres.

On the host (outside a container), `python manage.py test` selects these settings
automatically via ``manage.py``. Inside Docker, use explicit settings if needed:

    docker compose exec web python manage.py test tests --settings=utascompanion.test_settings

Or omit ``--settings`` to use project settings and the ``db`` service (Postgres).

Explicit usage:

    python manage.py test tests --settings=utascompanion.test_settings
"""

from .settings import *  # noqa: F403, F401

# Tests must not inherit DEBUG=0 / production SSL flags from the host environment.
DEBUG = True
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

# WhiteNoise warns if STATIC_ROOT is missing when the request cycle runs tests through the stack.
STATIC_ROOT.mkdir(parents=True, exist_ok=True)

# Import tests patch `enqueue_profile_analysis_tasks`; keep analysis queued via Celery, not inline OpenRouter calls.
ADVISING_ANALYSIS_SYNCHRONOUS_ON_IMPORT = False
ADVISING_AI_OPENROUTER_TIMEOUT = 15
ADVISING_AI_MAX_MODEL_ATTEMPTS = 1
# Seeded AcademicTermSequence includes future terms; wide gap keeps fixture PDFs ("2025 Fall") valid in tests.
ADVISING_IMPORT_MAX_SEMESTER_GAP = 100

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    }
}

AUTH_SECURITY_USERNAME_FAILURE_LIMIT = 3
AUTH_SECURITY_IP_FAILURE_LIMIT = 10
AUTH_SECURITY_LOCKOUT_MINUTES = 1
AUTH_SECURITY_FAILURE_WINDOW_MINUTES = 15
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]
