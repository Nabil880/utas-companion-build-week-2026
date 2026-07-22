"""Final Year Projects Phase 4: student assignment and HoU package (narrow flags)."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.dashboard.audit_scope import get_audit_logs_for_user
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    FYPTemplate,
    FYPTemplatePanelMember,
    FYPTemplateProjectCoordinator,
    FYPProposal,
    FYPSupervisorAssignment,
    PanelDecision,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.tasks import TASK_HOU
from apps.workflows.models import Task


def _staff(user, *, unit, spec, branch, role):
    StaffProfile.objects.create(
        user=user,
        name=user.username,
        email=user.email,
        unit=unit,
        specialization=spec,
        branch=branch,
        role=role,
    )


def _add_fyp_panel(template, user, level=ProjectCoordinatorLevel.BTECH_B):
    return FYPTemplatePanelMember.objects.create(template=template, level=level, user=user)


def _set_assignment_required_count(assignment, count: int, actor):
    fyp_services.update_supervisor_required_proposal_count(
        assignment=assignment, new_count=count, actor=actor
    )


def _select_and_submit_hou_package(tpl, pc, proposal):
    fyp_services.set_proposal_selected_for_hou_phase4(proposal=proposal, user=pc, selected=True)
    fyp_services.submit_template_hou_package_phase4(template=tpl, user=pc)
    tpl.refresh_from_db()
    proposal.refresh_from_db()


def _approve_hou_package(tpl, hou):
    fyp_services.hou_approve_package_phase4(template=tpl, user=hou)
    tpl.refresh_from_db()


def _p4_slot(n: int) -> dict:
    return {
        "title": f"P4 Title {n}",
        "description": f"P4 Abstract {n}",
        "objectives": f"P4 Obj {n}",
        "expected_outcomes": f"P4 Out {n}",
        "nature_of_project": f"P4 Nat {n}",
        "software_used": f"P4 Sw {n}",
        "idea_source": f"P4 Idea {n}",
    }


@override_settings(
    FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
    FYP_ENABLE_PANEL_REVIEW=True,
    FYP_ENABLE_STUDENT_ASSIGNMENT=True,
    FYP_ENABLE_HOU_APPROVAL=True,
    FYP_ENABLE_ADVANCED_WORKFLOW=False,
)
class FYPPhase4CoreTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.pc = User.objects.create_user("p4_pc", "p4_pc@test.edu", "pass")
        cls.coord = User.objects.create_user("p4_coord", "p4_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("p4_sup", "p4_sup@test.edu", "pass")
        cls.other_sup = User.objects.create_user("p4_osup", "p4_osup@test.edu", "pass")
        cls.pm1 = User.objects.create_user("p4_pm1", "p4_pm1@test.edu", "pass")
        cls.pm2 = User.objects.create_user("p4_pm2", "p4_pm2@test.edu", "pass")
        cls.hou = User.objects.create_user("p4_hou", "p4_hou@test.edu", "pass")
        cls.hou_sohar = User.objects.create_user("p4_hou_s", "p4_hou_s@test.edu", "pass")
        cls.upc = User.objects.create_user("p4_upc", "p4_upc@test.edu", "pass")
        for u in (cls.pc, cls.coord, cls.sup, cls.other_sup, cls.pm1, cls.pm2, cls.hou, cls.hou_sohar, cls.upc):
            _staff(
                u,
                unit="FYP P4 Unit",
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=cls.role_lec,
            )
        cls.pc.staff_profile.role = cls.role_pc
        cls.pc.staff_profile.save()
        cls.coord.staff_profile.role = cls.role_lec
        cls.coord.staff_profile.save()
        cls.hou.staff_profile.role = cls.role_hou
        cls.hou.staff_profile.save()
        cls.hou_sohar.staff_profile.role = cls.role_hou
        cls.hou_sohar.staff_profile.branch = UtasBranch.SOHAR
        cls.hou_sohar.staff_profile.save()
        cls.upc.staff_profile.role = cls.role_upc
        cls.upc.staff_profile.save()

        cls.tpl = FYPTemplate.objects.create(
            unit="FYP P4 Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2060-61",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=20),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.BTECH_B, user=cls.coord
        )
        _add_fyp_panel(cls.tpl, cls.pm1, ProjectCoordinatorLevel.BTECH_B)
        _add_fyp_panel(cls.tpl, cls.pm2, ProjectCoordinatorLevel.BTECH_B)
        _add_fyp_panel(cls.tpl, cls.pm1, ProjectCoordinatorLevel.BTECH_A)
        _add_fyp_panel(cls.tpl, cls.pm2, ProjectCoordinatorLevel.BTECH_A)
        fyp_services.assign_supervisor(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
        )
        cls.assignment = FYPSupervisorAssignment.objects.get(template=cls.tpl, supervisor=cls.sup)
        _set_assignment_required_count(cls.assignment, 2, cls.pc)
        fyp_services.submit_supervisor_proposals_joint(
            assignment=cls.assignment,
            user=cls.sup,
            slots=[_p4_slot(1), _p4_slot(2)],
            submit_final=True,
            bypass_deadline=False,
        )
        props = list(FYPProposal.objects.filter(assignment=cls.assignment).order_by("slot"))
        cls.p1, cls.p2 = props[0], props[1]
        c = Client()
        c.force_login(cls.pc)
        c.post(reverse("final_year_projects:send_proposal_to_panel", args=[cls.p1.pk]))
        for u in (cls.pm1, cls.pm2):
            fyp_services.record_panel_review_phase3(
                proposal=cls.p1,
                panelist=u,
                decision=PanelDecision.APPROVED,
                justification="",
            )
        cls.p1.refresh_from_db()
        fyp_services.assign_supervisor(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_A,
            supervisor=cls.other_sup,
            assigned_by=cls.pc,
        )
        cls.assignment2 = FYPSupervisorAssignment.objects.get(template=cls.tpl, supervisor=cls.other_sup)
        _set_assignment_required_count(cls.assignment2, 2, cls.pc)
        fyp_services.submit_supervisor_proposals_joint(
            assignment=cls.assignment2,
            user=cls.other_sup,
            slots=[_p4_slot(10), _p4_slot(11)],
            submit_final=True,
            bypass_deadline=False,
        )
        cls.p_rej = list(FYPProposal.objects.filter(assignment=cls.assignment2).order_by("slot"))[0]
        c.post(reverse("final_year_projects:send_proposal_to_panel", args=[cls.p_rej.pk]))
        fyp_services.record_panel_review_phase3(
            proposal=cls.p_rej,
            panelist=cls.pm1,
            decision=PanelDecision.REJECTED,
            justification="No.",
        )
        fyp_services.record_panel_review_phase3(
            proposal=cls.p_rej,
            panelist=cls.pm2,
            decision=PanelDecision.REJECTED,
            justification="No.",
        )

    def test_student_page_404_when_student_flag_off(self):
        c = Client()
        c.force_login(self.sup)
        with override_settings(
            FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
            FYP_ENABLE_PANEL_REVIEW=True,
            FYP_ENABLE_STUDENT_ASSIGNMENT=False,
            FYP_ENABLE_HOU_APPROVAL=True,
            FYP_ENABLE_ADVANCED_WORKFLOW=False,
        ):
            r = c.get(reverse("final_year_projects:student_assignments", args=[self.p1.pk]))
        self.assertEqual(r.status_code, 404)

    def test_hou_review_404_when_hou_flag_off(self):
        c = Client()
        c.force_login(self.hou)
        with override_settings(
            FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
            FYP_ENABLE_PANEL_REVIEW=True,
            FYP_ENABLE_STUDENT_ASSIGNMENT=True,
            FYP_ENABLE_HOU_APPROVAL=False,
            FYP_ENABLE_ADVANCED_WORKFLOW=False,
        ):
            r = c.get(reverse("final_year_projects:hou_review", args=[self.tpl.pk]))
        self.assertEqual(r.status_code, 404)

    def test_hou_review_available_when_student_flag_off(self):
        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        c = Client()
        c.force_login(self.hou)
        with override_settings(
            FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
            FYP_ENABLE_PANEL_REVIEW=True,
            FYP_ENABLE_STUDENT_ASSIGNMENT=False,
            FYP_ENABLE_HOU_APPROVAL=True,
            FYP_ENABLE_ADVANCED_WORKFLOW=False,
        ):
            r = c.get(reverse("final_year_projects:hou_review", args=[self.tpl.pk]))
        self.assertEqual(r.status_code, 200)

    def test_export_docx_available_for_pc(self):
        c = Client()
        c.force_login(self.pc)
        self.assertEqual(c.get(reverse("final_year_projects:export_docx", args=[self.tpl.pk])).status_code, 200)

    def test_hou_exports_only_after_package_submitted_or_approved(self):
        c = Client()
        c.force_login(self.hou)
        self.assertFalse(fyp_perm.user_may_export_docx(self.hou, self.tpl))
        self.assertEqual(c.get(reverse("final_year_projects:export_docx", args=[self.tpl.pk])).status_code, 403)
        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        self.tpl.refresh_from_db()
        self.assertTrue(fyp_perm.user_may_export_docx(self.hou, self.tpl))
        self.assertEqual(c.get(reverse("final_year_projects:export_docx", args=[self.tpl.pk])).status_code, 200)

    def test_panel_and_supervisor_only_users_cannot_export(self):
        c = Client()
        c.force_login(self.pm1)
        self.assertEqual(c.get(reverse("final_year_projects:export_docx", args=[self.tpl.pk])).status_code, 403)
        c.force_login(self.sup)
        self.assertEqual(c.get(reverse("final_year_projects:export_docx", args=[self.tpl.pk])).status_code, 403)

    def test_supervisor_add_student_and_duplicate_blocked(self):
        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        _approve_hou_package(self.tpl, self.hou)
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.p1, user=self.sup, student_id="S001", student_name="Alex"
        )
        with self.assertRaises(ValueError):
            fyp_services.add_student_to_proposal_phase4(
                proposal=self.p1, user=self.sup, student_id="s001", student_name="Other"
            )
        actions = [x.action for x in get_audit_logs_for_user(self.sup, limit=40)]
        self.assertIn("FYP_STUDENT_ASSIGNED", actions)

    def test_cannot_add_student_to_rejected_proposal(self):
        self.assertEqual(self.p_rej.status, FYPProposal.STATUS_PANEL_REJECTED)
        with self.assertRaises(ValueError):
            fyp_services.add_student_to_proposal_phase4(
                proposal=self.p_rej, user=self.sup, student_id="S777", student_name="X"
            )

    def test_other_supervisor_cannot_manage_students(self):
        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        _approve_hou_package(self.tpl, self.hou)
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.p1, user=self.sup, student_id="S002", student_name="Bo"
        )
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.other_sup, self.p1))

    def test_coord_cannot_submit_hou_package(self):
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.p1, user=self.pc, selected=True
        )
        self.assertFalse(fyp_perm.user_may_submit_hou_package_phase4(self.coord, self.tpl))
        with self.assertRaises(ValueError):
            fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.coord)

    def test_pc_submit_creates_hou_tasks_no_duplicates(self):
        from apps.final_year_projects.tasks import ensure_hou_approval_tasks_for_template

        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_state, FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU)
        n = Task.objects.filter(
            task_type=TASK_HOU,
            status="TODO",
            payload__fyp_template_id=self.tpl.pk,
        ).count()
        self.assertEqual(n, 1)
        ensure_hou_approval_tasks_for_template(self.tpl, actor=self.pc)
        n2 = Task.objects.filter(
            task_type=TASK_HOU,
            status="TODO",
            payload__fyp_template_id=self.tpl.pk,
        ).count()
        self.assertEqual(n2, 1)

    def test_hou_approve_allows_authorized_metadata_and_student_corrections(self):
        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        _approve_hou_package(self.tpl, self.hou)
        self.tpl.refresh_from_db()
        self.assertIsNotNone(self.tpl.hou_approved_at)
        self.assertTrue(fyp_perm.user_may_edit_template_metadata(self.pc, self.tpl))
        self.assertTrue(fyp_perm.user_may_edit_template_metadata(self.upc, self.tpl))
        self.assertFalse(fyp_perm.user_may_edit_template_metadata(self.coord, self.tpl))
        self.assertTrue(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.p1))
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.p1, user=self.sup, student_id="S002", student_name="Bo"
        )
        self.assertTrue(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.p1))
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=self.p1, actor=self.sup
        )
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.p1))
        self.assertFalse(fyp_perm.user_may_edit_template_metadata(self.hou, self.tpl))

    def test_hou_cannot_review_other_branch(self):
        tpl_s = FYPTemplate.objects.create(
            unit="FYP P4 Unit",
            branch=UtasBranch.SOHAR,
            specialization="Computer Engineering",
            academic_year="2060-61",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=20),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
            hou_package_state=FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU,
        )
        self.assertFalse(fyp_perm.user_may_review_hou_package_phase4(self.hou, tpl_s))
        self.assertTrue(fyp_perm.user_may_review_hou_package_phase4(self.hou_sohar, tpl_s))

    def test_dashboard_hou_task_deep_link(self):
        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        c = Client()
        c.force_login(self.hou)
        r = c.get(reverse("dashboard_home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, reverse("final_year_projects:hou_review", args=[self.tpl.pk]))

    def test_dashboard_hou_task_hidden_when_flag_off(self):
        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        c = Client()
        c.force_login(self.hou)
        with override_settings(
            FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
            FYP_ENABLE_PANEL_REVIEW=True,
            FYP_ENABLE_STUDENT_ASSIGNMENT=True,
            FYP_ENABLE_HOU_APPROVAL=False,
            FYP_ENABLE_ADVANCED_WORKFLOW=False,
        ):
            r = c.get(reverse("dashboard_home"))
        self.assertNotContains(r, reverse("final_year_projects:hou_review", args=[self.tpl.pk]))


@override_settings(
    FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
    FYP_ENABLE_PANEL_REVIEW=True,
    FYP_ENABLE_STUDENT_ASSIGNMENT=True,
    FYP_ENABLE_HOU_APPROVAL=True,
    FYP_ENABLE_ADVANCED_WORKFLOW=False,
)
class FYPPhase4HTTPTests(TestCase):
    """Smoke HTTP checks for Phase 4 routes."""

    def setUp(self):
        role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        self.pc = User.objects.create_user("p4h_pc", "p4h_pc@test.edu", "pass")
        self.sup = User.objects.create_user("p4h_sup", "p4h_sup@test.edu", "pass")
        self.hou = User.objects.create_user("p4h_hou", "p4h_hou@test.edu", "pass")
        self.pm1 = User.objects.create_user("p4h_pm1", "p4h_pm1@test.edu", "pass")
        self.pm2 = User.objects.create_user("p4h_pm2", "p4h_pm2@test.edu", "pass")
        for u in (self.pc, self.sup, self.hou, self.pm1, self.pm2):
            _staff(
                u,
                unit="FYP P4H Unit",
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=role_lec,
            )
        self.pc.staff_profile.role = role_pc
        self.pc.staff_profile.save()
        self.hou.staff_profile.role = role_hou
        self.hou.staff_profile.save()
        self.tpl = FYPTemplate.objects.create(
            unit="FYP P4H Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2061-62",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=20),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        _add_fyp_panel(self.tpl, self.pm1, ProjectCoordinatorLevel.BTECH_B)
        _add_fyp_panel(self.tpl, self.pm2, ProjectCoordinatorLevel.BTECH_B)
        fyp_services.assign_supervisor(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.sup,
            assigned_by=self.pc,
        )
        a = FYPSupervisorAssignment.objects.get(template=self.tpl, supervisor=self.sup)
        _set_assignment_required_count(a, 2, self.pc)
        fyp_services.submit_supervisor_proposals_joint(
            assignment=a,
            user=self.sup,
            slots=[_p4_slot(1), _p4_slot(2)],
            submit_final=True,
            bypass_deadline=False,
        )
        self.p1 = FYPProposal.objects.filter(assignment=a).order_by("slot").first()
        c = Client()
        c.force_login(self.pc)
        c.post(reverse("final_year_projects:send_proposal_to_panel", args=[self.p1.pk]))
        for u in (self.pm1, self.pm2):
            fyp_services.record_panel_review_phase3(
                proposal=self.p1,
                panelist=u,
                decision=PanelDecision.APPROVED,
                justification="",
            )
        self.p1.refresh_from_db()

    def test_student_assignments_page_loads_after_hou_approval(self):
        c = Client()
        c.force_login(self.sup)
        self.assertEqual(
            c.get(reverse("final_year_projects:student_assignments", args=[self.p1.pk])).status_code, 403
        )
        fyp_services.set_proposal_selected_for_hou_phase4(proposal=self.p1, user=self.pc, selected=True)
        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        _approve_hou_package(self.tpl, self.hou)
        self.p1.refresh_from_db()
        self.assertEqual(
            c.get(reverse("final_year_projects:student_assignments", args=[self.p1.pk])).status_code, 200
        )


class FYPHoUBeforeStudentsWorkflowTests(FYPPhase4CoreTests):
    """HoU package before student assignment; students only after HoU approval."""

    def test_submit_hou_without_students(self):
        fyp_services.set_proposal_selected_for_hou_phase4(proposal=self.p1, user=self.pc, selected=True)
        fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_state, FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU)
        self.assertEqual(self.p1.students.count(), 0)

    def test_cannot_submit_zero_selected(self):
        with self.assertRaises(ValueError):
            fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)

    def test_cannot_select_rejected_proposal(self):
        with self.assertRaises(ValueError):
            fyp_services.set_proposal_selected_for_hou_phase4(
                proposal=self.p_rej, user=self.pc, selected=True
            )

    def test_cannot_submit_rejected_proposal(self):
        self.p_rej.selected_for_hou = True
        self.p_rej.save(update_fields=["selected_for_hou"])
        with self.assertRaises(ValueError):
            fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)

    def test_student_assignment_blocked_before_hou_approval(self):
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.p1))
        with self.assertRaises(ValueError):
            fyp_services.add_student_to_proposal_phase4(
                proposal=self.p1, user=self.sup, student_id="S100", student_name="Pre HoU"
            )

    def test_pc_cannot_assign_students_after_hou_approval(self):
        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        _approve_hou_package(self.tpl, self.hou)
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.pc, self.p1))
        with self.assertRaises(ValueError):
            fyp_services.add_student_to_proposal_phase4(
                proposal=self.p1, user=self.pc, student_id="S101", student_name="By PC"
            )

    def test_coord_can_directly_assign_students_after_hou_approval(self):
        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        _approve_hou_package(self.tpl, self.hou)
        self.assertTrue(fyp_perm.user_may_manage_students_on_proposal_phase4(self.coord, self.p1))
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.p1, user=self.coord, student_id="S101", student_name="By LPC"
        )

    def test_hou_cannot_assign_students(self):
        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        _approve_hou_package(self.tpl, self.hou)
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.hou, self.p1))

    def test_panel_member_cannot_assign_students(self):
        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        _approve_hou_package(self.tpl, self.hou)
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.pm1, self.p1))

    def test_unselected_proposal_no_students_after_hou_approval(self):
        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        _approve_hou_package(self.tpl, self.hou)
        self.p2.selected_for_hou = False
        self.p2.save(update_fields=["selected_for_hou"])
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.p2))

    def test_hou_return_blocks_student_assignment(self):
        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        fyp_services.hou_return_package_phase4(
            template=self.tpl, user=self.hou, remarks="Please revise package."
        )
        self.tpl.refresh_from_db()
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.p1))
        self.assertTrue(fyp_perm.user_may_toggle_select_for_hou_phase4(self.pc, self.p1))

    def test_export_before_hou_approval_blank_students(self):
        from apps.final_year_projects.services import build_fyp_current_state_docx_context

        ctx = build_fyp_current_state_docx_context(self.tpl)
        row = next(r for r in ctx["project_rows"] if r["proposed_title"] == self.p1.title)
        self.assertEqual(row["student_id_list"], "")
        self.assertEqual(row["student_name_list"], "")

    def test_export_after_hou_before_students_shows_approved_blank_students(self):
        from apps.final_year_projects.services import build_fyp_current_state_docx_context

        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        _approve_hou_package(self.tpl, self.hou)
        ctx = build_fyp_current_state_docx_context(self.tpl)
        row = next(r for r in ctx["project_rows"] if r["proposed_title"] == self.p1.title)
        self.assertIn("Approved", row["hos_project_status"])
        self.assertEqual(row["student_id_list"], "")

    def test_export_after_student_assignment_lists_students(self):
        from apps.final_year_projects.services import build_fyp_current_state_docx_context

        _select_and_submit_hou_package(self.tpl, self.pc, self.p1)
        _approve_hou_package(self.tpl, self.hou)
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.p1, user=self.sup, student_id="S202", student_name="Zara Ali"
        )
        ctx = build_fyp_current_state_docx_context(self.tpl)
        row = next(r for r in ctx["project_rows"] if r["proposed_title"] == self.p1.title)
        self.assertIn("S202", row["student_id_list"])
        self.assertIn("Zara Ali", row["student_name_list"])
