from pathlib import Path
import os
from dotenv import load_dotenv
import dj_database_url
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _env_bool(*names: str, default: bool = False) -> bool:
    for name in names:
        raw = os.getenv(name)
        if raw is not None:
            return raw.strip().lower() in {"1", "true", "yes", "on"}
    return default

# True when running tests (utascompanion.test_settings); skips production-only validation.
_SETTINGS_MODULE = os.environ.get("DJANGO_SETTINGS_MODULE", "")
_IS_TEST_SETTINGS = _SETTINGS_MODULE.endswith("test_settings")

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY") or os.getenv("SECRET_KEY", "dev-insecure")
DEBUG = _env_bool("DJANGO_DEBUG", "DEBUG")

_allowed_hosts_raw = os.getenv("DJANGO_ALLOWED_HOSTS") or os.getenv("ALLOWED_HOSTS", "")
ALLOWED_HOSTS = [h.strip() for h in _allowed_hosts_raw.split(",") if h.strip()]

CSRF_TRUSTED_ORIGINS = [
    x.strip() for x in os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",") if x.strip()
]

# --- Production guards (Render + managed Postgres; not applied when using test_settings) ---
if not DEBUG and not _IS_TEST_SETTINGS:
    _insecure_keys = ("dev-insecure", "change-me", "")
    if not SECRET_KEY or SECRET_KEY in _insecure_keys:
        raise ImproperlyConfigured(
            "Set SECRET_KEY to a long random value in production (DEBUG=0)."
        )
    if not ALLOWED_HOSTS:
        raise ImproperlyConfigured(
            "ALLOWED_HOSTS must list your hostnames when DEBUG=0 (e.g. utascompanion.com,*.onrender.com)."
        )
    if not CSRF_TRUSTED_ORIGINS:
        raise ImproperlyConfigured(
            "CSRF_TRUSTED_ORIGINS must include your HTTPS origins when DEBUG=0 "
            "(e.g. https://utascompanion.com,https://www.utascompanion.com)."
        )
    _db_url = (os.getenv("DATABASE_URL") or "").strip()
    _db_components_configured = bool((os.getenv("DATABASE_NAME") or "").strip())
    if not _db_url.startswith(("postgres://", "postgresql://")) and not _db_components_configured:
        raise ImproperlyConfigured(
            "Configure DATABASE_URL or DATABASE_NAME/USER/PASSWORD/HOST/PORT for PostgreSQL when DEBUG=0."
        )

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "apps.auth_security.apps.AuthSecurityConfig",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_htmx",
    "storages",
    "apps.accounts",
    "apps.academic_operations",
    "apps.workflows",
    "apps.artifacts",
    "apps.catalog",
    "apps.course_workspace.apps.CourseWorkspaceConfig",
    "apps.dashboard",
    "apps.advising",
    "apps.cdp_builder",
    "apps.platform_ai.apps.PlatformAiConfig",
    "apps.exam_moderation",
    "apps.course_audit",
    "apps.final_results",
    "apps.department_resources",
    "apps.certificates",
    "apps.final_year_projects",
    "apps.observatory.apps.ObservatoryConfig",
    "apps.ejada.apps.EjadaConfig",
    "apps.exams_invigilation.apps.ExamsInvigilationConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "apps.auth_security.middleware.MandatoryMFAEnrollmentMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
]

ROOT_URLCONF = "utascompanion.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "django.template.context_processors.csrf",
                "apps.dashboard.context_processors.dashboard_context",
            ],
        },
    },
]

WSGI_APPLICATION = "utascompanion.wsgi.application"
ASGI_APPLICATION = "utascompanion.asgi.application"

_database_url = (os.getenv("DATABASE_URL") or "").strip()
_database_name = (os.getenv("DATABASE_NAME") or "").strip()
if _database_url:
    DATABASES = {
        "default": dj_database_url.config(
            default=_database_url,
            conn_max_age=600,
        )
    }
