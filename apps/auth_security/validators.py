"""Password validators for AUTH-SEC-1."""

from __future__ import annotations

import hashlib
import logging

import requests
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

from .services import record_password_breach_blocked, record_password_check_unavailable

logger = logging.getLogger(__name__)

_PWNED_RANGE_URL = "https://api.pwnedpasswords.com/range/{prefix}"


class PwnedPasswordValidator:
    """
    k-anonymity breached-password check (optional; off by default).
    Never sends the full password — only the first 5 chars of the SHA-1 hash.
    """

    def validate(self, password, user=None):
        if not bool(getattr(settings, "AUTH_SECURITY_PWNED_PASSWORD_CHECK_ENABLED", False)):
            return
        if not password:
            return

        sha1 = hashlib.sha1(password.encode("utf-8")).hexdigest().upper()
        prefix, suffix = sha1[:5], sha1[5:]
        timeout = float(getattr(settings, "AUTH_SECURITY_PWNED_PASSWORD_TIMEOUT", 5))

        try:
            response = requests.get(
                _PWNED_RANGE_URL.format(prefix=prefix),
                timeout=timeout,
                headers={"Add-Padding": "true"},
            )
            response.raise_for_status()
        except (requests.RequestException, OSError, ValueError):
            logger.warning("Pwned password API unavailable; failing open.")
            record_password_check_unavailable()
            return

        for line in response.text.splitlines():
            hash_suffix, _count = line.split(":", 1)
            if hash_suffix.strip().upper() == suffix:
                username = ""
                if user is not None:
                    username = getattr(user, "username", "") or ""
                record_password_breach_blocked(username=username)
                raise ValidationError(
                    _("This password has appeared in a known data breach. Choose a different password."),
                    code="password_breach",
                )

    def get_help_text(self):
        return _("Your password must not appear in known breach databases.")
