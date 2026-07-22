"""COURSE-WORKSPACE-H2B-C: Staff Timetable create/edit/submit/review UI."""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.course_workspace.models import (
    CourseOffering,
    CourseStaffAssignment,
    StaffSemesterTimetable,
)
from apps.course_workspace.timetable_constants import (
    AUDIT_STAFF_TIMETABLE_APPROVED,
    AUDIT_STAFF_TIMETABLE_CREATED,
    AUDIT_STAFF_TIMETABLE_RETURNED,
    AUDIT_STAFF_TIMETABLE_SUBMITTED,
    AUDIT_STAFF_TIMETABLE_UPDATED,
    NO_DEPUTY_PC_MESSAGE,
)
from apps.course_workspace.timetable_services import (
    add_or_update_timetable_course_line,
    create_or_get_staff_timetable,
    submit_staff_timetable,
)
from tests.staff_timetable_test_helpers import ensure_grid_placement_complete
from tests.staff_timetable_sig_utils import (
    DRAWN_SIGNATURE_DATA_URL,
    staff_tt_signature_file,
)
from apps.workflows.models import AuditLog

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
OTHER_UNIT = "Mechanical & Industrial Engineering"
SPEC = "Computer Engineering"
OTHER_SPEC = "Mechanical Engineering"
DEPT = "Engineering & Technology"


