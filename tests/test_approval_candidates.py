"""ROLE-H2-1B: branch-scoped approval candidate helper tests."""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.approval_candidates import (
    TARGET_ROLE_ANY_IN_SCOPE_STAFF,
    TARGET_ROLE_DEPUTY_PC,
    RecordScope,
    actor_scope_for_workflow,
    candidate_staff_for_workflow_selection,
    extract_record_scope,
    program_coordinator_candidates_for_record,
    deputy_pc_candidates_for_record,
    user_can_assign_workflow_approver,
    user_is_in_scope_for_record,
)
from apps.accounts.deputy_pc import user_is_deputy_pc
from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.course_audit.models import CourseAuditRequest
from apps.exam_moderation.models import ExamModerationRequest
from apps.final_results.models import FinalResultsOffering
from apps.workflows.models import WorkflowInstance

User = get_user_model()

DEPT = "Engineering & Technology"
SPEC = "Computer Engineering"
UNIT = "Electrical, Electronics & Computer Engineering"


class ApprovalCandidateFixtures(TestCase):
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
        cls.role_hou, _ = Role.objects.get_or_create(
            key="HOU", defaults={"name": "Head of Unit"}
        )
        cls.role_hod, _ = Role.objects.get_or_create(
            key="HOD", defaults={"name": "Head of Department"}
        )

        cls.superuser = User.objects.create_superuser(
            username="ac_super",
            email="ac.super@example.com",
            password="pass-super",
        )
        cls.muscat_pc = User.objects.create_user(
            username="ac_muscat_pc",
            email="ac.muscat.pc@example.com",
            password="pass-pc",
        )
        cls.sohar_pc = User.objects.create_user(
            username="ac_sohar_pc",
            email="ac.sohar.pc@example.com",
            password="pass-pc",
        )
        cls.muscat_deputy = User.objects.create_user(
            username="ac_muscat_deputy",
            email="ac.muscat.deputy@example.com",
            password="pass-deputy",
        )
        cls.sohar_deputy = User.objects.create_user(
            username="ac_sohar_deputy",
            email="ac.sohar.deputy@example.com",
            password="pass-deputy",
        )
        cls.inactive_deputy = User.objects.create_user(
            username="ac_inactive_deputy",
            email="ac.inactive.deputy@example.com",
            password="pass-deputy",
            is_active=False,
        )
        cls.muscat_lecturer = User.objects.create_user(
            username="ac_muscat_lecturer",
            email="ac.muscat.lecturer@example.com",
            password="pass-lec",
        )
        cls.muscat_hou = User.objects.create_user(
            username="ac_muscat_hou",
            email="ac.muscat.hou@example.com",
            password="pass-hou",
        )
        cls.muscat_hod = User.objects.create_user(
            username="ac_muscat_hod",
            email="ac.muscat.hod@example.com",
            password="pass-hod",
        )
        cls.hod_no_dept = User.objects.create_user(
            username="ac_hod_no_dept",
            email="ac.hod.nodept@example.com",
            password="pass-hod",
        )
        cls.sohar_staff_same_unit = User.objects.create_user(
            username="ac_sohar_staff",
            email="ac.sohar.staff@example.com",
            password="pass-staff",
        )
        cls.sohar_hod_same_dept = User.objects.create_user(
            username="ac_sohar_hod",
            email="ac.sohar.hod@example.com",
            password="pass-hod",
        )

        StaffProfile.objects.create(
            user=cls.muscat_pc,
            name="Muscat PC",
            email=cls.muscat_pc.email,
            role=cls.role_pc,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.sohar_pc,
            name="Sohar PC",
            email=cls.sohar_pc.email,
            role=cls.role_pc,
            branch=UtasBranch.SOHAR,
            unit=UNIT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.muscat_deputy,
            name="Muscat Deputy PC",
            email=cls.muscat_deputy.email,
            role=cls.role_deputy,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.sohar_deputy,
            name="Sohar Deputy PC",
            email=cls.sohar_deputy.email,
            role=cls.role_deputy,
            branch=UtasBranch.SOHAR,
            unit=UNIT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.inactive_deputy,
            name="Inactive Deputy PC",
            email=cls.inactive_deputy.email,
            role=cls.role_deputy,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.muscat_lecturer,
            name="Muscat Lecturer",
            email=cls.muscat_lecturer.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.muscat_hou,
            name="Muscat HoU",
            email=cls.muscat_hou.email,
            role=cls.role_hou,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
        )
        StaffProfile.objects.create(
            user=cls.muscat_hod,
            name="Muscat HoD",
            email=cls.muscat_hod.email,
            role=cls.role_hod,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
        )
        StaffProfile.objects.create(
            user=cls.hod_no_dept,
            name="HoD No Dept",
            email=cls.hod_no_dept.email,
            role=cls.role_hod,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department="",
        )
        StaffProfile.objects.create(
            user=cls.sohar_staff_same_unit,
            name="Sohar Staff EECE",
            email=cls.sohar_staff_same_unit.email,
            role=cls.role_lecturer,
            branch=UtasBranch.SOHAR,
            unit=UNIT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.sohar_hod_same_dept,
            name="Sohar HoD Same Dept Name",
            email=cls.sohar_hod_same_dept.email,
            role=cls.role_hod,
            branch=UtasBranch.SOHAR,
            unit=UNIT,
            department=DEPT,
        )

        cls.muscat_course = Course.objects.create(
            code="AC101M",
            title="Approval Candidates Muscat",
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.sohar_course = Course.objects.create(
            code="AC101S",
            title="Approval Candidates Sohar",
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            branch=UtasBranch.SOHAR,
            active=True,
        )

        cls.muscat_owner = cls.muscat_lecturer
        cls.cdp_muscat = CDPDocument.objects.create(
            course_code=cls.muscat_course.code,
            course_title=cls.muscat_course.title,
            semester="2",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            owner=cls.muscat_owner,
            data={},
        )
        cls.cdp_sohar = CDPDocument.objects.create(
            course_code=cls.sohar_course.code,
            course_title=cls.sohar_course.title,
            semester="2",
            academic_year="2025-26",
            branch=UtasBranch.SOHAR,
            owner=cls.sohar_staff_same_unit,
            data={},
        )

        wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": cls.muscat_course.code},
            created_by=cls.muscat_owner,
        )
        cls.audit_muscat = CourseAuditRequest.objects.create(
            workflow=wf,
            course=cls.muscat_course,
            cdp_document=cls.cdp_muscat,
            branch=UtasBranch.MUSCAT,
            created_by=cls.muscat_owner,
            status="DRAFT",
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
        )

        cls.exam_muscat = ExamModerationRequest.objects.create(
            created_by=cls.muscat_owner,
            owner=cls.muscat_owner,
            program_coordinator=cls.muscat_pc,
            source_type="COURSE_DB",
            source_course=cls.muscat_course,
            branch=UtasBranch.MUSCAT,
            semester="2",
            academic_year="2025-26",
            unit=UNIT,
            course_code=cls.muscat_course.code,
            course_title=cls.muscat_course.title,
            specialization=SPEC,
            template_used_for="FINAL",
            mid_sem_exam_marks=20,
            final_exam_marks=50,
            status="DRAFT",
        )

        fr_wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=cls.muscat_owner,
        )
        cls.offering_muscat = FinalResultsOffering.objects.create(
            course=cls.muscat_course,
            semester="2",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            workflow=fr_wf,
            created_by=cls.muscat_owner,
        )

    def _deputy_candidates(self, actor, record):
        return candidate_staff_for_workflow_selection(
            actor,
            "course_audit",
            record,
            TARGET_ROLE_DEPUTY_PC,
        )

    def _staff_candidates(self, actor, record):
        return candidate_staff_for_workflow_selection(
            actor,
            "course_audit",
            record,
            TARGET_ROLE_ANY_IN_SCOPE_STAFF,
        )

    def _ids(self, qs):
        return set(qs.values_list("pk", flat=True))

    def test_pc_sees_muscat_deputy_pc_in_matching_scope(self):
        qs = self._deputy_candidates(self.muscat_pc, self.audit_muscat)
        self.assertIn(self.muscat_deputy.pk, self._ids(qs))
        self.assertTrue(user_is_deputy_pc(self.muscat_deputy))

    def test_pc_cannot_see_cross_branch_deputy_pc(self):
        qs = self._deputy_candidates(self.muscat_pc, self.audit_muscat)
        self.assertNotIn(self.sohar_deputy.pk, self._ids(qs))

    def test_pc_cannot_see_lecturer_for_deputy_pc_target(self):
        qs = self._deputy_candidates(self.muscat_pc, self.audit_muscat)
        self.assertNotIn(self.muscat_lecturer.pk, self._ids(qs))

    def test_inactive_deputy_pc_excluded(self):
        qs = self._deputy_candidates(self.muscat_pc, self.audit_muscat)
        self.assertNotIn(self.inactive_deputy.pk, self._ids(qs))

    def test_deputy_pc_only_when_role_is_deputy_pc(self):
        qs = self._deputy_candidates(self.muscat_pc, self.audit_muscat)
        for user in qs:
            self.assertTrue(user_is_deputy_pc(user))

    def test_hou_sees_active_staff_in_branch_and_unit(self):
        qs = self._staff_candidates(self.muscat_hou, self.audit_muscat)
        ids = self._ids(qs)
        self.assertIn(self.muscat_lecturer.pk, ids)
        self.assertIn(self.muscat_deputy.pk, ids)
        self.assertNotIn(self.sohar_staff_same_unit.pk, ids)

    def test_hou_cannot_see_cross_branch_staff(self):
        qs = self._staff_candidates(self.muscat_hou, self.audit_muscat)
        self.assertNotIn(self.sohar_staff_same_unit.pk, self._ids(qs))

    def test_hod_sees_active_staff_in_branch_and_department(self):
        qs = self._staff_candidates(self.muscat_hod, self.audit_muscat)
        ids = self._ids(qs)
        self.assertIn(self.muscat_lecturer.pk, ids)
        self.assertNotIn(self.sohar_hod_same_dept.pk, self._ids(qs))

    def test_hod_cannot_see_cross_branch_staff_with_same_department_name(self):
        qs = self._staff_candidates(self.muscat_hod, self.audit_muscat)
        self.assertNotIn(self.sohar_hod_same_dept.pk, self._ids(qs))
        self.assertNotIn(self.sohar_staff_same_unit.pk, self._ids(qs))

    def test_hod_without_department_gets_empty_candidates(self):
        qs = self._staff_candidates(self.hod_no_dept, self.audit_muscat)
        self.assertEqual(qs.count(), 0)

    def test_lecturer_cannot_assign_workflow_approvers(self):
        self.assertFalse(
            user_can_assign_workflow_approver(
                self.muscat_lecturer,
                "course_audit",
                self.audit_muscat,
                target_role=TARGET_ROLE_DEPUTY_PC,
            )
        )
        self.assertEqual(
            self._deputy_candidates(self.muscat_lecturer, self.audit_muscat).count(),
            0,
        )

    def test_unknown_record_scope_returns_empty_candidates(self):
        class _UnsafeRecord:
            branch = ""
            course_code = "X"

        unsafe = _UnsafeRecord()
        self.assertFalse(extract_record_scope(unsafe).scope_ok)
        self.assertEqual(
            self._deputy_candidates(self.muscat_pc, unsafe).count(),
            0,
        )

    def test_same_specialization_across_branches_does_not_leak(self):
        sohar_wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": self.sohar_course.code},
            created_by=self.sohar_staff_same_unit,
        )
        audit_sohar = CourseAuditRequest.objects.create(
            workflow=sohar_wf,
            course=self.sohar_course,
            cdp_document=self.cdp_sohar,
            branch=UtasBranch.SOHAR,
            created_by=self.sohar_staff_same_unit,
            status="DRAFT",
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
        )
        muscat_for_sohar = self._deputy_candidates(self.muscat_pc, audit_sohar)
        self.assertEqual(muscat_for_sohar.count(), 0)
        sohar_qs = self._deputy_candidates(self.sohar_pc, audit_sohar)
        self.assertIn(self.sohar_deputy.pk, self._ids(sohar_qs))
        self.assertNotIn(self.muscat_deputy.pk, self._ids(sohar_qs))

    def test_superuser_can_assign_and_candidates_stay_record_branch_scoped(self):
        self.assertTrue(
            user_can_assign_workflow_approver(
                self.superuser,
                "course_audit",
                self.audit_muscat,
                target_role=TARGET_ROLE_DEPUTY_PC,
            )
        )
        qs = self._deputy_candidates(self.superuser, self.audit_muscat)
        self.assertIn(self.muscat_deputy.pk, self._ids(qs))
        self.assertNotIn(self.sohar_deputy.pk, self._ids(qs))

    def test_superuser_staff_candidates_scoped_to_record_branch_and_unit(self):
        qs = self._staff_candidates(self.superuser, self.audit_muscat)
        ids = self._ids(qs)
        self.assertIn(self.muscat_lecturer.pk, ids)
        self.assertNotIn(self.sohar_staff_same_unit.pk, ids)

    def test_record_scope_extraction_supported_models(self):
        for record in (
            self.cdp_muscat,
            self.audit_muscat,
            self.exam_muscat,
            self.offering_muscat,
        ):
            scope = extract_record_scope(record)
            self.assertTrue(scope.scope_ok)
            self.assertEqual(scope.branch, UtasBranch.MUSCAT)
            self.assertTrue(scope.specialization or scope.unit or scope.course_code)

    def test_user_is_in_scope_for_record_branch_and_specialization(self):
        self.assertTrue(user_is_in_scope_for_record(self.muscat_deputy, self.audit_muscat))
        self.assertFalse(user_is_in_scope_for_record(self.sohar_deputy, self.audit_muscat))

    def test_actor_scope_for_workflow_includes_actor_role(self):
        scope = actor_scope_for_workflow(self.muscat_pc, self.audit_muscat)
        self.assertEqual(scope.actor_role, "PROGRAM_COORDINATOR")
        self.assertEqual(scope.branch, UtasBranch.MUSCAT)

    def test_cdp_document_scope_used_for_deputy_candidates(self):
        qs = self._deputy_candidates(self.muscat_pc, self.cdp_muscat)
        self.assertIn(self.muscat_deputy.pk, self._ids(qs))

    def test_exam_moderation_record_scope_used_for_deputy_candidates(self):
        qs = candidate_staff_for_workflow_selection(
            self.muscat_pc,
            "exam_moderation",
            self.exam_muscat,
            TARGET_ROLE_DEPUTY_PC,
        )
        self.assertIn(self.muscat_deputy.pk, self._ids(qs))

    def test_final_results_offering_scope_used_for_deputy_candidates(self):
        qs = candidate_staff_for_workflow_selection(
            self.muscat_pc,
            "final_results",
            self.offering_muscat,
            TARGET_ROLE_DEPUTY_PC,
        )
        self.assertIn(self.muscat_deputy.pk, self._ids(qs))

    def test_program_coordinator_candidates_for_record(self):
        qs = program_coordinator_candidates_for_record(self.audit_muscat)
        self.assertIn(self.muscat_pc.pk, set(qs.values_list("pk", flat=True)))
        self.assertNotIn(self.sohar_pc.pk, set(qs.values_list("pk", flat=True)))
        self.assertNotIn(self.muscat_deputy.pk, set(qs.values_list("pk", flat=True)))

    def test_program_coordinator_excludes_specialization_as_unit_false_match(self):
        """
        Debug/test PCs that store the specialization name as ``unit`` must not
        win over a real unit-scoped Program Coordinator (Staff Timetable routing).
        """
        bogus = User.objects.create_user(
            username="ac_bogus_pc",
            email="ac.bogus.pc@example.com",
            password="pass-pc",
        )
        StaffProfile.objects.create(
            user=bogus,
            name="PC",
            email=bogus.email,
            role=self.role_pc,
            branch=UtasBranch.MUSCAT,
            unit=SPEC,  # wrongly uses specialization label as unit
            specialization=SPEC,
        )
        qs = program_coordinator_candidates_for_record(self.audit_muscat)
        ids = set(qs.values_list("pk", flat=True))
        self.assertIn(self.muscat_pc.pk, ids)
        self.assertNotIn(bogus.pk, ids)

    def test_deputy_pc_candidates_for_record_scoped_to_record(self):
        qs = deputy_pc_candidates_for_record(self.cdp_muscat)
        self.assertIn(self.muscat_deputy.pk, self._ids(qs))
        self.assertNotIn(self.sohar_deputy.pk, self._ids(qs))
        self.assertNotIn(self.muscat_pc.pk, self._ids(qs))

    def test_deputy_pc_candidates_for_record_excludes_user_id(self):
        qs = deputy_pc_candidates_for_record(
            self.cdp_muscat,
            exclude_user_id=self.muscat_deputy.pk,
        )
        self.assertNotIn(self.muscat_deputy.pk, self._ids(qs))

    def test_deputy_pc_candidates_for_record_cross_branch_excluded(self):
        qs = deputy_pc_candidates_for_record(self.cdp_muscat)
        self.assertNotIn(self.sohar_deputy.pk, self._ids(qs))

    def test_program_coordinator_candidates_unchanged_by_deputy_helper(self):
        pc_qs = program_coordinator_candidates_for_record(self.cdp_muscat)
        deputy_qs = deputy_pc_candidates_for_record(self.cdp_muscat)
        self.assertIn(self.muscat_pc.pk, self._ids(pc_qs))
        self.assertNotIn(self.muscat_deputy.pk, self._ids(pc_qs))
        self.assertNotIn(self.muscat_pc.pk, self._ids(deputy_qs))

    def test_record_scope_unsafe_dataclass(self):
        scope = RecordScope.unsafe()
        self.assertFalse(scope.scope_ok)
