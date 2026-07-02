"""BS-2B: branch-scoped central Audit Log visibility."""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.course_audit.models import CourseAuditRequest
from apps.dashboard.audit_scope import get_audit_logs_for_user, user_may_view_scoped_audit_log
from apps.exam_moderation.models import ExamModerationRequest
from apps.final_results.models import FinalResultsOffering
from apps.workflows.audit_log import AuditScopeSnapshot, create_audit_log
from apps.workflows.models import AuditLog, WorkflowInstance

User = get_user_model()


class AuditLogPopulatedScopeVisibilityTests(TestCase):
    """Populated scope_branch rows: branch match required before role responsibility."""

    @classmethod
    def setUpTestData(cls):
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_admin, _ = Role.objects.get_or_create(key="ADMIN", defaults={"name": "Administrator"})

        cls.unit_label = "Electrical & Electronics Engineering"
        cls.dept_label = "Engineering & Technology"
        cls.spec_label = "Computer Engineering"

        cls.actor = User.objects.create_user(
            username="bs2b_actor",
            email="bs2b.actor@example.com",
            password="pass-bs2b",
        )
        cls.superuser = User.objects.create_superuser(
            username="bs2b_super",
            email="bs2b.super@example.com",
            password="pass-bs2b",
        )

        cls.hou_muscat = cls._staff_user(
            "bs2b_hou_m",
            role=cls.role_hou,
            branch=UtasBranch.MUSCAT,
            unit=cls.unit_label,
        )
        cls.hod_muscat = cls._staff_user(
            "bs2b_hod_m",
            role=cls.role_hod,
            branch=UtasBranch.MUSCAT,
            department=cls.dept_label,
        )
        cls.pc_muscat = cls._staff_user(
            "bs2b_pc_m",
            role=cls.role_pc,
            branch=UtasBranch.MUSCAT,
            specialization=cls.spec_label,
        )
        cls.admin_muscat = cls._staff_user(
            "bs2b_admin_m",
            role=cls.role_admin,
            branch=UtasBranch.MUSCAT,
        )

    @classmethod
    def _staff_user(cls, username, *, role, branch, unit="", department="", specialization=""):
        user = User.objects.create_user(
            username=username,
            email=f"{username}@example.com",
            password="pass-bs2b",
        )
        StaffProfile.objects.create(
            user=user,
            name=username,
            email=user.email,
            role=role,
            branch=branch,
            unit=unit,
            department=department,
            specialization=specialization,
        )
        return user

    @classmethod
    def _scoped_log(cls, *, branch, unit="", department="", course_code="", specialization="", action="TEST"):
        return create_audit_log(
            cls.actor,
            action,
            "ScopedTestEntity",
            "1",
            scope=AuditScopeSnapshot(
                branch=branch,
                unit=unit,
                department=department,
                course_code=course_code,
                specialization=specialization,
            ),
        )

    def test_hou_muscat_sees_same_unit_muscat_row(self):
        log = self._scoped_log(branch=UtasBranch.MUSCAT, unit=self.unit_label)
        self.assertTrue(user_may_view_scoped_audit_log(self.hou_muscat, log))
        logs = get_audit_logs_for_user(self.hou_muscat, limit=20)
        self.assertIn(log, logs)

    def test_hou_muscat_does_not_see_nizwa_same_unit(self):
        log = self._scoped_log(branch=UtasBranch.NIZWA, unit=self.unit_label)
        self.assertFalse(user_may_view_scoped_audit_log(self.hou_muscat, log))
        logs = get_audit_logs_for_user(self.hou_muscat, limit=20)
        self.assertNotIn(log, logs)

    def test_hod_muscat_sees_same_department_muscat_row(self):
        log = self._scoped_log(branch=UtasBranch.MUSCAT, department=self.dept_label)
        self.assertTrue(user_may_view_scoped_audit_log(self.hod_muscat, log))
        logs = get_audit_logs_for_user(self.hod_muscat, limit=20)
        self.assertIn(log, logs)

    def test_hod_muscat_does_not_see_nizwa_same_department(self):
        log = self._scoped_log(branch=UtasBranch.NIZWA, department=self.dept_label)
        self.assertFalse(user_may_view_scoped_audit_log(self.hod_muscat, log))
        logs = get_audit_logs_for_user(self.hod_muscat, limit=20)
        self.assertNotIn(log, logs)

    def test_pc_muscat_sees_same_specialization_muscat_row(self):
        log = self._scoped_log(
            branch=UtasBranch.MUSCAT,
            specialization=self.spec_label,
        )
        self.assertTrue(user_may_view_scoped_audit_log(self.pc_muscat, log))
        logs = get_audit_logs_for_user(self.pc_muscat, limit=20)
        self.assertIn(log, logs)

    def test_pc_muscat_does_not_see_nizwa_same_specialization(self):
        log = self._scoped_log(
            branch=UtasBranch.NIZWA,
            specialization=self.spec_label,
        )
        self.assertFalse(user_may_view_scoped_audit_log(self.pc_muscat, log))
        logs = get_audit_logs_for_user(self.pc_muscat, limit=20)
        self.assertNotIn(log, logs)

    def test_staffprofile_admin_muscat_does_not_see_nizwa_scoped_row(self):
        log = self._scoped_log(branch=UtasBranch.NIZWA, unit=self.unit_label)
        self.assertFalse(user_may_view_scoped_audit_log(self.admin_muscat, log))
        logs = get_audit_logs_for_user(self.admin_muscat, limit=20)
        self.assertNotIn(log, logs)

    def test_staffprofile_admin_muscat_sees_muscat_scoped_row(self):
        log = self._scoped_log(branch=UtasBranch.MUSCAT, unit=self.unit_label)
        self.assertTrue(user_may_view_scoped_audit_log(self.admin_muscat, log))
        logs = get_audit_logs_for_user(self.admin_muscat, limit=20)
        self.assertIn(log, logs)

    def test_superuser_sees_both_branches(self):
        muscat = self._scoped_log(branch=UtasBranch.MUSCAT, action="MUSCAT_ROW")
        nizwa = self._scoped_log(branch=UtasBranch.NIZWA, action="NIZWA_ROW")
        logs = get_audit_logs_for_user(self.superuser, limit=50)
        ids = {log.id for log in logs}
        self.assertIn(muscat.id, ids)
        self.assertIn(nizwa.id, ids)


