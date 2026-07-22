"""FYP R2 fix — correction-request ladder and tightened post-approval permissions."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import correction_services
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    FYPCorrectionRequestStatus,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPProposal,
    FYPProposalStudent,
    FYPSupervisorAssignment,
    PanelDecision,
    ProjectCoordinatorLevel,
)
from apps.workflows.models import AuditLog

from tests.test_fyp_lock_softening import _build_approved_phase4_fixture
from tests.test_final_year_projects_phase4 import _staff


@override_settings(
    FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
    FYP_ENABLE_PANEL_REVIEW=True,
    FYP_ENABLE_STUDENT_ASSIGNMENT=True,
    FYP_ENABLE_HOU_APPROVAL=True,
    FYP_ENABLE_ADVANCED_WORKFLOW=False,
)
class FYPCorrectionRequestTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fx = _build_approved_phase4_fixture()
        cls.pc = fx["pc"]
        cls.coord = fx["coord"]
        cls.sup = fx["sup"]
        cls.other_sup = fx["other_sup"]
        cls.hou = fx["hou"]
        cls.upc = fx["upc"]
        cls.hod = fx["hod"]
        cls.tpl = fx["tpl"]
        cls.p1 = fx["p1"]

    def _assign_initial_student(self):
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.p1,
            user=self.sup,
            student_id="S9001",
            student_name="Student One",
        )
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=self.p1, actor=self.sup
        )

    def test_supervisor_can_request_student_correction(self):
        self._assign_initial_student()
        req = correction_services.create_student_correction_request(
            proposal=self.p1,
            user=self.sup,
            operation="remove",
            reason="Wrong student assigned.",
            student=FYPProposalStudent.objects.get(proposal=self.p1),
        )
        self.assertEqual(req.status, FYPCorrectionRequestStatus.REQUESTED)
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_CORRECTION_REQUESTED",
                entity_type="FYPCorrectionRequest",
                entity_id=str(req.pk),
            ).exists()
        )

    def test_supervisor_cannot_directly_remove_after_initial_assignment(self):
        self._assign_initial_student()
        row = FYPProposalStudent.objects.get(proposal=self.p1)
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.p1))
        with self.assertRaises(ValueError):
            fyp_services.remove_student_from_proposal_phase4(student=row, user=self.sup)

    def test_supervisor_cannot_request_for_other_proposal(self):
        self._assign_initial_student()
        other_assignment = FYPSupervisorAssignment.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.other_sup,
            required_proposal_count=1,
            assigned_by=self.pc,
        )
        other_prop = FYPProposal.objects.create(
            assignment=other_assignment,
            slot=1,
            title="Other",
            status=FYPProposal.STATUS_PANEL_APPROVED,
            selected_for_hou=True,
        )
        FYPProposalStudent.objects.create(
            proposal=other_prop,
            student_id="S8888",
            student_name="Other Student",
        )
        self.assertFalse(
            fyp_perm.user_may_create_student_correction_request(self.sup, other_prop)
        )
        with self.assertRaises(ValueError):
            correction_services.create_student_correction_request(
                proposal=other_prop,
                user=self.sup,
                operation="remove",
                reason="Nope",
                student=other_prop.students.first(),
            )

    def test_level_coordinator_can_accept_and_apply_own_level(self):
        self._assign_initial_student()
        student_pk = FYPProposalStudent.objects.get(proposal=self.p1).pk
        req = correction_services.create_student_correction_request(
            proposal=self.p1,
            user=self.sup,
            operation="remove",
            reason="Please remove.",
            student=FYPProposalStudent.objects.get(proposal=self.p1),
        )
        correction_services.level_review_correction_request(
            request_obj=req,
            user=self.coord,
            action="accept_and_apply",
            notes="Looks valid.",
        )
        req.refresh_from_db()
        self.assertEqual(req.status, FYPCorrectionRequestStatus.LPC_APPROVED_APPLIED)
        self.assertFalse(FYPProposalStudent.objects.filter(pk=student_pk).exists())
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_CORRECTION_LPC_APPROVED_APPLIED",
                entity_id=str(req.pk),
            ).exists()
        )

    def test_level_coordinator_cannot_apply(self):
        self._assign_initial_student()
        req = correction_services.create_student_correction_request(
            proposal=self.p1,
            user=self.sup,
            operation="remove",
            reason="Please remove.",
            student=FYPProposalStudent.objects.get(proposal=self.p1),
        )
        self.assertFalse(fyp_perm.user_may_apply_fyp_correction(self.coord, req))
        with self.assertRaises(ValueError):
            correction_services.apply_correction_request(request_obj=req, user=self.coord)

    def test_level_coordinator_cannot_review_other_level(self):
        role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        coord_d = User.objects.create_user("cr_coord_d", "cr_coord_d@test.edu", "pass")
        _staff(coord_d, unit="FYP R2 Unit", spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=role_lec)
        FYPTemplateProjectCoordinator.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.DIPLOMA,
            user=coord_d,
        )
        self._assign_initial_student()
        req = correction_services.create_student_correction_request(
            proposal=self.p1,
            user=self.sup,
            operation="remove",
            reason="Please remove.",
            student=FYPProposalStudent.objects.get(proposal=self.p1),
        )
        self.assertFalse(fyp_perm.user_may_review_fyp_correction_at_level(coord_d, req))
        with self.assertRaises(ValueError):
            correction_services.level_review_correction_request(
                request_obj=req,
                user=coord_d,
                action="accept_and_apply",
            )

    def test_lpc_accept_and_apply_new_flow(self):
        self._assign_initial_student()
        student_pk = FYPProposalStudent.objects.get(proposal=self.p1).pk
        req = correction_services.create_student_correction_request(
            proposal=self.p1,
            user=self.sup,
            operation="remove",
            reason="Please remove.",
            student=FYPProposalStudent.objects.get(proposal=self.p1),
        )
        with self.assertRaises(ValueError):
            correction_services.apply_correction_request(request_obj=req, user=self.pc)
        correction_services.level_review_correction_request(
            request_obj=req, user=self.coord, action="accept_and_apply", notes="OK"
        )
        req.refresh_from_db()
        self.assertEqual(req.status, FYPCorrectionRequestStatus.LPC_APPROVED_APPLIED)
        self.assertFalse(FYPProposalStudent.objects.filter(pk=student_pk).exists())
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_CORRECTION_LPC_APPROVED_APPLIED",
                entity_id=str(req.pk),
            ).exists()
        )

    def test_legacy_level_recommended_pc_can_approve_and_apply(self):
        self._assign_initial_student()
        student_pk = FYPProposalStudent.objects.get(proposal=self.p1).pk
        req = correction_services.create_student_correction_request(
            proposal=self.p1,
            user=self.sup,
            operation="remove",
            reason="Please remove.",
            student=FYPProposalStudent.objects.get(proposal=self.p1),
        )
        req.status = FYPCorrectionRequestStatus.LEVEL_RECOMMENDED
        req.level_reviewed_by = self.coord
        req.save(update_fields=["status", "level_reviewed_by", "updated_at"])
        correction_services.apply_correction_request(request_obj=req, user=self.pc)
        req.refresh_from_db()
        self.assertEqual(req.status, FYPCorrectionRequestStatus.PC_APPROVED_APPLIED)
        self.assertFalse(FYPProposalStudent.objects.filter(pk=student_pk).exists())
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_CORRECTION_PC_APPROVED_APPLIED",
                entity_id=str(req.pk),
            ).exists()
        )

    def test_legacy_level_recommended_upc_can_apply(self):
        self._assign_initial_student()
        req = correction_services.create_student_correction_request(
            proposal=self.p1,
            user=self.sup,
            operation="update",
            reason="Fix ID typo.",
            student=FYPProposalStudent.objects.get(proposal=self.p1),
            student_id="S9001",
            student_name="Student One Corrected",
        )
        req.status = FYPCorrectionRequestStatus.LEVEL_RECOMMENDED
        req.level_reviewed_by = self.coord
        req.save(update_fields=["status", "level_reviewed_by", "updated_at"])
        correction_services.apply_correction_request(request_obj=req, user=self.upc)
        req.refresh_from_db()
        self.assertEqual(req.status, FYPCorrectionRequestStatus.UPC_APPROVED_APPLIED)
        row = FYPProposalStudent.objects.get(proposal=self.p1)
        self.assertEqual(row.student_name, "Student One Corrected")

    def test_other_branch_upc_denied(self):
        role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        upc_sohar = User.objects.create_user("cr_upc_s", "cr_upc_s@test.edu", "pass")
        _staff(upc_sohar, unit="FYP R2 Unit", spec="Computer Engineering", branch=UtasBranch.SOHAR, role=role_upc)
        self._assign_initial_student()
        req = correction_services.create_student_correction_request(
            proposal=self.p1,
            user=self.sup,
            operation="remove",
            reason="Please remove.",
            student=FYPProposalStudent.objects.get(proposal=self.p1),
        )
        self.assertFalse(fyp_perm.user_may_apply_fyp_correction(upc_sohar, req))
        with self.assertRaises(ValueError):
            correction_services.apply_correction_request(request_obj=req, user=upc_sohar)

    def test_hou_cannot_apply(self):
        self._assign_initial_student()
        req = correction_services.create_student_correction_request(
            proposal=self.p1,
            user=self.sup,
            operation="remove",
            reason="Please remove.",
            student=FYPProposalStudent.objects.get(proposal=self.p1),
        )
        self.assertFalse(fyp_perm.user_may_apply_fyp_correction(self.hou, req))
        with self.assertRaises(ValueError):
            correction_services.apply_correction_request(request_obj=req, user=self.hou)

    def test_hod_cannot_apply(self):
        self._assign_initial_student()
        req = correction_services.create_student_correction_request(
            proposal=self.p1,
            user=self.sup,
            operation="remove",
            reason="Please remove.",
            student=FYPProposalStudent.objects.get(proposal=self.p1),
        )
        self.assertFalse(fyp_perm.user_may_apply_fyp_correction(self.hod, req))

    def test_applied_correction_preserves_hou_approval(self):
        before = self.tpl.hou_approved_at
        self._assign_initial_student()
        req = correction_services.create_student_correction_request(
            proposal=self.p1,
            user=self.sup,
            operation="remove",
            reason="Please remove.",
            student=FYPProposalStudent.objects.get(proposal=self.p1),
        )
        correction_services.level_review_correction_request(
            request_obj=req, user=self.coord, action="accept_and_apply", notes="OK"
        )
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_state, FYPTemplate.HOU_PACKAGE_APPROVED)
        self.assertEqual(self.tpl.hou_approved_at, before)

    def test_initial_student_assignment_after_hou_still_works(self):
        self.assertTrue(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.p1))
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.p1,
            user=self.sup,
            student_id="S0001",
            student_name="First Student",
        )
        # H2: draft group remains editable until workspace is finalized.
        self.assertTrue(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.p1))
        self.assertFalse(fyp_perm.user_may_create_student_correction_request(self.sup, self.p1))
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=self.p1, actor=self.sup
        )
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.p1))
        self.assertTrue(fyp_perm.user_may_create_student_correction_request(self.sup, self.p1))

    def test_correction_queues_accessible(self):
        c = Client()
        c.force_login(self.pc)
        self.assertEqual(c.get(reverse("final_year_projects:correction_queue")).status_code, 200)
        c.force_login(self.coord)
        self.assertEqual(c.get(reverse("final_year_projects:correction_level_queue")).status_code, 200)
