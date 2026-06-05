"""AUTH-SEC-4.1: email OTP production readiness and test email."""

import json

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.auth_security.email_readiness import get_email_otp_readiness
from apps.auth_security.email_test import send_security_test_email
from apps.auth_security.models import AuthSecurityEvent
from apps.workflows.models import AuditLog

User = get_user_model()

SMTP_READY = {
    "EMAIL_BACKEND": "django.core.mail.backends.smtp.EmailBackend",
    "EMAIL_HOST": "smtp.example.com",
    "EMAIL_PORT": 587,
    "EMAIL_USE_TLS": True,
    "EMAIL_HOST_USER": "no-reply@utascompanion.com",
    "EMAIL_HOST_PASSWORD": "secret-smtp-pass",
    "DEFAULT_FROM_EMAIL": "no-reply@utascompanion.com",
    "EMAIL_BACKEND_FOR_TESTS": "django.core.mail.backends.locmem.EmailBackend",
}


@override_settings(**{**SMTP_READY, "EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend"})
class EmailReadinessTests(TestCase):
    def test_incomplete_when_smtp_missing(self):
        with self.settings(EMAIL_HOST="", EMAIL_HOST_PASSWORD="", AUTH_SECURITY_EMAIL_OTP_ENABLED=True):
            readiness = get_email_otp_readiness()
        self.assertFalse(readiness["smtp_config_complete"])
        self.assertIn("SMTP configuration is incomplete", readiness["warnings"][0])

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
        EMAIL_HOST="smtp.example.com",
        EMAIL_PORT=587,
        EMAIL_HOST_USER="user@example.com",
        EMAIL_HOST_PASSWORD="pw",
        DEFAULT_FROM_EMAIL="no-reply@utascompanion.com",
    )
    def test_complete_when_smtp_present(self):
        readiness = get_email_otp_readiness()
        self.assertTrue(readiness["smtp_config_complete"])
        self.assertTrue(readiness["email_host_password_configured"])

    def test_password_never_in_readiness(self):
        with self.settings(EMAIL_HOST_PASSWORD="top-secret-smtp"):
            readiness = get_email_otp_readiness()
        blob = json.dumps(readiness)
        self.assertNotIn("top-secret-smtp", blob)
        self.assertTrue(readiness["email_host_password_configured"])

    @override_settings(
        AUTH_SECURITY_EMAIL_OTP_ENABLED=False,
        AUTH_SECURITY_EMAIL_OTP_LOGIN_ENABLED=True,
    )
    def test_login_flag_without_master_warns(self):
        readiness = get_email_otp_readiness()
        self.assertTrue(
            any("LOGIN_ENABLED" in w and "ENABLED is off" in w for w in readiness["warnings"])
        )


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    EMAIL_HOST="smtp.example.com",
    EMAIL_PORT=587,
    EMAIL_HOST_USER="no-reply@utascompanion.com",
    EMAIL_HOST_PASSWORD="pw",
    DEFAULT_FROM_EMAIL="no-reply@utascompanion.com",
)
class AuthSecurityOverviewReadinessTests(TestCase):
    def setUp(self):
        self.su = User.objects.create_superuser(
            username="ready_su",
            email="ready@example.com",
            password="x",
        )
        self.staff = User.objects.create_user(username="ready_staff", password="y")
        self.client = Client()

    def test_overview_shows_readiness_warning_when_otp_on_smtp_incomplete(self):
        with self.settings(AUTH_SECURITY_EMAIL_OTP_ENABLED=True, EMAIL_HOST=""):
            self.client.login(username="ready_su", password="x")
            resp = self.client.get(reverse("auth_security_overview"))
        self.assertContains(resp, "Email OTP readiness")
        self.assertContains(resp, "SMTP configuration is incomplete")

    def test_non_superuser_cannot_send_test_email(self):
        self.client.login(username="ready_staff", password="y")
        resp = self.client.post(reverse("auth_security_send_test_email"))
        self.assertEqual(resp.status_code, 403)


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    EMAIL_HOST="smtp.example.com",
    EMAIL_PORT=587,
    EMAIL_HOST_USER="no-reply@utascompanion.com",
    EMAIL_HOST_PASSWORD="pw",
    DEFAULT_FROM_EMAIL="no-reply@utascompanion.com",
)
class SecurityTestEmailTests(TestCase):
    def setUp(self):
        self.su = User.objects.create_superuser(
            username="test_mail_su",
            email="testmail@example.com",
            password="x",
        )
        self.client = Client()

    def test_superuser_send_test_email_success(self):
        self.client.login(username="test_mail_su", password="x")
        resp = self.client.post(reverse("auth_security_send_test_email"))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn("secret-smtp-pass", mail.outbox[0].body)
        self.assertTrue(
            AuthSecurityEvent.objects.filter(
                event_type=AuthSecurityEvent.EVENT_AUTH_EMAIL_TEST_SENT
            ).exists()
        )
        event = AuthSecurityEvent.objects.filter(
            event_type=AuthSecurityEvent.EVENT_AUTH_EMAIL_TEST_SENT
        ).latest("created_at")
        blob = json.dumps(event.metadata_json or {})
        self.assertNotIn("pw", blob)
        self.assertNotIn("testmail@example.com", blob)

    def test_missing_email_blocks_test(self):
        su = User.objects.create_superuser(username="no_email_su", email="", password="x")
        ok, msg = send_security_test_email(su, request=None)
        self.assertFalse(ok)
        self.assertIn("email address", msg.lower())
        self.assertTrue(
            AuthSecurityEvent.objects.filter(
                event_type=AuthSecurityEvent.EVENT_AUTH_EMAIL_TEST_BLOCKED
            ).exists()
        )

    def test_incomplete_smtp_blocks_test(self):
        with self.settings(EMAIL_HOST="", EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend"):
            ok, _msg = send_security_test_email(self.su, request=None)
        self.assertFalse(ok)
        self.assertTrue(
            AuthSecurityEvent.objects.filter(
                event_type=AuthSecurityEvent.EVENT_AUTH_EMAIL_TEST_BLOCKED
            ).exists()
        )

    def test_send_failure_safe_audit(self):
        from unittest.mock import patch

        with patch("apps.auth_security.email_test.send_mail", side_effect=OSError("network")):
            ok, msg = send_security_test_email(self.su, request=None)
        self.assertFalse(ok)
        self.assertNotIn("network", msg.lower())
        event = AuthSecurityEvent.objects.filter(
            event_type=AuthSecurityEvent.EVENT_AUTH_EMAIL_TEST_FAILED
        ).latest("created_at")
        self.assertEqual(event.metadata_json.get("error_category"), "OSError")
        audit = AuditLog.objects.filter(action=AuthSecurityEvent.EVENT_AUTH_EMAIL_TEST_FAILED).latest(
            "id"
        )
        self.assertNotIn("pw", json.dumps(audit.after or {}))
