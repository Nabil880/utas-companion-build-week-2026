"""AUTH-SEC-5: mandatory MFA policy rollout tests."""

import json

import pyotp
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.auth_security.mfa_policy import (
    SESSION_MFA_SETUP_REQUIRED,
    mfa_required_for_user,
    mfa_rollout_compliance_stats,
    user_is_mfa_compliant,
)
from apps.auth_security.mfa_services import enable_mfa_for_user, generate_totp_secret
from apps.auth_security.models import AuthSecurityEvent
from apps.auth_security.overview import build_auth_security_overview_context
from apps.workflows.models import AuditLog

User = get_user_model()

MFA_ON = {"AUTH_SECURITY_MFA_ENABLED": True}


@override_settings(**MFA_ON)
class MFAPolicyDefaultsTests(TestCase):
    def test_defaults_allow_login_without_mfa(self):
        user = User.objects.create_user(username="free_user", password="good-pass")
        client = Client()
        resp = client.post(
            reverse("login"),
            {"username": "free_user", "password": "good-pass"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(mfa_required_for_user(user))


@override_settings(**MFA_ON, AUTH_SECURITY_MFA_REQUIRED_FOR_SUPERUSERS=True)
class SuperuserMandatoryMFATests(TestCase):
    def setUp(self):
        User.objects.create_superuser(
            username="audit_su",
            email="audit@example.com",
            password="admin-pass",
        )
        self.su = User.objects.create_superuser(
            username="policy_su",
            email="su@example.com",
            password="su-pass",
        )
        self.client = Client()

    def test_superuser_without_mfa_redirected_to_security(self):
        resp = self.client.post(
            reverse("login"),
            {"username": "policy_su", "password": "su-pass"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("_auth_user_id", self.client.session)
        self.assertTrue(self.client.session.get(SESSION_MFA_SETUP_REQUIRED))
        follow = self.client.get(reverse("dashboard_home"))
        self.assertEqual(follow.status_code, 302)
        self.assertIn("security", follow.url)

    def test_security_and_setup_allowed(self):
        self.client.post(
            reverse("login"),
            {"username": "policy_su", "password": "su-pass"},
        )
        self.assertEqual(self.client.get(reverse("account_security")).status_code, 200)
        self.assertContains(self.client.get(reverse("account_security")), "MFA required for this account")
        self.assertEqual(self.client.get(reverse("mfa_setup")).status_code, 200)

    def test_setup_completion_allows_dashboard(self):
        self.client.post(
            reverse("login"),
            {"username": "policy_su", "password": "su-pass"},
        )
        self.client.get(reverse("mfa_setup"))
        secret = self.client.session["auth_mfa_pending_totp_secret"]
        code = pyotp.TOTP(secret).now()
        self.client.post(reverse("mfa_setup"), {"totp_code": code})
        self.assertFalse(self.client.session.get(SESSION_MFA_SETUP_REQUIRED))
        resp = self.client.get(reverse("dashboard_home"))
        self.assertEqual(resp.status_code, 200)

    def test_disable_blocked_for_mandatory_superuser(self):
        secret = generate_totp_secret()
        enable_mfa_for_user(self.su, plain_secret=secret)
        self.client.login(username="policy_su", password="su-pass")
        resp = self.client.post(
            reverse("mfa_disable"),
            {"verification_code": pyotp.TOTP(secret).now()},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(
            AuthSecurityEvent.objects.filter(
                event_type=AuthSecurityEvent.EVENT_MFA_DISABLE_BLOCKED_BY_POLICY,
                user=self.su,
            ).exists()
        )
        event = AuthSecurityEvent.objects.filter(
            event_type=AuthSecurityEvent.EVENT_MFA_DISABLE_BLOCKED_BY_POLICY
        ).latest("created_at")
        blob = json.dumps(event.metadata_json or {})
        self.assertNotIn(secret, blob)


@override_settings(**MFA_ON, AUTH_SECURITY_MFA_REQUIRED_FOR_STAFF=True)
class StaffMandatoryMFATests(TestCase):
    def setUp(self):
        User.objects.create_superuser(username="su_staff", password="x")
        self.staff = User.objects.create_user(
            username="policy_staff",
            password="staff-pass",
            is_staff=True,
        )
        self.other = User.objects.create_user(username="other_user", password="other-pass")
        self.client = Client()

    def test_staff_without_mfa_restricted(self):
        self.client.post(
            reverse("login"),
            {"username": "policy_staff", "password": "staff-pass"},
        )
        resp = self.client.get(reverse("dashboard_home"))
        self.assertEqual(resp.status_code, 302)

    def test_non_staff_not_restricted(self):
        resp = self.client.post(
            reverse("login"),
            {"username": "other_user", "password": "other-pass"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.client.get(reverse("dashboard_home")).status_code, 200)


@override_settings(**MFA_ON)
class MFAEnabledLoginTests(TestCase):
    def setUp(self):
        User.objects.create_superuser(username="su_mfa", password="x")
        self.user = User.objects.create_user(username="mfa_on_user", password="good-pass")
        enable_mfa_for_user(self.user, plain_secret=generate_totp_secret())
        self.client = Client()

    @override_settings(AUTH_SECURITY_MFA_REQUIRED_FOR_SUPERUSERS=True)
    def test_enabled_mfa_uses_verify_not_setup_loop(self):
        su = User.objects.create_superuser(
            username="mfa_on_su",
            password="good-pass",
        )
        enable_mfa_for_user(su, plain_secret=generate_totp_secret())
        resp = self.client.post(
            reverse("login"),
            {"username": "mfa_on_su", "password": "good-pass"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/accounts/login/mfa/", resp.url)
        self.assertNotIn("_auth_user_id", self.client.session)


@override_settings(**MFA_ON, AUTH_SECURITY_MFA_REQUIRED_FOR_SUPERUSERS=True)
class MFAOverviewPolicyTests(TestCase):
    def setUp(self):
        User.objects.create_superuser(
            username="overview_su",
            email="ov@example.com",
            password="x",
        )
        User.objects.create_superuser(
            username="missing_mfa_su",
            email="m@example.com",
            password="y",
        )
        self.client = Client()
        self.client.login(username="overview_su", password="x")

    def test_overview_shows_rollout_stats(self):
        resp = self.client.get(reverse("auth_security_overview"))
        self.assertContains(resp, "Mandatory MFA rollout")
        stats = mfa_rollout_compliance_stats()
        self.assertGreaterEqual(stats["required_user_count"], 1)
        self.assertGreaterEqual(stats["superusers_missing_mfa"], 1)

    def test_staff_cannot_access_overview(self):
        User.objects.create_user(username="not_su", password="z", is_staff=True)
        c = Client()
        c.login(username="not_su", password="z")
        self.assertEqual(c.get(reverse("auth_security_overview")).status_code, 403)


@override_settings(**MFA_ON)
class MFAPolicyUnitTests(TestCase):
    def test_compliance_when_optional(self):
        user = User.objects.create_user(username="u1", password="p")
        self.assertTrue(user_is_mfa_compliant(user))

    def test_setup_required_audit_on_login(self):
        User.objects.create_superuser(username="audit", password="x")
        su = User.objects.create_superuser(username="needs_setup", password="p")
        with self.settings(AUTH_SECURITY_MFA_REQUIRED_FOR_SUPERUSERS=True):
            client = Client()
            client.post(reverse("login"), {"username": "needs_setup", "password": "p"})
        self.assertTrue(
            AuthSecurityEvent.objects.filter(
                event_type=AuthSecurityEvent.EVENT_MFA_SETUP_REQUIRED,
                user=su,
            ).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(action=AuthSecurityEvent.EVENT_MFA_SETUP_REQUIRED).exists()
        )