elif _database_name:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": _database_name,
            "USER": os.getenv("DATABASE_USER", "utas_companion"),
            "PASSWORD": os.getenv("DATABASE_PASSWORD", ""),
            "HOST": os.getenv("DATABASE_HOST", "db"),
            "PORT": os.getenv("DATABASE_PORT", "5432"),
            "CONN_MAX_AGE": 600,
        }
    }
else:
    DATABASES = {
        "default": dj_database_url.config(
            default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
            conn_max_age=600,
        )
    }

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.BCryptSHA256PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "apps.auth_security.validators.PwnedPasswordValidator"},
]

# --- Authentication security (AUTH-SEC-1) ---
AUTH_SECURITY_ENABLED = os.getenv("AUTH_SECURITY_ENABLED", "1") == "1"
AUTH_SECURITY_HASH_KEY = os.getenv("AUTH_SECURITY_HASH_KEY", "").strip()
AUTH_SECURITY_FAILURE_WINDOW_MINUTES = int(os.getenv("AUTH_SECURITY_FAILURE_WINDOW_MINUTES", "15"))
AUTH_SECURITY_USERNAME_FAILURE_LIMIT = int(os.getenv("AUTH_SECURITY_USERNAME_FAILURE_LIMIT", "5"))
AUTH_SECURITY_IP_FAILURE_LIMIT = int(os.getenv("AUTH_SECURITY_IP_FAILURE_LIMIT", "20"))
AUTH_SECURITY_LOCKOUT_MINUTES = int(os.getenv("AUTH_SECURITY_LOCKOUT_MINUTES", "15"))
AUTH_SECURITY_PROGRESSIVE_LOCKOUT = os.getenv("AUTH_SECURITY_PROGRESSIVE_LOCKOUT", "1") == "1"
AUTH_SECURITY_PWNED_PASSWORD_CHECK_ENABLED = os.getenv("AUTH_SECURITY_PWNED_PASSWORD_CHECK_ENABLED", "0") == "1"
AUTH_SECURITY_PWNED_PASSWORD_TIMEOUT = float(os.getenv("AUTH_SECURITY_PWNED_PASSWORD_TIMEOUT", "5"))
AUTH_SECURITY_MFA_ENABLED = os.getenv("AUTH_SECURITY_MFA_ENABLED", "1") == "1"
AUTH_SECURITY_MFA_ISSUER = os.getenv("AUTH_SECURITY_MFA_ISSUER", "UTAS Companion")
AUTH_SECURITY_MFA_RECOVERY_CODE_COUNT = int(os.getenv("AUTH_SECURITY_MFA_RECOVERY_CODE_COUNT", "8"))
AUTH_SECURITY_MFA_REQUIRED_FOR_SUPERUSERS = os.getenv("AUTH_SECURITY_MFA_REQUIRED_FOR_SUPERUSERS", "0") == "1"
AUTH_SECURITY_MFA_REQUIRED_FOR_STAFF = os.getenv("AUTH_SECURITY_MFA_REQUIRED_FOR_STAFF", "0") == "1"
AUTH_SECURITY_MFA_REQUIRED_FOR_ALL_USERS = os.getenv("AUTH_SECURITY_MFA_REQUIRED_FOR_ALL_USERS", "0") == "1"

