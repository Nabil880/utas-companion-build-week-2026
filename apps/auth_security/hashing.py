"""Salted HMAC identifiers for auth security (no reversible storage of PII)."""

from __future__ import annotations

import hashlib
import hmac

from django.conf import settings


def _hash_key() -> str:
    dedicated = getattr(settings, "AUTH_SECURITY_HASH_KEY", "") or ""
    if dedicated.strip():
        return dedicated.strip()
    return settings.SECRET_KEY


def hash_identifier(value: str, *, namespace: str) -> str:
    if not value:
        return ""
    normalized = value.strip()
    if not normalized:
        return ""
    digest = hmac.new(
        _hash_key().encode("utf-8"),
        f"{namespace}:{normalized}".encode("utf-8"),
        hashlib.sha256,
    )
    return digest.hexdigest()


def hash_username(username: str) -> str:
    return hash_identifier(username.strip().lower(), namespace="username")


def hash_ip(ip: str) -> str:
    return hash_identifier(ip, namespace="ip")


def hash_user_agent(user_agent: str) -> str:
    return hash_identifier(user_agent[:512], namespace="user_agent")


def hash_email(email: str) -> str:
    return hash_identifier(email.strip().lower(), namespace="email")
