"""COURSE-WORKSPACE-H2B-B: Staff Semester Timetable models and services."""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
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
    StaffTimetableCourseLine,
)
from apps.course_workspace.timetable_constants import (
    AUDIT_STAFF_TIMETABLE_APPROVED,
    AUDIT_STAFF_TIMETABLE_CREATED,
    AUDIT_STAFF_TIMETABLE_RETURNED,
    AUDIT_STAFF_TIMETABLE_SUBMITTED,
    AUDIT_STAFF_TIMETABLE_UPDATED,
    GRID_END_MINUTES,
    GRID_START_MINUTES,
    NO_DEPUTY_PC_MESSAGE,
)
from apps.course_workspace.timetable_helpers import (
    SectionParseError,
    calculate_course_hours,
    calculate_total_contact_hours,
    course_contact_hours,
    make_grid_block_label,
    normalize_section_numbers,
)
from apps.course_workspace.timetable_services import (
    add_or_update_timetable_course_line,
    add_timetable_grid_block,
    approve_staff_timetable,
    create_or_get_staff_timetable,
    remove_timetable_course_line,
    return_staff_timetable,
    submit_staff_timetable,
    user_can_edit_staff_timetable,
    user_can_view_staff_timetable,
)
from apps.workflows.models import AuditLog
from tests.staff_timetable_test_helpers import ensure_grid_placement_complete
from tests.staff_timetable_sig_utils import staff_tt_signature_file

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
OTHER_UNIT = "Mechanical & Industrial Engineering"
SPEC = "Computer Engineering"
OTHER_SPEC = "Mechanical Engineering"
DEPT = "Engineering & Technology"


