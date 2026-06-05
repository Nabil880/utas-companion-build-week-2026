from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.catalog.models import Course
from apps.exam_moderation.history_pdf import moderation_history_pdf_data_rows
from apps.exam_moderation.models import ExamModerationRequest
from apps.exam_moderation.views import moderation_history_filtered_queryset

User = get_user_model()


class ExamModerationHistoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hou = Role.objects.create(key="HOU", name="Head of Unit")
        cls.role_hod = Role.objects.create(key="HOD", name="Head of Department")
        cls.role_pc = Role.objects.create(key="PROGRAM_COORDINATOR", name="PC")
        cls.role_lecturer = Role.objects.create(key="LECTURER", name="Lecturer")

        cls.superuser = User.objects.create_superuser(
            username="emh_super", email="emh_super@example.com", password="emh-pass"
        )
        cls.hou = User.objects.create_user(
            username="emh_hou", email="emh_hou@example.com", password="emh-pass"
        )
        cls.hod = User.objects.create_user(
            username="emh_hod", email="emh_hod@example.com", password="emh-pass"
        )
        cls.pc = User.objects.create_user(
            username="emh_pc", email="emh_pc@example.com", password="emh-pass"
        )
        cls.staff = User.objects.create_user(
            username="emh_staff", email="emh_staff@example.com", password="emh-pass"
        )
        cls.mod = User.objects.create_user(
            username="emh_mod", email="emh_mod@example.com", password="emh-pass"
        )

        StaffProfile.objects.create(
            user=cls.hou,
            name="HoU",
            email=cls.hou.email,
            role=cls.role_hou,
            unit="EECE",
            specialization="Computer Engineering",
        )
        StaffProfile.objects.create(
            user=cls.hod,
            name="HoD",
            email=cls.hod.email,
            role=cls.role_hod,
            unit="EECE",
            specialization="Computer Engineering",
        )
        StaffProfile.objects.create(
            user=cls.pc,
            name="PC",
            email=cls.pc.email,
            role=cls.role_pc,
            unit="EECE",
            specialization="Computer Engineering",
        )
        StaffProfile.objects.create(
            user=cls.staff,
            name="Staff",
            email=cls.staff.email,
            role=cls.role_lecturer,
            unit="EECE",
            specialization="Computer Engineering",
        )
        StaffProfile.objects.create(
            user=cls.mod,
            name="Moderator",
            email=cls.mod.email,
            role=cls.role_lecturer,
            unit="EECE",
            specialization="Computer Engineering",
        )

        Course.objects.create(
            code="EECE1001",
            title="Circuits",
            unit="EECE",
            specialization="Computer Engineering",
            active=True,
        )
        Course.objects.create(
            code="EECE2002",
            title="Signals",
            unit="EECE",
            specialization="Electronics Engineering",
            active=True,
        )
        Course.objects.create(
            code="MATH3001",
            title="Advanced Math",
            unit="Mathematics Unit",
            specialization="Applied Mathematics",
            active=True,
        )

        cls.req_pc_scope = ExamModerationRequest.objects.create(
            created_by=cls.staff,
            owner=cls.staff,
            program_coordinator=cls.pc,
            moderator=cls.mod,
            source_type="MANUAL",
            semester="2",
            academic_year="2026-27",
            unit="EECE",
            course_code="EECE1001",
            course_title="Circuits",
            specialization="Computer Engineering",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATION_APPROVED",
            approved_at=timezone.now(),
        )
        cls.req_hou_extra = ExamModerationRequest.objects.create(
            created_by=cls.staff,
            owner=cls.staff,
            program_coordinator=cls.pc,
            moderator=cls.mod,
            source_type="MANUAL",
            semester="1",
            academic_year="2025-26",
            unit="EECE",
            course_code="EECE2002",
            course_title="Signals",
            specialization="Electronics Engineering",
            template_used_for="FINAL",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATION_APPROVED",
            approved_at=timezone.now(),
        )
        cls.req_other_unit = ExamModerationRequest.objects.create(
            created_by=cls.staff,
            owner=cls.staff,
            program_coordinator=cls.pc,
            moderator=cls.mod,
            source_type="MANUAL",
            semester="1",
            academic_year="2026-27",
            unit="Mathematics Unit",
            course_code="MATH3001",
            course_title="Advanced Math",
            specialization="Applied Mathematics",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATION_APPROVED",
            approved_at=timezone.now(),
        )
        cls.req_not_approved = ExamModerationRequest.objects.create(
            created_by=cls.staff,
            owner=cls.staff,
            program_coordinator=cls.pc,
            moderator=cls.mod,
            source_type="MANUAL",
            semester="2",
            academic_year="2026-27",
            unit="EECE",
            course_code="EECE1001",
            course_title="Circuits Draft",
            specialization="Computer Engineering",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="DRAFT",
        )

    def _login(self, user):
        self.client.login(username=user.username, password="emh-pass")

    def test_superuser_can_access_history_page(self):
        self._login(self.superuser)
        r = self.client.get(reverse("exam_moderation_history"))
        self.assertEqual(r.status_code, 200)

    def test_hou_can_access_history_page(self):
        self._login(self.hou)
        r = self.client.get(reverse("exam_moderation_history"))
        self.assertEqual(r.status_code, 200)

    def test_pc_can_access_history_page(self):
        self._login(self.pc)
        r = self.client.get(reverse("exam_moderation_history"))
        self.assertEqual(r.status_code, 200)

    def test_normal_staff_cannot_access_history_page(self):
        self._login(self.staff)
        r = self.client.get(reverse("exam_moderation_history"))
        self.assertEqual(r.status_code, 403)

    def test_hou_sees_only_unit_scoped_records(self):
        self._login(self.hou)
        r = self.client.get(reverse("exam_moderation_history"))
        self.assertContains(r, "EECE1001")
        self.assertContains(r, "EECE2002")
        self.assertNotContains(r, "MATH3001")

    def test_pc_sees_only_specialization_scoped_records(self):
        self._login(self.pc)
        r = self.client.get(reverse("exam_moderation_history"))
        self.assertContains(r, "EECE1001")
        self.assertNotContains(r, "EECE2002")
        self.assertNotContains(r, "MATH3001")

    def test_superuser_sees_all_records(self):
        self._login(self.superuser)
        r = self.client.get(reverse("exam_moderation_history"))
        self.assertContains(r, "EECE1001")
        self.assertContains(r, "EECE2002")
        self.assertContains(r, "MATH3001")

    def test_approved_record_appears_non_approved_does_not(self):
        self._login(self.superuser)
        r = self.client.get(reverse("exam_moderation_history"))
        self.assertContains(r, "Circuits")
        self.assertNotContains(r, "Circuits Draft")

    def test_table_displays_core_columns_data(self):
        self._login(self.superuser)
        r = self.client.get(reverse("exam_moderation_history"))
        self.assertContains(r, "Academic Year")
        self.assertContains(r, "Semester")
        self.assertContains(r, "Course Coordinator / Initiator")
        self.assertContains(r, "Program Coordinator / PC")
        self.assertContains(r, "Moderation approved")

    def test_empty_state_when_no_accessible_approved_records(self):
        self.req_pc_scope.delete()
        self.req_hou_extra.delete()
        self.req_other_unit.delete()
        self._login(self.hod)
        r = self.client.get(reverse("exam_moderation_history"))
        self.assertContains(
            r,
            "No approved exam moderation history is available for your scope.",
        )

    def test_filter_by_academic_year(self):
        self._login(self.superuser)
        r = self.client.get(reverse("exam_moderation_history"), {"academic_year": "2025-26"})
        self.assertContains(r, "EECE2002")
        self.assertNotContains(r, "EECE1001")

    def test_filter_by_semester(self):
        self._login(self.superuser)
        r = self.client.get(reverse("exam_moderation_history"), {"semester": "2"})
        self.assertContains(r, "EECE1001")
        self.assertNotContains(r, "EECE2002")

    def test_filter_by_exam_type(self):
        self._login(self.superuser)
        r = self.client.get(reverse("exam_moderation_history"), {"exam_type": "FINAL"})
        self.assertContains(r, "EECE2002")
        self.assertNotContains(r, "EECE1001")

    def test_filter_by_course_code_search(self):
        self._login(self.superuser)
        r = self.client.get(reverse("exam_moderation_history"), {"course_q": "MATH"})
        self.assertContains(r, "MATH3001")
        self.assertNotContains(r, "EECE1001")

    def test_list_page_button_visibility_hou_pc_superuser(self):
        for user in (self.hou, self.pc, self.superuser):
            self._login(user)
            r = self.client.get(reverse("exam_moderation_list"))
            self.assertContains(r, "Moderation History")
            self.client.logout()

    def test_list_page_normal_staff_no_history_button(self):
        self._login(self.staff)
        r = self.client.get(reverse("exam_moderation_list"))
        self.assertNotContains(r, "Moderation History")

    def test_existing_buttons_still_present_where_expected(self):
        self._login(self.pc)
        r = self.client.get(reverse("exam_moderation_list"))
        self.assertContains(r, "Create Exam Moderation")
        self.assertContains(r, "Assign Moderators")

    # --- PDF export ---

    def test_pdf_row_builder_count_superuser_all_approved(self):
        qs, _ = moderation_history_filtered_queryset(self.superuser, {})
        rows = moderation_history_pdf_data_rows(qs)
        self.assertEqual(len(rows), 3)

    def test_pdf_queryset_excludes_non_approved(self):
        qs, _ = moderation_history_filtered_queryset(self.superuser, {})
        titles = [r[3] for r in moderation_history_pdf_data_rows(qs)]
        self.assertIn("Circuits", titles)
        self.assertNotIn("Circuits Draft", titles)

    def test_hou_pdf_queryset_other_unit_codes(self):
        qs, _ = moderation_history_filtered_queryset(self.hou, {})
        codes = [r[2] for r in moderation_history_pdf_data_rows(qs)]
        self.assertIn("EECE1001", codes)
        self.assertIn("EECE2002", codes)
        self.assertNotIn("MATH3001", codes)

    def test_pc_pdf_queryset_specialization_only(self):
        qs, _ = moderation_history_filtered_queryset(self.pc, {})
        codes = [r[2] for r in moderation_history_pdf_data_rows(qs)]
        self.assertEqual(codes, ["EECE1001"])

    def test_superuser_pdf_filter_academic_year(self):
        qs, _ = moderation_history_filtered_queryset(self.superuser, {"academic_year": "2025-26"})
        self.assertEqual(len(moderation_history_pdf_data_rows(qs)), 1)

    def test_superuser_pdf_filter_semester(self):
        qs, _ = moderation_history_filtered_queryset(self.superuser, {"semester": "2"})
        codes = [r[2] for r in moderation_history_pdf_data_rows(qs)]
        self.assertIn("EECE1001", codes)
        self.assertNotIn("EECE2002", codes)

    def test_superuser_pdf_filter_exam_type(self):
        qs, _ = moderation_history_filtered_queryset(self.superuser, {"exam_type": "FINAL"})
        codes = [r[2] for r in moderation_history_pdf_data_rows(qs)]
        self.assertIn("EECE2002", codes)
        self.assertNotIn("EECE1001", codes)

    def test_superuser_pdf_filter_course_q(self):
        qs, _ = moderation_history_filtered_queryset(self.superuser, {"course_q": "MATH"})
        codes = [r[2] for r in moderation_history_pdf_data_rows(qs)]
        self.assertEqual(codes, ["MATH3001"])

    def test_staff_pdf_export_forbidden(self):
        self._login(self.staff)
        r = self.client.get(reverse("exam_moderation_history_export_pdf"))
        self.assertEqual(r.status_code, 403)

    def _assert_valid_pdf_attachment(self, response):
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        cd = response.get("Content-Disposition", "")
        self.assertIn("attachment", cd.lower())
        self.assertIn(".pdf", cd.lower())
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_superuser_can_export_pdf(self):
        self._login(self.superuser)
        self._assert_valid_pdf_attachment(self.client.get(reverse("exam_moderation_history_export_pdf")))

    def test_hou_can_export_pdf(self):
        self._login(self.hou)
        self._assert_valid_pdf_attachment(self.client.get(reverse("exam_moderation_history_export_pdf")))

    def test_hod_can_export_pdf(self):
        self._login(self.hod)
        self._assert_valid_pdf_attachment(self.client.get(reverse("exam_moderation_history_export_pdf")))

    def test_pc_can_export_pdf(self):
        self._login(self.pc)
        self._assert_valid_pdf_attachment(self.client.get(reverse("exam_moderation_history_export_pdf")))

    def test_empty_filtered_export_still_pdf(self):
        self._login(self.superuser)
        self._assert_valid_pdf_attachment(
            self.client.get(reverse("exam_moderation_history_export_pdf"), {"academic_year": "2099-99"})
        )

    def test_history_page_export_button_and_preserves_querystring(self):
        self._login(self.superuser)
        r = self.client.get(reverse("exam_moderation_history"))
        self.assertContains(r, "Export PDF")
        self.assertContains(r, "/exam-moderation/history/export-pdf/")
        r2 = self.client.get(
            reverse("exam_moderation_history"),
            {"academic_year": "2025-26", "semester": "1", "exam_type": "MID", "course_q": "EECE"},
        )
        self.assertContains(r2, "academic_year=2025-26")
        self.assertContains(r2, "semester=1")
        self.assertContains(r2, "exam_type=MID")
        self.assertContains(r2, "course_q=EECE")
