"""AUTH-SEC-1: login hardening, lockout, password validators."""

import json
from unittest import mock

import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import Client, RequestFactory, TestCase, override_settings  # noqa: F401
from django.urls import reverse

from apps.auth_security.hashing import hash_username
from apps.auth_security.models import AuthSecurityEvent
from apps.auth_security.services import (
    GENERIC_LOGIN_FAILURE,
    LOCKOUT_MESSAGE,
    check_login_allowed,
    clear_login_counters,
    record_login_failure,
)
from apps.auth_security.validators import PwnedPasswordValidator
from apps.dashboard.audit_display import build_audit_log_display
from apps.workflows.models import AuditLog

User = get_user_model()


@override_settings(
    AUTH_SECURITY_ENABLED=True,
    AUTH_SECURITY_USERNAME_FAILURE_LIMIT=3,
    AUTH_SECURITY_IP_FAILURE_LIMIT=50,
    AUTH_SECURITY_LOCKOUT_MINUTES=1,
)
class AuthSecurityLoginTests(TestCase):
    def setUp(self):
        cache.clear()
        User.objects.create_superuser(
            username="auth_audit_admin",
            email="admin@example.com",
            password="admin-pass",
        )
        self.user = User.objects.create_user(
            username="authsec_user",
            email="authsec@example.com",
            password="good-pass",
        )
        self.client = Client()

    def test_successful_login_still_works(self):
        resp = self.client.post(
            reverse("login"),
            {"username": "authsec_user", "password": "good-pass"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(
            AuthSecurityEvent.objects.filter(
                event_type=AuthSecurityEvent.EVENT_LOGIN_SUCCESS,
                user=self.user,
            ).exists()
        )

    def test_failed_attempts_recorded(self):
        self.client.post(
            reverse("login"),
            {"username": "authsec_user", "password": "wrong"},
        )
        self.assertEqual(
            AuthSecurityEvent.objects.filter(
                event_type=AuthSecurityEvent.EVENT_LOGIN_FAILED
            ).count(),
            1,
        )

    def test_username_threshold_lockout(self):
        for _ in range(3):
            self.client.post(
                reverse("login"),
                {"username": "authsec_user", "password": "wrong"},
            )
        self.assertTrue(
            AuthSecurityEvent.objects.filter(
                event_type=AuthSecurityEvent.EVENT_LOGIN_LOCKED
            ).exists()
        )
        resp = self.client.post(
            reverse("login"),
            {"username": "authsec_user", "password": "good-pass"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Too many sign-in attempts")

    def test_locked_cannot_authenticate_until_cleared(self):
        factory = RequestFactory()
        request = factory.post("/accounts/login/")
        request.META["REMOTE_ADDR"] = "10.0.0.9"
        request.META["HTTP_USER_AGENT"] = "test-agent"
        for _ in range(3):
            record_login_failure(request, "authsec_user")
        allowed, msg = check_login_allowed(request, "authsec_user")
        self.assertFalse(allowed)
        self.assertEqual(msg, LOCKOUT_MESSAGE)
        clear_login_counters(request, "authsec_user")
        allowed, _ = check_login_allowed(request, "authsec_user")
        self.assertTrue(allowed)

    @override_settings(AUTH_SECURITY_USERNAME_FAILURE_LIMIT=50, AUTH_SECURITY_IP_FAILURE_LIMIT=2)
    def test_ip_threshold_lockout(self):
        for _ in range(2):
            self.client.post(
                reverse("login"),
                {"username": "nobody_here", "password": "x"},
            )
        resp = self.client.post(
            reverse("login"),
            {"username": "another_unknown", "password": "x"},
        )
        self.assertContains(resp, "Too many sign-in attempts", status_code=200)

    def test_generic_error_no_username_enumeration(self):
        resp_bad_user = self.client.post(
            reverse("login"),
            {"username": "no_such_user_xyz", "password": "wrong"},
        )
        resp_bad_pass = self.client.post(
            reverse("login"),
            {"username": "authsec_user", "password": "wrong"},
        )
        self.assertContains(resp_bad_user, GENERIC_LOGIN_FAILURE, status_code=200)
        self.assertContains(resp_bad_pass, GENERIC_LOGIN_FAILURE, status_code=200)
        self.assertNotContains(resp_bad_user, "no_such_user_xyz")

    @override_settings(
        AUTH_SECURITY_USERNAME_FAILURE_LIMIT=5,
        AUTH_SECURITY_IP_FAILURE_LIMIT=50,
    )
    def test_success_clears_failure_counters(self):
        from apps.auth_security.hashing import hash_username
        from apps.auth_security.services import (
            _cache_get_int,
            _fail_cache_key,
            check_login_allowed,
            record_login_failure,
            record_login_success,
        )

        request = RequestFactory().post("/accounts/login/")
        request.META["REMOTE_ADDR"] = "127.0.0.1"
        request.META["HTTP_USER_AGENT"] = "test-agent"
        record_login_failure(request, "authsec_user")
        record_login_failure(request, "authsec_user")
        allowed, _ = check_login_allowed(request, "authsec_user")
        self.assertTrue(allowed)
        record_login_success(request, "authsec_user", self.user)
        user_hash = hash_username("authsec_user")
        self.assertEqual(_cache_get_int(_fail_cache_key("user", user_hash)), 0)
        allowed, _ = check_login_allowed(request, "authsec_user")
        self.assertTrue(allowed)

    def test_passwords_never_in_event_metadata(self):
        self.client.post(
            reverse("login"),
            {"username": "authsec_user", "password": "super-secret-wrong"},
        )
        for event in AuthSecurityEvent.objects.all():
            blob = json.dumps(event.metadata_json or {})
            self.assertNotIn("super-secret-wrong", blob)
            self.assertNotIn("password", blob.lower())


class AuthSecuritySettingsTests(TestCase):
    def test_argon2_hasher_first(self):
        self.assertEqual(
            settings.PASSWORD_HASHERS[0],
            "django.contrib.auth.hashers.Argon2PasswordHasher",
        )

    def test_pbkdf2_password_still_verifies(self):
        user = User.objects.create_user(username="legacy_hash_user", password="")
        user.password = make_password("legacy-pass", hasher="pbkdf2_sha256")
        user.save()
        client = Client()
        resp = client.post(
            reverse("login"),
            {"username": "legacy_hash_user", "password": "legacy-pass"},
        )
        self.assertEqual(resp.status_code, 302)


@override_settings(AUTH_SECURITY_PWNED_PASSWORD_CHECK_ENABLED=True)
class PwnedPasswordValidatorTests(TestCase):
    def test_blocks_mocked_breached_password(self):
        import hashlib

        sha1 = hashlib.sha1(b"password").hexdigest().upper()
        prefix, suffix = sha1[:5], sha1[5:]
        mock_response = mock.Mock()
        mock_response.text = f"{suffix}:3861493\n"
        mock_response.raise_for_status = mock.Mock()
        with mock.patch(
            "apps.auth_security.validators.requests.get", return_value=mock_response
        ) as get:
            with self.assertRaises(ValidationError):
                PwnedPasswordValidator().validate("password")
            self.assertTrue(get.called)
            called_url = get.call_args[0][0]
            self.assertEqual(called_url, f"https://api.pwnedpasswords.com/range/{prefix}")
            self.assertNotIn(suffix, called_url)

    def test_fail_open_when_service_unavailable(self):
        with mock.patch(
            "apps.auth_security.validators.requests.get",
            side_effect=requests.RequestException("network down"),
        ):
            PwnedPasswordValidator().validate("UniqueSafePassword!99")
        self.assertTrue(
            AuthSecurityEvent.objects.filter(
                event_type=AuthSecurityEvent.EVENT_PASSWORD_POLICY_CHECK_UNAVAILABLE
            ).exists()
        )


class AuthSecurityAuditDisplayTests(TestCase):
    def setUp(self):
        self.actor = User.objects.create_superuser(
            username="auth_label_admin",
            email="ala@e.com",
            password="pw",
        )

    def test_login_locked_audit_label(self):
        log = AuditLog.objects.create(
            actor=self.actor,
            action="LOGIN_LOCKED",
            entity_type="AuthSecurity",
            entity_id="0",
            after={"lock_scope": "user"},
        )
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "Authentication security")
        self.assertIn("locked", d["activity_label"].lower())

    def test_password_breach_blocked_audit_label(self):
        log = AuditLog.objects.create(
            actor=self.actor,
            action="PASSWORD_BREACH_BLOCKED",
            entity_type="AuthSecurity",
            entity_id="0",
        )
        d = build_audit_log_display(log)
        self.assertIn("breach", d["activity_label"].lower())
