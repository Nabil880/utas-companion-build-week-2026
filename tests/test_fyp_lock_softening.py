"""FYP R2 — scoped post-approval corrections via correction-request ladder."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPProposal,
    FYPProposalStudent,
    FYPSupervisorAssignment,
    PanelDecision,
    ProjectCoordinatorLevel,
)
from apps.workflows.models import AuditLog

from tests.fyp_workspace_test_helpers import hou_approve_proposal_for_student_assignment
from tests.test_final_year_projects_phase4 import (
    _add_fyp_panel,
    _p4_slot,
    _set_assignment_required_count,
    _staff,
)


def _build_approved_phase4_fixture():
    role_pc, _ = Role.objects.get_or_create(
        key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
    )
    role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
    role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
    role_upc, _ = Role.objects.get_or_create(
        key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
    )
    role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
    pc = User.objects.create_user("r2_pc", "r2_pc@test.edu", "pass")
    coord = User.objects.create_user("r2_coord", "r2_coord@test.edu", "pass")
    sup = User.objects.create_user("r2_sup", "r2_sup@test.edu", "pass")
    other_sup = User.objects.create_user("r2_osup", "r2_osup@test.edu", "pass")
    pm1 = User.objects.create_user("r2_pm1", "r2_pm1@test.edu", "pass")
    pm2 = User.objects.create_user("r2_pm2", "r2_pm2@test.edu", "pass")
    hou = User.objects.create_user("r2_hou", "r2_hou@test.edu", "pass")
    upc = User.objects.create_user("r2_upc", "r2_upc@test.edu", "pass")
    hod = User.objects.create_user("r2_hod", "r2_hod@test.edu", "pass")
    for u, role in (
        (pc, role_pc),
        (coord, role_lec),
        (sup, role_lec),
        (other_sup, role_lec),
        (pm1, role_lec),
        (pm2, role_lec),
        (hou, role_hou),
        (upc, role_upc),
        (hod, role_hod),
    ):
        _staff(u, unit="FYP R2 Unit", spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=role)

    tpl = FYPTemplate.objects.create(
        unit="FYP R2 Unit",
        branch=UtasBranch.MUSCAT,
        specialization="Computer Engineering",
        academic_year="2062-63",
        semester="S1",
        proposal_deadline=date.today() + timedelta(days=20),
        created_by=pc,
        status=FYPTemplate.STATUS_OPEN,
    )
    FYPTemplateProjectCoordinator.objects.create(
        template=tpl, level=ProjectCoordinatorLevel.BTECH_B, user=coord
    )
    _add_fyp_panel(tpl, pm1, ProjectCoordinatorLevel.BTECH_B)
    _add_fyp_panel(tpl, pm2, ProjectCoordinatorLevel.BTECH_B)
    fyp_services.assign_supervisor(
        template=tpl, level=ProjectCoordinatorLevel.BTECH_B, supervisor=sup, assigned_by=pc
    )
    assignment = FYPSupervisorAssignment.objects.get(template=tpl, supervisor=sup)
    _set_assignment_required_count(assignment, 2, pc)
    fyp_services.submit_supervisor_proposals_joint(
        assignment=assignment,
        user=sup,
        slots=[_p4_slot(1), _p4_slot(2)],
        submit_final=True,
        bypass_deadline=False,
    )
    p1 = FYPProposal.objects.filter(assignment=assignment, slot=1).first()
    p2 = FYPProposal.objects.filter(assignment=assignment, slot=2).first()
    c = Client()
    c.force_login(pc)
    c.post(reverse("final_year_projects:send_proposal_to_panel", args=[p1.pk]))
    for u in (pm1, pm2):
        fyp_services.record_panel_review_phase3(
            proposal=p1, panelist=u, decision=PanelDecision.APPROVED, justification=""
        )
    p1.refresh_from_db()
    hou_approve_proposal_for_student_assignment(proposal=p1, pc=pc, hou=hou)
    tpl.refresh_from_db()
    p1.refresh_from_db()
    return {
        "pc": pc,
        "coord": coord,
        "sup": sup,
        "other_sup": other_sup,
        "hou": hou,
        "upc": upc,
        "hod": hod,
        "tpl": tpl,
        "p1": p1,
        "p2": p2,
    }


@override_settings(
    FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
    FYP_ENABLE_PANEL_REVIEW=True,
    FYP_ENABLE_STUDENT_ASSIGNMENT=True,
    FYP_ENABLE_HOU_APPROVAL=True,
    FYP_ENABLE_ADVANCED_WORKFLOW=False,
)
class FYPLockSofteningTests(TestCase):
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
        cls.p2 = fx["p2"]

    def test_pc_cannot_access_legacy_edit_after_hou_approval(self):
        c = Client()
        c.force_login(self.pc)
        self.assertEqual(c.get(reverse("final_year_projects:edit", args=[self.tpl.pk])).status_code, 403)

    def test_upc_cannot_access_legacy_edit_after_hou_approval(self):
        c = Client()
        c.force_login(self.upc)
        self.assertEqual(c.get(reverse("final_year_projects:edit", args=[self.tpl.pk])).status_code, 403)

    def test_level_coordinator_cannot_edit_template_after_hou_approval(self):
        c = Client()
        c.force_login(self.coord)
        self.assertEqual(c.get(reverse("final_year_projects:edit", args=[self.tpl.pk])).status_code, 403)

    def test_hou_cannot_edit_template_after_approval(self):
        c = Client()
        c.force_login(self.hou)
        self.assertEqual(c.get(reverse("final_year_projects:edit", args=[self.tpl.pk])).status_code, 403)

    def test_hod_cannot_edit_template(self):
        c = Client()
        c.force_login(self.hod)
        self.assertEqual(c.get(reverse("final_year_projects:edit", args=[self.tpl.pk])).status_code, 403)

    def test_other_branch_upc_cannot_edit(self):
        upc_sohar = User.objects.create_user("r2_upc_s2", "r2_upc_s2@test.edu", "pass")
        role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        _staff(
            upc_sohar,
            unit="FYP R2 Unit",
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=role_upc,
        )
        c = Client()
        c.force_login(upc_sohar)
        self.assertEqual(c.get(reverse("final_year_projects:edit", args=[self.tpl.pk])).status_code, 403)

    def test_supervisor_can_initial_assign_after_hou_approval(self):
        self.assertTrue(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.p1))
        c = Client()
        c.force_login(self.sup)
        self.assertEqual(
            c.get(reverse("final_year_projects:student_assignments", args=[self.p1.pk])).status_code, 200
        )

    def test_supervisor_cannot_manage_students_after_initial_assignment(self):
        """Draft mode: manage stays open until workspace exists; correction only after workspace."""
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.p1,
            user=self.sup,
            student_id="S9001",
            student_name="Student One",
        )
        self.assertTrue(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.p1))
        self.assertFalse(fyp_perm.user_may_create_student_correction_request(self.sup, self.p1))
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=self.p1, actor=self.sup
        )
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.p1))
        self.assertTrue(fyp_perm.user_may_create_student_correction_request(self.sup, self.p1))

    def test_other_supervisor_cannot_manage_students(self):
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.other_sup, self.p1))

    def test_pc_can_directly_correct_students_after_hou_approval(self):
        """PC/UPC are not default student-assignment actors (use correction ladder after workspace)."""
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.p1,
            user=self.sup,
            student_id="S9001",
            student_name="Student One",
        )
        with self.assertRaises(ValueError) as ctx:
            fyp_services.add_student_to_proposal_phase4(
                proposal=self.p1,
                user=self.pc,
                student_id="S9002",
                student_name="Student Two",
            )
        self.assertIn("cannot assign students", str(ctx.exception).lower())
        self.assertEqual(FYPProposalStudent.objects.filter(proposal=self.p1).count(), 1)

    def test_pc_can_remove_student_directly(self):
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.p1,
            user=self.sup,
            student_id="S9001",
            student_name="Student One",
        )
        row = FYPProposalStudent.objects.get(proposal=self.p1)
        with self.assertRaises(ValueError) as ctx:
            fyp_services.remove_student_from_proposal_phase4(student=row, user=self.pc)
        self.assertIn("cannot remove", str(ctx.exception).lower())
        self.assertTrue(FYPProposalStudent.objects.filter(pk=row.pk).exists())

    def test_pc_can_correct_hou_selection_after_approval(self):
        """After HoU package approval, selection is locked (package not editable)."""
        self.assertFalse(fyp_perm.user_may_toggle_select_for_hou_phase4(self.pc, self.p1))
        with self.assertRaises(ValueError) as ctx:
            fyp_services.set_proposal_selected_for_hou_phase4(
                proposal=self.p1, user=self.pc, selected=False
            )
        self.assertIn("cannot change", str(ctx.exception).lower())
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_state, FYPTemplate.HOU_PACKAGE_APPROVED)
        self.p1.refresh_from_db()
        self.assertTrue(self.p1.selected_for_hou)

    def test_creator_without_pc_role_cannot_toggle_hou_after_submission(self):
        creator_only = User.objects.create_user("r2_creator", "r2_creator@test.edu", "pass")
        role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        _staff(
            creator_only,
            unit="FYP R2 Unit",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=role_lec,
        )
        tpl2 = FYPTemplate.objects.create(
            unit="FYP R2 Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2063-64",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=20),
            created_by=creator_only,
            status=FYPTemplate.STATUS_OPEN,
            hou_package_state=FYPTemplate.HOU_PACKAGE_APPROVED,
        )
        assignment = FYPSupervisorAssignment.objects.create(
            template=tpl2,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.sup,
            required_proposal_count=1,
            assigned_by=self.pc,
        )
        prop = FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="T",
            status=FYPProposal.STATUS_PANEL_APPROVED,
            selected_for_hou=True,
        )
        self.assertFalse(fyp_perm.user_may_toggle_select_for_hou_phase4(creator_only, prop))

    def test_level_coordinator_cannot_toggle_hou_selection_after_approval(self):
        self.assertFalse(fyp_perm.user_may_toggle_select_for_hou_phase4(self.coord, self.p1))

    def test_hou_approve_does_not_write_operational_lock_audit(self):
        before = AuditLog.objects.filter(action="FYP_TEMPLATE_LOCKED", entity_id=str(self.tpl.pk)).count()
        self.assertEqual(before, 0)

    def test_detail_shows_soft_notice_not_hard_lock(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:detail", args=[self.tpl.pk]))
        self.assertContains(r, "correction-request workflow")
        self.assertNotContains(r, "Locked after Head of Unit approval")

    def test_student_assignment_still_blocked_before_hou_approval(self):
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.p2))
