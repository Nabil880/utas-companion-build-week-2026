"""FYP C2 — unit cycle detail and specialization dashboard shell."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import cycle_services
from apps.final_year_projects import metrics as fyp_metrics
from apps.final_year_projects.models import (
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPProposal,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.specialization_dashboard import specialization_dashboard_title
from apps.workflows.models import AuditLog
from tests.fyp_workspace_test_helpers import add_student_for_workspace_fixture

EECE_UNIT = "Electrical, Electronics & Computer Engineering"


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


class FYPMetricsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.pc = User.objects.create_user("met_pc", "met_pc@test.edu", "pass")
        _staff(
            cls.pc,
            unit="Engineering Unit Alpha",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=role_pc,
        )
        cls.tpl = FYPTemplate.objects.create(
            unit="Engineering Unit Alpha",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc,
        )
        cls.tpl.refresh_from_db()

    def test_empty_progress_baseline(self):
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["progress_percent"], 0)
        self.assertEqual(metrics["awaiting_supervisor_submission"], 0)

    def test_proposal_requests_alone_do_not_increase_progress(self):
        FYPSupervisorAssignment.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.pc,
            assigned_by=self.pc,
            required_proposal_count=3,
        )
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["progress_percent"], 0)
        self.assertEqual(metrics["proposal_request_count"], 3)

    def test_supervisor_assignment_does_not_inflate_progress(self):
        FYPSupervisorAssignment.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.pc,
            assigned_by=self.pc,
            required_proposal_count=2,
        )
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["progress_percent"], 0)
        self.assertEqual(
            metrics["progress_label"],
            "Setup in progress. Progress begins after supervisor proposals are submitted.",
        )

    def test_submitted_proposal_increases_progress(self):
        assignment = FYPSupervisorAssignment.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.pc,
            assigned_by=self.pc,
        )
        FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="Test",
            status=FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
        )
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertGreaterEqual(metrics["proposal_review_progress"], 15)
        self.assertGreater(metrics["progress_percent"], 0)
        self.assertIsNone(metrics["progress_label"])

    @override_settings(FYP_ENABLE_STUDENT_ASSIGNMENT=True, FYP_ENABLE_HOU_APPROVAL=True)
    def test_hou_approval_and_student_assignment_increase_progress(self):
        from django.utils import timezone

        from apps.final_year_projects.models import FYPHoUProposalDecision

        assignment = FYPSupervisorAssignment.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.pc,
            assigned_by=self.pc,
            required_proposal_count=1,
        )
        proposal = FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="Approved",
            status=FYPProposal.STATUS_COORDINATOR_APPROVED,
            selected_for_hou=True,
        )
        FYPHoUProposalDecision.objects.create(
            proposal=proposal,
            template=self.tpl,
            package_round=1,
            decision=FYPHoUProposalDecision.DECISION_APPROVED,
            decided_by=self.pc,
            decided_at=timezone.now(),
        )
        add_student_for_workspace_fixture(
            proposal=proposal,
            actor=self.pc,
            student_id="S001",
            student_name="Student One",
        )
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["approved_by_hou"], 1)
        self.assertGreaterEqual(metrics["project_setup_progress"], 50)
        self.assertGreaterEqual(metrics["progress_percent"], 40)
        self.assertEqual(metrics["active_workspaces"], 1)


class FYPCycleDetailC2Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.pc_ce = User.objects.create_user("c2_pc_ce", "c2_pc_ce@test.edu", "pass")
        cls.pc_ee = User.objects.create_user("c2_pc_ee", "c2_pc_ee@test.edu", "pass")
        cls.upc = User.objects.create_user("c2_upc", "c2_upc@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c2_upc_s", "c2_upc_s@test.edu", "pass")
        cls.sup = User.objects.create_user("c2_sup", "c2_sup@test.edu", "pass")
        cls.coord = User.objects.create_user("c2_coord", "c2_coord@test.edu", "pass")
        cls.hou = User.objects.create_user("c2_hou", "c2_hou@test.edu", "pass")
        _staff(cls.pc_ce, unit=EECE_UNIT, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=cls.role_pc)
        _staff(cls.pc_ee, unit=EECE_UNIT, spec="Electrical Engineering", branch=UtasBranch.MUSCAT, role=cls.role_pc)
        _staff(cls.upc, unit=EECE_UNIT, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=cls.role_upc)
        _staff(cls.upc_s, unit=EECE_UNIT, spec="Computer Engineering", branch=UtasBranch.SOHAR, role=cls.role_upc)
        _staff(cls.sup, unit=EECE_UNIT, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=cls.role_lec)
        _staff(cls.coord, unit=EECE_UNIT, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=cls.role_lec)
        _staff(cls.hou, unit=EECE_UNIT, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=cls.role_hou)
        cls.cycle = cycle_services.create_unit_cycle(
            user=cls.upc,
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2032-33",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=60),
        )
        cls.ce_tpl = cls.cycle.specialization_records.get(specialization="Computer Engineering")
        cls.ee_tpl = cls.cycle.specialization_records.get(specialization="Electrical Engineering")
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.ce_tpl, level=ProjectCoordinatorLevel.BTECH_B, user=cls.coord
        )
        FYPSupervisorAssignment.objects.create(
            template=cls.ce_tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc_ce,
        )

    def test_upc_sees_all_specialization_cards(self):
        c = Client()
        c.force_login(self.upc)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Computer Engineering")
        self.assertContains(r, "Electrical Engineering")
        self.assertContains(r, "Electronics and Communication Engineering")
        self.assertContains(r, "Open Dashboard")

    def test_pc_sees_only_own_specialization_card(self):
        c = Client()
        c.force_login(self.pc_ce)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertContains(r, "Computer Engineering")
        self.assertNotContains(r, "Electrical Engineering")
        self.assertNotContains(r, "Electronics and Communication Engineering")

    def test_supervisor_sees_assigned_specialization_only(self):
        c = Client()
        c.force_login(self.sup)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertContains(r, "Computer Engineering")
        self.assertNotContains(r, "Electrical Engineering")

    def test_cross_branch_denied(self):
        c = Client()
        c.force_login(self.upc_s)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertEqual(r.status_code, 403)

    def test_hou_sees_read_only_cycle_detail(self):
        c = Client()
        c.force_login(self.hou)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Create New Cycle")

    def test_level_coordinator_sees_assigned_specialization_only(self):
        c = Client()
        c.force_login(self.coord)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertContains(r, "Computer Engineering")
        self.assertNotContains(r, "Electrical Engineering")


class FYPSpecializationDashboardC2Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.pc = User.objects.create_user("dash_pc", "dash_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("dash_upc", "dash_upc@test.edu", "pass")
        cls.sup = User.objects.create_user("dash_sup", "dash_sup@test.edu", "pass")
        cls.coord = User.objects.create_user("dash_coord", "dash_coord@test.edu", "pass")
        cls.hou = User.objects.create_user("dash_hou", "dash_hou@test.edu", "pass")
        cls.hod = User.objects.create_user("dash_hod", "dash_hod@test.edu", "pass")
        unit = "Engineering Unit Alpha"
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.sup, cls.role_lec),
            (cls.coord, cls.role_lec),
            (cls.hou, cls.role_hou),
            (cls.hod, cls.role_hod),
        ):
            _staff(u, unit=unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=role)
        cls.tpl = FYPTemplate.objects.create(
            unit=unit,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        cls.tpl.refresh_from_db()
        cls.cycle = cls.tpl.unit_cycle
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.BTECH_B, user=cls.coord
        )
        FYPSupervisorAssignment.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
        )

    def _dashboard_url(self):
        return reverse(
            "final_year_projects:specialization_dashboard",
            args=[self.cycle.pk, self.tpl.pk],
        )

    def test_dashboard_title(self):
        self.assertEqual(
            specialization_dashboard_title(self.tpl),
            "Computer Engineering FYP 2026",
        )

    def test_wrong_cycle_template_returns_404(self):
        other_cycle = cycle_services.create_unit_cycle(
            user=self.upc,
            unit="Engineering Unit Alpha",
            branch=UtasBranch.MUSCAT,
            academic_year="2021-22",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            specializations=["Computer Engineering"],
        )
        c = Client()
        c.force_login(self.pc)
        r = c.get(
            reverse(
                "final_year_projects:specialization_dashboard",
                args=[other_cycle.pk, self.tpl.pk],
            )
        )
        self.assertEqual(r.status_code, 404)

    def test_dashboard_shows_progress_and_metrics(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._dashboard_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Overall cycle progress")
        self.assertNotContains(r, "Proposal review progress")
        self.assertNotContains(r, "Project setup progress")
        self.assertNotContains(r, "Assessment progress")
        self.assertContains(r, "archived history is excluded")
        self.assertContains(
            r,
            '<details class="card fyp-detail-collapse" style="margin-bottom: var(--space-lg);">',
        )
        self.assertContains(r, "Proposal requests")
        self.assertContains(r, "Submitted proposals")
        self.assertContains(r, "Interim assessment")
        self.assertContains(r, "Final assessment")
        self.assertNotContains(r, "Awaiting LPC decision")
        self.assertNotContains(r, "Review guidance ready")
        self.assertContains(r, "Computer Engineering FYP 2026")
        self.assertNotContains(r, "FYP Templates")

    def test_supervisor_sees_proposals_and_workspaces_only(self):
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._dashboard_url())
        self.assertContains(r, "Proposals")
        self.assertContains(r, "Workspaces")
        self.assertNotContains(r, "Correction Requests")
        self.assertNotContains(r, "Exports")
        self.assertNotContains(r, "Assessment Task Plan")
        self.assertNotContains(r, "Previous Completed FYP Projects")
        self.assertNotContains(r, "Monitoring")
        self.assertNotContains(r, "later phase")

    def test_pc_sees_proposals_workspaces_and_coordinator_card(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._dashboard_url())
        self.assertContains(r, "Proposals")
        self.assertContains(r, "Workspaces")
        self.assertContains(r, "Assign Level Project Coordinators")
        self.assertContains(r, "Manage coordinators")
        self.assertContains(
            r,
            reverse(
                "final_year_projects:specialization_level_coordinators",
                args=[self.cycle.pk, self.tpl.pk],
            ),
        )
        self.assertNotContains(r, reverse("final_year_projects:edit", args=[self.tpl.pk]))
        self.assertNotContains(r, "Monitoring")
        self.assertNotContains(r, "Assessment Task Plan")
        self.assertNotContains(r, "Previous Completed FYP Projects")

    def test_upc_sees_proposals_workspaces_and_coordinator_card(self):
        c = Client()
        c.force_login(self.upc)
        r = c.get(self._dashboard_url())
        self.assertContains(r, "Proposals")
        self.assertContains(r, "Workspaces")
        self.assertContains(r, "Assign Level Project Coordinators")
        self.assertNotContains(r, "Monitoring")
        self.assertNotContains(r, "FYP Templates")

    def test_level_pc_sees_proposals_and_workspaces_only(self):
        c = Client()
        c.force_login(self.coord)
        r = c.get(self._dashboard_url())
        self.assertContains(r, "Proposals")
        self.assertContains(r, "Workspaces")
        self.assertNotContains(r, "Assign Level Project Coordinators")
        self.assertNotContains(r, "Assessment Task Plan")
        self.assertNotContains(r, "Correction Requests for My Level")

    @override_settings(FYP_ENABLE_HOU_APPROVAL=True)
    def test_hou_sees_proposals_and_workspaces_on_specialization_dashboard(self):
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._dashboard_url())
        self.assertContains(r, "Proposals")
        self.assertContains(r, "Workspaces")
        self.assertNotContains(r, "Monitoring")
        self.assertNotContains(r, "Approvals")

    def test_hod_sees_proposals_and_workspaces_only(self):
        c = Client()
        c.force_login(self.hod)
        r = c.get(self._dashboard_url())
        self.assertContains(r, "Proposals")
        self.assertContains(r, "Workspaces")
        self.assertNotContains(r, "Monitoring")


class FYPCycleNavigationUxTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.pc = User.objects.create_user("nav_pc", "nav_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("nav_upc", "nav_upc@test.edu", "pass")
        cls.sup = User.objects.create_user("nav_sup", "nav_sup@test.edu", "pass")
        cls.coord = User.objects.create_user("nav_coord", "nav_coord@test.edu", "pass")
        cls.hou = User.objects.create_user("nav_hou", "nav_hou@test.edu", "pass")
        unit = "Engineering Unit Alpha"
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.sup, cls.role_lec),
            (cls.coord, cls.role_lec),
            (cls.hou, cls.role_hou),
        ):
            _staff(u, unit=unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=role)
        cls.tpl = FYPTemplate.objects.create(
            unit=unit,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        cls.tpl.refresh_from_db()
        cls.cycle = cls.tpl.unit_cycle
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.BTECH_B, user=cls.coord
        )
        FYPSupervisorAssignment.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
        )

    def _cycle_url(self):
        return reverse("final_year_projects:cycle_detail", args=[self.cycle.pk])

    def _dashboard_url(self):
        return reverse(
            "final_year_projects:specialization_dashboard",
            args=[self.cycle.pk, self.tpl.pk],
        )

    @override_settings(FYP_ENABLE_HOU_APPROVAL=True)
    def test_upc_sees_cycle_actions(self):
        c = Client()
        c.force_login(self.upc)
        r = c.get(self._cycle_url())
        self.assertContains(r, "Cycle actions")
        self.assertContains(r, "Assessment Task Plan")
        self.assertContains(r, "Monitoring")

    @override_settings(FYP_ENABLE_HOU_APPROVAL=True)
    def test_pc_sees_cycle_actions(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._cycle_url())
        self.assertContains(r, "Cycle actions")
        self.assertContains(r, "Assessment Task Plan")
        self.assertContains(r, "Monitoring")

    @override_settings(FYP_ENABLE_HOU_APPROVAL=True)
    def test_level_pc_sees_scoped_cycle_actions(self):
        c = Client()
        c.force_login(self.coord)
        r = c.get(self._cycle_url())
        self.assertContains(r, "Cycle actions")
        self.assertContains(r, "Assessment Task Plan")
        self.assertContains(r, "Monitoring")

    def test_supervisor_does_not_see_cycle_admin_actions(self):
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._cycle_url())
        self.assertNotContains(r, "Cycle actions")
        self.assertNotContains(r, "Assessment Task Plan")

    @override_settings(FYP_ENABLE_HOU_APPROVAL=True)
    def test_hou_sees_cycle_approvals_and_monitoring(self):
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._cycle_url())
        self.assertContains(r, "Approvals")
        self.assertContains(r, "Monitoring")

    def test_home_shows_previous_projects_card_for_pc(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:home"))
        self.assertContains(r, "Previous Completed FYP Projects")
        self.assertContains(r, "Browse completed FYP projects from recent semesters")

    def test_specialization_dashboard_hides_previous_projects(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._dashboard_url())
        self.assertNotContains(r, "Previous Completed FYP Projects")


class FYPLevelCoordinatorsPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.pc = User.objects.create_user("lc_pc", "lc_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("lc_upc", "lc_upc@test.edu", "pass")
        cls.upc_s = User.objects.create_user("lc_upc_s", "lc_upc_s@test.edu", "pass")
        cls.sup = User.objects.create_user("lc_sup", "lc_sup@test.edu", "pass")
        cls.coord = User.objects.create_user("lc_coord", "lc_coord@test.edu", "pass")
        cls.hou = User.objects.create_user("lc_hou", "lc_hou@test.edu", "pass")
        cls.su = User.objects.create_superuser("lc_su", "lc_su@test.edu", "pass")
        unit = "Engineering Unit Alpha"
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.upc_s, cls.role_upc),
            (cls.sup, cls.role_lec),
            (cls.coord, cls.role_lec),
            (cls.hou, cls.role_hou),
        ):
            branch = UtasBranch.SOHAR if u == cls.upc_s else UtasBranch.MUSCAT
            _staff(u, unit=unit, spec="Computer Engineering", branch=branch, role=role)
        cls.tpl = FYPTemplate.objects.create(
            unit=unit,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        cls.tpl.refresh_from_db()
        cls.cycle = cls.tpl.unit_cycle
        cls.coord_staff = User.objects.create_user("lc_coord_staff", "lc_coord_staff@test.edu", "pass")
        _staff(
            cls.coord_staff,
            unit=unit,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_lec,
        )

    def _page_url(self):
        return reverse(
            "final_year_projects:specialization_level_coordinators",
            args=[self.cycle.pk, self.tpl.pk],
        )

    def _dashboard_url(self):
        return reverse(
            "final_year_projects:specialization_dashboard",
            args=[self.cycle.pk, self.tpl.pk],
        )

    def test_upc_can_open_level_coordinators_page(self):
        c = Client()
        c.force_login(self.upc)
        r = c.get(self._page_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Assign Level Project Coordinators")
        self.assertContains(r, "Project coordinators by level")
        self.assertContains(r, "B.Tech.B")

    def test_page_hides_legacy_template_fields(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._page_url())
        self.assertNotContains(r, "Panel members by level")
        self.assertNotContains(r, 'name="unit"')
        self.assertNotContains(r, 'name="specialization"')
        self.assertNotContains(r, 'name="academic_year"')
        self.assertNotContains(r, 'name="semester"')
        self.assertNotContains(r, 'name="proposal_deadline"')
        self.assertNotContains(r, 'name="hou_review_deadline"')

    def test_supervisor_and_level_pc_denied(self):
        for user in (self.sup, self.coord):
            c = Client()
            c.force_login(user)
            self.assertEqual(c.get(self._page_url()).status_code, 403)

    def test_hou_denied(self):
        c = Client()
        c.force_login(self.hou)
        self.assertEqual(c.get(self._page_url()).status_code, 403)

    def test_cross_branch_denied(self):
        c = Client()
        c.force_login(self.upc_s)
        self.assertEqual(c.get(self._page_url()).status_code, 403)

    def test_upc_can_save_and_redirect_with_audit(self):
        c = Client()
        c.force_login(self.upc)
        data = {
            f"coord_{ProjectCoordinatorLevel.BTECH_B}": str(self.coord_staff.pk),
            f"coord_{ProjectCoordinatorLevel.BTECH_A}": "",
            f"coord_{ProjectCoordinatorLevel.ADVANCED_DIPLOMA}": "",
            f"coord_{ProjectCoordinatorLevel.DIPLOMA}": "",
        }
        r = c.post(self._page_url(), data)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, self._dashboard_url())
        row = FYPTemplateProjectCoordinator.objects.get(
            template=self.tpl, level=ProjectCoordinatorLevel.BTECH_B
        )
        self.assertEqual(row.user_id, self.coord_staff.pk)
        self.assertFalse(
            FYPTemplateProjectCoordinator.objects.filter(
                template=self.tpl, level=ProjectCoordinatorLevel.BTECH_A
            ).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_LEVEL_COORDINATORS_UPDATED", entity_id=str(self.tpl.pk)
            ).exists()
        )

    def test_legacy_edit_restricted_to_superuser(self):
        c = Client()
        c.force_login(self.pc)
        self.assertEqual(
            c.get(reverse("final_year_projects:edit", args=[self.tpl.pk])).status_code, 403
        )
        c.force_login(self.su)
        r = c.get(reverse("final_year_projects:edit", args=[self.tpl.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Legacy FYP Template Setup")
        self.assertContains(r, "support/admin maintenance only")