# Email OTP (AUTH-SEC-4) — SMTP via Django EMAIL_* settings (env-based, not stored in DB)
AUTH_SECURITY_EMAIL_OTP_ENABLED = os.getenv("AUTH_SECURITY_EMAIL_OTP_ENABLED", "0") == "1"
AUTH_SECURITY_EMAIL_OTP_LOGIN_ENABLED = os.getenv("AUTH_SECURITY_EMAIL_OTP_LOGIN_ENABLED", "0") == "1"
AUTH_SECURITY_EMAIL_OTP_PASSWORD_RESET_ENABLED = (
    os.getenv("AUTH_SECURITY_EMAIL_OTP_PASSWORD_RESET_ENABLED", "1") == "1"
)
AUTH_SECURITY_EMAIL_OTP_TTL_SECONDS = int(os.getenv("AUTH_SECURITY_EMAIL_OTP_TTL_SECONDS", "600"))
AUTH_SECURITY_EMAIL_OTP_LENGTH = int(os.getenv("AUTH_SECURITY_EMAIL_OTP_LENGTH", "6"))
AUTH_SECURITY_EMAIL_OTP_MAX_ATTEMPTS = int(os.getenv("AUTH_SECURITY_EMAIL_OTP_MAX_ATTEMPTS", "5"))
AUTH_SECURITY_EMAIL_OTP_RESEND_COOLDOWN_SECONDS = int(
    os.getenv("AUTH_SECURITY_EMAIL_OTP_RESEND_COOLDOWN_SECONDS", "60")
)
AUTH_SECURITY_EMAIL_OTP_DAILY_LIMIT_PER_USER = int(
    os.getenv("AUTH_SECURITY_EMAIL_OTP_DAILY_LIMIT_PER_USER", "10")
)
AUTH_SECURITY_EMAIL_OTP_DAILY_LIMIT_PER_IP = int(
    os.getenv("AUTH_SECURITY_EMAIL_OTP_DAILY_LIMIT_PER_IP", "30")
)

EMAIL_BACKEND = os.getenv(
    "EMAIL_BACKEND",
    "django.core.mail.backends.console.EmailBackend",
)
EMAIL_HOST = os.getenv("EMAIL_HOST", "")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "1") == "1"
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "no-reply@utascompanion.com")
SERVER_EMAIL = os.getenv("SERVER_EMAIL", DEFAULT_FROM_EMAIL)

# Session / CSRF cookies (env-controlled for local HTTP dev)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = os.getenv("SESSION_COOKIE_SAMESITE", "Lax")
CSRF_COOKIE_HTTPONLY = os.getenv("CSRF_COOKIE_HTTPONLY", "1") == "1"
CSRF_COOKIE_SAMESITE = os.getenv("CSRF_COOKIE_SAMESITE", "Lax")
CSRF_FAILURE_VIEW = "apps.dashboard.views.csrf_failure"
if DEBUG or _IS_TEST_SETTINGS:
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "0") == "1"
    CSRF_COOKIE_SECURE = os.getenv("CSRF_COOKIE_SECURE", "0") == "1"
    SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "0"))
else:
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "1") == "1"
    CSRF_COOKIE_SECURE = os.getenv("CSRF_COOKIE_SECURE", "1") == "1"
    SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "31536000"))

LANGUAGE_CODE = "en-us"
# Timezone for CDP creation timestamps and all datetime handling.
# Set TIME_ZONE env var when deploying (e.g. Asia/Muscat, America/New_York).
TIME_ZONE = os.getenv("TIME_ZONE", "Asia/Muscat")
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_STORAGE = "whitenoise.storage.CompressedManifestStaticFilesStorage"

MEDIA_URL = os.getenv("MEDIA_URL", "/media/")
# Render persistent disk: set MEDIA_ROOT=/var/data/media (see docs/deployment-render.md)
_media_root_env = os.getenv("MEDIA_ROOT")
if _media_root_env:
    MEDIA_ROOT = Path(_media_root_env)
else:
    MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

 # CDP Builder: HMAC key for signing approved CDP JSON (set in production)
CDP_APPROVAL_HMAC_KEY = os.getenv("CDP_APPROVAL_HMAC_KEY", "dev-insecure-hmac-key")

# CDP (and future forms): path to .docx template for export. Relative to BASE_DIR or absolute.
# Place placeholders like {{ course_code }} in the template; see docs/cdp_docx_placeholders.md
CDP_DOCX_TEMPLATE_PATH = os.getenv("CDP_DOCX_TEMPLATE_PATH", "media/cdp_templates/cdp_template.docx")

