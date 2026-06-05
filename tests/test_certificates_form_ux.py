"""Guided certificate creation (type → category → scoped form) and validation."""

from __future__ import annotations

from datetime import date

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.certificates.certificate_catalog import (
    APPRECIATION_CATEGORIES_ORDERED,
    PARTICIPATION_CATEGORIES_ORDERED,
    get_category_entry,
    resolve_docx_template_slug,
)
from apps.certificates.certificate_docx import select_template_slug
from apps.certificates.models import CertificateRecipient, CertificateRequest

User = get_user_model()

U = "Computer Engineering"
DEPT = "Engineering & Technology"


class CertificatesFormUxTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hr, _ = Role.objects.get_or_create(key="HR", defaults={"name": "HR"})
        cls.user_hr = User.objects.create_user(
            username="ux_hr", email="uxhr@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hr,
            name="HR UX",
            email="uxhr@example.com",
            role=cls.role_hr,
            unit=U,
            department=DEPT,
        )

    def test_create_start_shows_two_certificate_types(self):
        c = Client()
        c.force_login(self.user_hr)
        r = c.get(reverse("certificates:create_start"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Appreciation")
        self.assertContains(r, "Participation")
        self.assertContains(r, reverse("certificates:create_category", kwargs={"cert_type_slug": "appreciation"}))
        self.assertContains(r, reverse("certificates:create_category", kwargs={"cert_type_slug": "participation"}))

    def test_appreciation_category_page_lists_seven_categories(self):
        c = Client()
        c.force_login(self.user_hr)
        r = c.get(reverse("certificates:create_category", kwargs={"cert_type_slug": "appreciation"}))
        self.assertEqual(r.status_code, 200)
        for cat in APPRECIATION_CATEGORIES_ORDERED:
            self.assertContains(r, get_category_entry(cat).display_label)

    def test_participation_category_page_lists_three_categories(self):
        c = Client()
        c.force_login(self.user_hr)
        r = c.get(reverse("certificates:create_category", kwargs={"cert_type_slug": "participation"}))
        self.assertEqual(r.status_code, 200)
        for cat in PARTICIPATION_CATEGORIES_ORDERED:
            self.assertContains(r, get_category_entry(cat).display_label)

    def test_wrong_type_for_category_returns_404(self):
        c = Client()
        c.force_login(self.user_hr)
        r = c.get(
            reverse(
                "certificates:create",
                kwargs={"cert_type_slug": "appreciation", "category_slug": "event_participation"},
            )
        )
        self.assertEqual(r.status_code, 404)

    def test_best_project_form_shows_project_fields_not_lecture(self):
        c = Client()
        c.force_login(self.user_hr)
        r = c.get(
            reverse(
                "certificates:create",
                kwargs={"cert_type_slug": "appreciation", "category_slug": "best_project"},
            )
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "project_title")
        self.assertContains(r, "academic_level")
        self.assertNotContains(r, "lecture_or_topic_title")

    def test_guest_speaker_form_shows_lecture_not_project_title(self):
        c = Client()
        c.force_login(self.user_hr)
        r = c.get(
            reverse(
                "certificates:create",
                kwargs={"cert_type_slug": "appreciation", "category_slug": "guest_speaker"},
            )
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "lecture_or_topic_title")
        self.assertContains(r, "Audience / target group")
        self.assertNotContains(r, "project_title")

    def test_event_participation_form_shows_role_detail_label(self):
        c = Client()
        c.force_login(self.user_hr)
        r = c.get(
            reverse(
                "certificates:create",
                kwargs={"cert_type_slug": "participation", "category_slug": "event_participation"},
            )
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Role / contribution detail")
        self.assertNotContains(r, "project_title")

    def test_industry_visit_form_lists_organization_fields(self):
        c = Client()
        c.force_login(self.user_hr)
        r = c.get(
            reverse(
                "certificates:create",
                kwargs={"cert_type_slug": "appreciation", "category_slug": "industry_visit"},
            )
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "external_organization")
        self.assertContains(r, "Organization / group name")

    def test_guest_speaker_post_missing_required_rejected(self):
        c = Client()
        c.force_login(self.user_hr)
        payload = {
            "certificate_type": CertificateRequest.CertificateType.APPRECIATION,
            "category": CertificateRequest.Category.GUEST_SPEAKER,
            "event_name": "Talk",
            # missing event_date, certificate_date, lecture_or_topic_title
            "recipients-TOTAL_FORMS": 1,
            "recipients-INITIAL_FORMS": 0,
            "recipients-MIN_NUM_FORMS": 0,
            "recipients-MAX_NUM_FORMS": 50,
            "recipients-0-title_prefix": "",
            "recipients-0-full_name": "Sam",
            "recipients-0-designation": "",
            "recipients-0-organization": "",
            "recipients-0-pronoun_style": "",
            "recipients-0-id": "",
            "recipients-0-DELETE": "",
        }
        r = c.post(
            reverse(
                "certificates:create",
                kwargs={"cert_type_slug": "appreciation", "category_slug": "guest_speaker"},
            ),
            payload,
        )
        self.assertEqual(r.status_code, 200)
        self.assertFalse(CertificateRequest.objects.filter(event_name="Talk").exists())

    def test_submit_rejects_missing_catalog_required_fields(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Incomplete",
            # missing dates + lecture
        )
        CertificateRecipient.objects.create(request=req, full_name="R", display_order=0)
        c = Client()
        c.force_login(self.user_hr)
        r = c.post(reverse("certificates:submit", args=[req.pk]))
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.DRAFT)

    def test_edit_returned_request_scoped_best_project(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.RETURNED_BY_HOU,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.BEST_PROJECT,
            event_name="Capstone fair",
            certificate_date=date(2026, 9, 1),
            academic_year="2026",
            semester=CertificateRequest.Semester.SEMESTER_1,
            academic_level=CertificateRequest.AcademicLevel.BACHELOR,
            specialization="Computer Engineering",
            project_title="Smart sensor",
        )
        CertificateRecipient.objects.create(
            request=req,
            full_name="Student A",
            recipient_type=CertificateRecipient.RecipientType.STUDENT,
            display_order=0,
        )
        c = Client()
        c.force_login(self.user_hr)
        r = c.get(reverse("certificates:edit", args=[req.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "project_title")
        self.assertNotContains(r, "lecture_or_topic_title")

    def test_select_template_slug_delegates_to_catalog_resolver(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Talk",
        )
        CertificateRecipient.objects.create(request=req, full_name="Recipient", display_order=0)
        self.assertEqual(select_template_slug(req), resolve_docx_template_slug(req))
