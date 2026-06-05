"""AUTH-SEC-2: local MFA / TOTP tests."""

import json

import pyotp
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.auth_security.mfa_crypto import decrypt_totp_secret, encrypt_totp_secret, hash_recovery_code
from apps.auth_security.mfa_services import (
    SESSION_MFA_PENDING_SECRET,
    SESSION_MFA_RECOVERY_CODES_ONCE,
    SESSION_PENDING_MFA_USER_ID,
    enable_mfa_for_user,
    generate_totp_secret,
    user_has_mfa_enabled,
    verify_totp_code,
)
from apps.auth_security.models import AuthSecurityEvent, UserMFARecoveryCode, UserMFASetting
from apps.workflows.models import AuditLog

User = get_user_model()


@override_settings(AUTH_SECURITY_MFA_ENABLED=True)
class MFASetupTests(TestCase):
    def setUp(self):
        User.objects.create_superuser(
            username="mfa_audit_admin",
            email="mfa_admin@example.com",
            password="admin-pass",
        )
        self.user = User.objects.create_user(
            username="mfa_user",
            email="mfa_user@example.com",
            password="good-pass",
        )
        self.client = Client()
        self.client.login(username="mfa_user", password="good-pass")

    def test_setup_stores_pending_secret_in_session_not_db(self):
        resp = self.client.get(reverse("mfa_setup"))
        self.assertEqual(resp.status_code, 200)
        secret = self.client.session.get(SESSION_MFA_PENDING_SECRET)
        self.assertTrue(secret)
        self.assertFalse(UserMFASetting.objects.filter(user=self.user, is_enabled=True).exists())
        self.assertContains(resp, "Manual secret key")
        self.assertContains(resp, "Advanced setup URI")
        self.assertContains(resp, "Copy manual key")
        self.assertContains(resp, "autocomplete=\"one-time-code\"")
        self.assertContains(resp, "maxlength=\"6\"")
        self.assertContains(resp, "pattern=\"[0-9]{6}\"")

    def test_valid_totp_enables_mfa_and_hashed_recovery_codes(self):
        self.client.get(reverse("mfa_setup"))
        secret = self.client.session[SESSION_MFA_PENDING_SECRET]
        code = pyotp.TOTP(secret).now()
        resp = self.client.post(reverse("mfa_setup"), {"totp_code": code})
        self.assertRedirects(resp, reverse("mfa_recovery_codes"), fetch_redirect_response=False)
        setting = UserMFASetting.objects.get(user=self.user)
        self.assertTrue(setting.is_enabled)
        self.assertNotEqual(setting.encrypted_totp_secret, secret)
        self.assertEqual(decrypt_totp_secret(setting.encrypted_totp_secret), secret)
        self.assertEqual(UserMFARecoveryCode.objects.filter(setting=setting).count(), 8)
        for row in UserMFARecoveryCode.objects.filter(setting=setting):
            self.assertEqual(len(row.code_hash), 64)

    def test_invalid_totp_does_not_enable_mfa(self):
        self.client.get(reverse("mfa_setup"))
        resp = self.client.post(reverse("mfa_setup"), {"totp_code": "000000"})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(user_has_mfa_enabled(self.user))