# Exam Moderation: Moderation Form .docx for test export (relative to BASE_DIR or absolute).
EXAM_MODERATION_MODERATION_FORM_DOCX_TEMPLATE_PATH = os.getenv(
    "EXAM_MODERATION_MODERATION_FORM_DOCX_TEMPLATE_PATH",
    "media/exam_moderation_templates/moderation_form_template.docx",
)

# Exam Moderation: ToS .docx export template (relative to BASE_DIR or absolute).
EXAM_MODERATION_TOS_DOCX_TEMPLATE_PATH = os.getenv(
    "EXAM_MODERATION_TOS_DOCX_TEMPLATE_PATH",
    "media/exam_moderation_templates/tos_template.docx",
)

# Exam Moderation: exam envelope / attendance / door list templates directory.
EXAM_MODERATION_EXAM_FORMS_TEMPLATE_DIR = os.getenv(
    "EXAM_MODERATION_EXAM_FORMS_TEMPLATE_DIR",
    "media/exam_moderation_templates/exam forms",
)

# Course Audit: Word template for Course Audit Form export (relative to BASE_DIR or absolute).
COURSE_AUDIT_FORM_DOCX_TEMPLATE_PATH = os.getenv(
    "COURSE_AUDIT_FORM_DOCX_TEMPLATE_PATH",
    "media/course_audit_templates/course_audit_form_template.docx",
)

# Course Grade Analysis: official Student Marks Report DOCX (relative to BASE_DIR or absolute).
# Runtime resolver falls back to media/final_results/merged_report.docx.docx when absent.
FINAL_RESULTS_OFFICIAL_SMR_TEMPLATE = os.getenv(
    "FINAL_RESULTS_OFFICIAL_SMR_TEMPLATE",
    "media/final_results/student_marks_report_official.docx",
)

# Final Year Projects: Approved titles export (.docx). Relative to BASE_DIR or absolute.
FYP_APPROVED_TITLES_DOCX_TEMPLATE_PATH = os.getenv(
    "FYP_APPROVED_TITLES_DOCX_TEMPLATE_PATH",
    "media/fyp_templates/CE_FYP_Approved_Titles_DOCX_Template.docx",
)

# Advising: Advisory File Audit Form export (Phase 2A). Relative to BASE_DIR or absolute.
ADVISORY_AUDIT_DOCX_TEMPLATE_PATH = os.getenv(
    "ADVISORY_AUDIT_DOCX_TEMPLATE_PATH",
    "media/advising_templates/UTAS_advisory_file_audit_placeholder_template.docx",
)

# Phase 2 (narrow): supervisor assignment + two-slot proposal tasks (default off).
FYP_ENABLE_SUPERVISOR_PROPOSALS = os.getenv("FYP_ENABLE_SUPERVISOR_PROPOSALS", "0") == "1"

# Phase 3 (narrow): panel review + supervisor revision loop (default off; requires Phase 2).
FYP_ENABLE_PANEL_REVIEW = os.getenv("FYP_ENABLE_PANEL_REVIEW", "0") == "1"

# Phase 4 (narrow): student assignment on panel-approved proposals (default off; requires Phase 2+3).
FYP_ENABLE_STUDENT_ASSIGNMENT = os.getenv("FYP_ENABLE_STUDENT_ASSIGNMENT", "0") == "1"

# Phase 4 (narrow): HoU package submit/approve/return (default off; requires Phase 2 + proposal review path).
FYP_ENABLE_HOU_APPROVAL = os.getenv("FYP_ENABLE_HOU_APPROVAL", "0") == "1"

# Phase C5B/C5E (narrow): AI-assisted proposal review backend (mock default; platform_ai optional).
FYP_ENABLE_AI_PROPOSAL_REVIEW = os.getenv("FYP_ENABLE_AI_PROPOSAL_REVIEW", "0") == "1"