class AuditLogBranchHardenedModuleVisibilityTests(TestCase):
    """Branch-hardened module audit rows respect delivery branch, not catalog Course.branch alone."""

    @classmethod
    def setUpTestData(cls):
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.unit = "Engineering Computing"

        cls.actor = User.objects.create_user(
            username="bs2b_mod_actor",
            email="bs2b.mod.actor@example.com",
            password="pass-bs2b",
        )
        cls.hou_muscat = User.objects.create_user(
            username="bs2b_mod_hou",
            email="bs2b.mod.hou@example.com",
            password="pass-bs2b",
        )
        StaffProfile.objects.create(
            user=cls.hou_muscat,
            name="HoU Muscat",
            email=cls.hou_muscat.email,
            role=cls.role_hou,
            branch=UtasBranch.MUSCAT,
            unit=cls.unit,
        )

        cls.course = Course.objects.create(
            code="MOD4400",
            title="Shared code course",
            active=True,
            branch=UtasBranch.MUSCAT,
            unit=cls.unit,
            specialization="Computer Engineering",
        )

    def _visible_to_hou_muscat(self, log_id: int) -> bool:
        logs = get_audit_logs_for_user(self.hou_muscat, limit=50)
        return any(log.id == log_id for log in logs)

    def test_cdp_nizwa_audit_hidden_from_muscat_hou(self):
        cdp = CDPDocument.objects.create(
            owner=self.actor,
            course_code=self.course.code,
            course_title=self.course.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.NIZWA,
            status="APPROVED",
            data={},
        )
        log = create_audit_log(self.actor, "CDP_APPROVED", "CDPDocument", cdp.pk)
        self.assertEqual(log.scope_branch, UtasBranch.NIZWA)
        self.assertFalse(self._visible_to_hou_muscat(log.id))

    def test_cga_same_course_code_different_offering_branch_hidden(self):
        offering_nizwa = FinalResultsOffering.objects.create(
            course=self.course,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.NIZWA,
            created_by=self.actor,
        )
        log = create_audit_log(
            self.actor,
            "CGA_CREATED",
            "FinalResultsOffering",
            offering_nizwa.pk,
        )
        self.assertEqual(log.scope_branch, UtasBranch.NIZWA)
        self.assertFalse(self._visible_to_hou_muscat(log.id))

    def test_exam_moderation_request_branch_hidden_from_other_branch(self):
        req = ExamModerationRequest.objects.create(
            created_by=self.actor,
            owner=self.actor,
            source_type="COURSE_DB",
            source_course=self.course,
            semester="Spring",
            academic_year="2025-26",
            unit=self.unit,
            course_code=self.course.code,
            course_title=self.course.title,
            template_used_for="FINAL",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            branch=UtasBranch.NIZWA,
            status="DRAFT",
        )
        log = create_audit_log(self.actor, "EXAM_CREATED", "ExamModerationRequest", req.pk)
        self.assertEqual(log.scope_branch, UtasBranch.NIZWA)
        self.assertFalse(self._visible_to_hou_muscat(log.id))

    def test_course_audit_request_branch_hidden_from_other_branch(self):
        cdp = CDPDocument.objects.create(
            owner=self.actor,
            course_code=self.course.code,
            course_title=self.course.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.NIZWA,
            status="APPROVED",
            data={},
        )
        workflow = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": self.course.code},
            created_by=self.actor,
        )
        audit_req = CourseAuditRequest.objects.create(
            workflow=workflow,
            course=self.course,
            cdp_document=cdp,
            branch=UtasBranch.NIZWA,
            created_by=self.actor,
            status="IN_PROGRESS",
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
        )
        log = create_audit_log(self.actor, "CA_CREATED", "CourseAuditRequest", audit_req.pk)
        self.assertEqual(log.scope_branch, UtasBranch.NIZWA)
        self.assertFalse(self._visible_to_hou_muscat(log.id))