class StaffTimetableH2BCUITests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_deputy, _ = Role.objects.get_or_create(
            key="DEPUTY_PC", defaults={"name": "Deputy Program Coordinator"}
        )
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        today = timezone.localdate()
        cls.term, _ = AcademicTermSequence.objects.get_or_create(
            term_label="2026 Spring",
            defaults={
                "year": 2026,
                "term_code": AcademicTermSequence.TERM_SPRING,
                "semester_number": 69,
                "sort_order": 69,
                "is_active": True,
            },
        )
        AcademicTermSequence.objects.exclude(pk=cls.term.pk).update(
            start_date=None, end_date=None
        )
        cls.term.start_date = today - timedelta(days=14)
        cls.term.end_date = today + timedelta(days=60)
        cls.term.is_active = True
        cls.term.save(update_fields=["start_date", "end_date", "is_active"])

        cls.course = Course.objects.create(
            code="H2BC100",
            title="UI Timetable Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=3,
            active=True,
        )

        cls.owner = User.objects.create_user(
            username="h2bc_owner", email="h2bc.owner@example.com", password="pass"
        )
        cls.unassigned = User.objects.create_user(
            username="h2bc_none", email="h2bc.none@example.com", password="pass"
        )
        cls.unrelated = User.objects.create_user(
            username="h2bc_other", email="h2bc.other@example.com", password="pass"
        )
        cls.pc = User.objects.create_user(
            username="h2bc_pc", email="h2bc.pc@example.com", password="pass"
        )
        cls.pc_other = User.objects.create_user(
            username="h2bc_pc_ou", email="h2bc.pc.ou@example.com", password="pass"
        )
        cls.deputy = User.objects.create_user(
            username="h2bc_dep", email="h2bc.dep@example.com", password="pass"
        )

        cls.owner_sp = StaffProfile.objects.create(
            user=cls.owner,
            name="Owner Staff",
            email=cls.owner.email,
            role=cls.role_lecturer,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.unassigned,
            name="Unassigned Staff",
            email=cls.unassigned.email,
            role=cls.role_lecturer,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.unrelated,
            name="Unrelated Staff",
            email=cls.unrelated.email,
            role=cls.role_lecturer,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.pc,
            name="PC Muscat",
            email=cls.pc.email,
            role=cls.role_pc,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.pc_other,
            name="PC Other Unit",
            email=cls.pc_other.email,
            role=cls.role_pc,
            unit=OTHER_UNIT,
            specialization=OTHER_SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.deputy,
            name="Deputy PC",
            email=cls.deputy.email,
            role=cls.role_deputy,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )

        cls.offering = CourseOffering.objects.create(
            course=cls.course,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            status=CourseOffering.Status.ACTIVE,
            created_by=cls.pc,
        )
        CourseStaffAssignment.objects.create(
            offering=cls.offering,
            staff_profile=cls.owner_sp,
            role=CourseStaffAssignment.Role.COORDINATOR,
            assigned_by=cls.pc,
            is_active=True,
        )

        cls.qa_url = reverse("course_workspace:semester_qa_compliance")
        cls.create_url = reverse("course_workspace:staff_timetable_create")
        cls.reviews_url = reverse("course_workspace:staff_timetable_reviews")

    def _client(self, user):
        client = Client()
        client.force_login(user)
        return client

    def _create_tt(self, user=None):
        user = user or self.owner
        result = create_or_get_staff_timetable(user, term=self.term)
        self.assertTrue(result.ok, result.error)
        return result.timetable

    def _submit(self, user, tt):
        ensure_grid_placement_complete(user, tt)
        return submit_staff_timetable(user, tt, signature_file=staff_tt_signature_file())

    # --- Semester QA card ---

    def test_01_no_timetable_not_started_create(self):
        client = self._client(self.owner)
        resp = client.get(self.qa_url)
        self.assertContains(resp, "Not started")
        self.assertContains(resp, "Create timetable")
        self.assertContains(resp, reverse("course_workspace:staff_timetable_create"))

    def test_02_draft_shows_view_only_on_qa(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        client = self._client(self.owner)
        resp = client.get(self.qa_url)
        self.assertContains(resp, "Draft")
        self.assertContains(resp, "View timetable")
        self.assertContains(resp, "Grid placement incomplete")
        self.assertNotContains(resp, "Edit timetable")
        self.assertNotContains(resp, "Submit for approval")
        ensure_grid_placement_complete(self.owner, tt)
        resp = client.get(self.qa_url)
        self.assertContains(resp, "Grid placement complete")
        self.assertContains(resp, "View timetable")
        self.assertNotContains(resp, "Submit for approval")

    def test_03_submitted_shows_pending_reviewer(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        client = self._client(self.owner)
        resp = client.get(self.qa_url)
        self.assertContains(resp, "Submitted")
        self.assertContains(resp, "Pending review by")
        self.assertContains(resp, "PC Muscat")
        self.assertContains(resp, "View timetable")

    def test_04_returned_shows_remarks_view_only_on_qa(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        from apps.course_workspace.timetable_services import return_staff_timetable

        return_staff_timetable(self.pc, tt, "Fix sections")
        client = self._client(self.owner)
        resp = client.get(self.qa_url)
        self.assertContains(resp, "Returned")
        self.assertContains(resp, "Fix sections")
        self.assertContains(resp, "View timetable")
        self.assertNotContains(resp, "Edit timetable")
        self.assertNotContains(resp, "Submit for approval")

    def test_05_approved_shows_view_only_on_qa(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        from apps.course_workspace.timetable_services import approve_staff_timetable

        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        client = self._client(self.owner)
        resp = client.get(self.qa_url)
        self.assertContains(resp, "Approved")
        self.assertContains(resp, "View timetable")
        self.assertNotContains(resp, "Generate official timetable")
        self.assertNotContains(resp, "Revise timetable")
        self.assertNotContains(resp, "Download official timetable")
        self.assertNotContains(
            resp, "Official timetable generation will be available in the next phase."
        )

    def test_06_checklist_staff_timetable_status(self):
        client = self._client(self.owner)
        resp = client.get(self.qa_url)
        self.assertContains(resp, "Pending")

        tt = self._create_tt()
        resp = client.get(self.qa_url)
        self.assertContains(resp, "Draft")

        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        resp = client.get(self.qa_url)
        self.assertContains(resp, "Submitted")

        from apps.course_workspace.timetable_services import approve_staff_timetable

        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        resp = client.get(self.qa_url)
        self.assertContains(resp, "Available")

    # --- Create/edit ---

    def test_07_edit_requires_login(self):
        tt = self._create_tt()
        client = Client()
        resp = client.get(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk])
        )
        self.assertEqual(resp.status_code, 302)

    def test_08_assigned_staff_can_create_open(self):
        client = self._client(self.owner)
        AuditLog.objects.all().delete()
        resp = client.get(self.create_url)
        self.assertEqual(resp.status_code, 302)
        tt = StaffSemesterTimetable.objects.get(staff_profile=self.owner_sp)
        self.assertRedirects(
            resp, reverse("course_workspace:staff_timetable_edit", args=[tt.pk])
        )
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_CREATED).exists()
        )

    def test_09_no_assignments_empty_state(self):
        client = self._client(self.unassigned)
        resp = client.get(self.create_url)
        self.assertEqual(resp.status_code, 302)
        tt = StaffSemesterTimetable.objects.get(
            staff_profile=self.unassigned.staff_profile
        )
        edit = client.get(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk])
        )
        self.assertContains(edit, "No current-term courses are assigned")

    def test_10_sections_create_course_line(self):
        tt = self._create_tt()
        client = self._client(self.owner)
        resp = client.post(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk]),
            {
                "action": "save",
                "project_hours": "0",
                "committee_hours": "0",
                f"sections_{self.offering.pk}": "1, 3",
                "sunday_time_in_out": "",
                "monday_time_in_out": "",
                "tuesday_time_in_out": "",
                "wednesday_time_in_out": "",
                "thursday_time_in_out": "",
            },
        )
        self.assertEqual(resp.status_code, 302)
        tt.refresh_from_db()
        line = tt.course_lines.get()
        self.assertEqual(line.sections_normalized, [1, 3])
        self.assertEqual(line.course_hours, Decimal("4"))

    def test_11_theory_only_practical_ignored(self):
        tt = self._create_tt()
        client = self._client(self.owner)
        client.post(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk]),
            {
                "action": "save",
                "project_hours": "0",
                "committee_hours": "0",
                f"sections_{self.offering.pk}": "1, 3",
                "sunday_time_in_out": "",
                "monday_time_in_out": "",
                "tuesday_time_in_out": "",
                "wednesday_time_in_out": "",
                "thursday_time_in_out": "",
            },
        )
        line = tt.course_lines.get()
        self.assertEqual(line.catalog_contact_hours, Decimal("2"))
        self.assertEqual(line.course_hours, Decimal("4"))
        self.assertNotEqual(line.course_hours, Decimal("10"))

    def test_12_invalid_sections_form_error(self):
        tt = self._create_tt()
        client = self._client(self.owner)
        resp = client.post(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk]),
            {
                "action": "save",
                "project_hours": "0",
                "committee_hours": "0",
                f"sections_{self.offering.pk}": "1, x",
                "sunday_time_in_out": "",
                "monday_time_in_out": "",
                "tuesday_time_in_out": "",
                "wednesday_time_in_out": "",
                "thursday_time_in_out": "",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Some section values could not be saved")
        self.assertFalse(tt.course_lines.exists())

    def test_13_project_committee_hours_not_staff_editable(self):
        tt = self._create_tt()
        tt.project_hours = Decimal("1.5")
        tt.committee_hours = Decimal("0.5")
        tt.save(update_fields=["project_hours", "committee_hours", "updated_at"])
        client = self._client(self.owner)
        edit = client.get(reverse("course_workspace:staff_timetable_edit", args=[tt.pk]))
        self.assertNotContains(edit, "Project supervision hours")
        self.assertNotContains(edit, "Committee hours")
        self.assertNotIn("project_hours", edit.context["form"].fields)
        client.post(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk]),
            {
                "action": "save",
                "project_hours": "9",
                "committee_hours": "9",
                f"sections_{self.offering.pk}": "1",
                "sunday_time_in_out": "",
                "monday_time_in_out": "",
                "tuesday_time_in_out": "",
                "wednesday_time_in_out": "",
                "thursday_time_in_out": "",
            },
        )
        tt.refresh_from_db()
        # Legacy fields preserved; staff POST cannot change them via the form.
        self.assertEqual(tt.project_hours, Decimal("1.5"))
        self.assertEqual(tt.committee_hours, Decimal("0.5"))

    def test_14_time_in_out_save(self):
        tt = self._create_tt()
        client = self._client(self.owner)
        client.post(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk]),
            {
                "action": "save",
                "project_hours": "0",
                "committee_hours": "0",
                f"sections_{self.offering.pk}": "1",
                "sunday_time_in_out": "8:00 AM – 3:00 PM",
                "monday_time_in_out": "8:00 AM – 2:00 PM",
                "tuesday_time_in_out": "",
                "wednesday_time_in_out": "",
                "thursday_time_in_out": "",
            },
        )
        tt.refresh_from_db()
        self.assertEqual(tt.sunday_time_in_out, "8:00 AM – 3:00 PM")
        self.assertEqual(tt.monday_time_in_out, "8:00 AM – 2:00 PM")

    def test_15_total_contact_hours_display(self):
        tt = self._create_tt()
        client = self._client(self.owner)
        client.post(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk]),
            {
                "action": "save",
                f"sections_{self.offering.pk}": "1, 3",
                "sunday_time_in_out": "",
                "monday_time_in_out": "",
                "tuesday_time_in_out": "",
                "wednesday_time_in_out": "",
                "thursday_time_in_out": "",
            },
        )
        resp = client.get(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk])
        )
        self.assertContains(resp, "Weekly workload summary")
        self.assertContains(resp, "Total contact hours")
        # theory 2 × 2 sections = 4 (course contact only)
        self.assertEqual(resp.context["total_contact_hours"], Decimal("4"))
        self.assertContains(resp, "4")

    def test_16_submitted_not_editable_by_owner(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        client = self._client(self.owner)
        resp = client.get(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk])
        )
        self.assertEqual(resp.status_code, 302)
        self.assertRedirects(
            resp, reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )

    def test_17_approved_not_editable_by_owner(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        from apps.course_workspace.timetable_services import approve_staff_timetable

        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        client = self._client(self.owner)
        resp = client.get(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk])
        )
        self.assertRedirects(
            resp, reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )

    # --- Submit ---

    def test_18_draft_with_line_can_submit(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        ensure_grid_placement_complete(self.owner, tt)
        client = self._client(self.owner)
        resp = client.post(
            reverse("course_workspace:staff_timetable_submit", args=[tt.pk]),
            {"signature_data": DRAWN_SIGNATURE_DATA_URL},
        )
        self.assertEqual(resp.status_code, 302)
        tt.refresh_from_db()
        self.assertEqual(tt.status, StaffSemesterTimetable.Status.SUBMITTED)

    def test_19_without_course_line_cannot_submit(self):
        tt = self._create_tt()
        client = self._client(self.owner)
        resp = client.post(
            reverse("course_workspace:staff_timetable_submit", args=[tt.pk]),
            {"signature_data": DRAWN_SIGNATURE_DATA_URL},
            follow=True,
        )
        self.assertContains(resp, "Add at least one course")
        tt.refresh_from_db()
        self.assertEqual(tt.status, StaffSemesterTimetable.Status.DRAFT)

    def test_20_non_pc_routes_to_pc(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        ensure_grid_placement_complete(self.owner, tt)
        client = self._client(self.owner)
        client.post(
            reverse("course_workspace:staff_timetable_submit", args=[tt.pk]),
            {"signature_data": DRAWN_SIGNATURE_DATA_URL},
        )
        tt.refresh_from_db()
        self.assertEqual(tt.submitted_to_id, self.pc.pk)

    def test_21_pc_submitter_routes_to_deputy(self):
        CourseStaffAssignment.objects.create(
            offering=self.offering,
            staff_profile=self.pc.staff_profile,
            role=CourseStaffAssignment.Role.LECTURER,
            assigned_by=self.pc,
            is_active=True,
        )
        tt = self._create_tt(self.pc)
        add_or_update_timetable_course_line(self.pc, tt, self.offering, "1")
        ensure_grid_placement_complete(self.pc, tt)
        client = self._client(self.pc)
        client.post(
            reverse("course_workspace:staff_timetable_submit", args=[tt.pk]),
            {"signature_data": DRAWN_SIGNATURE_DATA_URL},
        )
        tt.refresh_from_db()
        self.assertEqual(tt.submitted_to_id, self.deputy.pk)

    def test_22_pc_without_deputy_error(self):
        dep = self.deputy.staff_profile
        dep.unit = OTHER_UNIT
        dep.save(update_fields=["unit"])
        CourseStaffAssignment.objects.create(
            offering=self.offering,
            staff_profile=self.pc.staff_profile,
            role=CourseStaffAssignment.Role.LECTURER,
            assigned_by=self.pc,
            is_active=True,
        )
        tt = self._create_tt(self.pc)
        add_or_update_timetable_course_line(self.pc, tt, self.offering, "1")
        ensure_grid_placement_complete(self.pc, tt)
        client = self._client(self.pc)
        resp = client.post(
            reverse("course_workspace:staff_timetable_submit", args=[tt.pk]),
            {"signature_data": DRAWN_SIGNATURE_DATA_URL},
            follow=True,
        )
        self.assertContains(resp, NO_DEPUTY_PC_MESSAGE)
        dep.unit = UNIT
        dep.save(update_fields=["unit"])

    def test_23_submit_creates_audit(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        ensure_grid_placement_complete(self.owner, tt)
        AuditLog.objects.all().delete()
        client = self._client(self.owner)
        client.post(
            reverse("course_workspace:staff_timetable_submit", args=[tt.pk]),
            {"signature_data": DRAWN_SIGNATURE_DATA_URL},
        )
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_SUBMITTED).exists()
        )

    # --- Review ---

    def test_24_reviews_require_login(self):
        resp = Client().get(self.reviews_url)
        self.assertEqual(resp.status_code, 302)

    def test_25_assigned_reviewer_sees_submission(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        client = self._client(self.pc)
        resp = client.get(self.reviews_url)
        self.assertContains(resp, "Owner Staff")
        self.assertContains(
            resp, reverse("course_workspace:staff_timetable_review_detail", args=[tt.pk])
        )

    def test_26_unrelated_pc_cannot_see(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        client = self._client(self.pc_other)
        resp = client.get(self.reviews_url)
        self.assertNotContains(resp, "Owner Staff")

    def test_27_review_detail_shows_lines_totals(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1, 3")
        tt.project_hours = Decimal("1")
        tt.committee_hours = Decimal("1")
        tt.save(update_fields=["project_hours", "committee_hours"])
        self._submit(self.owner, tt)
        client = self._client(self.pc)
        resp = client.get(
            reverse("course_workspace:staff_timetable_review_detail", args=[tt.pk])
        )
        self.assertContains(resp, "H2BC100")
        self.assertContains(resp, "1, 3")
        self.assertContains(resp, "Total contact hours")
        self.assertContains(resp, "6")

    def test_28_reviewer_can_return(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        client = self._client(self.pc)
        resp = client.post(
            reverse("course_workspace:staff_timetable_review_detail", args=[tt.pk]),
            {"action": "return", "review_remarks": "Please revise sections"},
        )
        self.assertEqual(resp.status_code, 302)
        tt.refresh_from_db()
        self.assertEqual(tt.status, StaffSemesterTimetable.Status.RETURNED)
        self.assertEqual(tt.review_remarks, "Please revise sections")

    def test_29_returned_editable_by_owner(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        from apps.course_workspace.timetable_services import return_staff_timetable

        return_staff_timetable(self.pc, tt, "fix")
        client = self._client(self.owner)
        resp = client.get(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk])
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Save")

    def test_30_reviewer_can_approve(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        client = self._client(self.pc)
        resp = client.post(
            reverse("course_workspace:staff_timetable_review_detail", args=[tt.pk]),
            {
                "action": "approve",
                "review_remarks": "OK",
                "signature_data": DRAWN_SIGNATURE_DATA_URL,
            },
        )
        self.assertEqual(resp.status_code, 302)
        tt.refresh_from_db()
        self.assertEqual(tt.status, StaffSemesterTimetable.Status.APPROVED)

    def test_31_approved_readonly_for_owner(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        from apps.course_workspace.timetable_services import approve_staff_timetable

        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        client = self._client(self.owner)
        detail = client.get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertEqual(detail.status_code, 200)
        self.assertNotContains(detail, 'name="action" value="save"')
        edit = client.get(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk])
        )
        self.assertEqual(edit.status_code, 302)

    def test_32_non_reviewer_cannot_approve(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        client = self._client(self.unrelated)
        resp = client.post(
            reverse("course_workspace:staff_timetable_review_detail", args=[tt.pk]),
            {
                "action": "approve",
                "review_remarks": "",
                "signature_data": DRAWN_SIGNATURE_DATA_URL,
            },
        )
        self.assertIn(resp.status_code, (403, 302))
        tt.refresh_from_db()
        self.assertEqual(tt.status, StaffSemesterTimetable.Status.SUBMITTED)

    def test_33_return_approve_audit(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        AuditLog.objects.all().delete()
        client = self._client(self.pc)
        client.post(
            reverse("course_workspace:staff_timetable_review_detail", args=[tt.pk]),
            {"action": "return", "review_remarks": "fix"},
        )
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_RETURNED).exists()
        )
        tt.refresh_from_db()
        self._submit(self.owner, tt)
        AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_APPROVED).delete()
        client.post(
            reverse("course_workspace:staff_timetable_review_detail", args=[tt.pk]),
            {
                "action": "approve",
                "review_remarks": "",
                "signature_data": DRAWN_SIGNATURE_DATA_URL,
            },
        )
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_APPROVED).exists()
        )

    def test_39_no_page_view_audit(self):
        tt = self._create_tt()
        AuditLog.objects.all().delete()
        client = self._client(self.owner)
        client.get(self.qa_url)
        client.get(reverse("course_workspace:staff_timetable_detail", args=[tt.pk]))
        client.get(reverse("course_workspace:staff_timetable_edit", args=[tt.pk]))
        client.get(self.reviews_url)
        self.assertEqual(AuditLog.objects.count(), 0)

    def test_38_dashboard_home_renders(self):
        client = self._client(self.owner)
        resp = client.get(reverse("dashboard_home"))
        self.assertEqual(resp.status_code, 200)