# Phase C5B (narrow): Level Project Coordinator official proposal decision (default off).
FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW = os.getenv("FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", "0") == "1"

# When true, coordinator decision requires a completed non-stale AI-assisted review.
FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION = (
    os.getenv("FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION", "0") == "1"
)

# Current-state DOCX export for FYP templates (default off; independent of advanced workflow).
FYP_ENABLE_DOCX_EXPORT = os.getenv("FYP_ENABLE_DOCX_EXPORT", "0") == "1"

# Full legacy FYP workflow: HoU queue, legacy per-proposal paths, etc. (default off).
FYP_ENABLE_ADVANCED_WORKFLOW = os.getenv("FYP_ENABLE_ADVANCED_WORKFLOW", "0") == "1"

# Superuser-only destructive purge of test/legacy FYP cycles (default on when DEBUG).
_fyp_purge_env = os.getenv("FYP_ENABLE_SUPERUSER_CYCLE_PURGE")
if _fyp_purge_env is not None:
    FYP_ENABLE_SUPERUSER_CYCLE_PURGE = _fyp_purge_env == "1"
else:
    FYP_ENABLE_SUPERUSER_CYCLE_PURGE = DEBUG

# Institutional current semester for FYP auto-create → AcademicTermSequence.semester_number.
_raw_fyp_sem = os.getenv("FYP_CURRENT_SEMESTER_NUMBER", "").strip()
FYP_CURRENT_SEMESTER_NUMBER = int(_raw_fyp_sem) if _raw_fyp_sem.isdigit() else None

# OpenRouter / AI review configuration
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
OPENROUTER_API_BASE_URL = os.getenv("OPENROUTER_API_BASE_URL", "https://openrouter.ai/api/v1")
OPENROUTER_SITE_URL = os.getenv("OPENROUTER_SITE_URL", "http://localhost:8000")
# CDP AI review (Phase AI-5A): dedicated OpenAI model/timeout for multi-stage CDP review jobs.
# Must be an OpenAI Chat Completions model id (not an OpenRouter slug like vendor/model:free).
_cdp_ai_review_model_env = (os.getenv("CDP_AI_REVIEW_MODEL") or "").strip()
_platform_ai_model = (os.getenv("PLATFORM_AI_MODEL") or "gpt-4o-mini").strip() or "gpt-4o-mini"
if _cdp_ai_review_model_env and "/" in _cdp_ai_review_model_env:
    CDP_AI_REVIEW_MODEL = _platform_ai_model
else:
    CDP_AI_REVIEW_MODEL = _cdp_ai_review_model_env or _platform_ai_model or "gpt-4.1"
