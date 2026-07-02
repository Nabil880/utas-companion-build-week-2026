"""
Regression: audit dashboard gate and course scoping (Phase 3 policy).
"""

from django.contrib.auth.models import AnonymousUser
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile, UserRole
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.dashboard.audit_scope import (
    get_allowed_course_codes_for_user,
    get_audit_logs_for_user,
    resolve_entity_to_course_code,
    user_can_view_audit_dashboard,
)

User = get_user_model()


class AuditScopeGateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR",
            defaults={"name": "Program Coordinator"},
        )
        cls.role_admin, _ = Role.objects.get_or_create(
            key="ADMIN",
            defaults={"name": "Administrator"},
        )

    def test_anonymous_cannot_view_audit_dashboard(self):
        self.assertFalse(user_can_view_audit_dashboard(AnonymousUser()))

    def test_superuser_can_view_audit_dashboard(self):
        user = User.objects.create_superuser(
            username="audit_super",
            email="audit_super@example.com",
            password="audit-pass-phase1",
        )
        self.assertTrue(user_can_view_audit_dashboard(user))

    def test_userrole_only_program_coordinator_cannot_view_audit_dashboard(self):
        """UserRole without StaffProfile cannot open audit UI (Phase 3: org context required)."""
        user = User.objects.create_user(
            username="audit_ur_pc",
            email="audit_ur_pc@example.com",
            password="audit-pass-phase1",
        )
        UserRole.objects.create(user=user, role=self.role_pc)
        self.assertFalse(user_can_view_audit_dashboard(user))

    def test_plain_user_without_roles_cannot_view_audit_dashboard(self):
        user = User.objects.create_user(
            username="plain_audit",
            email="plain_audit@example.com",
            password="audit-pass-phase1",
        )
        StaffProfile.objects.create(user=user, name="Plain", email=user.email)
        self.assertFalse(user_can_view_audit_dashboard(user))

    def test_staffprofile_pc_gets_scoped_course_codes(self):
        Course.objects.create(
            code="CE-P3-1",
            title="Scoped",
            specialization="Computer Engineering",
            unit="",
            active=True,
        )
        user = User.objects.create_user(
            username="pc_scope",
            email="pc_scope@example.com",
            password="audit-pass-phase1",
        )
        StaffProfile.objects.create(
            user=user,
            name="PC Scope",
            email=user.email,
            specialization="Computer Engineering",
            role=self.role_pc,
        )
        codes = get_allowed_course_codes_for_user(user)
        self.assertIn("CE-P3-1", codes)

    def test_staffprofile_pc_empty_specialization_falls_back_to_unit(self):
        """PC with blank specialization still sees courses in their unit (same labels as HoU matching)."""
        Course.objects.create(
            code="CE-UNIT-FB",
            title="CE in EEE unit",
            specialization="Computer Engineering",
            unit="Electrical & Electronics Engineering",
            active=True,
        )
        user = User.objects.create_user(
            username="pc_spec_empty",
            email="pc_spec_empty@example.com",
            password="audit-pass-phase1",
        )
        StaffProfile.objects.create(
            user=user,
            name="PC No Spec",
            email=user.email,
            specialization="",
            unit="Electrical & Electronics Engineering",
            role=self.role_pc,
        )
        codes = get_allowed_course_codes_for_user(user)
        self.assertIn("CE-UNIT-FB", codes)

    def test_staffprofile_pc_same_specialization_other_branch_denied(self):
        """PC branch isolation: same specialization on another campus is not in scope."""
        Course.objects.create(
            code="CE-P3-M",
            title="Muscat CE",
            specialization="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        Course.objects.create(
            code="CE-P3-N",
            title="Nizwa CE",
            specialization="Computer Engineering",
            branch=UtasBranch.NIZWA,
            active=True,
        )
        user = User.objects.create_user(
            username="pc_branch_scope",
            email="pc_branch_scope@example.com",
            password="audit-pass-phase1",
        )
        StaffProfile.objects.create(
            user=user,
            name="PC Muscat",
            email=user.email,
            specialization="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=self.role_pc,
        )
        codes = get_allowed_course_codes_for_user(user)
        self.assertIn("CE-P3-M", codes)
        self.assertNotIn("CE-P3-N", codes)

    def test_staffprofile_userrole_admin_gets_branch_scoped_course_scope(self):
        Course.objects.create(
            code="ADM-P3-1",
            title="Muscat",
            active=True,
            branch=UtasBranch.MUSCAT,
        )
        Course.objects.create(
            code="ADM-P3-2",
            title="Sohar",
            active=True,
            branch=UtasBranch.SOHAR,
        )
        user = User.objects.create_user(
            username="adm_ur",
            email="adm_ur@example.com",
            password="audit-pass-phase1",
        )
        StaffProfile.objects.create(
            user=user,
            name="Admin UR",
            email=user.email,
            unit="X",
            branch=UtasBranch.MUSCAT,
            role=None,
        )
        UserRole.objects.create(user=user, role=self.role_admin)
        codes = get_allowed_course_codes_for_user(user)
        self.assertIn("ADM-P3-1", codes)
        self.assertNotIn("ADM-P3-2", codes)

    def test_userrole_only_gets_empty_audit_scope_even_with_courses(self):
        Course.objects.create(code="ORPHAN", title="Orphan", active=True)
        user = User.objects.create_user(
            username="ur_scope",
            email="ur_scope@example.com",
            password="audit-pass-phase1",
        )
        UserRole.objects.create(user=user, role=self.role_admin)
        self.assertEqual(get_allowed_course_codes_for_user(user), set())

    def test_certificate_audit_log_visible_to_matching_hou_without_course_scope(self):
        """Certificate AuditLog rows are org-scoped (not course-coded); branch+unit HoU sees them (BS-2/BS-5).

        Branch-first isolation still applies: the request and audit row carry an explicit
        branch_snapshot/scope_branch, the viewing HoU shares that branch and unit, and there is
        no scope_course_code. A same-unit HoU in a different branch must not see the row.
        """
        from apps.certificates.models import CertificateRequest
        from apps.workflows.models import AuditLog

        role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        role_hr, _ = Role.objects.get_or_create(key="HR", defaults={"name": "HR"})
        U = "Computer Engineering"
        DEPT = "Engineering & Technology"
        BRANCH = UtasBranch.MUSCAT

        hr_user = User.objects.create_user("aud_cert_hr", "ach@x.com", "pass12345")
        StaffProfile.objects.create(
            user=hr_user,
            name="HR",
            email=hr_user.email,
            role=role_hr,
            unit=U,
            department=DEPT,
            branch=BRANCH,
        )
        hou_user = User.objects.create_user("aud_cert_hou", "achou@x.com", "pass12345")
        StaffProfile.objects.create(
            user=hou_user,
            name="HoU",
            email=hou_user.email,
            role=role_hou,
            unit=U,
            department=DEPT,
            branch=BRANCH,
        )
        other_branch_hou = User.objects.create_user("aud_cert_hou_nz", "achounz@x.com", "pass12345")
        StaffProfile.objects.create(
            user=other_branch_hou,
            name="HoU Nizwa",
            email=other_branch_hou.email,
            role=role_hou,
            unit=U,
            department=DEPT,
            branch=UtasBranch.NIZWA,
        )

        req = CertificateRequest.objects.create(
            created_by=hr_user,
            unit_snapshot=U,
            department_snapshot=DEPT,
            branch_snapshot=BRANCH,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Talk",
        )
        AuditLog.objects.create(
            actor=hr_user,
            action="CERTIFICATE_REQUEST_SUBMITTED",
            entity_type="CertificateRequest",
            entity_id=str(req.pk),
            scope_branch=BRANCH,
            scope_unit=U,
            scope_department=DEPT,
        )

        logs = get_audit_logs_for_user(hou_user, limit=50)
        self.assertTrue(any(l.action == "CERTIFICATE_REQUEST_SUBMITTED" for l in logs))

        other_logs = get_audit_logs_for_user(other_branch_hou, limit=50)
        self.assertFalse(any(l.action == "CERTIFICATE_REQUEST_SUBMITTED" for l in other_logs))


