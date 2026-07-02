"""Exam Moderation approved-CDP access helper and branch-aware picker (Phase EM-1)."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.access import approved_cdps_for_exam_moderation
from apps.cdp_builder.cdp_data import default_cdp_data
from apps.cdp_builder.models import CDPDocument
from apps.exam_moderation.models import ExamModerationRequest
from apps.workflows.models import AuditLog

User = get_user_model()


class ApprovedCdpsForExamModerationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = Course.objects.create(
            code="EMCDP100",
            title="EM CDP Access Course",
            active=True,
        )
        cls.owner = User.objects.create_user(
            username="em_cdp_owner",
            email="em.cdp.owner@example.com",
            password="pass-em-cdp-owner",
        )
        cls.scheduled = User.objects.create_user(
            username="em_cdp_scheduled",
            email="em.cdp.scheduled@example.com",
            password="pass-em-cdp-scheduled",
        )
        cls.signer = User.objects.create_user(
            username="em_cdp_signer",
            email="em.cdp.signer@example.com",
            password="pass-em-cdp-signer",
        )
        cls.data = default_cdp_data()
        cls.data["clos"] = ["CLO1"]
        cls.owner_cdp = CDPDocument.objects.create(
            owner=cls.owner,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Fall",
            academic_year="2025-26",
            status="APPROVED",
            revision=1,
            branch=UtasBranch.MUSCAT,
            data={
                **cls.data,
                "faculty": [
                    {"name": "Owner", "email": cls.owner.email},
                    {
                        "name": "Scheduled",
                        "email": cls.scheduled.email,
                        "schedule": [{"section": "01", "days": "Mon", "time": "09:00"}],
                    },
                ],
                "prepared_by": [
                    {
                        "staff_user_id": str(cls.signer.id),
                        "staff_name": "Lab Instructor",
                        "branch": "Muscat",
                    }
                ],
            },
        )

    def test_helper_returns_only_owner_approved_cdps(self):
        qs = approved_cdps_for_exam_moderation(self.owner)
        self.assertEqual(list(qs.values_list("id", flat=True)), [self.owner_cdp.id])

    def test_helper_excludes_scheduled_faculty_on_another_cdp(self):
        qs = approved_cdps_for_exam_moderation(self.scheduled)
        self.assertEqual(qs.count(), 0)

    def test_helper_excludes_signature_only_staff(self):
        qs = approved_cdps_for_exam_moderation(self.signer)
        self.assertEqual(qs.count(), 0)


class ExamModerationCrossBranchCdpPickerTests(TestCase):
    def setUp(self):
        self.course = Course.objects.create(
            code="EMBR200",
            title="Cross Branch EM Course",
            active=True,
        )
        self.owner = User.objects.create_user(
            username="em_br_owner",
            email="em.br.owner@example.com",
            password="pass-em-br-owner",
        )
        data = default_cdp_data()
        data["clos"] = ["CLO1"]
        self.cdp_muscat = CDPDocument.objects.create(
            owner=self.owner,
            course_code="EMBR200",
            course_title="Cross Branch EM Course",
            semester="Fall",
            academic_year="2025-26",
            status="APPROVED",
            revision=1,
            branch=UtasBranch.MUSCAT,
            data=data,
        )
        self.cdp_sohar = CDPDocument.objects.create(
            owner=self.owner,
            course_code="EMBR200",
            course_title="Cross Branch EM Course",
            semester="Fall",
            academic_year="2025-26",
            status="APPROVED",
            revision=2,
            branch=UtasBranch.SOHAR,
            data=data,
        )
        self.client.login(username="em_br_owner", password="pass-em-br-owner")

    def test_picker_shows_both_branch_labels(self):
        r = self.client.get(reverse("exam_moderation_new"))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn("Muscat", html)
        self.assertIn("Sohar", html)
        self.assertIn("EMBR200", html)

    def test_create_from_each_branch_cdp(self):
        for cdp in (self.cdp_muscat, self.cdp_sohar):
            before = ExamModerationRequest.objects.filter(created_by=self.owner).count()
            r = self.client.post(
                reverse("exam_moderation_new"),
                {
                    "source_approved_cdp": cdp.pk,
                    "number_of_students_enrolled": 15,
                },
            )
            self.assertEqual(r.status_code, 302, msg=f"create failed for CDP {cdp.pk}")
            self.assertEqual(
                ExamModerationRequest.objects.filter(created_by=self.owner).count(),
                before + 1,
            )
        reqs = ExamModerationRequest.objects.filter(
            created_by=self.owner, course_code="EMBR200"
        ).order_by("id")
        self.assertEqual(reqs.count(), 2)
        branches = sorted(req.branch for req in reqs)
        self.assertEqual(branches, [UtasBranch.MUSCAT, UtasBranch.SOHAR])
        for req in reqs:
            self.assertEqual(req.source_type, "APPROVED_CDP")
            self.assertEqual(req.semester, "Fall")
            self.assertEqual(req.academic_year, "2025-26")
            self.assertIsNotNone(req.source_cdp_id)

    def test_missing_branch_cdp_blocked(self):
        no_branch = CDPDocument.objects.create(
            owner=self.owner,
            course_code="EMBR200",
            course_title="Cross Branch EM Course",
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            revision=3,
            branch="",
            data=default_cdp_data(),
        )
        r = self.client.post(
            reverse("exam_moderation_new"),
            {
                "source_approved_cdp": no_branch.pk,
                "number_of_students_enrolled": 15,
            },
        )
        self.assertNotEqual(r.status_code, 302)
        self.assertIn("does not have a branch", r.content.decode())
        self.assertFalse(
            ExamModerationRequest.objects.filter(
                created_by=self.owner, semester="Spring"
            ).exists()
        )

    def test_created_audit_includes_source_cdp_id(self):
        self.client.post(
            reverse("exam_moderation_new"),
            {
                "source_approved_cdp": self.cdp_muscat.pk,
                "number_of_students_enrolled": 12,
            },
        )
        req = ExamModerationRequest.objects.filter(created_by=self.owner).latest("id")
        log = AuditLog.objects.filter(
            action="EXAM_MODERATION_CREATED",
            entity_type="ExamModerationRequest",
            entity_id=str(req.id),
        ).latest("id")
        self.assertEqual(log.after.get("source_cdp_id"), self.cdp_muscat.id)
        self.assertEqual(log.after.get("course_code"), "EMBR200")
        self.assertEqual(log.after.get("branch"), UtasBranch.MUSCAT)