CDP_AI_REVIEW_TIMEOUT = int(os.getenv("CDP_AI_REVIEW_TIMEOUT", "120"))
# The Observatory: OpenAI Chat Completions only (no OpenRouter for this module).
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
AI_DEMO_MODE = _env_bool("AI_DEMO_MODE")
BUILD_WEEK_DEMO_MODE = _env_bool("BUILD_WEEK_DEMO_MODE")
OBSERVATORY_OPENAI_MODEL = os.getenv("OBSERVATORY_OPENAI_MODEL", "gpt-4o-mini")
OBSERVATORY_OPENAI_TIMEOUT = int(os.getenv("OBSERVATORY_OPENAI_TIMEOUT", "60"))
# Display-only staleness threshold for Observatory AI brief status (Phase AI-6F); does not trigger scans.
OBSERVATORY_AI_BRIEF_STALE_DAYS = int(os.getenv("OBSERVATORY_AI_BRIEF_STALE_DAYS", "7"))
# Superuser bulk AI brief enqueue cap (Phase AI-6G); server-side limit only — no automatic scans.
OBSERVATORY_BULK_SCAN_LIMIT = int(os.getenv("OBSERVATORY_BULK_SCAN_LIMIT", "10"))
# Shared OpenAI-first client (``apps.platform_ai``) for future module migration; Observatory keeps its own client for now.
PLATFORM_AI_MODEL = os.getenv("PLATFORM_AI_MODEL", "gpt-4o-mini")
PLATFORM_AI_TIMEOUT = int(os.getenv("PLATFORM_AI_TIMEOUT", "60"))
# Phase C5E / REAL-H1: FYP proposal AI review provider (mock default; platform_ai when configured).
# Invalid values are preserved and rejected at runtime by ai_review_provider (not silently coerced to mock).
FYP_AI_REVIEW_PROVIDER = (os.getenv("FYP_AI_REVIEW_PROVIDER", "mock") or "mock").strip().lower()
FYP_AI_MODEL = (os.getenv("FYP_AI_MODEL") or PLATFORM_AI_MODEL).strip() or PLATFORM_AI_MODEL
FYP_AI_TIMEOUT = int(os.getenv("FYP_AI_TIMEOUT", str(PLATFORM_AI_TIMEOUT)))
FYP_AI_MAX_PREVIOUS_PROJECT_MATCHES = int(os.getenv("FYP_AI_MAX_PREVIOUS_PROJECT_MATCHES", "5"))
FYP_AI_INCLUDE_PREVIOUS_PROJECTS_LOOKBACK = int(
    os.getenv("FYP_AI_INCLUDE_PREVIOUS_PROJECTS_LOOKBACK", "4")
)
# Phase C6F: FYP report review AI (mock default; platform_ai when configured).
_fyp_report_review_ai_provider = (
    os.getenv("FYP_REPORT_REVIEW_AI_PROVIDER", "mock") or "mock"
).strip().lower()
FYP_REPORT_REVIEW_AI_PROVIDER = (
    _fyp_report_review_ai_provider
    if _fyp_report_review_ai_provider in ("mock", "platform_ai")
    else "mock"
)
FYP_REPORT_REVIEW_AI_MODEL = (
    os.getenv("FYP_REPORT_REVIEW_AI_MODEL") or FYP_AI_MODEL
).strip() or FYP_AI_MODEL
FYP_REPORT_REVIEW_AI_TIMEOUT = int(
    os.getenv("FYP_REPORT_REVIEW_AI_TIMEOUT", str(FYP_AI_TIMEOUT))
)
FYP_REPORT_REVIEW_MAX_TEXT_CHARS = max(
    1000, int(os.getenv("FYP_REPORT_REVIEW_MAX_TEXT_CHARS", "120000"))
)
# Course Audit AI (CA-AI-2B): OpenAI via apps.platform_ai — not OpenRouter.
# If COURSE_AUDIT_AI_MODEL looks like an OpenRouter slug (contains "/"), fall back to PLATFORM_AI_MODEL.
_ca_ai_model_raw = (os.getenv("COURSE_AUDIT_AI_MODEL") or "").strip()
if _ca_ai_model_raw and "/" in _ca_ai_model_raw:
    COURSE_AUDIT_AI_MODEL = (os.getenv("PLATFORM_AI_MODEL") or "gpt-4o-mini").strip() or "gpt-4o-mini"
elif _ca_ai_model_raw:
    COURSE_AUDIT_AI_MODEL = _ca_ai_model_raw
else:
    COURSE_AUDIT_AI_MODEL = (os.getenv("PLATFORM_AI_MODEL") or "gpt-4o-mini").strip() or "gpt-4o-mini"
