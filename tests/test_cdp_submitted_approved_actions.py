"""
CDP edit page: action buttons for SUBMITTED and APPROVED (read-only card only; no workflow logic).
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.cdp_builder.cdp_data import default_cdp_data
from apps.cdp_builder.models import CDPDocument

User = get_user_model()


class CDPSubmittedApprovedActionButtonsTests(TestCase):
    """Ensure the post-submit / approved action card shows only the intended controls."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="cdp_actions_u",
            email="cdp_actions@example.com",
            password="pw-actions-cdp",
        )
        StaffProfile.objects.create(
            user=self.user,
            name="Actions User",
            email=self.user.email,
            office="O-1",
            extension="1111",
            branch=UtasBranch.SOHAR,
        )
        self.client.login(username="cdp_actions_u", password="pw-actions-cdp")

    def _make_doc(self, status):
        return CDPDocument.objects.create(
            owner=self.user,
            course_code="ACT1",
            course_title="Actions Course",
            semester="Fall",
            academic_year="2025-26",
            status=status,
            data=default_cdp_data(),
        )

    def test_submitted_page_loads_without_clone_button(self):
        doc = self._make_doc("SUBMITTED")
        r = self.client.get(reverse("cdp_edit", args=[doc.id]))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertNotIn(reverse("cdp_clone", args=[doc.id]), html)
        self.assertNotIn(reverse("cdp_export_docx", args=[doc.id]), html)
        self.assertIn(reverse("cdp_preview", args=[doc.id]), html)
        self.assertIn("Back to list", html)

    def test_approved_page_has_docx_not_clone_or_json(self):
        doc = self._make_doc("APPROVED")
        r = self.client.get(reverse("cdp_edit", args=[doc.id]))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertNotIn(reverse("cdp_clone", args=[doc.id]), html)
        self.assertNotIn(reverse("cdp_export_approved_json", args=[doc.id]), html)
        self.assertIn(reverse("cdp_export_docx", args=[doc.id]), html)
        self.assertIn(reverse("cdp_preview", args=[doc.id]), html)
        self.assertIn("Back to list", html)