@override_settings(AUTH_SECURITY_MFA_ENABLED=True)
class MFALoginFlowTests(TestCase):
    def setUp(self):
        User.objects.create_superuser(
            username="mfa_audit_admin2",
            email="mfa_admin2@example.com",
            password="admin-pass",
        )
        self.user = User.objects.create_user(
            username="mfa_login_user",
            email="mfa_login@example.com",
            password="good-pass",
        )
        self.client = Client()

    def test_user_without_mfa_logs_in_normally(self):
        resp = self.client.post(
            reverse("login"),
            {"username": "mfa_login_user", "password": "good-pass"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn(SESSION_PENDING_MFA_USER_ID, self.client.session)

    def test_mfa_user_not_authenticated_before_verification(self):
        secret = generate_totp_secret()
        enable_mfa_for_user(self.user, plain_secret=secret)
        self.client.post(
            reverse("login"),
            {"username": "mfa_login_user", "password": "good-pass"},
        )
        self.assertIn(SESSION_PENDING_MFA_USER_ID, self.client.session)
        self.assertFalse(self.client.session.get("_auth_user_id"))

    def test_valid_totp_completes_login(self):
        secret = generate_totp_secret()
        enable_mfa_for_user(self.user, plain_secret=secret)
        self.client.post(
            reverse("login"),
            {"username": "mfa_login_user", "password": "good-pass"},
        )
        code = pyotp.TOTP(secret).now()
        resp = self.client.post(reverse("mfa_verify_login"), {"totp_code": code})
        self.assertEqual(resp.status_code, 302)
        self.assertIn("_auth_user_id", self.client.session)

    def test_invalid_totp_does_not_complete_login(self):
        secret = generate_totp_secret()
        enable_mfa_for_user(self.user, plain_secret=secret)
        self.client.post(
            reverse("login"),
            {"username": "mfa_login_user", "password": "good-pass"},
        )
        resp = self.client.post(reverse("mfa_verify_login"), {"totp_code": "000000"})
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_recovery_code_completes_login_and_is_consumed(self):
        secret = generate_totp_secret()
        _setting, codes = enable_mfa_for_user(self.user, plain_secret=secret)
        recovery = codes[0]
        self.client.post(
            reverse("login"),
            {"username": "mfa_login_user", "password": "good-pass"},
        )
        resp = self.client.post(reverse("mfa_verify_login"), {"recovery_code": recovery})
        self.assertEqual(resp.status_code, 302)
        row = UserMFARecoveryCode.objects.get(
            setting__user=self.user, code_hash=hash_recovery_code(recovery)
        )
        self.assertIsNotNone(row.used_at)
        self.client.logout()
        self.client.post(
            reverse("login"),
            {"username": "mfa_login_user", "password": "good-pass"},
        )
        resp2 = self.client.post(reverse("mfa_verify_login"), {"recovery_code": recovery})
        self.assertEqual(resp2.status_code, 200)

    def test_superuser_with_mfa_cannot_bypass(self):
        su = User.objects.create_superuser(
            username="mfa_su",
            email="mfa_su@example.com",
            password="su-pass",
        )
        secret = generate_totp_secret()
        enable_mfa_for_user(su, plain_secret=secret)
        self.client.post(reverse("login"), {"username": "mfa_su", "password": "su-pass"})
        self.assertIn(SESSION_PENDING_MFA_USER_ID, self.client.session)
        self.assertNotIn("_auth_user_id", self.client.session)


@override_settings(AUTH_SECURITY_MFA_ENABLED=True)
class MFASecurityTests(TestCase):
    def setUp(self):
        User.objects.create_superuser(username="mfa_sec_admin", email="a@e.com", password="x")
        self.user = User.objects.create_user(username="mfa_sec", email="s@e.com", password="p")
        self.client = Client()

    def test_audit_events_exclude_secrets_and_codes(self):
        self.client.login(username="mfa_sec", password="p")
        self.client.get(reverse("mfa_setup"))
        secret = self.client.session[SESSION_MFA_PENDING_SECRET]
        code = pyotp.TOTP(secret).now()
        self.client.post(reverse("mfa_setup"), {"totp_code": code})
        for log in AuthSecurityEvent.objects.filter(event_type__startswith="MFA_"):
            blob = json.dumps(log.metadata_json or {})
            self.assertNotIn(secret, blob)
            self.assertNotIn(code, blob)
        for log in AuditLog.objects.filter(action__startswith="MFA_"):
            blob = json.dumps({"after": log.after})
            self.assertNotIn(secret, blob)

    def test_regenerate_invalidates_old_recovery_codes(self):
        secret = generate_totp_secret()
        self.client.login(username="mfa_sec", password="p")
        _s, codes = enable_mfa_for_user(self.user, plain_secret=secret)
        old = codes[0]
        self.client.post(
            reverse("mfa_recovery_codes"),
            {"confirm_regenerate": "1"},
        )
        row = UserMFARecoveryCode.objects.get(
            setting__user=self.user, code_hash=hash_recovery_code(old)
        )
        self.assertIsNotNone(row.used_at)

    def test_disable_requires_valid_totp(self):
        secret = generate_totp_secret()
        self.client.login(username="mfa_sec", password="p")
        enable_mfa_for_user(self.user, plain_secret=secret)
        bad = self.client.post(reverse("mfa_disable"), {"verification_code": "000000"})
        self.assertEqual(bad.status_code, 200)
        self.assertTrue(user_has_mfa_enabled(self.user))
        good = self.client.post(
            reverse("mfa_disable"),
            {"verification_code": pyotp.TOTP(secret).now()},
        )
        self.assertEqual(good.status_code, 302)
        self.assertFalse(user_has_mfa_enabled(self.user))


class MFACryptoTests(TestCase):
    def test_encrypt_decrypt_roundtrip(self):
        secret = generate_totp_secret()
        enc = encrypt_totp_secret(secret)
        self.assertNotIn(secret, enc)
        self.assertEqual(decrypt_totp_secret(enc), secret)

    def test_verify_totp_code(self):
        secret = generate_totp_secret()
        code = pyotp.TOTP(secret).now()
        self.assertTrue(verify_totp_code(secret, code))
        self.assertFalse(verify_totp_code(secret, "000000"))