class AuditScopeFinalResultsTests(TestCase):
    """Course Grade Analysis: central AuditLog rows resolve to catalog course codes."""

    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR",
            defaults={"name": "Program Coordinator"},
        )

    def test_resolve_final_results_offering_to_course_code(self):
        from apps.final_results.models import FinalResultsOffering
        from apps.workflows.models import WorkflowInstance

        course = Course.objects.create(
            code="FR-AUD-1",
            title="Audit scope FR",
            specialization="Computer Engineering",
            unit="Engineering Computing",
            active=True,
        )
        u = User.objects.create_user("fr_res_off", "fro@x.com", "pass12345")
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={"course_code": course.code},
            created_by=u,
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="1",
            academic_year="2025-26",
            workflow=wf,
            created_by=u,
        )
        self.assertEqual(
            resolve_entity_to_course_code("FinalResultsOffering", str(offering.pk)),
            "FR-AUD-1",
        )

    def test_resolve_final_results_lab_entry_request_via_offering_course(self):
        from apps.final_results.models import FinalResultsLabEntryRequest, FinalResultsOffering
        from apps.workflows.models import Task, WorkflowInstance

        course = Course.objects.create(
            code="FR-AUD-LAB",
            title="Lab audit",
            specialization="Computer Engineering",
            unit="Engineering Computing",
            active=True,
        )
        u = User.objects.create_user("fr_res_lab", "frl@x.com", "pass12345")
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=u,
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="1",
            academic_year="2025-26",
            workflow=wf,
            created_by=u,
        )
        task = Task.objects.create(
            workflow=wf,
            task_type="FINAL_RESULTS_LAB_ENTRY",
            title="Lab",
            status="TODO",
            assigned_to=u,
        )
        req = FinalResultsLabEntryRequest.objects.create(
            offering=offering,
            task=task,
            requested_by=u,
            assigned_to=u,
            status=FinalResultsLabEntryRequest.STATUS_SENT,
        )
        self.assertEqual(
            resolve_entity_to_course_code("FinalResultsLabEntryRequest", str(req.pk)),
            "FR-AUD-LAB",
        )

    def test_pc_sees_final_results_offering_and_lab_entry_audit_rows(self):
        from apps.final_results.models import (
            FinalResultsLabEntryRequest,
            FinalResultsOffering,
        )
        from apps.workflows.models import AuditLog, Task, WorkflowInstance

        course = Course.objects.create(
            code="FR-AUD-SCOPE",
            title="Scoped FR",
            specialization="Computer Engineering",
            unit="",
            active=True,
        )
        actor = User.objects.create_user("fr_actor", "fa@x.com", "pass12345")
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=actor,
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="1",
            academic_year="2025-26",
            workflow=wf,
            created_by=actor,
        )
        AuditLog.objects.create(
            actor=actor,
            action="FINAL_RESULTS_OFFERING_CREATED",
            entity_type="FinalResultsOffering",
            entity_id=str(offering.pk),
        )
        task = Task.objects.create(
            workflow=wf,
            task_type="FINAL_RESULTS_LAB_ENTRY",
            title="Lab",
            status="DONE",
            assigned_to=actor,
        )
        req = FinalResultsLabEntryRequest.objects.create(
            offering=offering,
            task=task,
            requested_by=actor,
            assigned_to=actor,
            status=FinalResultsLabEntryRequest.STATUS_RETURNED,
        )
        AuditLog.objects.create(
            actor=actor,
            action="FINAL_RESULTS_LAB_ENTRY_SENT",
            entity_type="FinalResultsLabEntryRequest",
            entity_id=str(req.pk),
        )

        pc = User.objects.create_user("fr_pc_scope", "fpc@x.com", "pass12345")
        StaffProfile.objects.create(
            user=pc,
            name="PC FR",
            email=pc.email,
            specialization="Computer Engineering",
            role=self.role_pc,
        )
        logs = get_audit_logs_for_user(pc, limit=50)
        actions = {(log.entity_type, log.action) for log in logs}
        self.assertIn(("FinalResultsOffering", "FINAL_RESULTS_OFFERING_CREATED"), actions)
        self.assertIn(("FinalResultsLabEntryRequest", "FINAL_RESULTS_LAB_ENTRY_SENT"), actions)

        outsider = User.objects.create_user("fr_out", "fo@x.com", "pass12345")
        StaffProfile.objects.create(
            user=outsider,
            name="Other",
            email=outsider.email,
            specialization="Mechanical Engineering",
            role=self.role_pc,
        )
        out_logs = get_audit_logs_for_user(outsider, limit=50)
        out_actions = {(log.entity_type, log.action, log.entity_id) for log in out_logs}
        self.assertNotIn(
            ("FinalResultsOffering", "FINAL_RESULTS_OFFERING_CREATED", str(offering.pk)),
            out_actions,
        )
        self.assertNotIn(
            ("FinalResultsLabEntryRequest", "FINAL_RESULTS_LAB_ENTRY_SENT", str(req.pk)),
            out_actions,
        )


