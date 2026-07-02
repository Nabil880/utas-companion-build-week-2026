"""Phase CGA-2C.1: coordinator management gates for CGA workspace actions."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.final_results.models import (
    FinalResultsImport,
    FinalResultsOffering,
    FinalResultsRosterEntry,
    FinalResultsTheoryMark,
)
from apps.final_results.services import (
    ensure_assessment_scheme,
    ensure_blank_mark_records_for_offering,
    sync_section_contributions,
    user_may_mutate_offering,
)
from apps.workflows.models import Task, WorkflowInstance
from tests.test_final_results_phase1 import _build_absent_percentage_pdf

User = get_user_model()


class CoordinatorManagementFixtureMixin:
    @classmethod
    def _setup_users(cls):
        cls.course = Course.objects.create(
            code="EGCO4800",
            title="Coordinator Management Course",
            active=True,
            course_type=2,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        cls.coordinator = User.objects.create_user(
            username="cga2c1_coord",
            email="cga2c1.coord@example.com",
            password="pass-coord",
        )
        cls.lecturer = User.objects.create_user(
            username="cga2c1_lec",
            email="cga2c1.lec@example.com",
            password="pass-lec",
        )
        cls.creator_not_coord = User.objects.create_user(
            username="cga2c1_creator",
            email="cga2c1.creator@example.com",
            password="pass-creator",
        )
        cls.lab_assignee = User.objects.create_user(
            username="cga2c1_lab",
            email="cga2c1.lab@example.com",
            password="pass-lab",
        )
        StaffProfile.objects.create(
            user=cls.coordinator,
            name="Coordinator",
            email=cls.coordinator.email,
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
        )
        StaffProfile.objects.create(
            user=cls.lecturer,
            name="Section Lecturer",
            email=cls.lecturer.email,
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
        )
        StaffProfile.objects.create(
            user=cls.lab_assignee,
            name="Lab Handler",
            email=cls.lab_assignee.email,
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            designation="Lecturer",
        )
        cls.cdp = CDPDocument.objects.create(
            owner=cls.coordinator,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={
                "faculty": [
                    {
                        "name": "Section Lecturer",
                        "email": cls.lecturer.email,
                        "schedule": [{"section": "01", "days": "Sun", "time": "09:00"}],
                    },
                ],
            },
        )

    @classmethod
    def _offering(cls, *, created_by=None, source_cdp=None, course_type=None):
        created_by = created_by or cls.lecturer
        course = cls.course
        if course_type is not None and course_type != course.course_type:
            course = Course.objects.create(
                code=f"EGCO48{course_type}",
                title="Alt Course",
                active=True,
                course_type=course_type,
                unit="Engineering Computing",
                specialization="Software Engineering",
            )
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=created_by,
        )
        return FinalResultsOffering.objects.create(
            course=course,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            source_cdp=source_cdp,
            workflow=wf,
            created_by=created_by,
        )

    @classmethod
    def _offering_with_roster(cls, *, created_by=None, source_cdp=None):
        offering = cls._offering(created_by=created_by, source_cdp=source_cdp)
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="S9001",
            student_name="Student One",
            section_number="1",
        )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        if source_cdp:
            sync_section_contributions(offering)
        return offering


class CoordinatorManagementAccessTests(CoordinatorManagementFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users()

    def test_coordinator_not_creator_sees_roster_upload(self):
        offering = self._offering(created_by=self.lecturer, source_cdp=self.cdp)
        self.client.login(username="cga2c1_coord", password="pass-coord")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Upload student list")

    def test_coordinator_not_creator_can_upload_roster(self):
        offering = self._offering(created_by=self.lecturer, source_cdp=self.cdp)
        pdf_bytes = _build_absent_percentage_pdf(
            course_code=self.course.code,
            course_title=self.course.title,
            student_rows=[("11111111", "One Student", "2")],
        )
        self.client.login(username="cga2c1_coord", password="pass-coord")
        response = self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": SimpleUploadedFile("a.pdf", pdf_bytes, content_type="application/pdf")},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(FinalResultsImport.objects.filter(offering=offering).count(), 1)

    def test_coordinator_not_creator_can_save_report_metadata(self):
        offering = self._offering_with_roster(created_by=self.lecturer, source_cdp=self.cdp)
        exam_date = timezone.now().date()
        self.client.login(username="cga2c1_coord", password="pass-coord")
        response = self.client.post(
            reverse("final_results_report_metadata_update", kwargs={"pk": offering.pk}),
            {
                "mid_exam_date": exam_date.isoformat(),
                "final_exam_date": exam_date.isoformat(),
            },
        )
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.mid_exam_date, exam_date)

    def test_coordinator_not_creator_can_save_grade_justification(self):
        offering = self._offering_with_roster(created_by=self.lecturer, source_cdp=self.cdp)
        self.client.login(username="cga2c1_coord", password="pass-coord")
        response = self.client.post(
            reverse("final_results_grade_justification_save", kwargs={"pk": offering.pk}),
            {"high_a_justification": "Coordinator justification.", "fail_justification": ""},
        )
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertIn("Coordinator justification", offering.high_a_justification or "")

    def test_coordinator_can_manage_lab_activity_count(self):
        offering = self._offering_with_roster(created_by=self.lecturer, source_cdp=self.cdp)
        row = offering.roster_entries.get()
        self.client.login(username="cga2c1_coord", password="pass-coord")
        response = self.client.post(
            reverse("final_results_lab_entry", kwargs={"pk": offering.pk}),
            {"activity_count": "10", f"act_{row.id}_10": "6"},
        )
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(
            offering.assessment_scheme_json["components"]["lab"]["items"]["lab_activity"]["activity_count"],
            10,
        )

    def test_coordinator_can_send_lab_entry_request(self):
        offering = self._offering_with_roster(created_by=self.lecturer, source_cdp=self.cdp)
        self.client.login(username="cga2c1_coord", password="pass-coord")
        response = self.client.post(
            reverse("final_results_lab_entry_request_create", kwargs={"pk": offering.pk}),
            {"assignee_id": str(self.lab_assignee.id)},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Task.objects.filter(task_type="FINAL_RESULTS_LAB_ENTRY").exists())


class CoordinatorManagementDenialTests(CoordinatorManagementFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users()

    def test_section_lecturer_cannot_upload_roster(self):
        offering = self._offering(created_by=self.lecturer, source_cdp=self.cdp)
        pdf_bytes = _build_absent_percentage_pdf(
            course_code=self.course.code,
            course_title=self.course.title,
            student_rows=[("11111111", "One Student", "2")],
        )
        self.client.login(username="cga2c1_lec", password="pass-lec")
        response = self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": SimpleUploadedFile("a.pdf", pdf_bytes, content_type="application/pdf")},
        )
        self.assertEqual(response.status_code, 403)

    def test_section_lecturer_detail_hides_roster_upload(self):
        offering = self._offering(created_by=self.lecturer, source_cdp=self.cdp)
        self.client.login(username="cga2c1_lec", password="pass-lec")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Upload student list")

    def test_section_lecturer_cannot_save_grade_justification(self):
        offering = self._offering_with_roster(created_by=self.lecturer, source_cdp=self.cdp)
        self.client.login(username="cga2c1_lec", password="pass-lec")
        response = self.client.post(
            reverse("final_results_grade_justification_save", kwargs={"pk": offering.pk}),
            {"high_a_justification": "nope", "fail_justification": ""},
        )
        self.assertEqual(response.status_code, 403)

    def test_section_lecturer_cannot_send_lab_entry_request(self):
        offering = self._offering_with_roster(created_by=self.lecturer, source_cdp=self.cdp)
        self.client.login(username="cga2c1_lec", password="pass-lec")
        response = self.client.post(
            reverse("final_results_lab_entry_request_create", kwargs={"pk": offering.pk}),
            {"assignee_id": str(self.lab_assignee.id)},
        )
        self.assertEqual(response.status_code, 403)

    def test_non_coordinator_creator_cannot_upload_roster(self):
        offering = self._offering(created_by=self.creator_not_coord, source_cdp=self.cdp)
        pdf_bytes = _build_absent_percentage_pdf(
            course_code=self.course.code,
            course_title=self.course.title,
            student_rows=[("11111111", "One Student", "2")],
        )
        self.client.login(username="cga2c1_creator", password="pass-creator")
        response = self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": SimpleUploadedFile("a.pdf", pdf_bytes, content_type="application/pdf")},
        )
        self.assertEqual(response.status_code, 403)

    def test_non_coordinator_creator_cannot_save_report_metadata(self):
        offering = self._offering_with_roster(created_by=self.creator_not_coord, source_cdp=self.cdp)
        self.client.login(username="cga2c1_creator", password="pass-creator")
        response = self.client.post(
            reverse("final_results_report_metadata_update", kwargs={"pk": offering.pk}),
            {
                "mid_exam_date": timezone.now().date().isoformat(),
                "final_exam_date": timezone.now().date().isoformat(),
            },
        )
        self.assertEqual(response.status_code, 403)


class LegacyCreatorManagementTests(CoordinatorManagementFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users()

    def test_legacy_creator_can_upload_roster(self):
        offering = self._offering(created_by=self.creator_not_coord, source_cdp=None)
        pdf_bytes = _build_absent_percentage_pdf(
            course_code=self.course.code,
            course_title=self.course.title,
            student_rows=[("22222222", "Legacy Student", "1")],
        )
        self.client.login(username="cga2c1_creator", password="pass-creator")
        response = self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": SimpleUploadedFile("a.pdf", pdf_bytes, content_type="application/pdf")},
        )
        self.assertEqual(response.status_code, 302)

    def test_legacy_creator_can_save_report_metadata(self):
        offering = self._offering_with_roster(created_by=self.creator_not_coord, source_cdp=None)
        exam_date = timezone.now().date()
        self.client.login(username="cga2c1_creator", password="pass-creator")
        response = self.client.post(
            reverse("final_results_report_metadata_update", kwargs={"pk": offering.pk}),
            {
                "mid_exam_date": exam_date.isoformat(),
                "final_exam_date": exam_date.isoformat(),
            },
        )
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.mid_exam_date, exam_date)


class MutateOfferingRegressionTests(CoordinatorManagementFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users()

    def test_user_may_mutate_offering_unchanged(self):
        offering = self._offering(created_by=self.lecturer, source_cdp=self.cdp)
        self.assertTrue(user_may_mutate_offering(self.lecturer, offering))
        self.assertFalse(user_may_mutate_offering(self.coordinator, offering))
