"""
HTTP integration: login behavior and authenticated dashboard access.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

User = get_user_model()


class AuthDashboardIntegrationTests(TestCase):
    def test_login_page_renders_for_anonymous_user(self):
        response = self.client.get(reverse("login"), {"next": "/"}, HTTP_HOST="localhost")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Login", html=False)

    def test_dashboard_redirects_to_login_when_anonymous(self):
        response = self.client.get(reverse("dashboard_home"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_authenticated_user_receives_dashboard(self):
        user = User.objects.create_user(
            username="phase1user",
            email="phase1@example.com",
            password="test-pass-phase1",
        )
        logged_in = self.client.login(
            username="phase1user",
            password="test-pass-phase1",
        )
        self.assertTrue(logged_in)

        response = self.client.get(reverse("dashboard_home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Dashboard", html=False)