class AuditLogLegacyBlankScopeVisibilityTests(TestCase):
    """Blank scope rows: conservative fallback without cross-branch unit/dept leakage."""

    @classmethod
    def setUpTestData(cls):
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.unit = "Engineering Computing"

        cls.actor = User.objects.create_user(
            username="bs2b_legacy_actor",
            email="bs2b.legacy.actor@example.com",
            password="pass-bs2b",
        )
        cls.hou_muscat = User.objects.create_user(
            username="bs2b_legacy_hou_m",
            email="bs2b.legacy.hou.m@example.com",
            password="pass-bs2b",
        )
        cls.hou_nizwa = User.objects.create_user(
            username="bs2b_legacy_hou_n",
            email="bs2b.legacy.hou.n@example.com",
            password="pass-bs2b",
        )
        StaffProfile.objects.create(
            user=cls.hou_muscat,
            name="HoU Muscat",
            email=cls.hou_muscat.email,
            role=cls.role_hou,
            branch=UtasBranch.MUSCAT,
            unit=cls.unit,
        )
        StaffProfile.objects.create(
            user=cls.hou_nizwa,
            name="HoU Nizwa",
            email=cls.hou_nizwa.email,
            role=cls.role_hou,
            branch=UtasBranch.NIZWA,
            unit=cls.unit,
        )

    def test_blank_scope_row_does_not_crash_visibility(self):
        log = AuditLog.objects.create(
            actor=self.actor,
            action="LEGACY_BLANK",
            entity_type="UnknownLegacyEntity",
            entity_id="999",
        )
        muscat_logs = get_audit_logs_for_user(self.hou_muscat, limit=20)
        self.assertNotIn(log, muscat_logs)

    def test_blank_scope_cdp_resolves_live_delivery_branch(self):
        course = Course.objects.create(
            code="LEG-CDP-1",
            title="Legacy CDP",
            active=True,
            branch=UtasBranch.NIZWA,
            unit=self.unit,
        )
        cdp = CDPDocument.objects.create(
            owner=self.actor,
            course_code=course.code,
            course_title=course.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.NIZWA,
            status="APPROVED",
            data={},
        )
        log = AuditLog.objects.create(
            actor=self.actor,
            action="CDP_LEGACY",
            entity_type="CDPDocument",
            entity_id=str(cdp.pk),
        )
        muscat_logs = get_audit_logs_for_user(self.hou_muscat, limit=20)
        nizwa_logs = get_audit_logs_for_user(self.hou_nizwa, limit=20)
        self.assertNotIn(log, muscat_logs)
        self.assertIn(log, nizwa_logs)

    def test_blank_scope_course_code_only_respects_catalog_branch(self):
        course_m = Course.objects.create(
            code="LEG-CC-M",
            title="Muscat course",
            active=True,
            branch=UtasBranch.MUSCAT,
            unit=self.unit,
        )
        Course.objects.create(
            code="LEG-CC-N",
            title="Nizwa course",
            active=True,
            branch=UtasBranch.NIZWA,
            unit=self.unit,
        )
        log_m = AuditLog.objects.create(
            actor=self.actor,
            action="LEGACY_COURSE_M",
            entity_type="CDPDocument",
            entity_id="88881",
        )
        log_n = AuditLog.objects.create(
            actor=self.actor,
            action="LEGACY_COURSE_N",
            entity_type="CDPDocument",
            entity_id="88882",
        )
        from apps.dashboard.audit_scope import resolve_entity_to_course_code
        from unittest.mock import patch

        with patch(
            "apps.dashboard.audit_scope.resolve_entity_to_course_code",
            side_effect=lambda et, eid: course_m.code if eid == "88881" else "LEG-CC-N",
        ):
            muscat_logs = get_audit_logs_for_user(self.hou_muscat, limit=50)
            ids = {log.id for log in muscat_logs}
            self.assertIn(log_m.id, ids)
            self.assertNotIn(log_n.id, ids)