class StaffTimetableH2BBTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_deputy, _ = Role.objects.get_or_create(
            key="DEPUTY_PC", defaults={"name": "Deputy Program Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(
            key="HOU", defaults={"name": "Head of Unit"}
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

        cls.other_term, _ = AcademicTermSequence.objects.get_or_create(
            term_label="2025 Fall",
            defaults={
                "year": 2025,
                "term_code": AcademicTermSequence.TERM_FALL,
                "semester_number": 68,
                "sort_order": 68,
                "is_active": True,
            },
        )
        cls.other_term.start_date = None
        cls.other_term.end_date = None
        cls.other_term.save(update_fields=["start_date", "end_date"])

        cls.course = Course.objects.create(
            code="EGCE3180",
            title="Timetable Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=3,
            active=True,
        )
        cls.course_other_branch = Course.objects.create(
            code="EGCE3181",
            title="Sohar Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.SOHAR,
            hours_theory=2,
            hours_practical=3,
            active=True,
        )

        cls.superuser = User.objects.create_superuser(
            username="h2bb_super", email="h2bb.super@example.com", password="pass"
        )
        cls.owner = User.objects.create_user(
            username="h2bb_owner", email="h2bb.owner@example.com", password="pass"
        )
        cls.unrelated = User.objects.create_user(
            username="h2bb_other", email="h2bb.other@example.com", password="pass"
        )
        cls.pc = User.objects.create_user(
            username="h2bb_pc", email="h2bb.pc@example.com", password="pass"
        )
        cls.pc_other_unit = User.objects.create_user(
            username="h2bb_pc_ou", email="h2bb.pc.ou@example.com", password="pass"
        )
        cls.pc_other_branch = User.objects.create_user(
            username="h2bb_pc_ob", email="h2bb.pc.ob@example.com", password="pass"
        )
        cls.deputy = User.objects.create_user(
            username="h2bb_dep", email="h2bb.dep@example.com", password="pass"
        )
        cls.hou = User.objects.create_user(
            username="h2bb_hou", email="h2bb.hou@example.com", password="pass"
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
            user=cls.pc_other_unit,
            name="PC Other Unit",
            email=cls.pc_other_unit.email,
            role=cls.role_pc,
            unit=OTHER_UNIT,
            specialization=OTHER_SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.pc_other_branch,
            name="PC Sohar",
            email=cls.pc_other_branch.email,
            role=cls.role_pc,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.SOHAR,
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
        StaffProfile.objects.create(
            user=cls.hou,
            name="HoU Muscat",
            email=cls.hou.email,
            role=cls.role_hou,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.superuser,
            name="Super Staff",
            email=cls.superuser.email,
            role=cls.role_lecturer,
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
        cls.offering_other_branch = CourseOffering.objects.create(
            course=cls.course_other_branch,
            term=cls.term,
            branch=UtasBranch.SOHAR,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            status=CourseOffering.Status.ACTIVE,
            created_by=cls.pc_other_branch,
        )
        cls.offering_other_term = CourseOffering.objects.create(
            course=cls.course,
            term=cls.other_term,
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

    def _create_timetable(self, user=None, term=None):
        user = user or self.owner
        result = create_or_get_staff_timetable(user, term=term or self.term)
        self.assertTrue(result.ok, result.error)
        return result.timetable

    def _submit(self, user, tt):
        ensure_grid_placement_complete(user, tt)
        return submit_staff_timetable(user, tt, signature_file=staff_tt_signature_file())

    # --- Model / uniqueness ---

    def test_01_create_timetable_for_staff_term_branch(self):
        tt = self._create_timetable()
        self.assertEqual(tt.staff_profile_id, self.owner_sp.pk)
        self.assertEqual(tt.term_id, self.term.pk)
        self.assertEqual(tt.branch, UtasBranch.MUSCAT)
        self.assertEqual(tt.status, StaffSemesterTimetable.Status.DRAFT)

    def test_02_duplicate_active_timetable_blocked(self):
        self._create_timetable()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                StaffSemesterTimetable.objects.create(
                    staff_profile=self.owner_sp,
                    term=self.term,
                    branch=UtasBranch.MUSCAT,
                    unit=UNIT,
                    status=StaffSemesterTimetable.Status.DRAFT,
                    created_by=self.owner,
                )

    def test_03_archived_does_not_block_new_active(self):
        tt = self._create_timetable()
        tt.status = StaffSemesterTimetable.Status.ARCHIVED
        tt.archived_at = timezone.now()
        tt.save(update_fields=["status", "archived_at", "updated_at"])
        result = create_or_get_staff_timetable(self.owner, term=self.term)
        self.assertTrue(result.ok)
        self.assertTrue(result.created)
        self.assertNotEqual(result.timetable.pk, tt.pk)
        self.assertEqual(result.timetable.status, StaffSemesterTimetable.Status.DRAFT)

    def test_04_course_line_matching_offering(self):
        tt = self._create_timetable()
        line = add_or_update_timetable_course_line(
            self.owner, tt, self.offering, "1, 3"
        )
        self.assertEqual(line.course_offering_id, self.offering.pk)
        self.assertEqual(line.sections_normalized, [1, 3])

    def test_05_course_line_rejects_other_branch(self):
        tt = self._create_timetable()
        with self.assertRaises(ValidationError):
            add_or_update_timetable_course_line(
                self.owner, tt, self.offering_other_branch, "1"
            )

    def test_06_course_line_rejects_other_term(self):
        tt = self._create_timetable()
        with self.assertRaises(ValidationError):
            add_or_update_timetable_course_line(
                self.owner, tt, self.offering_other_term, "1"
            )

    # --- Sections / hours ---

    def test_07_normalize_sections_basic(self):
        self.assertEqual(normalize_section_numbers("1, 3"), [1, 3])

    def test_08_normalize_sections_dedupe_sort(self):
        self.assertEqual(normalize_section_numbers("01, 3, 3"), [1, 3])

    def test_09_invalid_sections_rejected(self):
        with self.assertRaises(SectionParseError):
            normalize_section_numbers("1, a")

    def test_10_zero_negative_sections_rejected(self):
        with self.assertRaises(SectionParseError):
            normalize_section_numbers("0, 1")
        with self.assertRaises(SectionParseError):
            normalize_section_numbers("-1, 2")

    def test_11_course_contact_hours_theory_only(self):
        self.assertEqual(course_contact_hours(self.course), Decimal("2"))

    def test_12_practical_hours_ignored(self):
        self.assertEqual(self.course.hours_practical, 3)
        self.assertEqual(course_contact_hours(self.course), Decimal("2"))

    def test_13_course_hours_theory_times_sections(self):
        self.assertEqual(
            calculate_course_hours(self.course, [1, 3]),
            Decimal("4"),
        )

    def test_14_example_theory2_practical3_sections_gives_4_not_10(self):
        hours = calculate_course_hours(self.course, [1, 3])
        self.assertEqual(hours, Decimal("4"))
        self.assertNotEqual(hours, Decimal("10"))

    def test_15_total_contact_hours(self):
        tt = self._create_timetable()
        tt.project_hours = Decimal("1.5")
        tt.committee_hours = Decimal("0.5")
        tt.save(update_fields=["project_hours", "committee_hours", "updated_at"])
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1, 3")
        self.assertEqual(calculate_total_contact_hours(tt), Decimal("6"))

    # --- Permissions ---

    def test_16_owner_can_view(self):
        tt = self._create_timetable()
        self.assertTrue(user_can_view_staff_timetable(self.owner, tt))

    def test_17_owner_can_edit_draft(self):
        tt = self._create_timetable()
        self.assertTrue(user_can_edit_staff_timetable(self.owner, tt))

    def test_18_owner_can_edit_returned(self):
        tt = self._create_timetable()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        return_staff_timetable(self.pc, tt, "fix sections")
        tt.refresh_from_db()
        self.assertEqual(tt.status, StaffSemesterTimetable.Status.RETURNED)
        self.assertTrue(user_can_edit_staff_timetable(self.owner, tt))

    def test_19_owner_cannot_edit_submitted(self):
        tt = self._create_timetable()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        tt.refresh_from_db()
        self.assertFalse(user_can_edit_staff_timetable(self.owner, tt))

    def test_20_owner_cannot_edit_approved(self):
        tt = self._create_timetable()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        tt.refresh_from_db()
        self.assertFalse(user_can_edit_staff_timetable(self.owner, tt))

    def test_21_unrelated_cannot_view(self):
        tt = self._create_timetable()
        self.assertFalse(user_can_view_staff_timetable(self.unrelated, tt))

    def test_22_pc_same_branch_unit_can_view(self):
        tt = self._create_timetable()
        self.assertTrue(user_can_view_staff_timetable(self.pc, tt))

    def test_23_pc_other_branch_cannot_view(self):
        tt = self._create_timetable()
        self.assertFalse(user_can_view_staff_timetable(self.pc_other_branch, tt))

    def test_24_pc_other_unit_cannot_view(self):
        tt = self._create_timetable()
        self.assertFalse(user_can_view_staff_timetable(self.pc_other_unit, tt))

    def test_25_superuser_can_view_edit(self):
        tt = self._create_timetable()
        self.assertTrue(user_can_view_staff_timetable(self.superuser, tt))
        self.assertTrue(user_can_edit_staff_timetable(self.superuser, tt))

    # --- Grid blocks ---

    def test_26_grid_block_valid_half_hour(self):
        tt = self._create_timetable()
        line = add_or_update_timetable_course_line(
            self.owner, tt, self.offering, "1, 3"
        )
        block = add_timetable_grid_block(
            self.owner,
            tt,
            line,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=1,
            location="T1",
        )
        self.assertEqual(block.day, "SUN")
        self.assertEqual(block.label, "EGCE3180 // 1 // T1")

    def test_27_grid_block_rejects_outside_range(self):
        tt = self._create_timetable()
        line = add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        with self.assertRaises(ValidationError):
            add_timetable_grid_block(
                self.owner,
                tt,
                line,
                day="MON",
                start_minutes=7 * 60,
                end_minutes=8 * 60,
                section_number=1,
            location="T1",
        )
        with self.assertRaises(ValidationError):
            add_timetable_grid_block(
                self.owner,
                tt,
                line,
                day="MON",
                start_minutes=17 * 60,
                end_minutes=GRID_END_MINUTES + 30,
                section_number=1,
            location="T1",
        )

    def test_28_grid_block_rejects_non_30_boundary(self):
        tt = self._create_timetable()
        line = add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        with self.assertRaises(ValidationError):
            add_timetable_grid_block(
                self.owner,
                tt,
                line,
                day="TUE",
                start_minutes=8 * 60 + 15,
                end_minutes=9 * 60,
                section_number=1,
            location="T1",
        )

    def test_29_grid_block_rejects_overlap(self):
        tt = self._create_timetable()
        line = add_or_update_timetable_course_line(self.owner, tt, self.offering, "1, 3")
        add_timetable_grid_block(
            self.owner,
            tt,
            line,
            day="WED",
            start_minutes=8 * 60,
            end_minutes=10 * 60,
            section_number=1,
            location="T1",
        )
        with self.assertRaises(ValidationError):
            add_timetable_grid_block(
                self.owner,
                tt,
                line,
                day="WED",
                start_minutes=9 * 60,
                end_minutes=11 * 60,
                section_number=3,
            location="T1",
        )

    def test_30_grid_block_allows_non_overlap(self):
        tt = self._create_timetable()
        line = add_or_update_timetable_course_line(self.owner, tt, self.offering, "1, 3")
        add_timetable_grid_block(
            self.owner,
            tt,
            line,
            day="THU",
            start_minutes=8 * 60,
            end_minutes=10 * 60,
            section_number=1,
            location="T1",
        )
        block2 = add_timetable_grid_block(
            self.owner,
            tt,
            line,
            day="THU",
            start_minutes=10 * 60,
            end_minutes=12 * 60,
            section_number=3,
            location="T1",
        )
        self.assertEqual(block2.start_minutes, 10 * 60)

    def test_31_grid_block_label_format(self):
        tt = self._create_timetable()
        line = add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self.assertEqual(make_grid_block_label(line, 1), "EGCE3180 // 1")

    # --- Approval ---

    def test_32_non_pc_submit_routes_to_scoped_pc(self):
        tt = self._create_timetable()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        tt.refresh_from_db()
        self.assertEqual(tt.status, StaffSemesterTimetable.Status.SUBMITTED)
        self.assertEqual(tt.submitted_to_id, self.pc.pk)

    def test_33_pc_submitter_routes_to_deputy(self):
        pc_sp = self.pc.staff_profile
        CourseStaffAssignment.objects.create(
            offering=self.offering,
            staff_profile=pc_sp,
            role=CourseStaffAssignment.Role.LECTURER,
            assigned_by=self.pc,
            is_active=True,
        )
        result = create_or_get_staff_timetable(self.pc, term=self.term)
        self.assertTrue(result.ok)
        tt = result.timetable
        add_or_update_timetable_course_line(self.pc, tt, self.offering, "1")
        self._submit(self.pc, tt)
        tt.refresh_from_db()
        self.assertEqual(tt.submitted_to_id, self.deputy.pk)

    def test_34_pc_without_deputy_clear_error(self):
        # Remove deputy from scope by changing unit
        dep_sp = self.deputy.staff_profile
        dep_sp.unit = OTHER_UNIT
        dep_sp.save(update_fields=["unit"])
        pc_sp = self.pc.staff_profile
        CourseStaffAssignment.objects.create(
            offering=self.offering,
            staff_profile=pc_sp,
            role=CourseStaffAssignment.Role.LECTURER,
            assigned_by=self.pc,
            is_active=True,
        )
        result = create_or_get_staff_timetable(self.pc, term=self.term)
        tt = result.timetable
        add_or_update_timetable_course_line(self.pc, tt, self.offering, "1")
        with self.assertRaises(ValidationError) as ctx:
            self._submit(self.pc, tt)
        self.assertIn(NO_DEPUTY_PC_MESSAGE, str(ctx.exception))
        # restore for other tests in class — setUpTestData is shared; fix deputy
        dep_sp.unit = UNIT
        dep_sp.save(update_fields=["unit"])

    def test_35_approver_can_return(self):
        tt = self._create_timetable()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        return_staff_timetable(self.pc, tt, "Please revise")
        tt.refresh_from_db()
        self.assertEqual(tt.status, StaffSemesterTimetable.Status.RETURNED)
        self.assertEqual(tt.review_remarks, "Please revise")

    def test_36_approver_can_approve(self):
        tt = self._create_timetable()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        approve_staff_timetable(self.pc, tt, "OK", signature_file=staff_tt_signature_file())
        tt.refresh_from_db()
        self.assertEqual(tt.status, StaffSemesterTimetable.Status.APPROVED)

    def test_37_non_approver_cannot_approve(self):
        tt = self._create_timetable()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        with self.assertRaises(PermissionDenied):
            approve_staff_timetable(self.unrelated, tt, signature_file=staff_tt_signature_file())

    def test_38_approved_readonly_for_owner(self):
        tt = self._create_timetable()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self._submit(self.owner, tt)
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        tt.refresh_from_db()
        self.assertFalse(user_can_edit_staff_timetable(self.owner, tt))
        with self.assertRaises(PermissionDenied):
            add_or_update_timetable_course_line(self.owner, tt, self.offering, "1, 2")

    # --- Audit ---

    def test_39_audit_on_create_update_submit_return_approve(self):
        AuditLog.objects.all().delete()
        tt = self._create_timetable()
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_CREATED).exists()
        )
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_UPDATED).exists()
        )
        self._submit(self.owner, tt)
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_SUBMITTED).exists()
        )
        return_staff_timetable(self.pc, tt, "fix")
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_RETURNED).exists()
        )
        self._submit(self.owner, tt)
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_APPROVED).exists()
        )

    def test_40_no_audit_on_permission_checks(self):
        tt = self._create_timetable()
        AuditLog.objects.all().delete()
        user_can_view_staff_timetable(self.owner, tt)
        user_can_edit_staff_timetable(self.owner, tt)
        user_can_view_staff_timetable(self.unrelated, tt)
        self.assertEqual(AuditLog.objects.count(), 0)

    def test_remove_course_line_and_blocks(self):
        tt = self._create_timetable()
        line = add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        add_timetable_grid_block(
            self.owner,
            tt,
            line,
            day="SUN",
            start_minutes=8 * 60,
            end_minutes=10 * 60,
            section_number=1,
            location="T1",
        )
        remove_timetable_course_line(self.owner, line)
        self.assertFalse(StaffTimetableCourseLine.objects.filter(pk=line.pk).exists())
        self.assertEqual(tt.grid_blocks.count(), 0)

    def test_41_dashboard_home_still_renders(self):
        client = Client()
        client.force_login(self.owner)
        resp = client.get(reverse("dashboard_home"))
        self.assertEqual(resp.status_code, 200)
