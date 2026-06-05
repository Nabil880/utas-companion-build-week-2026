"""
Brute-force protection and auth security event recording (AUTH-SEC-1).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone

from apps.workflows.models import AuditLog

from .hashing import hash_ip, hash_user_agent, hash_username
from .models import AuthSecurityEvent

logger = logging.getLogger(__name__)

GENERIC_LOGIN_FAILURE = "Unable to sign in with the provided credentials."
LOCKOUT_MESSAGE = (
    "Too many sign-in attempts. Please try again later or contact the system administrator."
)

_CACHE_FAIL_USER = "authsec:fail:user:{username_hash}"
_CACHE_FAIL_IP = "authsec:fail:ip:{ip_hash}"
_CACHE_LOCK_USER = "authsec:lock:user:{username_hash}"
_CACHE_LOCK_IP = "authsec:lock:ip:{ip_hash}"


def auth_security_enabled() -> bool:
    return bool(getattr(settings, "AUTH_SECURITY_ENABLED", True))


def _window_seconds() -> int:
    return max(1, int(getattr(settings, "AUTH_SECURITY_FAILURE_WINDOW_MINUTES", 15))) * 60


def _lockout_seconds() -> int:
    return max(1, int(getattr(settings, "AUTH_SECURITY_LOCKOUT_MINUTES", 15))) * 60


def _username_limit() -> int:
    return int(getattr(settings, "AUTH_SECURITY_USERNAME_FAILURE_LIMIT", 5))


def _ip_limit() -> int:
    return int(getattr(settings, "AUTH_SECURITY_IP_FAILURE_LIMIT", 20))


def _progressive_lockout() -> bool:
    return bool(getattr(settings, "AUTH_SECURITY_PROGRESSIVE_LOCKOUT", True))


def get_client_ip(request) -> str:
    forwarded = (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return (request.META.get("REMOTE_ADDR") or "").strip() or "unknown"


def _request_hashes(request, username: str) -> dict[str, str]:
    return {
        "username_hash": hash_username(username),
        "ip_hash": hash_ip(get_client_ip(request)),
        "user_agent_hash": hash_user_agent(request.META.get("HTTP_USER_AGENT", "") or ""),
    }


def _safe_metadata(**kwargs: Any) -> dict[str, Any]:
    blocked = {
        "password",
        "passwd",
        "secret",
        "token",
        "session",
        "cookie",
        "csrf",
        "code",
        "totp",
        "recovery",
        "otp",
    }
    out: dict[str, Any] = {}
    for key, value in kwargs.items():
        lower = key.lower()
        if any(b in lower for b in blocked):
            continue
        out[key] = value
    return out


def record_event(
    event_type: str,
    *,
    request,
    username: str = "",
    user=None,
    metadata: dict[str, Any] | None = None,
) -> AuthSecurityEvent:
    hashes = _request_hashes(request, username) if request else {
        "username_hash": hash_username(username) if username else "",
        "ip_hash": "",
        "user_agent_hash": "",
    }
    return AuthSecurityEvent.objects.create(
        event_type=event_type,
        username_hash=hashes["username_hash"],
        ip_hash=hashes["ip_hash"],
        user_agent_hash=hashes["user_agent_hash"],
        user=user,
        request_path=(request.path[:255] if request else ""),
        metadata_json=_safe_metadata(**(metadata or {})),
    )


def _cache_get_int(key: str) -> int:
    try:
        val = cache.get(key)
        return int(val) if val is not None else 0
    except Exception:
        return 0


def _cache_set_int(key: str, value: int, timeout: int) -> None:
    try:
        cache.set(key, value, timeout=timeout)
    except Exception:
        pass


def _cache_delete(key: str) -> None:
    try:
        cache.delete(key)
    except Exception:
        pass


def _lock_cache_key(kind: str, identifier_hash: str) -> str:
    if kind == "user":
        return _CACHE_LOCK_USER.format(username_hash=identifier_hash)
    return _CACHE_LOCK_IP.format(ip_hash=identifier_hash)


def _fail_cache_key(kind: str, identifier_hash: str) -> str:
    if kind == "user":
        return _CACHE_FAIL_USER.format(username_hash=identifier_hash)
    return _CACHE_FAIL_IP.format(ip_hash=identifier_hash)


def _cache_available() -> bool:
    try:
        cache.set("authsec:ping", 1, timeout=2)
        return cache.get("authsec:ping") == 1
    except Exception:
        return False


def _is_locked_in_cache(identifier_hash: str, kind: str) -> bool:
    key = _lock_cache_key(kind, identifier_hash)
    try:
        return bool(cache.get(key))
    except Exception:
        return False


def _db_failure_count(identifier_hash: str, *, field: str, since) -> int:
    if not identifier_hash:
        return 0
    filters = {"event_type": AuthSecurityEvent.EVENT_LOGIN_FAILED, "created_at__gte": since}
    filters[field] = identifier_hash
    return AuthSecurityEvent.objects.filter(**filters).count()


def _db_is_locked(identifier_hash: str, *, field: str) -> bool:
    if not identifier_hash:
        return False
    now = timezone.now()
    latest = (
        AuthSecurityEvent.objects.filter(
            event_type=AuthSecurityEvent.EVENT_LOGIN_LOCKED,
            **{field: identifier_hash},
        )
        .order_by("-created_at")
        .first()
    )
    if not latest or not latest.metadata_json:
        return False
    locked_until = latest.metadata_json.get("locked_until")
    if not locked_until:
        return False
    try:
        from django.utils.dateparse import parse_datetime

        until = parse_datetime(locked_until)
        if until is None:
            return False
        if timezone.is_naive(until):
            until = timezone.make_aware(until, timezone.get_current_timezone())
        return until > now
    except Exception:
        return False


def _is_locked(identifier_hash: str, kind: str, *, field: str) -> bool:
    if _is_locked_in_cache(identifier_hash, kind):
        return True
    if _cache_available():
        return False
    return _db_is_locked(identifier_hash, field=field)


def _failure_count(identifier_hash: str, kind: str, *, field: str) -> int:
    count = _cache_get_int(_fail_cache_key(kind, identifier_hash))
    if count:
        return count
    since = timezone.now() - timedelta(seconds=_window_seconds())
    return _db_failure_count(identifier_hash, field=field, since=since)


def _apply_lockout(
    request,
    *,
    username: str,
    kind: str,
    identifier_hash: str,
    field: str,
    failure_count: int,
) -> None:
    base_seconds = _lockout_seconds()
    multiplier = 1
    if _progressive_lockout() and failure_count > _username_limit():
        multiplier = min(4, 1 + (failure_count // max(_username_limit(), 1)))
    lock_seconds = base_seconds * multiplier
    locked_until = timezone.now() + timedelta(seconds=lock_seconds)
    _cache_set_int(_lock_cache_key(kind, identifier_hash), 1, lock_seconds)
    meta = _safe_metadata(
        locked_until=locked_until.isoformat(),
        failure_count=failure_count,
        lock_scope=kind,
    )
    record_event(
        AuthSecurityEvent.EVENT_LOGIN_LOCKED,
        request=request,
        username=username,
        metadata=meta,
    )
    _write_audit_log(
        "LOGIN_LOCKED",
        metadata={
            "lock_scope": kind,
            "failure_count": failure_count,
            "locked_until": locked_until.isoformat(),
        },
    )


def _write_audit_log(action: str, metadata: dict[str, Any] | None = None) -> None:
    actor = (
        get_user_model()
        .objects.filter(is_superuser=True)
        .order_by("pk")
        .first()
    )
    if not actor:
        return
    try:
        AuditLog.objects.create(
            actor=actor,
            action=action,
            entity_type="AuthSecurity",
            entity_id="0",
            after=_safe_metadata(**(metadata or {})),
        )
    except Exception:
        logger.exception("Failed to write auth security AuditLog entry")


def check_login_allowed(request, username: str) -> tuple[bool, str]:
    """
    Return (allowed, user_message_if_blocked).
    Generic messages only; never reveal whether username exists.
    """
    if not auth_security_enabled():
        return True, ""

    username = (username or "").strip()
    hashes = _request_hashes(request, username)

    for kind, h, field in (
        ("user", hashes["username_hash"], "username_hash"),
        ("ip", hashes["ip_hash"], "ip_hash"),
    ):
        if h and _is_locked(h, kind, field=field):
            record_event(
                AuthSecurityEvent.EVENT_LOGIN_BLOCKED_LOCKOUT,
                request=request,
                username=username,
                metadata=_safe_metadata(lock_scope=kind),
            )
            return False, LOCKOUT_MESSAGE

    return True, ""


def record_login_failure(request, username: str) -> None:
    if not auth_security_enabled():
        return

    username = (username or "").strip()
    hashes = _request_hashes(request, username)
    window = _window_seconds()

    record_event(
        AuthSecurityEvent.EVENT_LOGIN_FAILED,
        request=request,
        username=username,
        metadata=_safe_metadata(),
    )

    for kind, h, field, limit in (
        ("user", hashes["username_hash"], "username_hash", _username_limit()),
        ("ip", hashes["ip_hash"], "ip_hash", _ip_limit()),
    ):
        if not h:
            continue
        fail_key = _fail_cache_key(kind, h)
        cached = _cache_get_int(fail_key)
        if cached:
            count = cached + 1
        else:
            since = timezone.now() - timedelta(seconds=window)
            count = _db_failure_count(h, field=field, since=since) + 1
        _cache_set_int(fail_key, count, window)
        if count >= limit and not _is_locked(h, kind, field=field):
            _apply_lockout(
                request,
                username=username,
                kind=kind,
                identifier_hash=h,
                field=field,
                failure_count=count,
            )


def clear_login_counters(request, username: str) -> None:
    if not auth_security_enabled():
        return
    hashes = _request_hashes(request, username)
    for kind, h in (("user", hashes["username_hash"]), ("ip", hashes["ip_hash"])):
        if not h:
            continue
        _cache_delete(_fail_cache_key(kind, h))
        _cache_delete(_lock_cache_key(kind, h))


def record_login_success(request, username: str, user) -> None:
    if not auth_security_enabled():
        return
    clear_login_counters(request, username)
    record_event(
        AuthSecurityEvent.EVENT_LOGIN_SUCCESS,
        request=request,
        username=username,
        user=user,
        metadata=_safe_metadata(),
    )


def record_password_breach_blocked(request=None, *, username: str = "") -> None:
    record_event(
        AuthSecurityEvent.EVENT_PASSWORD_BREACH_BLOCKED,
        request=request,
        username=username,
        metadata=_safe_metadata(),
    )
    _write_audit_log("PASSWORD_BREACH_BLOCKED", metadata={})


def record_password_policy_blocked(request=None, *, username: str = "") -> None:
    record_event(
        AuthSecurityEvent.EVENT_PASSWORD_POLICY_BLOCKED,
        request=request,
        username=username,
        metadata=_safe_metadata(),
    )


def record_password_check_unavailable() -> None:
    AuthSecurityEvent.objects.create(
        event_type=AuthSecurityEvent.EVENT_PASSWORD_POLICY_CHECK_UNAVAILABLE,
        metadata_json=_safe_metadata(source="pwned_password_validator"),
    )
