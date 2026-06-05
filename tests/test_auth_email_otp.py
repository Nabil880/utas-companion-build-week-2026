"""AUTH-SEC-4: email OTP and password reset tests."""

import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.auth_security.email_otp import (
    SESSION_PENDING_EMAIL_OTP_USER_ID,
    create_and_send_email_otp,
    create_email_otp_challenge,
    generate_numeric_otp,
    resend_email_otp_challenge,
    verify_email_otp_challenge,
)
from apps.auth_security.models import AuthEmailOTPChallenge, AuthSecurityEvent
from apps.auth_security.overview import build_auth_security_overview_context, staff_security_context

User = get_user_model()

EMAIL_OTP_SETTINGS = {
    "AUTH_SECURITY_EMAIL_OTP_ENABLED": True,
    "AUTH_SECURITY_EMAIL_OTP_LOGIN_ENABLED": True,
    "AUTH_SECURITY_EMAIL_OTP_PASSWORD_RESET_ENABLED": True,
    "AUTH_SECURITY_EMAIL_OTP_TTL_SECONDS": 600,
    "AUTH_SECURITY_EMAIL_OTP_MAX_ATTEMPTS": 5,
    "AUTH_SECURITY_EMAIL_OTP_RESEND_COOLDOWN_SECONDS": 60,
    "AUTH_SECURITY_EMAIL_OTP_DAILY_LIMIT_PER_USER": 100,
    "AUTH_SECURITY_EMAIL_OTP_DAILY_LIMIT_PER_IP": 100,
    "EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend",
}


@override_settings(**EMAIL_OTP_SETTINGS)
class EmailOTPCryptoTests(TestCase):
    def test_otp_hash_not_plaintext_in_db(self):
        user = User.objects.create_user(
            username="otp_hash_user",
            email="otp@example.com",
            password="pass",
        )
        challenge, plain = create_email_otp_challenge(
            user,
            AuthEmailOTPChallenge.PURPOSE_PASSWORD_RESET,
        )
        self.assertEqual(len(plain), 6)
        self.assertNotEqual(challenge.otp_hash, plain)
        row = AuthEmailOTPChallenge.objects.get(pk=challenge.pk)
        self.assertNotIn(plain, row.otp_hash)


@override_settings(**EMAIL_OTP_SETTINGS)
class EmailOTPVerifyTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="otp_verify",
            email="verify@example.com",
            password="good-pass",
        )

    def test_verify_success_and_no_reuse(self):
        challenge, plain = create_email_otp_challenge(
            self.user,
            AuthEmailOTPChallenge.PURPOSE_PASSWORD_RESET,
        )
        self.assertTrue(verify_email_otp_challenge(challenge, plain))
        challenge.refresh_from_db()
        self.assertEqual(challenge.status, AuthEmailOTPChallenge.STATUS_VERIFIED)
        self.assertFalse(verify_email_otp_challenge(challenge, plain))

    def test_invalid_code_increments_attempts(self):
        challenge, _plain = create_email_otp_challenge(
            self.user,
            AuthEmailOTPChallenge.PURPOSE_PASSWORD_RESET,
        )
        self.assertFalse(verify_email_otp_challenge(challenge, "000000"))
        challenge.refresh_from_db()
        self.assertEqual(challenge.attempts_count, 1)

    def test_max_attempts_marks_failed(self):
        challenge, _plain = create_email_otp_challenge(
            self.user,
            AuthEmailOTPChallenge.PURPOSE_PASSWORD_RESET,
        )
        for _ in range(5):
            verify_email_otp_challenge(challenge, "000000")
        challenge.refresh_from_db()
        self.assertEqual(challenge.status, AuthEmailOTPChallenge.STATUS_FAILED)

    def test_expired_challenge_fails(self):
        from datetime import timedelta

        from django.utils import timezone

        challenge, plain = create_email_otp_challenge(
            self.user,
            AuthEmailOTPChallenge.PURPOSE_PASSWORD_RESET,
        )
        challenge.expires_at = timezone.now() - timedelta(seconds=1)
        challenge.save(update_fields=["expires_at"])
        self.assertFalse(verify_email_otp_challenge(challenge, plain))


@override_settings(**EMAIL_OTP_SETTINGS)
class EmailOTPResendTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="otp_resend",
            email="resend@example.com",
            password="p",
        )

    def test_resend_cooldown(self):
        challenge = create_and_send_email_otp(
            self.user,
            AuthEmailOTPChallenge.PURPOSE_PASSWORD_RESET,
        )
        plain = mail.outbox[0].body.strip().split("\n\n")[1].strip()
        from apps.auth_security.email_otp import EmailOTPSendError

        with self.assertRaises(EmailOTPSendError):
            resend_email_otp_challenge(challenge)
        challenge.refresh_from_db()
        self.assertEqual(challenge.resend_count, 0)
        self.assertTrue(verify_email_otp_challenge(challenge, plain))


