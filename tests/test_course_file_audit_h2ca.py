"""COURSE-WORKSPACE-H2C-A — Course File Audit foundation + readiness adapters."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.cdp_builder.models import CDPDocument
from apps.course_audit.models import CourseAuditRequest
from apps.course_workspace.course_file_audit_constants import (
    AUDIT_COURSE_FILE_AUDIT_ACKNOWLEDGED,
    AUDIT_COURSE_FILE_AUDIT_COMPLETED,
    AUDIT_COURSE_FILE_AUDIT_CREATED,
    AUDIT_COURSE_FILE_AUDIT_UPDATED,
    COURSE_FILE_AUDIT_ROW_DEFS,
    ITEM_KEYS,
    SYSTEM_AVAILABLE,
    SYSTEM_COMING_NEXT,
    SYSTEM_NOT_OK,
    SYSTEM_PENDING,
)
from apps.course_workspace.course_file_audit_readiness import (
    required_exam_moderation_types,
    summarize_course_file_audit_readiness,
)
from apps.course_workspace.course_file_audit_services import (
    CourseFileAuditError,
    acknowledge_course_file_audit,
    complete_course_file_audit,
    create_or_get_course_file_audit,
    ensure_course_file_audit_items,
    get_course_file_audit_for_offering,
    sync_course_file_audit_readiness,
    update_course_file_audit_item,
    user_can_manage_course_file_audit,
    user_can_view_course_file_audit,
)
from apps.course_workspace.models import (
    CourseFileAudit,
    CourseFileAuditItem,
    CourseStaffAssignment,
    StaffSemesterTimetable,
)
from apps.course_workspace.qa_compliance_display import build_semester_qa_compliance_page
from apps.course_workspace.services import assign_course_staff, create_or_get_course_offering
from apps.exam_moderation.models import ExamModerationRequest
from apps.final_results.models import FinalResultsOffering
from apps.workflows.models import AuditLog, WorkflowInstance

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


class CourseFileAuditH2CATests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(
            key="HOU", defaults={"name": "Head of Unit"}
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
            code="H2CA100",
            title="Course File Audit Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )

        cls.superuser = User.objects.create_superuser(
            username="h2ca_super", email="h2ca.super@example.com", password="pass"
        )
        cls.coord = User.objects.create_user(
            username="h2ca_coord", email="h2ca.coord@example.com", password="pass"
        )
        cls.lecturer = User.objects.create_user(
            username="h2ca_lect", email="h2ca.lect@example.com", password="pass"
        )
        cls.unrelated = User.objects.create_user(
            username="h2ca_none", email="h2ca.none@example.com", password="pass"
        )
        cls.pc = User.objects.create_user(
            username="h2ca_pc", email="h2ca.pc@example.com", password="pass"
        )
        cls.pc_other_branch = User.objects.create_user(
            username="h2ca_pc_ob", email="h2ca.pc.ob@example.com", password="pass"
        )
        cls.pc_other_unit = User.objects.create_user(
            username="h2ca_pc_ou", email="h2ca.pc.ou@example.com", password="pass"
        )
        cls.hou = User.objects.create_user(
            username="h2ca_hou", email="h2ca.hou@example.com", password="pass"
        )

        for user, name, role, branch, unit in (
            (cls.coord, "Coord", cls.role_lecturer, UtasBranch.MUSCAT, UNIT),
            (cls.lecturer, "Lecturer", cls.role_lecturer, UtasBranch.MUSCAT, UNIT),
            (cls.unrelated, "Unrelated", cls.role_lecturer, UtasBranch.MUSCAT, UNIT),
            (cls.pc, "PC", cls.role_pc, UtasBranch.MUSCAT, UNIT),
            (cls.pc_other_branch, "PC Other Branch", cls.role_pc, UtasBranch.SALALAH, UNIT),
            (cls.pc_other_unit, "PC Other Unit", cls.role_pc, UtasBranch.MUSCAT, "Other Unit"),
            (cls.hou, "HoU", cls.role_hou, UtasBranch.MUSCAT, UNIT),
        ):
            StaffProfile.objects.create(
                user=user,
                name=name,
                email=user.email,
                role=role,
                branch=branch,
                unit=unit,
                department=DEPT,
                specialization=SPEC,
            )

        cls.offering, _ = create_or_get_course_offering(
            actor=cls.superuser,
            course=cls.course,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        assign_course_staff(
            actor=cls.superuser,
            offering=cls.offering,
            staff_profile=cls.coord.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
        )
        assign_course_staff(
            actor=cls.superuser,
            offering=cls.offering,
            staff_profile=cls.lecturer.staff_profile,
            role=CourseStaffAssignment.Role.LECTURER,
        )

        from apps.cdp_builder.course_workspace_create import (
            academic_year_from_offering_term,
            semester_term_from_offering,
        )

        cls.academic_year = academic_year_from_offering_term(cls.offering)
        cls.semester = semester_term_from_offering(cls.offering)

    def _row(self, readiness, key: str):
        return next(r for r in readiness if r.item_key == key)

    def _make_timetable(self, *, status="APPROVED"):
        return StaffSemesterTimetable.objects.create(
            staff_profile=self.coord.staff_profile,
            term=self.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            specialization=SPEC,
            status=status,
            created_by=self.coord,
        )

    def _make_cdp(self, *, status="APPROVED", data=None):
        return CDPDocument.objects.create(
            owner=self.coord,
            course_code=self.course.code,
            course_title=self.course.title,
            semester=self.semester or "Spring",
            academic_year=self.academic_year,
            branch=UtasBranch.MUSCAT,
            status=status,
            data=data or {"semester_term": self.semester or "Spring"},
        )

    def _make_cga(self, *, approval_status=FinalResultsOffering.APPROVAL_APPROVED):
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            created_by=self.coord,
        )
        return FinalResultsOffering.objects.create(
            course=self.course,
            semester=self.semester or "Spring",
            academic_year=self.academic_year,
            branch=UtasBranch.MUSCAT,
            approval_status=approval_status,
            created_by=self.coord,
            workflow=wf,
        )

    def _make_em(self, *, template_used_for="FINAL", status="MODERATION_APPROVED"):
        return ExamModerationRequest.objects.create(
            created_by=self.coord,
            owner=self.coord,
            source_type="COURSE_DB",
            source_course=self.course,
            semester=self.semester or "Spring",
            academic_year=self.academic_year,
            unit=UNIT,
            course_code=self.course.code,
            course_title=self.course.title,
            branch=UtasBranch.MUSCAT,
            template_used_for=template_used_for,
            mid_sem_exam_marks=20,
            final_exam_marks=50,
            status=status,
        )

    def _make_course_audit(self, *, status="COMPLETED", pc_review=None):
        cdp = self._make_cdp()
        wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            created_by=self.coord,
        )
        result = {
            "pc_review": pc_review
            or [
                {
                    "criterion": "updated_vs_previous",
                    "rating": "meet",
                    "remarks": "ok",
                    "evidence": "e",
                }
            ],
            "cc_review": [],
        }
        return CourseAuditRequest.objects.create(
            workflow=wf,
            course=self.course,
            cdp_document=cdp,
            created_by=self.coord,
            branch=UtasBranch.MUSCAT,
            status=status,
            audit_result_json=result,
            pc_review_override_json={
                r["criterion"]: r for r in result["pc_review"] if r.get("criterion")
            },
        )

    # --- Fixed rows / create ---

    def test_create_course_file_audit_for_offering(self):
        audit, created = create_or_get_course_file_audit(self.superuser, self.offering)
        self.assertTrue(created)
        self.assertEqual(audit.course_offering_id, self.offering.pk)
        self.assertEqual(audit.course_id, self.course.pk)
        self.assertEqual(audit.term_id, self.term.pk)
        self.assertEqual(audit.branch, UtasBranch.MUSCAT)
        self.assertEqual(audit.unit, UNIT)
        self.assertEqual(audit.specialization, SPEC)
        self.assertEqual(audit.audited_staff_profile_id, self.coord.staff_profile.pk)

    def test_duplicate_active_audit_blocked(self):
        create_or_get_course_file_audit(self.superuser, self.offering)
        with self.assertRaises(IntegrityError):
            CourseFileAudit.objects.create(
                course_offering=self.offering,
                term=self.term,
                course=self.course,
                branch=UtasBranch.MUSCAT,
                unit=UNIT,
                specialization=SPEC,
                created_by=self.superuser,
            )

    def test_archived_audit_allows_new_active(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        audit.status = CourseFileAudit.Status.ARCHIVED
        audit.archived_at = timezone.now()
        audit.save(update_fields=["status", "archived_at", "updated_at"])
        audit2, created = create_or_get_course_file_audit(self.superuser, self.offering)
        self.assertTrue(created)
        self.assertNotEqual(audit2.pk, audit.pk)
        self.assertEqual(
            CourseFileAudit.objects.filter(course_offering=self.offering)
            .exclude(status=CourseFileAudit.Status.ARCHIVED)
            .count(),
            1,
        )

    def test_create_or_get_creates_exactly_16_items(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        self.assertEqual(audit.items.count(), 16)
        self.assertEqual(
            set(audit.items.values_list("item_key", flat=True)),
            set(ITEM_KEYS),
        )

    def test_ensure_items_does_not_duplicate(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        ensure_course_file_audit_items(audit)
        ensure_course_file_audit_items(audit)
        self.assertEqual(audit.items.count(), 16)

    def test_fixed_item_keys_and_order(self):
        self.assertEqual(tuple(r.item_key for r in COURSE_FILE_AUDIT_ROW_DEFS), ITEM_KEYS)
        readiness = summarize_course_file_audit_readiness(self.offering)
        self.assertEqual(tuple(r.item_key for r in readiness), ITEM_KEYS)
        self.assertEqual(
            tuple(r.official_number for r in readiness),
            tuple(r.official_number for r in COURSE_FILE_AUDIT_ROW_DEFS),
        )

    def test_unknown_item_key_rejected(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        with self.assertRaises(CourseFileAuditError):
            update_course_file_audit_item(
                self.superuser, audit, "cf99", "CHECKED", remarks="x"
            )

    def test_missing_coordinator_tolerated(self):
        CourseStaffAssignment.objects.filter(
            offering=self.offering, role=CourseStaffAssignment.Role.COORDINATOR
        ).update(is_active=False)
        audit, created = create_or_get_course_file_audit(self.superuser, self.offering)
        self.assertTrue(created)
        self.assertIsNone(audit.audited_staff_profile)
        # restore
        CourseStaffAssignment.objects.filter(
            offering=self.offering, role=CourseStaffAssignment.Role.COORDINATOR
        ).update(is_active=True)

    # --- Readiness cf01 / cf02 ---

    def test_cf01_available_when_approved_timetable(self):
        self._make_timetable(status="APPROVED")
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf01")
        self.assertEqual(row.system_status, SYSTEM_AVAILABLE)
        self.assertEqual(row.display_status, "Available")

    def test_cf01_pending_without_approved_timetable(self):
        self._make_timetable(status="DRAFT")
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf01")
        self.assertEqual(row.system_status, SYSTEM_PENDING)

    def test_cf02_available_when_approved_cdp(self):
        self._make_cdp(status="APPROVED")
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf02")
        self.assertEqual(row.system_status, SYSTEM_AVAILABLE)

    def test_cf02_pending_without_approved_cdp(self):
        self._make_cdp(status="DRAFT")
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf02")
        self.assertEqual(row.system_status, SYSTEM_PENDING)

    # --- cf09 CGA ---

    def test_cf09_available_when_approved_cga(self):
        self._make_cga(approval_status=FinalResultsOffering.APPROVAL_APPROVED)
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf09")
        self.assertEqual(row.system_status, SYSTEM_AVAILABLE)
        self.assertIn("Course Grade Analysis", row.source_label)

    def test_cf09_pending_when_missing(self):
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf09")
        self.assertEqual(row.system_status, SYSTEM_PENDING)

    def test_cf09_pending_when_draft_or_submitted(self):
        self._make_cga(approval_status=FinalResultsOffering.APPROVAL_DRAFT)
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf09")
        self.assertEqual(row.system_status, SYSTEM_PENDING)
        FinalResultsOffering.objects.all().delete()
        self._make_cga(approval_status=FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf09")
        self.assertEqual(row.system_status, SYSTEM_PENDING)

    # --- cf10 Exam Moderation ---

    def test_cf10_final_only_when_final_approved(self):
        self._make_em(template_used_for="FINAL", status="MODERATION_APPROVED")
        self.assertEqual(required_exam_moderation_types(self.offering), ("FINAL",))
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf10")
        self.assertEqual(row.system_status, SYSTEM_AVAILABLE)
        self.assertIn("Final approved", row.source_label)

    def test_cf10_mid_and_final_both_approved(self):
        self._make_em(template_used_for="MID", status="MODERATION_APPROVED")
        self._make_em(template_used_for="FINAL", status="MODERATION_APPROVED")
        self.assertEqual(required_exam_moderation_types(self.offering), ("MID", "FINAL"))
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf10")
        self.assertEqual(row.system_status, SYSTEM_AVAILABLE)
        self.assertIn("Mid and Final approved", row.source_label)

    def test_cf10_pending_when_final_missing(self):
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf10")
        self.assertEqual(row.system_status, SYSTEM_PENDING)
        self.assertIn("Final missing", row.source_label)

    def test_cf10_pending_when_mid_required_but_missing(self):
        self._make_em(template_used_for="MID", status="DRAFT")
        self._make_em(template_used_for="FINAL", status="MODERATION_APPROVED")
        self.assertEqual(required_exam_moderation_types(self.offering), ("MID", "FINAL"))
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf10")
        self.assertEqual(row.system_status, SYSTEM_PENDING)
        self.assertIn("Mid missing", row.source_label)

    def test_cf10_does_not_require_mid_without_signal(self):
        self.assertEqual(required_exam_moderation_types(self.offering), ("FINAL",))
        self._make_em(template_used_for="FINAL", status="MODERATION_APPROVED")
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf10")
        self.assertEqual(row.system_status, SYSTEM_AVAILABLE)

    def test_cf10_cdp_mid_assessment_requires_mid(self):
        self._make_cdp(
            status="APPROVED",
            data={
                "semester_term": self.semester or "Spring",
                "assessments_theory": [{"type": "Mid-Semester Exam", "weight": 20}],
            },
        )
        self.assertEqual(required_exam_moderation_types(self.offering), ("MID", "FINAL"))

    def test_cf10_draft_moderation_not_approved(self):
        self._make_em(template_used_for="FINAL", status="DRAFT")
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf10")
        self.assertEqual(row.system_status, SYSTEM_PENDING)

    # --- cf11 / cf12 Course Audit ---

    def test_cf11_available_when_completed_course_audit(self):
        self._make_course_audit(status="COMPLETED")
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf11")
        self.assertEqual(row.system_status, SYSTEM_AVAILABLE)

    def test_cf11_pending_without_completed(self):
        self._make_course_audit(status="DRAFT")
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf11")
        self.assertEqual(row.system_status, SYSTEM_PENDING)

    def test_cf12_yes_when_criterion_meet(self):
        self._make_course_audit(
            status="COMPLETED",
            pc_review=[
                {
                    "criterion": "updated_vs_previous",
                    "rating": "meet",
                    "remarks": "",
                    "evidence": "",
                }
            ],
        )
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf12")
        self.assertEqual(row.system_status, SYSTEM_AVAILABLE)
        self.assertEqual(row.display_status, "Yes")

    def test_cf12_no_when_criterion_below(self):
        self._make_course_audit(
            status="COMPLETED",
            pc_review=[
                {
                    "criterion": "updated_vs_previous",
                    "rating": "below",
                    "remarks": "",
                    "evidence": "",
                }
            ],
        )
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf12")
        self.assertEqual(row.system_status, SYSTEM_NOT_OK)
        self.assertEqual(row.display_status, "No")

    def test_cf12_pending_when_criterion_missing(self):
        self._make_course_audit(
            status="COMPLETED",
            pc_review=[{"criterion": "coverage_vs_outcomes", "rating": "meet"}],
        )
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf12")
        self.assertEqual(row.system_status, SYSTEM_PENDING)
        self.assertIn("not found", row.source_label.lower())

    def test_cf12_pending_without_completed_audit(self):
        row = self._row(summarize_course_file_audit_readiness(self.offering), "cf12")
        self.assertEqual(row.system_status, SYSTEM_PENDING)

    def test_manual_future_rows_coming_next(self):
        readiness = summarize_course_file_audit_readiness(self.offering)
        # cf03 is now a real workflow (Course Delivery Follow-up) — see H2C-A-B.
        # cf13/cf14/cf15 are now Student E-learning Verification — see H2C-A-C.
        # cf04–cf08 are now attendance staff self-assessment — see H2C-A-D.
        # cf16 remains internally conservative (Coming next) but is hidden staff-facing.
        coming_next_keys = {"cf16"}
        for row in readiness:
            if row.item_key in coming_next_keys:
                self.assertEqual(row.system_status, SYSTEM_COMING_NEXT)

    # --- Permissions ---

    def test_assigned_staff_can_view(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        self.assertTrue(user_can_view_course_file_audit(self.coord, audit))
        self.assertTrue(user_can_view_course_file_audit(self.lecturer, audit))

    def test_unrelated_cannot_view(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        self.assertFalse(user_can_view_course_file_audit(self.unrelated, audit))

    def test_pc_same_branch_unit_can_view(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        self.assertTrue(user_can_view_course_file_audit(self.pc, audit))

    def test_pc_other_branch_cannot_view(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        self.assertFalse(user_can_view_course_file_audit(self.pc_other_branch, audit))

    def test_pc_other_unit_cannot_view(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        self.assertFalse(user_can_view_course_file_audit(self.pc_other_unit, audit))

    def test_hou_same_branch_unit_can_view(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        self.assertTrue(user_can_view_course_file_audit(self.hou, audit))

    def test_superuser_can_view_and_manage(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        self.assertTrue(user_can_view_course_file_audit(self.superuser, audit))
        self.assertTrue(user_can_manage_course_file_audit(self.superuser, audit))

    def test_manage_conservative_without_qa_role(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        self.assertFalse(user_can_manage_course_file_audit(self.pc, audit))
        self.assertFalse(user_can_manage_course_file_audit(self.hou, audit))
        self.assertFalse(user_can_manage_course_file_audit(self.coord, audit))

    # --- Workflow ---

    def test_manager_can_update_item(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        item = update_course_file_audit_item(
            self.superuser, audit, "cf01", "CHECKED", remarks="OK"
        )
        self.assertEqual(item.reviewer_result, "CHECKED")
        self.assertEqual(item.remarks, "OK")

    def test_non_manager_cannot_update_item(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        with self.assertRaises(CourseFileAuditError):
            update_course_file_audit_item(self.pc, audit, "cf01", "CHECKED")

    def test_complete_sets_completed(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        complete_course_file_audit(self.superuser, audit, auditor_comments="Done")
        audit.refresh_from_db()
        self.assertEqual(audit.status, CourseFileAudit.Status.COMPLETED)
        self.assertIsNotNone(audit.audit_date)
        self.assertIsNotNone(audit.completed_at)

    def test_audited_staff_can_acknowledge(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        complete_course_file_audit(self.superuser, audit)
        acknowledge_course_file_audit(self.coord, audit)
        audit.refresh_from_db()
        self.assertEqual(audit.status, CourseFileAudit.Status.ACKNOWLEDGED)
        self.assertEqual(audit.staff_acknowledged_by_id, self.coord.staff_profile.pk)

    def test_unrelated_cannot_acknowledge(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        complete_course_file_audit(self.superuser, audit)
        with self.assertRaises(CourseFileAuditError):
            acknowledge_course_file_audit(self.unrelated, audit)

    # --- Audit log ---

    def test_audit_log_created_updated_completed_acknowledged(self):
        before = AuditLog.objects.count()
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        self.assertTrue(
            AuditLog.objects.filter(
                action=AUDIT_COURSE_FILE_AUDIT_CREATED, entity_id=str(audit.pk)
            ).exists()
        )
        update_course_file_audit_item(self.superuser, audit, "cf16", "CHECKED")
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_COURSE_FILE_AUDIT_UPDATED).exists()
        )
        complete_course_file_audit(self.superuser, audit)
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_COURSE_FILE_AUDIT_COMPLETED).exists()
        )
        acknowledge_course_file_audit(self.coord, audit)
        self.assertTrue(
            AuditLog.objects.filter(
                action=AUDIT_COURSE_FILE_AUDIT_ACKNOWLEDGED
            ).exists()
        )
        self.assertGreater(AuditLog.objects.count(), before)

    def test_readiness_helper_writes_no_audit(self):
        before = AuditLog.objects.count()
        summarize_course_file_audit_readiness(self.offering)
        sync_course_file_audit_readiness(
            create_or_get_course_file_audit(self.superuser, self.offering)[0]
        )
        # create writes one; readiness/sync alone should not add more on second call
        create_count = AuditLog.objects.filter(
            action=AUDIT_COURSE_FILE_AUDIT_CREATED
        ).count()
        self.assertEqual(create_count, 1)
        # Pure readiness before create:
        AuditLog.objects.all().delete()
        summarize_course_file_audit_readiness(self.offering)
        self.assertEqual(AuditLog.objects.count(), 0)
        del before  # silence unused

    # --- Semester QA display ---

    def test_semester_qa_uses_readiness_adapters(self):
        self._make_timetable(status="APPROVED")
        self._make_cdp(status="APPROVED")
        self._make_cga()
        self._make_em(template_used_for="FINAL", status="MODERATION_APPROVED")
        self._make_course_audit(status="COMPLETED")
        page = build_semester_qa_compliance_page(self.coord)
        self.assertTrue(page.course_cards)
        card = page.course_cards[0]
        by_code = {r.code: r for r in card.evidence_rows}
        self.assertEqual(by_code["1"].status, "Available")
        self.assertEqual(by_code["2"].status, "Available")
        self.assertEqual(by_code["4"].status, "Available")
        self.assertEqual(by_code["5"].status, "Available")
        self.assertEqual(by_code["6"].status, "Available")
        self.assertEqual(by_code["6.1"].status, "Yes")

    def test_semester_qa_page_renders_without_audit_log(self):
        client = Client()
        self.assertTrue(client.login(username="h2ca_coord", password="pass"))
        before = AuditLog.objects.count()
        url = reverse("course_workspace:semester_qa_compliance")
        response = client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Marks Record")
        self.assertContains(response, "Assessment Files")
        self.assertContains(response, "Course Material")
        self.assertEqual(AuditLog.objects.count(), before)

    def test_get_for_offering_returns_active(self):
        audit, _ = create_or_get_course_file_audit(self.superuser, self.offering)
        self.assertEqual(get_course_file_audit_for_offering(self.offering).pk, audit.pk)
