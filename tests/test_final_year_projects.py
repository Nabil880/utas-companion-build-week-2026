"""Final Year Projects — Phase 1 containment (permissions, branch scope, feature flag)."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.db import IntegrityError
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.dashboard.audit_scope import get_audit_logs_for_user
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.audit import log_fyp
from apps.final_year_projects.models import (
    FYPTemplate,
    FYPTemplatePanelMember,
    FYPTemplateProjectCoordinator,
    FYPProposal,
    FYPProposalStudent,
    FYPSupervisorAssignment,
    PanelDecision,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.tasks import TASK_PANEL, TASK_SUPERVISOR, TASK_SUPERVISOR_REVISION, TASK_HOU
from apps.workflows.models import Task
from apps.final_year_projects.org import units_equivalent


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


class FYPBranchScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.u_pc_muscat = User.objects.create_user("pc_m", "pc_m@test.edu", "pass")
        cls.u_pc_sohar = User.objects.create_user("pc_s", "pc_s@test.edu", "pass")
        cls.u_other = User.objects.create_user("other", "other@test.edu", "pass")
        _staff(
            cls.u_pc_muscat,
            unit="Computer Engineering Unit",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        _staff(
            cls.u_pc_sohar,
            unit="Computer Engineering Unit",
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=cls.role_pc,
        )
        _staff(
            cls.u_other,
            unit="Other Unit",
            spec="Mechanical Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        cls.t_muscat = FYPTemplate.objects.create(
            unit="Computer Engineering Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2025-26",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.u_pc_muscat,
            status=FYPTemplate.STATUS_DRAFT,
        )
        cls.t_sohar = FYPTemplate.objects.create(
            unit="Computer Engineering Unit",
            branch=UtasBranch.SOHAR,
            specialization="Computer Engineering",
            academic_year="2025-26",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.u_pc_sohar,
            status=FYPTemplate.STATUS_DRAFT,
        )

    def test_pc_sees_only_matching_branch_template(self):
        self.assertTrue(fyp_perm.user_may_view_template(self.u_pc_muscat, self.t_muscat))
        self.assertFalse(fyp_perm.user_may_view_template(self.u_pc_muscat, self.t_sohar))
        self.assertTrue(fyp_perm.user_may_view_template(self.u_pc_sohar, self.t_sohar))
        self.assertFalse(fyp_perm.user_may_view_template(self.u_pc_sohar, self.t_muscat))

    def test_other_specialization_denied(self):
        self.assertFalse(fyp_perm.user_may_view_template(self.u_other, self.t_muscat))

    def test_units_equivalent_helper(self):
        self.assertTrue(units_equivalent("Computer Engineering Unit", "Computer  &  Engineering  Unit"))


class FYPAuditScopePhase1Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.u = User.objects.create_user("aud_pc", "aud_pc@test.edu", "pass")
        _staff(
            cls.u,
            unit="Electrical Engineering",
            spec="Power",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        cls.tpl = FYPTemplate.objects.create(
            unit="Electrical Engineering",
            branch=UtasBranch.MUSCAT,
            specialization="Power",
            academic_year="2025-26",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=20),
            created_by=cls.u,
            status=FYPTemplate.STATUS_OPEN,
        )
        log_fyp(cls.u, "FYP_TEMPLATE_CREATED", "FYPTemplate", cls.tpl.pk, after={})

    def test_pc_sees_fyp_template_audit_row(self):
        logs = get_audit_logs_for_user(self.u, limit=50)
        actions = [log.action for log in logs]
        self.assertIn("FYP_TEMPLATE_CREATED", actions)

    @override_settings(FYP_ENABLE_ADVANCED_WORKFLOW=False)
    def test_proposal_audit_hidden_when_advanced_disabled(self):
        a = FYPSupervisorAssignment.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.u,
            assigned_by=self.u,
        )
        p = FYPProposal.objects.create(assignment=a, slot=1, title="T")
        log_fyp(self.u, "FYP_PROPOSAL_SUBMITTED", "FYPProposal", p.pk, after={})
        logs = get_audit_logs_for_user(self.u, limit=50)
        self.assertNotIn("FYP_PROPOSAL_SUBMITTED", [x.action for x in logs])


class FYPPhase1HTTPTests(TestCase):
    """Phase 1: create/edit/detail; advanced routes return 404 when flag is off."""

    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.pc = User.objects.create_user("fyp_pc", "fyp_pc@test.edu", "pass")
        cls.lec = User.objects.create_user("fyp_lec", "fyp_lec@test.edu", "pass")
        cls.upc_ok = User.objects.create_user("fyp_upc_ok", "fyp_upc_ok@test.edu", "pass")
        cls.upc_bad = User.objects.create_user("fyp_upc_bad", "fyp_upc_bad@test.edu", "pass")
        cls.c1 = User.objects.create_user("fyp_c1", "fyp_c1@test.edu", "pass")
        cls.c2 = User.objects.create_user("fyp_c2", "fyp_c2@test.edu", "pass")
        cls.c3 = User.objects.create_user("fyp_c3", "fyp_c3@test.edu", "pass")
        cls.c4 = User.objects.create_user("fyp_c4", "fyp_c4@test.edu", "pass")
        cls.p1 = User.objects.create_user("fyp_p1", "fyp_p1@test.edu", "pass")
        cls.p2 = User.objects.create_user("fyp_p2", "fyp_p2@test.edu", "pass")
        for u in (cls.pc, cls.lec, cls.upc_ok, cls.upc_bad, cls.c1, cls.c2, cls.c3, cls.c4, cls.p1, cls.p2):
            _staff(
                u,
                unit="Engineering Unit Alpha",
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=cls.role_lec,
            )
        cls.pc.staff_profile.role = cls.role_pc
        cls.pc.staff_profile.save()
        cls.upc_ok.staff_profile.role = cls.role_upc
        cls.upc_ok.staff_profile.save()
        cls.upc_bad.staff_profile.branch = UtasBranch.SOHAR
        cls.upc_bad.staff_profile.role = cls.role_upc
        cls.upc_bad.staff_profile.save()

    def _post_data(self, **overrides):
        d = {
            "unit": "Engineering Unit Alpha",
            "branch": UtasBranch.MUSCAT,
            "specialization": "Computer Engineering",
            "academic_year": "2026-27",
            "semester": "S1",
            "proposal_deadline": (date.today() + timedelta(days=10)).isoformat(),
            "hou_review_deadline": "",
        }
        d.update(overrides)
        for lvl, uid in (
            ("coord_BTECH_B", str(self.c1.pk)),
            ("coord_BTECH_A", str(self.c2.pk)),
            ("coord_ADVANCED_DIPLOMA", str(self.c3.pk)),
            ("coord_DIPLOMA", str(self.c4.pk)),
        ):
            d[lvl] = uid
        return d

    def test_non_pc_cannot_create(self):
        c = Client()
        c.force_login(self.lec)
        r = c.get(reverse("final_year_projects:create"))
        self.assertEqual(r.status_code, 403)

    @override_settings(FYP_ENABLE_PANEL_REVIEW=True, FYP_ENABLE_SUPERVISOR_PROPOSALS=True)
    def test_pc_can_create_and_coords_and_panel(self):
        c = Client()
        c.force_login(self.pc)
        data = self._post_data()
        data["panel_users_BTECH_B"] = [str(self.p1.pk), str(self.p2.pk)]
        data["panel_users_BTECH_A"] = [str(self.p1.pk)]
        data["panel_users_ADVANCED_DIPLOMA"] = [str(self.p2.pk)]
        data["panel_users_DIPLOMA"] = []
        r = c.post(reverse("final_year_projects:create"), data)
        self.assertEqual(r.status_code, 302)
        tpl = FYPTemplate.objects.order_by("-pk").first()
        self.assertIsNotNone(tpl)
        self.assertEqual(FYPTemplateProjectCoordinator.objects.filter(template=tpl).count(), 4)
        levels = set(FYPTemplateProjectCoordinator.objects.filter(template=tpl).values_list("level", flat=True))
        self.assertEqual(levels, set(ProjectCoordinatorLevel.values))
        self.assertEqual(
            set(
                FYPTemplatePanelMember.objects.filter(
                    template=tpl, level=ProjectCoordinatorLevel.BTECH_B
                ).values_list("user_id", flat=True)
            ),
            {self.p1.pk, self.p2.pk},
        )
        self.assertEqual(
            FYPTemplatePanelMember.objects.filter(
                template=tpl, level=ProjectCoordinatorLevel.BTECH_A
            ).count(),
            1,
        )

    def test_duplicate_same_scope_blocked(self):
        c = Client()
        c.force_login(self.pc)
        data = self._post_data(academic_year="2027-28", semester="S2")
        self.assertEqual(c.post(reverse("final_year_projects:create"), data).status_code, 302)
        r2 = c.post(reverse("final_year_projects:create"), data)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(FYPTemplate.objects.filter(academic_year="2027-28", semester="S2").count(), 1)
        self.assertContains(r2, "already exists", status_code=200)

    def test_same_unit_spec_different_branches_allowed(self):
        c = Client()
        c.force_login(self.pc)
        data = self._post_data(academic_year="2028-29", semester="S1", branch=UtasBranch.MUSCAT)
        self.assertEqual(c.post(reverse("final_year_projects:create"), data).status_code, 302)

        # Same unit/specialization is allowed in another branch, but after BS-6A the acting
        # PC and the assigned coordinators must belong to that branch (no cross-branch reuse).
        pc_sohar = User.objects.create_user("fyp_pc_sohar", "fyp_pc_sohar@test.edu", "pass")
        _staff(
            pc_sohar,
            unit="Engineering Unit Alpha",
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=self.role_pc,
        )
        sohar_coords = []
        for i in range(4):
            u = User.objects.create_user(
                f"fyp_sohar_c{i}", f"fyp_sohar_c{i}@test.edu", "pass"
            )
            _staff(
                u,
                unit="Engineering Unit Alpha",
                spec="Computer Engineering",
                branch=UtasBranch.SOHAR,
                role=self.role_lec,
            )
            sohar_coords.append(u)

        c.force_login(pc_sohar)
        data2 = self._post_data(academic_year="2028-29", semester="S1", branch=UtasBranch.SOHAR)
        for lvl, coord in (
            ("coord_BTECH_B", sohar_coords[0]),
            ("coord_BTECH_A", sohar_coords[1]),
            ("coord_ADVANCED_DIPLOMA", sohar_coords[2]),
            ("coord_DIPLOMA", sohar_coords[3]),
        ):
            data2[lvl] = str(coord.pk)
        self.assertEqual(c.post(reverse("final_year_projects:create"), data2).status_code, 302)
        self.assertEqual(FYPTemplate.objects.filter(academic_year="2028-29", semester="S1").count(), 2)

    @override_settings(FYP_ENABLE_ADVANCED_WORKFLOW=False)
    def test_proposal_edit_route_returns_404_when_disabled(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:proposal_edit", args=[999999]))
        self.assertEqual(r.status_code, 404)

    @override_settings(FYP_ENABLE_ADVANCED_WORKFLOW=False)
    def test_current_state_export_available_without_advanced_workflow(self):
        tpl = FYPTemplate.objects.create(
            unit="Engineering Unit Alpha",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2029-30",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=5),
            created_by=self.pc,
            status=FYPTemplate.STATUS_DRAFT,
        )
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:export_docx", args=[tpl.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(
            r["Content-Type"],
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    @override_settings(FYP_ENABLE_ADVANCED_WORKFLOW=False)
    def test_detail_has_current_state_export_button(self):
        tpl = FYPTemplate.objects.create(
            unit="Engineering Unit Alpha",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2030-31",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=5),
            created_by=self.pc,
            status=FYPTemplate.STATUS_DRAFT,
        )
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:detail", args=[tpl.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Download FYP Template DOCX")

    def test_upc_edit_same_branch(self):
        tpl = FYPTemplate.objects.create(
            unit="Engineering Unit Alpha",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2031-32",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=5),
            created_by=self.pc,
            status=FYPTemplate.STATUS_DRAFT,
        )
        self.assertTrue(fyp_perm.user_may_edit_template_metadata(self.upc_ok, tpl))

    def test_upc_cannot_edit_other_branch_template(self):
        tpl = FYPTemplate.objects.create(
            unit="Engineering Unit Alpha",
            branch=UtasBranch.SOHAR,
            specialization="Computer Engineering",
            academic_year="2032-33",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=5),
            created_by=self.pc,
            status=FYPTemplate.STATUS_DRAFT,
        )
        self.assertFalse(fyp_perm.user_may_edit_template_metadata(self.upc_ok, tpl))


def _joint_proposal_post(slots: int = 1):
    """POST data for supervisor proposal form (prefixes s1, s2, …)."""
    d = {}
    for i in range(1, slots + 1):
        pfx = f"s{i}"
        d[f"{pfx}-title"] = f"Title {i}"
        d[f"{pfx}-description"] = f"Abstract {i}"
        d[f"{pfx}-objectives"] = f"Objectives {i}"
        d[f"{pfx}-expected_outcomes"] = f"Outcomes {i}"
        d[f"{pfx}-nature_of_project"] = f"Nature {i}"
        d[f"{pfx}-software_used"] = f"Software {i}"
        d[f"{pfx}-idea_source"] = f"Industry partner {i}"
    return d


def _set_assignment_required_count(assignment, count: int, actor):
    fyp_services.update_supervisor_required_proposal_count(
        assignment=assignment, new_count=count, actor=actor
    )


@override_settings(FYP_ENABLE_SUPERVISOR_PROPOSALS=True, FYP_ENABLE_ADVANCED_WORKFLOW=False)
class FYPPhase2SupervisorProposalsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.pc = User.objects.create_user("p2_pc", "p2_pc@test.edu", "pass")
        cls.coord_b = User.objects.create_user("p2_cb", "p2_cb@test.edu", "pass")
        cls.coord_a = User.objects.create_user("p2_ca", "p2_ca@test.edu", "pass")
        cls.sup_a = User.objects.create_user("p2_supa", "p2_supa@test.edu", "pass")
        cls.sup_b = User.objects.create_user("p2_supb", "p2_supb@test.edu", "pass")
        cls.upc = User.objects.create_user("p2_upc", "p2_upc@test.edu", "pass")
        cls.panel = User.objects.create_user("p2_panel", "p2_panel@test.edu", "pass")
        cls.hou = User.objects.create_user("p2_hou", "p2_hou@test.edu", "pass")
        cls.other = User.objects.create_user("p2_other", "p2_other@test.edu", "pass")
        cls.pc_sohar = User.objects.create_user("p2_pc_sohar", "p2_pc_sohar@test.edu", "pass")
        for u in (cls.pc, cls.coord_b, cls.coord_a, cls.sup_a, cls.sup_b, cls.upc, cls.panel, cls.hou, cls.other):
            _staff(
                u,
                unit="FYP Phase2 Unit",
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=cls.role_lec,
            )
        _staff(
            cls.pc_sohar,
            unit="FYP Phase2 Unit",
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=cls.role_pc,
        )
        cls.pc.staff_profile.role = cls.role_pc
        cls.pc.staff_profile.save()
        cls.upc.staff_profile.role = cls.role_upc
        cls.upc.staff_profile.save()
        cls.hou.staff_profile.role = cls.role_hou
        cls.hou.staff_profile.save()
        cls.tpl = FYPTemplate.objects.create(
            unit="FYP Phase2 Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2040-41",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=14),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.BTECH_B, user=cls.coord_b
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.BTECH_A, user=cls.coord_a
        )
        _add_fyp_panel(cls.tpl, cls.panel, ProjectCoordinatorLevel.BTECH_B)
        cls.tpl.refresh_from_db()
        cls.cycle = cls.tpl.unit_cycle

    def test_detail_disabled_next_step_card_when_supervisor_flag_off(self):
        c = Client()
        c.force_login(self.pc)
        with override_settings(FYP_ENABLE_SUPERVISOR_PROPOSALS=False, FYP_ENABLE_ADVANCED_WORKFLOW=False):
            r = c.get(reverse("final_year_projects:detail", args=[self.tpl.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Next step: Assign supervisors")
        self.assertContains(r, "Supervisor assignment is currently disabled by server configuration.")
        self.assertNotContains(r, "Manage supervisors")

    def test_pc_sees_manage_supervisors_for_all_levels_on_detail(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:detail", args=[self.tpl.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Manage supervisors", count=5)
        self.assertContains(r, "B.Tech.B")
        self.assertContains(r, "B.Tech.A")
        self.assertContains(r, "Advanced Diploma")
        self.assertContains(r, "Diploma")
        r_manage = c.get(reverse("final_year_projects:supervisor_manage", args=[self.tpl.pk]))
        self.assertEqual(r_manage.status_code, 200)
        self.assertContains(r_manage, "Back to proposals")
        self.assertContains(r_manage, "btn--secondary")
        self.assertContains(
            r_manage,
            reverse(
                "final_year_projects:specialization_proposals",
                args=[self.cycle.pk, self.tpl.pk],
            ),
        )
        self.assertNotContains(r_manage, "Back to template")

    def test_supervisor_manage_back_link_legacy_without_cycle(self):
        legacy_tpl = FYPTemplate.objects.create(
            unit="FYP Phase2 Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2039-40",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=14),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        FYPTemplate.objects.filter(pk=legacy_tpl.pk).update(unit_cycle_id=None)
        legacy_tpl.refresh_from_db()
        self.assertIsNone(legacy_tpl.unit_cycle_id)
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:supervisor_manage", args=[legacy_tpl.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Back to template workspace")
        self.assertContains(r, reverse("final_year_projects:detail", args=[legacy_tpl.pk]))
        self.assertNotContains(r, "Back to proposals")

    def test_upc_sees_manage_supervisors_for_same_unit_branch_levels(self):
        c = Client()
        c.force_login(self.upc)
        r = c.get(reverse("final_year_projects:detail", args=[self.tpl.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Manage supervisors", count=5)
        self.assertEqual(c.get(reverse("final_year_projects:supervisor_manage", args=[self.tpl.pk])).status_code, 200)

    def test_assigned_project_coordinator_sees_manage_only_for_own_level(self):
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(reverse("final_year_projects:detail", args=[self.tpl.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Manage supervisors", count=2)
        self.assertTrue(fyp_perm.user_may_assign_supervisor_at_level(self.coord_b, self.tpl, ProjectCoordinatorLevel.BTECH_B))
        self.assertFalse(fyp_perm.user_may_assign_supervisor_at_level(self.coord_b, self.tpl, ProjectCoordinatorLevel.BTECH_A))
        self.assertEqual(c.get(reverse("final_year_projects:supervisor_manage", args=[self.tpl.pk])).status_code, 200)

    def test_panel_and_hou_do_not_see_or_reach_manage_supervisors(self):
        for user in (self.panel, self.hou):
            c = Client()
            c.force_login(user)
            r = c.get(reverse("final_year_projects:detail", args=[self.tpl.pk]))
            self.assertEqual(r.status_code, 200)
            self.assertNotContains(r, "Manage supervisors")
            self.assertEqual(c.get(reverse("final_year_projects:supervisor_manage", args=[self.tpl.pk])).status_code, 403)

    def test_other_staff_cannot_manage_supervisors(self):
        self.assertFalse(fyp_perm.user_may_assign_supervisors(self.other, self.tpl))
        c = Client()
        c.force_login(self.other)
        self.assertEqual(c.get(reverse("final_year_projects:detail", args=[self.tpl.pk])).status_code, 403)

    def test_cross_branch_pc_cannot_manage_supervisors(self):
        c = Client()
        c.force_login(self.pc_sohar)
        self.assertEqual(c.get(reverse("final_year_projects:detail", args=[self.tpl.pk])).status_code, 403)
        self.assertEqual(c.get(reverse("final_year_projects:supervisor_manage", args=[self.tpl.pk])).status_code, 403)

    def test_phase2_routes_404_when_flag_off(self):
        tpl = FYPTemplate.objects.create(
            unit="FYP Phase2 Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2041-42",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=10),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        c = Client()
        c.force_login(self.pc)
        with override_settings(FYP_ENABLE_SUPERVISOR_PROPOSALS=False):
            r = c.post(
                reverse("final_year_projects:assign_supervisor", args=[tpl.pk]),
                {"level": ProjectCoordinatorLevel.BTECH_B, "supervisor_id": self.sup_a.pk},
            )
            self.assertEqual(r.status_code, 404)
            r2 = c.get(reverse("final_year_projects:supervisor_manage", args=[tpl.pk]))
            self.assertEqual(r2.status_code, 404)

    def test_level_coord_assigns_own_level_and_task_created(self):
        c = Client()
        c.force_login(self.coord_b)
        r = c.post(
            reverse("final_year_projects:assign_supervisor", args=[self.tpl.pk]),
            {"level": ProjectCoordinatorLevel.BTECH_B, "supervisor_id": self.sup_a.pk},
        )
        self.assertEqual(r.status_code, 302)
        a = FYPSupervisorAssignment.objects.get(template=self.tpl, supervisor=self.sup_a)
        self.assertEqual(a.level, ProjectCoordinatorLevel.BTECH_B)
        self.assertEqual(a.required_proposal_count, 1)
        self.assertEqual(FYPProposal.objects.filter(assignment=a).count(), 1)
        qs = Task.objects.filter(
            workflow__workflow_type="FYP_TEMPLATE",
            task_type=TASK_SUPERVISOR,
            assigned_to=self.sup_a,
            status="TODO",
        )
        self.assertEqual(qs.count(), 1)
        self.assertEqual(qs.first().payload.get("fyp_supervisor_assignment_id"), a.pk)

    def test_level_coord_forbidden_other_level(self):
        c = Client()
        c.force_login(self.coord_b)
        r = c.post(
            reverse("final_year_projects:assign_supervisor", args=[self.tpl.pk]),
            {"level": ProjectCoordinatorLevel.BTECH_A, "supervisor_id": self.sup_b.pk},
        )
        self.assertEqual(r.status_code, 403)

    def test_pc_assigns_all_levels(self):
        c = Client()
        c.force_login(self.pc)
        r = c.post(
            reverse("final_year_projects:assign_supervisor", args=[self.tpl.pk]),
            {"level": ProjectCoordinatorLevel.BTECH_A, "supervisor_id": self.sup_b.pk},
        )
        self.assertEqual(r.status_code, 302)
        self.assertTrue(
            FYPSupervisorAssignment.objects.filter(
                template=self.tpl, supervisor=self.sup_b, level=ProjectCoordinatorLevel.BTECH_A
            ).exists()
        )

    def test_duplicate_assign_no_duplicate_task(self):
        c = Client()
        c.force_login(self.coord_b)
        url = reverse("final_year_projects:assign_supervisor", args=[self.tpl.pk])
        body = {"level": ProjectCoordinatorLevel.BTECH_B, "supervisor_id": self.sup_a.pk}
        self.assertEqual(c.post(url, body).status_code, 302)
        self.assertEqual(c.post(url, body).status_code, 302)
        self.assertEqual(
            Task.objects.filter(
                task_type=TASK_SUPERVISOR,
                assigned_to=self.sup_a,
                payload__fyp_supervisor_assignment_id=FYPSupervisorAssignment.objects.get(
                    template=self.tpl, supervisor=self.sup_a
                ).pk,
                status="TODO",
            ).count(),
            1,
        )

    def test_supervisor_proposal_form_and_submit(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(
            reverse("final_year_projects:assign_supervisor", args=[self.tpl.pk]),
            {"level": ProjectCoordinatorLevel.BTECH_B, "supervisor_id": self.sup_a.pk},
        )
        a = FYPSupervisorAssignment.objects.get(template=self.tpl, supervisor=self.sup_a)
        c2 = Client()
        c2.force_login(self.sup_a)
        self.assertEqual(c2.get(reverse("final_year_projects:supervisor_proposals", args=[a.pk])).status_code, 200)
        c3 = Client()
        c3.force_login(self.sup_b)
        self.assertEqual(c3.get(reverse("final_year_projects:supervisor_proposals", args=[a.pk])).status_code, 403)
        data = _joint_proposal_post()
        data["submit_final"] = "1"
        r = c2.post(reverse("final_year_projects:supervisor_proposals", args=[a.pk]), data)
        self.assertEqual(r.status_code, 302)
        props = list(FYPProposal.objects.filter(assignment=a).order_by("slot"))
        self.assertEqual(len(props), 1)
        self.assertEqual(props[0].status, FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR)
        self.assertEqual(props[0].idea_source, "Industry partner 1")
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_SUPERVISOR,
                assigned_to=self.sup_a,
                payload__fyp_supervisor_assignment_id=a.pk,
                status="TODO",
            ).exists()
        )
        logs = get_audit_logs_for_user(self.sup_a, limit=20)
        self.assertIn(
            "FYP_SUPERVISOR_PROPOSALS_SUBMITTED",
            [x.action for x in logs],
        )

    def test_joint_submit_requires_all_fields(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(
            reverse("final_year_projects:assign_supervisor", args=[self.tpl.pk]),
            {"level": ProjectCoordinatorLevel.BTECH_B, "supervisor_id": self.sup_a.pk},
        )
        a = FYPSupervisorAssignment.objects.get(template=self.tpl, supervisor=self.sup_a)
        c2 = Client()
        c2.force_login(self.sup_a)
        _set_assignment_required_count(a, 2, self.pc)
        data = _joint_proposal_post(slots=2)
        data["s2-idea_source"] = ""
        data["submit_final"] = "1"
        r = c2.post(reverse("final_year_projects:supervisor_proposals", args=[a.pk]), data)
        self.assertContains(r, "Missing required field", status_code=200)
        self.assertTrue(
            all(
                p.status == FYPProposal.STATUS_DRAFT
                for p in FYPProposal.objects.filter(assignment=a)
            )
        )

    def test_deadline_blocks_supervisor_not_upc(self):
        tpl = FYPTemplate.objects.create(
            unit="FYP Phase2 Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2042-43",
            semester="S1",
            proposal_deadline=date(2019, 6, 1),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=tpl, level=ProjectCoordinatorLevel.BTECH_B, user=self.coord_b
        )
        c = Client()
        c.force_login(self.coord_b)
        c.post(
            reverse("final_year_projects:assign_supervisor", args=[tpl.pk]),
            {"level": ProjectCoordinatorLevel.BTECH_B, "supervisor_id": self.sup_a.pk},
        )
        a = FYPSupervisorAssignment.objects.get(template=tpl, supervisor=self.sup_a)
        c2 = Client()
        c2.force_login(self.sup_a)
        data = _joint_proposal_post()
        data["submit_final"] = "1"
        r = c2.post(reverse("final_year_projects:supervisor_proposals", args=[a.pk]), data)
        self.assertContains(r, "proposal deadline", status_code=200)
        self.assertTrue(
            all(
                p.status == FYPProposal.STATUS_DRAFT
                for p in FYPProposal.objects.filter(assignment=a)
            )
        )

    def test_upc_bypasses_deadline_for_supervisor_submit(self):
        tpl = FYPTemplate.objects.create(
            unit="FYP Phase2 Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2043-44",
            semester="S1",
            proposal_deadline=date(2019, 6, 1),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=tpl, level=ProjectCoordinatorLevel.BTECH_B, user=self.coord_b
        )
        c = Client()
        c.force_login(self.coord_b)
        c.post(
            reverse("final_year_projects:assign_supervisor", args=[tpl.pk]),
            {"level": ProjectCoordinatorLevel.BTECH_B, "supervisor_id": self.upc.pk},
        )
        a = FYPSupervisorAssignment.objects.get(template=tpl, supervisor=self.upc)
        c2 = Client()
        c2.force_login(self.upc)
        data = _joint_proposal_post()
        data["submit_final"] = "1"
        r = c2.post(reverse("final_year_projects:supervisor_proposals", args=[a.pk]), data)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(
            all(p.status == FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR for p in a.proposals.all())
        )

    def test_upc_same_branch_supervisor_assign_other_branch_denied(self):
        tpl_sohar = FYPTemplate.objects.create(
            unit="FYP Phase2 Unit",
            branch=UtasBranch.SOHAR,
            specialization="Computer Engineering",
            academic_year="2044-45",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=5),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=tpl_sohar, level=ProjectCoordinatorLevel.BTECH_B, user=self.coord_b
        )
        c = Client()
        c.force_login(self.upc)
        r = c.post(
            reverse("final_year_projects:assign_supervisor", args=[tpl_sohar.pk]),
            {"level": ProjectCoordinatorLevel.BTECH_B, "supervisor_id": self.sup_a.pk},
        )
        self.assertEqual(r.status_code, 403)

    def test_panel_review_route_still_404_without_advanced_but_export_available(self):
        tpl = FYPTemplate.objects.create(
            unit="FYP Phase2 Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2045-46",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=5),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        c = Client()
        c.force_login(self.pc)
        self.assertEqual(c.get(reverse("final_year_projects:export_docx", args=[tpl.pk])).status_code, 200)
        self.assertEqual(c.get(reverse("final_year_projects:panel_review", args=[999999])).status_code, 404)

    def test_dashboard_my_tasks_fyp_supervisor_link(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(
            reverse("final_year_projects:assign_supervisor", args=[self.tpl.pk]),
            {"level": ProjectCoordinatorLevel.BTECH_B, "supervisor_id": self.sup_a.pk},
        )
        a = FYPSupervisorAssignment.objects.get(template=self.tpl, supervisor=self.sup_a)
        c2 = Client()
        c2.force_login(self.sup_a)
        r = c2.get(reverse("dashboard_home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, reverse("final_year_projects:supervisor_proposals", args=[a.pk]))
        with override_settings(FYP_ENABLE_SUPERVISOR_PROPOSALS=False):
            r2 = c2.get(reverse("dashboard_home"))
            self.assertNotContains(r2, reverse("final_year_projects:supervisor_proposals", args=[a.pk]))


def _p3_slot_payloads(count: int) -> list[dict]:
    return [_p3_slot(i) for i in range(1, count + 1)]


def _p3_slot(n: int) -> dict:
    return {
        "title": f"P3 Title {n}",
        "description": f"P3 Abstract {n}",
        "objectives": f"P3 Obj {n}",
        "expected_outcomes": f"P3 Out {n}",
        "nature_of_project": f"P3 Nat {n}",
        "software_used": f"P3 Sw {n}",
        "idea_source": f"P3 Idea {n}",
    }


@override_settings(
    FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
    FYP_ENABLE_PANEL_REVIEW=True,
    FYP_ENABLE_ADVANCED_WORKFLOW=False,
)
class FYPPhase3PanelReviewTests(TestCase):
    def setUp(self):
        self.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        self.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        self.pc = User.objects.create_user("p3_pc", "p3_pc@test.edu", "pass")
        self.coord_b = User.objects.create_user("p3_cb", "p3_cb@test.edu", "pass")
        self.coord_a = User.objects.create_user("p3_ca", "p3_ca@test.edu", "pass")
        self.sup_a = User.objects.create_user("p3_supa", "p3_supa@test.edu", "pass")
        self.pm1 = User.objects.create_user("p3_pm1", "p3_pm1@test.edu", "pass")
        self.pm2 = User.objects.create_user("p3_pm2", "p3_pm2@test.edu", "pass")
        for u in (self.pc, self.coord_b, self.coord_a, self.sup_a, self.pm1, self.pm2):
            _staff(
                u,
                unit="FYP P3 Unit",
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=self.role_lec,
            )
        self.pc.staff_profile.role = self.role_pc
        self.pc.staff_profile.save()
        self.tpl = FYPTemplate.objects.create(
            unit="FYP P3 Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2050-51",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=20),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=self.tpl, level=ProjectCoordinatorLevel.BTECH_B, user=self.coord_b
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=self.tpl, level=ProjectCoordinatorLevel.BTECH_A, user=self.coord_a
        )
        _add_fyp_panel(self.tpl, self.pm1, ProjectCoordinatorLevel.BTECH_B)
        _add_fyp_panel(self.tpl, self.pm2, ProjectCoordinatorLevel.BTECH_B)
        fyp_services.assign_supervisor(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.sup_a,
            assigned_by=self.pc,
        )
        self.assignment = FYPSupervisorAssignment.objects.get(template=self.tpl, supervisor=self.sup_a)
        _set_assignment_required_count(self.assignment, 2, self.pc)
        fyp_services.submit_supervisor_proposals_joint(
            assignment=self.assignment,
            user=self.sup_a,
            slots=_p3_slot_payloads(2),
            submit_final=True,
            bypass_deadline=False,
        )
        props = list(FYPProposal.objects.filter(assignment=self.assignment).order_by("slot"))
        self.p1, self.p2 = props[0], props[1]

    def _send_panel(self, user):
        c = Client()
        c.force_login(user)
        return c.post(reverse("final_year_projects:send_proposal_to_panel", args=[self.p1.pk]))

    def test_send_to_panel_404_when_panel_flag_off(self):
        c = Client()
        c.force_login(self.pc)
        with override_settings(FYP_ENABLE_PANEL_REVIEW=False, FYP_ENABLE_SUPERVISOR_PROPOSALS=True):
            r = c.post(reverse("final_year_projects:send_proposal_to_panel", args=[self.p1.pk]))
        self.assertEqual(r.status_code, 404)

    def test_send_to_panel_404_when_sup_proposals_off(self):
        c = Client()
        c.force_login(self.pc)
        with override_settings(FYP_ENABLE_PANEL_REVIEW=True, FYP_ENABLE_SUPERVISOR_PROPOSALS=False):
            r = c.post(reverse("final_year_projects:send_proposal_to_panel", args=[self.p1.pk]))
        self.assertEqual(r.status_code, 404)

    def test_panel_review_get_404_when_flags_off(self):
        c = Client()
        c.force_login(self.pm1)
        with override_settings(FYP_ENABLE_PANEL_REVIEW=False, FYP_ENABLE_SUPERVISOR_PROPOSALS=True):
            r = c.get(reverse("final_year_projects:panel_review", args=[self.p1.pk]))
        self.assertEqual(r.status_code, 404)

    def test_hou_queue_still_404_but_export_available(self):
        c = Client()
        c.force_login(self.pc)
        self.assertEqual(c.get(reverse("final_year_projects:export_docx", args=[self.tpl.pk])).status_code, 200)
        self.assertEqual(c.post(reverse("final_year_projects:queue_hou", args=[self.p1.pk])).status_code, 404)

    def test_pc_can_send_and_creates_panel_tasks(self):
        self.assertEqual(self._send_panel(self.pc).status_code, 302)
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.status, FYPProposal.STATUS_PANEL_REVIEW_PENDING)
        n = Task.objects.filter(
            task_type=TASK_PANEL,
            assigned_to_id__in=(self.pm1.pk, self.pm2.pk),
            status="TODO",
            payload__fyp_proposal_id=self.p1.pk,
        ).count()
        self.assertEqual(n, 2)
        actions = [x.action for x in get_audit_logs_for_user(self.pc, limit=30)]
        self.assertIn("FYP_PROPOSALS_SENT_TO_PANEL", actions)

    def test_coord_can_send_own_level_only(self):
        self.assertEqual(self._send_panel(self.coord_b).status_code, 302)
        c = Client()
        c.force_login(self.coord_a)
        self.assertEqual(
            c.post(reverse("final_year_projects:send_proposal_to_panel", args=[self.p1.pk])).status_code, 403
        )

    def test_draft_cannot_send(self):
        self.p2.status = FYPProposal.STATUS_DRAFT
        self.p2.save()
        c = Client()
        c.force_login(self.pc)
        r = c.post(reverse("final_year_projects:send_proposal_to_panel", args=[self.p2.pk]))
        self.assertEqual(r.status_code, 403)

    def test_duplicate_send_does_not_duplicate_tasks(self):
        self.p1.refresh_from_db()
        if self.p1.status != FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR:
            self.p1.status = FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR
            self.p1.save(update_fields=["status"])
        self.assertEqual(self._send_panel(self.pc).status_code, 302)
        self.assertEqual(self._send_panel(self.pc).status_code, 403)
        self.assertEqual(
            Task.objects.filter(
                task_type=TASK_PANEL,
                payload__fyp_proposal_id=self.p1.pk,
                status="TODO",
            ).count(),
            2,
        )

    def test_dashboard_links_panel_and_revision(self):
        self.assertEqual(self._send_panel(self.pc).status_code, 302)
        c = Client()
        c.force_login(self.pm1)
        r = c.get(reverse("dashboard_home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, reverse("final_year_projects:panel_review", args=[self.p1.pk]))
        fyp_services.record_panel_review_phase3(
            proposal=self.p1,
            panelist=self.pm1,
            decision=PanelDecision.APPROVED_WITH_MODIFICATIONS,
            justification="Please shorten the title.",
        )
        fyp_services.record_panel_review_phase3(
            proposal=self.p1,
            panelist=self.pm2,
            decision=PanelDecision.APPROVED,
            justification="",
        )
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.status, FYPProposal.STATUS_REVISION_REQUESTED)
        c2 = Client()
        c2.force_login(self.sup_a)
        r2 = c2.get(reverse("dashboard_home"))
        self.assertContains(r2, reverse("final_year_projects:proposal_revision", args=[self.p1.pk]))
        # Panel flag off hides panel tasks only; supervisor revision stays when proposals are on.
        with override_settings(FYP_ENABLE_PANEL_REVIEW=False, FYP_ENABLE_SUPERVISOR_PROPOSALS=True):
            r3 = c2.get(reverse("dashboard_home"))
        self.assertContains(r3, reverse("final_year_projects:proposal_revision", args=[self.p1.pk]))

    def test_non_panel_cannot_open_panel_review(self):
        self.assertEqual(self._send_panel(self.pc).status_code, 302)
        c = Client()
        c.force_login(self.sup_a)
        self.assertEqual(c.get(reverse("final_year_projects:panel_review", args=[self.p1.pk])).status_code, 403)

    def test_panel_validation_mods_and_reject(self):
        self.assertEqual(self._send_panel(self.pc).status_code, 302)
        c = Client()
        c.force_login(self.pm1)
        r = c.post(
            reverse("final_year_projects:panel_review", args=[self.p1.pk]),
            {"decision": PanelDecision.APPROVED_WITH_MODIFICATIONS, "justification": ""},
        )
        self.assertContains(r, "Justification", status_code=200)
        r2 = c.post(
            reverse("final_year_projects:panel_review", args=[self.p1.pk]),
            {"decision": PanelDecision.REJECTED, "justification": ""},
        )
        self.assertContains(r2, "Justification", status_code=200)

    def test_all_approve_finalizes(self):
        self.assertEqual(self._send_panel(self.pc).status_code, 302)
        for u in (self.pm1, self.pm2):
            fyp_services.record_panel_review_phase3(
                proposal=self.p1,
                panelist=u,
                decision=PanelDecision.APPROVED,
                justification="",
            )
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.status, FYPProposal.STATUS_PANEL_APPROVED)
        self.assertFalse(
            Task.objects.filter(task_type=TASK_SUPERVISOR_REVISION, status="TODO").exists()
        )

    def test_any_modification_requests_revision(self):
        self.assertEqual(self._send_panel(self.pc).status_code, 302)
        fyp_services.record_panel_review_phase3(
            proposal=self.p1,
            panelist=self.pm1,
            decision=PanelDecision.APPROVED_WITH_MODIFICATIONS,
            justification="Tighten abstract.",
        )
        fyp_services.record_panel_review_phase3(
            proposal=self.p1,
            panelist=self.pm2,
            decision=PanelDecision.APPROVED,
            justification="",
        )
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.status, FYPProposal.STATUS_REVISION_REQUESTED)
        self.assertTrue(
            Task.objects.filter(
                task_type=TASK_SUPERVISOR_REVISION,
                assigned_to=self.sup_a,
                status="TODO",
                payload__fyp_proposal_id=self.p1.pk,
            ).exists()
        )

    def test_any_reject_finalizes_without_revision_task(self):
        self.assertEqual(self._send_panel(self.pc).status_code, 302)
        fyp_services.record_panel_review_phase3(
            proposal=self.p1,
            panelist=self.pm1,
            decision=PanelDecision.APPROVED,
            justification="",
        )
        fyp_services.record_panel_review_phase3(
            proposal=self.p1,
            panelist=self.pm2,
            decision=PanelDecision.REJECTED,
            justification="Not suitable.",
        )
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.status, FYPProposal.STATUS_PANEL_REJECTED)
        self.assertFalse(
            Task.objects.filter(task_type=TASK_SUPERVISOR_REVISION, status="TODO").exists()
        )

    def test_supervisor_revision_resubmit_and_resend(self):
        self.assertEqual(self._send_panel(self.pc).status_code, 302)
        fyp_services.record_panel_review_phase3(
            proposal=self.p1,
            panelist=self.pm1,
            decision=PanelDecision.APPROVED_WITH_MODIFICATIONS,
            justification="Clarify outcomes.",
        )
        fyp_services.record_panel_review_phase3(
            proposal=self.p1,
            panelist=self.pm2,
            decision=PanelDecision.APPROVED,
            justification="",
        )
        self.p1.refresh_from_db()
        c = Client()
        c.force_login(self.sup_a)
        self.assertEqual(c.get(reverse("final_year_projects:proposal_revision", args=[self.p1.pk])).status_code, 200)
        c_other = Client()
        c_other.force_login(self.coord_b)
        self.assertEqual(
            c_other.get(reverse("final_year_projects:proposal_revision", args=[self.p1.pk])).status_code, 403
        )
        body = {
            "title": "Revised title",
            "description": "Rev abstract",
            "objectives": "Rev obj",
            "expected_outcomes": "Rev out",
            "nature_of_project": "Nat",
            "software_used": "Sw",
            "idea_source": "Idea",
        }
        r = c.post(reverse("final_year_projects:proposal_revision", args=[self.p1.pk]), body)
        self.assertEqual(r.status_code, 302)
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.status, FYPProposal.STATUS_REVISION_SUBMITTED)
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_SUPERVISOR_REVISION,
                payload__fyp_proposal_id=self.p1.pk,
                status="TODO",
            ).exists()
        )
        self.assertEqual(self._send_panel(self.pc).status_code, 302)
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.status, FYPProposal.STATUS_PANEL_REVIEW_PENDING)
        self.assertEqual(self.p1.panel_review_round, 2)
        actions = [x.action for x in get_audit_logs_for_user(self.sup_a, limit=30)]
        self.assertIn("FYP_PROPOSAL_REVISION_SUBMITTED", actions)

    def test_audit_send_hidden_from_wrong_level_coordinator(self):
        self.assertEqual(self._send_panel(self.pc).status_code, 302)
        actions = [x.action for x in get_audit_logs_for_user(self.coord_a, limit=30)]
        self.assertNotIn("FYP_PROPOSALS_SENT_TO_PANEL", actions)

    def test_partial_panel_keeps_pending(self):
        self.assertEqual(self._send_panel(self.pc).status_code, 302)
        fyp_services.record_panel_review_phase3(
            proposal=self.p1,
            panelist=self.pm1,
            decision=PanelDecision.APPROVED,
            justification="",
        )
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.status, FYPProposal.STATUS_PANEL_REVIEW_PENDING)

    def test_panel_member_sees_submitted_review_audit(self):
        self.assertEqual(self._send_panel(self.pc).status_code, 302)
        fyp_services.record_panel_review_phase3(
            proposal=self.p1,
            panelist=self.pm1,
            decision=PanelDecision.APPROVED,
            justification="",
        )
        actions = [x.action for x in get_audit_logs_for_user(self.pm1, limit=30)]
        self.assertIn("FYP_PANEL_REVIEW_SUBMITTED", actions)

    def test_panel_member_opens_assigned_task(self):
        self.assertEqual(self._send_panel(self.pc).status_code, 302)
        c = Client()
        c.force_login(self.pm1)
        self.assertEqual(c.get(reverse("final_year_projects:panel_review", args=[self.p1.pk])).status_code, 200)


@override_settings(
    FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
    FYP_ENABLE_PANEL_REVIEW=True,
    FYP_ENABLE_ADVANCED_WORKFLOW=False,
)
class FYPLevelSpecificPanelTests(TestCase):
    """Panel membership and routing scoped by FYP level."""

    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.pc = User.objects.create_user("lv_pc", "lv_pc@test.edu", "pass")
        cls.pm_b = User.objects.create_user("lv_pmb", "lv_pmb@test.edu", "pass")
        cls.pm_a = User.objects.create_user("lv_pma", "lv_pma@test.edu", "pass")
        cls.pm_dip = User.objects.create_user("lv_pmd", "lv_pmd@test.edu", "pass")
        cls.pm_multi = User.objects.create_user("lv_pmm", "lv_pmm@test.edu", "pass")
        cls.sup_b = User.objects.create_user("lv_supb", "lv_supb@test.edu", "pass")
        cls.su = User.objects.create_superuser("lv_su", "lv_su@test.edu", "pass")
        cls.sup_dip = User.objects.create_user("lv_supd", "lv_supd@test.edu", "pass")
        for u in (cls.pc, cls.pm_b, cls.pm_a, cls.pm_dip, cls.pm_multi, cls.sup_b, cls.sup_dip):
            _staff(
                u,
                unit="FYP Level Panel Unit",
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=cls.role_lec,
            )
        cls.pc.staff_profile.role = cls.role_pc
        cls.pc.staff_profile.save()
        cls.tpl = FYPTemplate.objects.create(
            unit="FYP Level Panel Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2070-71",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=20),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.BTECH_B, user=cls.pc
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.DIPLOMA, user=cls.pc
        )
        _add_fyp_panel(cls.tpl, cls.pm_b, ProjectCoordinatorLevel.BTECH_B)
        _add_fyp_panel(cls.tpl, cls.pm_a, ProjectCoordinatorLevel.BTECH_A)
        _add_fyp_panel(cls.tpl, cls.pm_dip, ProjectCoordinatorLevel.DIPLOMA)
        _add_fyp_panel(cls.tpl, cls.pm_multi, ProjectCoordinatorLevel.BTECH_B)
        _add_fyp_panel(cls.tpl, cls.pm_multi, ProjectCoordinatorLevel.DIPLOMA)
        fyp_services.assign_supervisor(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup_b,
            assigned_by=cls.pc,
        )
        fyp_services.assign_supervisor(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.DIPLOMA,
            supervisor=cls.sup_dip,
            assigned_by=cls.pc,
        )
        cls.assign_b = FYPSupervisorAssignment.objects.get(template=cls.tpl, supervisor=cls.sup_b)
        cls.assign_dip = FYPSupervisorAssignment.objects.get(template=cls.tpl, supervisor=cls.sup_dip)
        _set_assignment_required_count(cls.assign_b, 2, cls.pc)
        fyp_services.submit_supervisor_proposals_joint(
            assignment=cls.assign_b,
            user=cls.sup_b,
            slots=_p3_slot_payloads(2),
            submit_final=True,
            bypass_deadline=False,
        )
        _set_assignment_required_count(cls.assign_dip, 2, cls.pc)
        fyp_services.submit_supervisor_proposals_joint(
            assignment=cls.assign_dip,
            user=cls.sup_dip,
            slots=_p3_slot_payloads(2),
            submit_final=True,
            bypass_deadline=False,
        )
        cls.prop_b = FYPProposal.objects.filter(assignment=cls.assign_b, slot=1).first()
        cls.prop_dip = FYPProposal.objects.filter(assignment=cls.assign_dip, slot=1).first()

    def test_same_user_multiple_levels_allowed(self):
        self.assertEqual(
            FYPTemplatePanelMember.objects.filter(template=self.tpl, user=self.pm_multi).count(),
            2,
        )

    def test_duplicate_template_level_user_blocked(self):
        with self.assertRaises(IntegrityError):
            _add_fyp_panel(self.tpl, self.pm_b, ProjectCoordinatorLevel.BTECH_B)

    def test_edit_updates_one_level_without_clearing_other(self):
        c = Client()
        c.force_login(self.su)
        r = c.get(reverse("final_year_projects:edit", args=[self.tpl.pk]))
        self.assertEqual(r.status_code, 200)
        data = {
            "unit": self.tpl.unit,
            "branch": self.tpl.branch,
            "specialization": self.tpl.specialization,
            "academic_year": self.tpl.academic_year,
            "semester": self.tpl.semester,
            "proposal_deadline": self.tpl.proposal_deadline.isoformat(),
            "hou_review_deadline": "",
            f"coord_{ProjectCoordinatorLevel.BTECH_B}": str(self.pc.pk),
            f"coord_{ProjectCoordinatorLevel.BTECH_A}": "",
            f"coord_{ProjectCoordinatorLevel.ADVANCED_DIPLOMA}": "",
            f"coord_{ProjectCoordinatorLevel.DIPLOMA}": str(self.pc.pk),
            f"panel_users_{ProjectCoordinatorLevel.BTECH_B}": [str(self.pm_b.pk)],
            f"panel_users_{ProjectCoordinatorLevel.BTECH_A}": [str(self.pm_a.pk)],
            f"panel_users_{ProjectCoordinatorLevel.ADVANCED_DIPLOMA}": [],
            f"panel_users_{ProjectCoordinatorLevel.DIPLOMA}": [
                str(self.pm_dip.pk),
                str(self.pm_multi.pk),
            ],
        }
        self.assertEqual(c.post(reverse("final_year_projects:edit", args=[self.tpl.pk]), data).status_code, 302)
        self.assertFalse(
            FYPTemplatePanelMember.objects.filter(
                template=self.tpl, level=ProjectCoordinatorLevel.BTECH_B, user=self.pm_multi
            ).exists()
        )
        self.assertTrue(
            FYPTemplatePanelMember.objects.filter(
                template=self.tpl, level=ProjectCoordinatorLevel.DIPLOMA, user=self.pm_multi
            ).exists()
        )

    def test_detail_shows_panel_by_level_and_empty_state(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:detail", args=[self.tpl.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Panel members by level")
        self.assertContains(r, "No panel members assigned for this level")

    def test_send_btech_b_creates_tasks_only_for_btech_b_panel(self):
        c = Client()
        c.force_login(self.pc)
        self.assertEqual(
            c.post(reverse("final_year_projects:send_proposal_to_panel", args=[self.prop_b.pk])).status_code,
            302,
        )
        assigned = set(
            Task.objects.filter(
                task_type=TASK_PANEL,
                payload__fyp_proposal_id=self.prop_b.pk,
                status="TODO",
            ).values_list("assigned_to_id", flat=True)
        )
        self.assertEqual(assigned, {self.pm_b.pk, self.pm_multi.pk})
        self.assertNotIn(self.pm_a.pk, assigned)
        self.assertNotIn(self.pm_dip.pk, assigned)

    def test_send_blocked_when_level_has_no_panel(self):
        tpl = FYPTemplate.objects.create(
            unit="FYP Level Panel Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2071-72",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=20),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        fyp_services.assign_supervisor(
            template=tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.sup_b,
            assigned_by=self.pc,
        )
        a = FYPSupervisorAssignment.objects.get(template=tpl, supervisor=self.sup_b)
        fyp_services.submit_supervisor_proposals_joint(
            assignment=a,
            user=self.sup_b,
            slots=_p3_slot_payloads(1),
            submit_final=True,
            bypass_deadline=False,
        )
        prop = FYPProposal.objects.filter(assignment=a, slot=1).first()
        c = Client()
        c.force_login(self.pc)
        r = c.post(reverse("final_year_projects:send_proposal_to_panel", args=[prop.pk]))
        self.assertEqual(r.status_code, 302)
        prop.refresh_from_db()
        self.assertEqual(prop.status, FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR)
        self.assertFalse(
            Task.objects.filter(task_type=TASK_PANEL, payload__fyp_proposal_id=prop.pk).exists()
        )

    def test_btech_b_panel_can_review_btech_b_not_diploma(self):
        c = Client()
        c.force_login(self.pc)
        c.post(reverse("final_year_projects:send_proposal_to_panel", args=[self.prop_b.pk]))
        c.post(reverse("final_year_projects:send_proposal_to_panel", args=[self.prop_dip.pk]))
        cb = Client()
        cb.force_login(self.pm_b)
        self.assertEqual(cb.get(reverse("final_year_projects:panel_review", args=[self.prop_b.pk])).status_code, 200)
        self.assertEqual(cb.get(reverse("final_year_projects:panel_review", args=[self.prop_dip.pk])).status_code, 403)

    def test_multi_level_panelist_can_review_assigned_levels_only(self):
        c = Client()
        c.force_login(self.pc)
        self.assertEqual(
            c.post(reverse("final_year_projects:send_proposal_to_panel", args=[self.prop_b.pk])).status_code,
            302,
        )
        self.assertEqual(
            c.post(reverse("final_year_projects:send_proposal_to_panel", args=[self.prop_dip.pk])).status_code,
            302,
        )
        self.prop_b.refresh_from_db()
        self.prop_dip.refresh_from_db()
        self.assertEqual(self.prop_b.status, FYPProposal.STATUS_PANEL_REVIEW_PENDING)
        cm = Client()
        cm.force_login(self.pm_multi)
        self.assertEqual(cm.get(reverse("final_year_projects:panel_review", args=[self.prop_b.pk])).status_code, 200)
        self.assertEqual(cm.get(reverse("final_year_projects:panel_review", args=[self.prop_dip.pk])).status_code, 200)
        self.assertTrue(fyp_perm.user_may_review_proposal_as_panel_phase3(self.pm_multi, self.prop_b))
        self.assertTrue(fyp_perm.user_may_review_proposal_as_panel_phase3(self.pm_multi, self.prop_dip))

    def test_panel_audit_visible_for_assigned_level_only(self):
        c = Client()
        c.force_login(self.pc)
        c.post(reverse("final_year_projects:send_proposal_to_panel", args=[self.prop_b.pk]))
        actions_b = [x.action for x in get_audit_logs_for_user(self.pm_b, limit=30)]
        actions_dip = [x.action for x in get_audit_logs_for_user(self.pm_dip, limit=30)]
        self.assertIn("FYP_PROPOSALS_SENT_TO_PANEL", actions_b)
        self.assertNotIn("FYP_PROPOSALS_SENT_TO_PANEL", actions_dip)


@override_settings(
    FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
    FYP_ENABLE_PANEL_REVIEW=True,
    FYP_ENABLE_ADVANCED_WORKFLOW=False,
)
class FYPProposalWorkspaceTests(TestCase):
    """Proposal workspace section on template detail."""

    def setUp(self):
        self.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        self.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        self.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        self.pc = User.objects.create_user("ws_pc", "ws_pc@test.edu", "pass")
        self.coord_b = User.objects.create_user("ws_cb", "ws_cb@test.edu", "pass")
        self.coord_a = User.objects.create_user("ws_ca", "ws_ca@test.edu", "pass")
        self.sup_a = User.objects.create_user("ws_supa", "ws_supa@test.edu", "pass")
        self.upc = User.objects.create_user("ws_upc", "ws_upc@test.edu", "pass")
        self.pm1 = User.objects.create_user("ws_pm1", "ws_pm1@test.edu", "pass")
        self.pm2 = User.objects.create_user("ws_pm2", "ws_pm2@test.edu", "pass")
        self.other = User.objects.create_user("ws_other", "ws_other@test.edu", "pass")
        for u in (
            self.pc,
            self.coord_b,
            self.coord_a,
            self.sup_a,
            self.upc,
            self.pm1,
            self.pm2,
            self.other,
        ):
            _staff(
                u,
                unit="FYP WS Unit",
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=self.role_lec,
            )
        self.pc.staff_profile.role = self.role_pc
        self.pc.staff_profile.save()
        self.upc.staff_profile.role = self.role_upc
        self.upc.staff_profile.save()
        self.tpl = FYPTemplate.objects.create(
            unit="FYP WS Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2060-61",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=20),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=self.tpl, level=ProjectCoordinatorLevel.BTECH_B, user=self.coord_b
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=self.tpl, level=ProjectCoordinatorLevel.BTECH_A, user=self.coord_a
        )
        _add_fyp_panel(self.tpl, self.pm1, ProjectCoordinatorLevel.BTECH_B)
        _add_fyp_panel(self.tpl, self.pm2, ProjectCoordinatorLevel.BTECH_B)
        fyp_services.assign_supervisor(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.sup_a,
            assigned_by=self.pc,
        )
        self.assignment = FYPSupervisorAssignment.objects.get(template=self.tpl, supervisor=self.sup_a)
        _set_assignment_required_count(self.assignment, 2, self.pc)
        fyp_services.submit_supervisor_proposals_joint(
            assignment=self.assignment,
            user=self.sup_a,
            slots=_p3_slot_payloads(2),
            submit_final=True,
            bypass_deadline=False,
        )
        props = list(FYPProposal.objects.filter(assignment=self.assignment).order_by("slot"))
        self.p1, self.p2 = props[0], props[1]

    def _detail(self, user):
        c = Client()
        c.force_login(user)
        return c.get(reverse("final_year_projects:detail", args=[self.tpl.pk]))

    def test_pc_sees_proposal_workspace(self):
        r = self._detail(self.pc)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Proposal workspace")
        self.assertContains(r, "Supervisor proposal progress")
        self.assertContains(r, "Submitted proposals")

    def test_upc_sees_proposal_workspace_same_branch(self):
        r = self._detail(self.upc)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Proposal workspace")

    def test_level_coord_sees_own_level_workspace_actions(self):
        r = self._detail(self.coord_b)
        self.assertContains(r, "B.Tech.B")
        self.assertContains(r, "Send to panel")
        self.assertContains(r, self.p1.title[:20])
        r_a = self._detail(self.coord_a)
        self.assertNotContains(r_a, self.p1.title[:20])

    def test_supervisor_sees_progress_no_send_to_panel(self):
        r = self._detail(self.sup_a)
        self.assertContains(r, "Proposal workspace")
        self.assertContains(r, "Submitted")
        self.assertNotContains(r, "Send to panel")

    def test_panel_member_no_send_to_panel(self):
        r = self._detail(self.pm1)
        self.assertNotContains(r, "Send to panel")

    def test_empty_state_no_supervisors(self):
        tpl = FYPTemplate.objects.create(
            unit="FYP WS Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2061-62",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=20),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:detail", args=[tpl.pk]))
        self.assertContains(r, "No supervisors assigned yet")
        self.assertContains(r, "Manage supervisors")

    def test_empty_state_waiting_for_submissions(self):
        tpl = FYPTemplate.objects.create(
            unit="FYP WS Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2063-64",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=20),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        fyp_services.assign_supervisor(
            template=tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.sup_a,
            assigned_by=self.pc,
        )
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:detail", args=[tpl.pk]))
        self.assertContains(r, "Waiting for supervisor proposal submissions")

    def test_supervisor_flag_off_workspace_disabled_card(self):
        c = Client()
        c.force_login(self.pc)
        with override_settings(FYP_ENABLE_SUPERVISOR_PROPOSALS=False, FYP_ENABLE_PANEL_REVIEW=True):
            r = c.get(reverse("final_year_projects:detail", args=[self.tpl.pk]))
        self.assertContains(r, "Proposal workspace")
        self.assertContains(r, "Next step: Assign supervisors")
        self.assertContains(r, "Supervisor assignment is currently disabled by server configuration.")

    def test_panel_flag_off_hides_send_and_shows_next_step(self):
        c = Client()
        c.force_login(self.pc)
        with override_settings(FYP_ENABLE_PANEL_REVIEW=False, FYP_ENABLE_SUPERVISOR_PROPOSALS=True):
            r = c.get(reverse("final_year_projects:detail", args=[self.tpl.pk]))
        self.assertNotContains(r, "Send to panel")
        self.assertContains(r, "Next step: Panel review")
        self.assertContains(r, "Panel review is currently disabled by server configuration.")

    def test_progress_counts_and_partial_submission(self):
        self.p2.status = FYPProposal.STATUS_DRAFT
        self.p2.save()
        r = self._detail(self.pc)
        self.assertContains(r, "Required")
        self.assertContains(r, "Partially submitted")
        self.assertContains(r, self.p1.title[:20])
        self.assertEqual(r.content.count(self.p2.title.encode()[:20]), 0)

    def test_pc_can_send_to_panel_from_workspace(self):
        r = self._detail(self.pc)
        self.assertContains(r, "Send to panel")
        c = Client()
        c.force_login(self.pc)
        self.assertEqual(
            c.post(reverse("final_year_projects:send_proposal_to_panel", args=[self.p1.pk])).status_code, 302
        )
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.status, FYPProposal.STATUS_PANEL_REVIEW_PENDING)

    def test_coord_can_send_own_level_only(self):
        r = self._detail(self.coord_b)
        self.assertContains(r, "Send to panel")
        c = Client()
        c.force_login(self.coord_a)
        self.assertEqual(
            c.post(reverse("final_year_projects:send_proposal_to_panel", args=[self.p1.pk])).status_code, 403
        )

    def test_no_panel_members_shows_message_not_send(self):
        tpl = FYPTemplate.objects.create(
            unit="FYP WS Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2062-63",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=20),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=tpl, level=ProjectCoordinatorLevel.BTECH_B, user=self.coord_b
        )
        fyp_services.assign_supervisor(
            template=tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.sup_a,
            assigned_by=self.pc,
        )
        a = FYPSupervisorAssignment.objects.get(template=tpl, supervisor=self.sup_a)
        fyp_services.submit_supervisor_proposals_joint(
            assignment=a,
            user=self.sup_a,
            slots=_p3_slot_payloads(1),
            submit_final=True,
            bypass_deadline=False,
        )
        prop = FYPProposal.objects.get(assignment=a, slot=1)
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:detail", args=[tpl.pk]))
        self.assertContains(r, "Panel not assigned for this level")
        self.assertNotContains(r, "Send to panel")
        self.assertEqual(c.post(reverse("final_year_projects:send_proposal_to_panel", args=[prop.pk])).status_code, 302)
        prop.refresh_from_db()
        self.assertEqual(prop.status, FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR)

    def test_panel_pending_summary_and_approved_outcome(self):
        fyp_services.send_proposal_to_panel_phase3(proposal=self.p1, actor=self.pc)
        r = self._detail(self.pc)
        self.assertContains(r, "Panel review pending — 0 / 2 completed")
        fyp_services.record_panel_review_phase3(
            proposal=self.p1,
            panelist=self.pm1,
            decision=PanelDecision.APPROVED,
            justification="",
        )
        fyp_services.record_panel_review_phase3(
            proposal=self.p1,
            panelist=self.pm2,
            decision=PanelDecision.APPROVED,
            justification="",
        )
        r2 = self._detail(self.pc)
        self.assertContains(r2, "Approved")

    def test_revision_required_shows_supervisor_revise_link(self):
        fyp_services.send_proposal_to_panel_phase3(proposal=self.p1, actor=self.pc)
        fyp_services.record_panel_review_phase3(
            proposal=self.p1,
            panelist=self.pm1,
            decision=PanelDecision.APPROVED_WITH_MODIFICATIONS,
            justification="Shorten title.",
        )
        fyp_services.record_panel_review_phase3(
            proposal=self.p1,
            panelist=self.pm2,
            decision=PanelDecision.APPROVED,
            justification="",
        )
        r_pc = self._detail(self.pc)
        self.assertContains(r_pc, "supervisor revision is required")
        self.assertNotContains(r_pc, reverse("final_year_projects:proposal_revision", args=[self.p1.pk]))
        r_sup = self._detail(self.sup_a)
        self.assertContains(r_sup, "Revise proposal")
        self.assertContains(r_sup, reverse("final_year_projects:proposal_revision", args=[self.p1.pk]))


@override_settings(FYP_ENABLE_SUPERVISOR_PROPOSALS=True, FYP_ENABLE_ADVANCED_WORKFLOW=False)
class FYPRequiredProposalCountTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.pc = User.objects.create_user("rpc_pc", "rpc_pc@test.edu", "pass")
        cls.coord_b = User.objects.create_user("rpc_cb", "rpc_cb@test.edu", "pass")
        cls.coord_a = User.objects.create_user("rpc_ca", "rpc_ca@test.edu", "pass")
        cls.sup = User.objects.create_user("rpc_sup", "rpc_sup@test.edu", "pass")
        cls.upc = User.objects.create_user("rpc_upc", "rpc_upc@test.edu", "pass")
        cls.upc_sohar = User.objects.create_user("rpc_upc_s", "rpc_upc_s@test.edu", "pass")
        cls.panel = User.objects.create_user("rpc_panel", "rpc_panel@test.edu", "pass")
        cls.hou = User.objects.create_user("rpc_hou", "rpc_hou@test.edu", "pass")
        for u in (cls.pc, cls.coord_b, cls.coord_a, cls.sup, cls.upc, cls.upc_sohar, cls.panel, cls.hou):
            _staff(
                u,
                unit="FYP RPC Unit",
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=cls.role_lec,
            )
        cls.upc_sohar.staff_profile.branch = UtasBranch.SOHAR
        cls.upc_sohar.staff_profile.save()
        cls.pc.staff_profile.role = cls.role_pc
        cls.pc.staff_profile.save()
        cls.upc.staff_profile.role = cls.role_upc
        cls.upc.staff_profile.save()
        cls.hou.staff_profile.role = cls.role_hou
        cls.hou.staff_profile.save()
        cls.tpl = FYPTemplate.objects.create(
            unit="FYP RPC Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2080-81",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=14),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.BTECH_B, user=cls.coord_b
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.BTECH_A, user=cls.coord_a
        )

    def _assign_b(self):
        fyp_services.assign_supervisor(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.sup,
            assigned_by=self.pc,
        )
        return FYPSupervisorAssignment.objects.get(template=self.tpl, supervisor=self.sup)

    def test_new_assignment_defaults_to_one_slot(self):
        a = self._assign_b()
        self.assertEqual(a.required_proposal_count, 1)
        self.assertEqual(FYPProposal.objects.filter(assignment=a).count(), 1)

    def test_pc_can_increase_required_count(self):
        a = self._assign_b()
        c = Client()
        c.force_login(self.pc)
        r = c.post(
            reverse("final_year_projects:update_supervisor_proposal_count", args=[self.tpl.pk]),
            {"assignment_id": a.pk, "required_proposal_count": "3"},
        )
        self.assertEqual(r.status_code, 302)
        a.refresh_from_db()
        self.assertEqual(a.required_proposal_count, 3)
        self.assertEqual(FYPProposal.objects.filter(assignment=a).count(), 3)

    def test_coord_can_update_own_level_only(self):
        a = self._assign_b()
        c = Client()
        c.force_login(self.coord_b)
        self.assertEqual(
            c.post(
                reverse("final_year_projects:update_supervisor_proposal_count", args=[self.tpl.pk]),
                {"assignment_id": a.pk, "required_proposal_count": "2"},
            ).status_code,
            302,
        )
        c2 = Client()
        c2.force_login(self.coord_a)
        self.assertEqual(
            c2.post(
                reverse("final_year_projects:update_supervisor_proposal_count", args=[self.tpl.pk]),
                {"assignment_id": a.pk, "required_proposal_count": "3"},
            ).status_code,
            403,
        )

    def test_upc_same_branch_can_update_other_branch_denied(self):
        a = self._assign_b()
        c = Client()
        c.force_login(self.upc)
        self.assertEqual(
            c.post(
                reverse("final_year_projects:update_supervisor_proposal_count", args=[self.tpl.pk]),
                {"assignment_id": a.pk, "required_proposal_count": "2"},
            ).status_code,
            302,
        )
        c2 = Client()
        c2.force_login(self.upc_sohar)
        self.assertEqual(
            c2.post(
                reverse("final_year_projects:update_supervisor_proposal_count", args=[self.tpl.pk]),
                {"assignment_id": a.pk, "required_proposal_count": "3"},
            ).status_code,
            403,
        )

    def test_supervisor_panel_hou_cannot_update_count(self):
        a = self._assign_b()
        for user in (self.sup, self.panel, self.hou):
            c = Client()
            c.force_login(user)
            self.assertEqual(
                c.post(
                    reverse("final_year_projects:update_supervisor_proposal_count", args=[self.tpl.pk]),
                    {"assignment_id": a.pk, "required_proposal_count": "2"},
                ).status_code,
                403,
            )

    def test_decrease_blocked_when_slot_has_content(self):
        a = self._assign_b()
        _set_assignment_required_count(a, 2, self.pc)
        prop2 = FYPProposal.objects.get(assignment=a, slot=2)
        prop2.title = "Typed title"
        prop2.save()
        c = Client()
        c.force_login(self.pc)
        c.post(
            reverse("final_year_projects:update_supervisor_proposal_count", args=[self.tpl.pk]),
            {"assignment_id": a.pk, "required_proposal_count": "1"},
        )
        a.refresh_from_db()
        self.assertEqual(a.required_proposal_count, 2)

    def test_decrease_removes_empty_draft_slots(self):
        a = self._assign_b()
        _set_assignment_required_count(a, 3, self.pc)
        c = Client()
        c.force_login(self.pc)
        c.post(
            reverse("final_year_projects:update_supervisor_proposal_count", args=[self.tpl.pk]),
            {"assignment_id": a.pk, "required_proposal_count": "1"},
        )
        a.refresh_from_db()
        self.assertEqual(a.required_proposal_count, 1)
        self.assertEqual(FYPProposal.objects.filter(assignment=a).count(), 1)

    def test_form_shows_three_slots_after_increase(self):
        a = self._assign_b()
        _set_assignment_required_count(a, 3, self.pc)
        c = Client()
        c.force_login(self.sup)
        r = c.get(reverse("final_year_projects:supervisor_proposals", args=[a.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Proposal slot 1")
        self.assertContains(r, "Proposal slot 3")
        self.assertNotContains(r, "Proposal slot 4")

    def test_submit_all_required_slots_completes_task(self):
        a = self._assign_b()
        _set_assignment_required_count(a, 2, self.pc)
        c = Client()
        c.force_login(self.sup)
        data = _joint_proposal_post(slots=2)
        data["submit_final"] = "1"
        self.assertEqual(c.post(reverse("final_year_projects:supervisor_proposals", args=[a.pk]), data).status_code, 302)
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_SUPERVISOR,
                assigned_to=self.sup,
                payload__fyp_supervisor_assignment_id=a.pk,
                status="TODO",
            ).exists()
        )

    def test_increase_after_submit_reopens_task_without_duplicate(self):
        a = self._assign_b()
        c = Client()
        c.force_login(self.sup)
        data = _joint_proposal_post(slots=1)
        data["submit_final"] = "1"
        c.post(reverse("final_year_projects:supervisor_proposals", args=[a.pk]), data)
        c2 = Client()
        c2.force_login(self.pc)
        c2.post(
            reverse("final_year_projects:update_supervisor_proposal_count", args=[self.tpl.pk]),
            {"assignment_id": a.pk, "required_proposal_count": "2"},
        )
        self.assertEqual(
            Task.objects.filter(
                task_type=TASK_SUPERVISOR,
                assigned_to=self.sup,
                payload__fyp_supervisor_assignment_id=a.pk,
                status="TODO",
            ).count(),
            1,
        )
        actions = [x.action for x in get_audit_logs_for_user(self.pc, limit=30)]
        self.assertIn("FYP_SUPERVISOR_PROPOSAL_REQUIREMENT_UPDATED", actions)
