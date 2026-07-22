"""AUTH-SEC-3: account security discoverability and superuser overview."""

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.auth_security.mfa_services import enable_mfa_for_user, generate_totp_secret
from apps.auth_security.models import UserMFASetting
from apps.auth_security.overview import build_auth_security_overview_context

User = get_user_model()


class AccountSecurityAccessTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="staff_sec", password="good-pass")
        self.client = Client()

    def test_anonymous_cannot_access_account_security(self):
        resp = self.client.get(reverse("account_security"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/accounts/login/", resp.url)

    def test_authenticated_user_can_access_account_security(self):
        self.client.login(username="staff_sec", password="good-pass")
        resp = self.client.get(reverse("account_security"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Account security")
        self.assertContains(resp, "Authentication protections active")


class AuthSecurityOverviewAccessTests(TestCase):
    def setUp(self):
        User.objects.create_superuser(username="su_overview", password="su-pass")
        self.staff = User.objects.create_user(username="staff_overview", password="staff-pass")
        self.client = Client()

    def test_non_superuser_gets_403_on_overview(self):
        self.client.login(username="staff_overview", password="staff-pass")
        resp = self.client.get(reverse("auth_security_overview"))
        self.assertEqual(resp.status_code, 403)

    def test_superuser_can_access_overview(self):
        self.client.login(username="su_overview", password="su-pass")
        resp = self.client.get(reverse("auth_security_overview"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Authentication security overview")


@override_settings(
    AUTH_SECURITY_USERNAME_FAILURE_LIMIT=7,
    AUTH_SECURITY_IP_FAILURE_LIMIT=42,
    AUTH_SECURITY_FAILURE_WINDOW_MINUTES=20,
    AUTH_SECURITY_LOCKOUT_MINUTES=25,
)
class AuthSecurityOverviewContentTests(TestCase):
    def setUp(self):
        User.objects.create_superuser(username="su_content", password="su-pass")
        self.client = Client()
        self.client.login(username="su_content", password="su-pass")

    def test_overview_shows_major_controls(self):
        resp = self.client.get(reverse("auth_security_overview"))
        self.assertContains(resp, "Brute-force protection")
        self.assertContains(resp, "Argon2")
        self.assertContains(resp, "MFA")
        self.assertContains(resp, "apps/auth_security/mfa_crypto.py")
        self.assertContains(resp, "Login event logging")
        self.assertContains(resp, "MFA demo readiness")

    def test_brute_force_thresholds_from_settings(self):
        resp = self.client.get(reverse("auth_security_overview"))
        self.assertContains(resp, "7")
        self.assertContains(resp, "42")
        self.assertContains(resp, "20")
        self.assertContains(resp, "25")

    def test_overview_does_not_expose_sensitive_values(self):
        from django.conf import settings

        secret = generate_totp_secret()
        enable_mfa_for_user(User.objects.get(username="su_content"), plain_secret=secret)
        recovery = "AAAA-BBBB-CCCC"
        UserMFASetting.objects.filter(user__username="su_content").update(
            encrypted_totp_secret="ENCRYPTED_BLOB_EXAMPLE"
        )

        resp = self.client.get(reverse("auth_security_overview"))
        content = resp.content.decode()
        self.assertNotIn(settings.SECRET_KEY, content)
        self.assertNotIn("good-pass", content)
        self.assertNotIn(secret, content)
        self.assertNotIn(recovery, content)
        self.assertNotIn("ENCRYPTED_BLOB_EXAMPLE", content)
        csrf_cookie = resp.cookies.get(settings.CSRF_COOKIE_NAME)
        self.assertIsNotNone(csrf_cookie)
        self.assertNotIn(csrf_cookie.value, content)

    def test_mfa_aggregate_counts(self):
        User.objects.create_user(username="mfa_on", password="x", is_active=True)
        User.objects.create_user(username="mfa_off", password="x", is_active=True)
        enable_mfa_for_user(User.objects.get(username="mfa_on"), plain_secret=generate_totp_secret())

        ctx = build_auth_security_overview_context()
        self.assertGreaterEqual(ctx["mfa_stats"]["active_users"], 3)
        self.assertGreaterEqual(ctx["mfa_stats"]["mfa_enabled"], 1)
        self.assertGreaterEqual(ctx["mfa_stats"]["mfa_not_enabled"], 1)

        resp = self.client.get(reverse("auth_security_overview"))
        self.assertContains(resp, "MFA enabled")
        self.assertContains(resp, str(ctx["mfa_stats"]["mfa_enabled"]))