COURSE_AUDIT_AI_TIMEOUT = int(os.getenv("COURSE_AUDIT_AI_TIMEOUT", "180"))
# Course Audit AI — large material coverage (CA-AI-2C): deterministic chunking + chunk-map batches.
COURSE_AUDIT_AI_CHUNK_CHARS = max(500, int(os.getenv("COURSE_AUDIT_AI_CHUNK_CHARS", "7000")))
COURSE_AUDIT_AI_CHUNK_OVERLAP_CHARS = max(0, int(os.getenv("COURSE_AUDIT_AI_CHUNK_OVERLAP_CHARS", "600")))
COURSE_AUDIT_AI_MAX_CHUNKS_PER_FILE = max(1, int(os.getenv("COURSE_AUDIT_AI_MAX_CHUNKS_PER_FILE", "40")))
COURSE_AUDIT_AI_MAX_CHUNKS_PER_JOB = max(1, int(os.getenv("COURSE_AUDIT_AI_MAX_CHUNKS_PER_JOB", "120")))
COURSE_AUDIT_AI_CHUNK_BATCH_SIZE = max(1, int(os.getenv("COURSE_AUDIT_AI_CHUNK_BATCH_SIZE", "5")))
# Course Audit AI — direct source-rich review (CA-AI-3A): max extracted chars sent to final model.
COURSE_AUDIT_AI_DIRECT_MAX_CHARS = max(10_000, int(os.getenv("COURSE_AUDIT_AI_DIRECT_MAX_CHARS", "70000")))
# Advising AI (Phase AI-7B): OpenAI via apps.platform_ai — not OpenRouter.
_adv_ai_model_raw = (os.getenv("ADVISING_AI_MODEL") or "").strip()
if _adv_ai_model_raw and "/" in _adv_ai_model_raw:
    ADVISING_AI_MODEL = (os.getenv("PLATFORM_AI_MODEL") or "gpt-4o-mini").strip() or "gpt-4o-mini"
elif _adv_ai_model_raw:
    ADVISING_AI_MODEL = _adv_ai_model_raw
else:
    ADVISING_AI_MODEL = (os.getenv("PLATFORM_AI_MODEL") or "gpt-4o-mini").strip() or "gpt-4o-mini"
ADVISING_AI_TIMEOUT = int(os.getenv("ADVISING_AI_TIMEOUT", "120"))
ADVISING_AI_MAX_TRANSCRIPT_CHARS = max(2000, int(os.getenv("ADVISING_AI_MAX_TRANSCRIPT_CHARS", "12000")))

# Staff login from config YAML (lecturers list); path relative to BASE_DIR or absolute
# Default to legacy Streamlit config so staff list works without extra setup
STAFF_CONFIG_PATH = os.getenv("STAFF_CONFIG_PATH", "legacy/streamlit/config.yaml")
AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "apps.accounts.backends.StaffProfileBackend",
    "apps.accounts.backends.StaffConfigBackend",
]
LOGIN_REDIRECT_URL = "dashboard_home"
LOGIN_URL = "login"
LOGOUT_REDIRECT_URL = "login"

# Celery (optional; no app tasks require a worker for HTTP — first Render deploy is web + Postgres only)
CELERY_BROKER_URL = os.getenv(
    "CELERY_BROKER_URL",
    os.getenv("REDIS_URL", "redis://localhost:6379/0"),
)
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", CELERY_BROKER_URL)
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = 60 * 15
# When 1, transcript import runs full AI analysis in the web process (slow; use only without a Celery worker).
# Default 0: enqueue analyze_advising_profile_task per profile so the upload returns after parsing + DB work only.
ADVISING_ANALYSIS_SYNCHRONOUS_ON_IMPORT = os.getenv("ADVISING_ANALYSIS_SYNCHRONOUS_ON_IMPORT", "0") == "1"
# Transcript ZIP: latest semester must be within ADVISING_IMPORT_MAX_SEMESTER_GAP steps of the **anchor** term
# (latest catalog term in the current calendar year — not the farthest future seeded year). Optional override:
# ADVISING_IMPORT_ANCHOR_TERM_LABEL=2026 Spring
ADVISING_IMPORT_REQUIRE_MY_ADVISEE_ROSTER = os.getenv("ADVISING_IMPORT_REQUIRE_MY_ADVISEE_ROSTER", "1") == "1"
ADVISING_IMPORT_VALIDATE_LATEST_SEMESTER = os.getenv("ADVISING_IMPORT_VALIDATE_LATEST_SEMESTER", "1") == "1"
ADVISING_IMPORT_MAX_SEMESTER_GAP = max(0, int(os.getenv("ADVISING_IMPORT_MAX_SEMESTER_GAP", "12")))
ADVISING_IMPORT_ANCHOR_TERM_LABEL = os.getenv("ADVISING_IMPORT_ANCHOR_TERM_LABEL", "").strip()
# Optional explicit floor (semester sequence number). Empty = use gap rule only.
_raw_min_sem = os.getenv("ADVISING_IMPORT_MIN_LATEST_SEMESTER_NUMBER", "").strip()
ADVISING_IMPORT_MIN_LATEST_SEMESTER_NUMBER = int(_raw_min_sem) if _raw_min_sem.isdigit() else None