class AuditScopeHoUHodBranchTests(TestCase):
    """Phase D1: HoU/HoD course allowlist uses leadership_course_scope (unit+branch / dept+branch)."""

    @classmethod
    def setUpTestData(cls):
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})

    def test_superuser_allowed_codes_include_all_active(self):
        Course.objects.create(code="D1-SU-1", title="A", active=True)
        Course.objects.create(code="D1-SU-2", title="B", active=False)
        u = User.objects.create_superuser("d1_su", "d1_su@x.com", "x")
        codes = get_allowed_course_codes_for_user(u)
        self.assertIn("D1-SU-1", codes)
        self.assertNotIn("D1-SU-2", codes)

    def test_hou_sees_only_unit_and_branch(self):
        unit_label = "Electrical & Electronics Engineering"
        Course.objects.create(
            code="D1-HOU-M",
            title="M",
            unit=unit_label,
            branch=UtasBranch.MUSCAT,
        )
        Course.objects.create(
            code="D1-HOU-S",
            title="S",
            unit=unit_label,
            branch=UtasBranch.SOHAR,
        )
        u = User.objects.create_user("d1_hou", "d1_hou@x.com", "x")
        StaffProfile.objects.create(
            user=u,
            name="HoU",
            email=u.email,
            role=self.role_hou,
            unit="Electrical, Electronics & Computer Engineering.",
            branch=UtasBranch.MUSCAT,
        )
        codes = get_allowed_course_codes_for_user(u)
        self.assertIn("D1-HOU-M", codes)
        self.assertNotIn("D1-HOU-S", codes)

    def test_hou_empty_unit_no_course_codes(self):
        u = User.objects.create_user("d1_hou_e", "d1_hou_e@x.com", "x")
        StaffProfile.objects.create(
            user=u,
            name="HoU",
            email=u.email,
            role=self.role_hou,
            unit="",
            branch=UtasBranch.MUSCAT,
        )
        self.assertEqual(get_allowed_course_codes_for_user(u), set())

    def test_hod_department_wide_same_branch(self):
        dept = "Engineering"
        Course.objects.create(
            code="D1-HOD-U1",
            title="U1",
            department=dept,
            unit="Unit Alpha",
            branch=UtasBranch.MUSCAT,
        )
        Course.objects.create(
            code="D1-HOD-U2",
            title="U2",
            department=dept,
            unit="Unit Beta",
            branch=UtasBranch.MUSCAT,
        )
        u = User.objects.create_user("d1_hod", "d1_hod@x.com", "x")
        StaffProfile.objects.create(
            user=u,
            name="HoD",
            email=u.email,
            role=self.role_hod,
            department=dept,
            unit="Unit Alpha",
            branch=UtasBranch.MUSCAT,
        )
        codes = get_allowed_course_codes_for_user(u)
        self.assertEqual(codes, {"D1-HOD-U1", "D1-HOD-U2"})

    def test_hod_excludes_other_branch(self):
        dept = "Engineering & Technology"
        Course.objects.create(
            code="D1-HOD-B1",
            title="B1",
            department=dept,
            unit="U1",
            branch=UtasBranch.MUSCAT,
        )
        Course.objects.create(
            code="D1-HOD-B2",
            title="B2",
            department=dept,
            unit="U2",
            branch=UtasBranch.SOHAR,
        )
        u = User.objects.create_user("d1_hod_br", "d1_hod_br@x.com", "x")
        StaffProfile.objects.create(
            user=u,
            name="HoD",
            email=u.email,
            role=self.role_hod,
            department=dept,
            branch=UtasBranch.MUSCAT,
        )
        codes = get_allowed_course_codes_for_user(u)
        self.assertEqual(codes, {"D1-HOD-B1"})

    def test_hod_excludes_other_department(self):
        Course.objects.create(
            code="D1-HOD-D1",
            title="In",
            department="Engineering",
            unit="U",
            branch=UtasBranch.MUSCAT,
        )
        Course.objects.create(
            code="D1-HOD-D2",
            title="Out",
            department="Business",
            unit="U",
            branch=UtasBranch.MUSCAT,
        )
        u = User.objects.create_user("d1_hod_dept", "d1_hod_dept@x.com", "x")
        StaffProfile.objects.create(
            user=u,
            name="HoD",
            email=u.email,
            role=self.role_hod,
            department="Engineering",
            branch=UtasBranch.MUSCAT,
        )
        codes = get_allowed_course_codes_for_user(u)
        self.assertEqual(codes, {"D1-HOD-D1"})

    def test_hod_empty_department_no_course_codes(self):
        u = User.objects.create_user("d1_hod_ed", "d1_hod_ed@x.com", "x")
        StaffProfile.objects.create(
            user=u,
            name="HoD",
            email=u.email,
            role=self.role_hod,
            department="",
            unit="Some Unit",
            branch=UtasBranch.MUSCAT,
        )
        self.assertEqual(get_allowed_course_codes_for_user(u), set())

    def test_scoped_user_does_not_see_unresolved_entity_superuser_does(self):
        from apps.workflows.models import AuditLog

        actor = User.objects.create_user("d1_actor", "d1_actor@x.com", "x")
        AuditLog.objects.create(
            actor=actor,
            action="UNKNOWN_THING",
            entity_type="UnknownEntityType",
            entity_id="99999",
        )
        pc = User.objects.create_user("d1_pc_unres", "d1_pc_unres@x.com", "x")
        role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR",
            defaults={"name": "Program Coordinator"},
        )
        StaffProfile.objects.create(
            user=pc,
            name="PC",
            email=pc.email,
            role=role_pc,
            specialization="Computer Engineering",
        )
        su = User.objects.create_superuser("d1_su_unres", "d1_su_unres@x.com", "x")
        self.assertEqual(len(get_audit_logs_for_user(pc, limit=20)), 0)
        self.assertTrue(any(l.entity_type == "UnknownEntityType" for l in get_audit_logs_for_user(su, limit=50)))
