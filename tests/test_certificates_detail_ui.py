"""Certificate request detail page: category-aware sections and compact layout."""

from __future__ import annotations

from datetime import date

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.certificates.models import CertificateRecipient, CertificateRequest

User = get_user_model()

U = "Computer Engineering"
DEPT = "Engineering & Technology"


class CertificatesDetailUiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hr, _ = Role.objects.get_or_create(key="HR", defaults={"name": "HR"})
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.user_hr = User.objects.create_user("det_hr", "dethr@example.com", "testpass123")
        StaffProfile.objects.create(
            user=cls.user_hr,
            name="HR",
            email="dethr@example.com",
            role=cls.role_hr,
            unit=U,
            department=DEPT,
        )
        cls.user_hou = User.objects.create_user("det_hou", "dethou@example.com", "testpass123")
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU",
            email="dethou@example.com",
            role=cls.role_hou,
            unit=U,
            department=DEPT,
        )

    def test_guest_speaker_draft_hides_empty_review_record(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Annual Lecture",
            event_date=date(2026, 4, 1),
            certificate_date=date(2026, 4, 15),
            lecture_or_topic_title="Systems design",
        )
        CertificateRecipient.objects.create(
            request=req,
            full_name="Jamie",
            recipient_type=CertificateRecipient.RecipientType.STUDENT,
            display_order=0,
        )
        c = Client()
        c.force_login(self.user_hr)
        r = c.get(reverse("certificates:detail", args=[req.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "<h2>Review record</h2>", html=True)

    def test_guest_speaker_draft_no_blank_academic_section(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Talk",
            event_date=date(2026, 5, 1),
            certificate_date=date(2026, 5, 10),
            lecture_or_topic_title="Intro",
        )
        CertificateRecipient.objects.create(request=req, full_name="Alex", display_order=0)
        c = Client()
        c.force_login(self.user_hr)
        r = c.get(reverse("certificates:detail", args=[req.pk]))
        self.assertNotContains(r, "<h2>Academic & project</h2>", html=True)
        self.assertNotContains(r, "<dt>Academic year</dt>", html=True)

    def test_guest_speaker_shows_lecture_topic_when_set(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="E",
            event_date=date(2026, 6, 1),
            certificate_date=date(2026, 6, 2),
            lecture_or_topic_title="Unique Lecture Title XYZ",
        )
        CertificateRecipient.objects.create(request=req, full_name="R", display_order=0)
        c = Client()
        c.force_login(self.user_hr)
        r = c.get(reverse("certificates:detail", args=[req.pk]))
        self.assertContains(r, "Unique Lecture Title XYZ")

    def test_best_project_shows_academic_cards_when_present(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.BEST_PROJECT,
            event_name="Fair",
            certificate_date=date(2026, 7, 1),
            academic_year="2026",
            semester=CertificateRequest.Semester.SEMESTER_1,
            academic_level=CertificateRequest.AcademicLevel.BACHELOR,
            specialization="Computer Engineering",
            project_title="Capstone ABC",
        )
        CertificateRecipient.objects.create(
            request=req,
            full_name="Student",
            recipient_type=CertificateRecipient.RecipientType.STUDENT,
            display_order=0,
        )
        c = Client()
        c.force_login(self.user_hr)
        r = c.get(reverse("certificates:detail", args=[req.pk]))
        self.assertContains(r, "Capstone ABC")
        self.assertContains(r, "Computer Engineering")

    def test_review_record_visible_after_hou_approval(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.WORKSHOP_FACILITATOR,
            event_name="Lab",
            event_date=date(2026, 8, 1),
            certificate_date=date(2026, 8, 5),
            hou_reviewer=self.user_hou,
            hou_approved_at=timezone.now(),
        )
        CertificateRecipient.objects.create(request=req, full_name="R", display_order=0)
        c = Client()
        c.force_login(self.user_hr)
        r = c.get(reverse("certificates:detail", args=[req.pk]))
        self.assertContains(r, "<h2>Review record</h2>", html=True)
        self.assertContains(r, "Head of Unit")
        self.assertContains(r, self.user_hou.username)

    def test_recipients_table_hides_role_column_when_all_blank(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="E",
            event_date=date(2026, 9, 1),
            certificate_date=date(2026, 9, 2),
            lecture_or_topic_title="T",
        )
        CertificateRecipient.objects.create(
            request=req,
            full_name="Sam",
            recipient_type=CertificateRecipient.RecipientType.STUDENT,
            role_in_activity="",
            display_order=0,
        )
        c = Client()
        c.force_login(self.user_hr)
        r = c.get(reverse("certificates:detail", args=[req.pk]))
        self.assertNotContains(r, "<th>Role in activity</th>", html=True)