@override_settings(**EMAIL_OTP_SETTINGS)
class LoginEmailOTPTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="login_otp",
            email="loginotp@example.com",
            password="good-pass",
        )
        self.no_email = User.objects.create_user(
            username="no_email_user",
            email="",
            password="good-pass",
        )
        self.client = Client()

    def test_login_step_up_not_authenticated_before_verify(self):
        self.client.post(
            reverse("login"),
            {"username": "login_otp", "password": "good-pass"},
        )
        self.assertIn(SESSION_PENDING_EMAIL_OTP_USER_ID, self.client.session)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn("good-pass", mail.outbox[0].body)

    def test_valid_otp_completes_login(self):
        self.client.post(
            reverse("login"),
            {"username": "login_otp", "password": "good-pass"},
        )
        code = mail.outbox[0].body.strip().split("\n\n")[1].strip()
        resp = self.client.post(reverse("email_otp_verify_login"), {"otp_code": code})
        self.assertEqual(resp.status_code, 302)
        self.assertIn("_auth_user_id", self.client.session)

    def test_invalid_otp_does_not_login(self):
        self.client.post(
            reverse("login"),
            {"username": "login_otp", "password": "good-pass"},
        )
        resp = self.client.post(reverse("email_otp_verify_login"), {"otp_code": "000000"})
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_user_without_email_blocked_when_login_otp_enabled(self):
        resp = self.client.post(
            reverse("login"),
            {"username": "no_email_user", "password": "good-pass"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertContains(resp, "email address on file")


@override_settings(**EMAIL_OTP_SETTINGS)
class PasswordResetFlowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="reset_user",
            email="reset@example.com",
            password="old-pass-12",
        )
        self.client = Client()

    def test_request_does_not_enumerate(self):
        resp = self.client.post(
            reverse("password_reset_request"),
            {"identifier": "unknown_user_xyz"},
        )
        self.assertEqual(resp.status_code, 302)
        follow = self.client.get(reverse("password_reset_verify"))
        self.assertIn(follow.status_code, (200, 302))

        resp2 = self.client.post(
            reverse("password_reset_request"),
            {"identifier": "reset_user"},
        )
        self.assertEqual(resp2.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)

    def test_reset_verify_and_confirm_changes_password(self):
        self.client.post(
            reverse("password_reset_request"),
            {"identifier": "reset_user"},
        )
        code = mail.outbox[0].body.strip().split("\n\n")[1].strip()
        self.client.post(reverse("password_reset_verify"), {"otp_code": code})
        resp = self.client.post(
            reverse("password_reset_confirm"),
            {"new_password": "New-secure-99", "confirm_password": "New-secure-99"},
        )
        self.assertEqual(resp.status_code, 302)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("New-secure-99"))

    def test_invalid_reset_otp_generic(self):
        self.client.post(
            reverse("password_reset_request"),
            {"identifier": "reset_user"},
        )
        resp = self.client.post(reverse("password_reset_verify"), {"otp_code": "000000"})
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("does not exist", resp.content.decode().lower())


@override_settings(**EMAIL_OTP_SETTINGS)
class EmailOTPSecurityEventTests(TestCase):
    def test_send_failure_no_otp_in_event(self):
        user = User.objects.create_user(
            username="send_fail",
            email="fail@example.com",
            password="p",
        )
        challenge, plain = create_email_otp_challenge(
            user,
            AuthEmailOTPChallenge.PURPOSE_PASSWORD_RESET,
        )
        with patch("apps.auth_security.email_otp.send_mail", side_effect=OSError("smtp down")):
            from apps.auth_security.email_otp import EmailOTPSendError, send_email_otp_challenge

            with self.assertRaises(EmailOTPSendError):
                send_email_otp_challenge(challenge, plain)
        event = AuthSecurityEvent.objects.filter(
            event_type=AuthSecurityEvent.EVENT_EMAIL_OTP_SEND_FAILED
        ).latest("created_at")
        blob = json.dumps(event.metadata_json or {})
        self.assertNotIn(plain, blob)


@override_settings(**EMAIL_OTP_SETTINGS)
class EmailOTPUIContextTests(TestCase):
    def test_account_security_shows_email_otp_posture(self):
        user = User.objects.create_user(
            username="sec_ui",
            email="ui@example.com",
            password="p",
        )
        client = Client()
        client.login(username="sec_ui", password="p")
        resp = client.get(reverse("account_security"))
        self.assertContains(resp, "Email verification")
        ctx = staff_security_context(user)
        self.assertTrue(ctx["has_email"])

    def test_overview_masked_config(self):
        User.objects.create_superuser(username="su_otp", password="x", email="su@example.com")
        client = Client()
        client.login(username="su_otp", password="x")
        resp = client.get(reverse("auth_security_overview"))
        self.assertContains(resp, "Email OTP")
        from django.conf import settings

        self.assertNotIn(settings.SECRET_KEY, resp.content.decode())
        ctx = build_auth_security_overview_context()
        self.assertIn("email_readiness", ctx)
        self.assertIn("masked_host", ctx["email_readiness"])


@override_settings(**EMAIL_OTP_SETTINGS)
class EmailOTPDailyLimitTests(TestCase):
    @override_settings(AUTH_SECURITY_EMAIL_OTP_DAILY_LIMIT_PER_USER=1)
    def test_daily_user_limit(self):
        user = User.objects.create_user(
            username="daily_lim",
            email="daily@example.com",
            password="p",
        )
        create_and_send_email_otp(user, AuthEmailOTPChallenge.PURPOSE_PASSWORD_RESET)
        from apps.auth_security.email_otp import EmailOTPSendError

        with self.assertRaises(EmailOTPSendError):
            create_and_send_email_otp(user, AuthEmailOTPChallenge.PURPOSE_PASSWORD_RESET)


class EmailOTPUnitTests(TestCase):
    def test_generate_numeric_otp_length(self):
        code = generate_numeric_otp(6)
        self.assertEqual(len(code), 6)
        self.assertTrue(code.isdigit())