# Ejada: institutional current semester for one-click cycle start (AcademicTermSequence.semester_number).
# Unset = fail closed; admin must configure per deployment.
_raw_ejada_sem = os.getenv("EJADA_CURRENT_SEMESTER_NUMBER", "").strip()
EJADA_CURRENT_SEMESTER_NUMBER = int(_raw_ejada_sem) if _raw_ejada_sem.isdigit() else None

# Legacy env names kept for compatibility; Advising AI no longer calls OpenRouter.
ADVISING_AI_OPENROUTER_TIMEOUT = int(os.getenv("ADVISING_AI_OPENROUTER_TIMEOUT", "60"))
ADVISING_AI_MAX_MODEL_ATTEMPTS = max(1, int(os.getenv("ADVISING_AI_MAX_MODEL_ATTEMPTS", "1")))
# Cap rule rows embedded in the advising AI JSON bundle (large evaluations inflate tokens and latency).
ADVISING_AI_MAX_RULE_RESULTS_IN_BUNDLE = max(1, int(os.getenv("ADVISING_AI_MAX_RULE_RESULTS_IN_BUNDLE", "40")))
# If True, Celery revoke() also SIGKILLs the worker child (prefork); use only when workers are dedicated.
ADVISING_AI_CELERY_REVOKE_TERMINATE = os.getenv("ADVISING_AI_CELERY_REVOKE_TERMINATE", "0") == "1"
ADVISING_PUBLIC_SIGN_TOKEN_TTL_DAYS = max(1, int(os.getenv("ADVISING_PUBLIC_SIGN_TOKEN_TTL_DAYS", "14")))

# HTTPS / proxy (Render terminates TLS)
if not DEBUG and not _IS_TEST_SETTINGS:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    USE_X_FORWARDED_HOST = True
    SECURE_SSL_REDIRECT = os.getenv("SECURE_SSL_REDIRECT", "1") == "1"
    SECURE_HSTS_INCLUDE_SUBDOMAINS = os.getenv("SECURE_HSTS_INCLUDE_SUBDOMAINS", "1") == "1"
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"

# Optional S3 storage (later)
USE_S3 = os.getenv("USE_S3", "0") == "1"
if USE_S3:
    STORAGES = {
        "default": {
            "BACKEND": "storages.backends.s3.S3Storage",
        },
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
        },
    }
    AWS_ACCESS_KEY_ID = os.getenv("AWS_ACCESS_KEY_ID")
    AWS_SECRET_ACCESS_KEY = os.getenv("AWS_SECRET_ACCESS_KEY")
    AWS_STORAGE_BUCKET_NAME = os.getenv("AWS_STORAGE_BUCKET_NAME")
    AWS_S3_ENDPOINT_URL = os.getenv("AWS_S3_ENDPOINT_URL")
    AWS_S3_REGION_NAME = os.getenv("AWS_S3_REGION_NAME", "auto")
    AWS_QUERYSTRING_AUTH = True
