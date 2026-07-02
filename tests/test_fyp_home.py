"""FYP home — cycle-first entry and scoped lists."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects.home import build_cycle_home_rows
from apps.final_year_projects.models import (
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.scope import visible_templates_qs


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


class FYPHomeAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )
        cls.pc = User.objects.create_user("home_pc", "home_pc@test.edu", "pass")
        _staff(
            cls.pc,
            unit="Engineering Unit Alpha",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )

    def test_anonymous_redirected_to_login(self):
        r = Client().get(reverse("final_year_projects:home"))
        self.assertEqual(r.status_code, 302)

    def test_staff_with_profile_can_open_home(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Final Year Projects")


class FYPHomeCycleVisibilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(
            key="HOU", defaults={"name": "Head of Unit"}
        )
        cls.role_hod, _ = Role.objects.get_or_create(
            key="HOD", defaults={"name": "Head of Department"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )
        cls.pc = User.objects.create_user("card_pc", "card_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("card_upc", "card_upc@test.edu", "pass")
        cls.hou = User.objects.create_user("card_hou", "card_hou@test.edu", "pass")
        cls.hod = User.objects.create_user("card_hod", "card_hod@test.edu", "pass")
        cls.sup = User.objects.create_user("card_sup", "card_sup@test.edu", "pass")
        cls.coord = User.objects.create_user("card_coord", "card_coord@test.edu", "pass")
        cls.other = User.objects.create_user("card_other", "card_other@test.edu", "pass")
        cls.su = User.objects.create_superuser("card_su", "card_su@test.edu", "pass")
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.hou, cls.role_hou),
            (cls.hod, cls.role_hod),
            (cls.sup, cls.role_lec),
            (cls.coord, cls.role_lec),
            (cls.other, cls.role_lec),
        ):
            _staff(
                u,
                unit="Engineering Unit Alpha",
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=role,
            )
        cls.tpl = FYPTemplate.objects.create(
            unit="Engineering Unit Alpha",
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

    def test_pc_home_shows_cycle_not_workflow_cards(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:home"))
        self.assertContains(r, "Open Cycle")
        self.assertNotContains(r, "FYP Templates")
        self.assertNotContains(r, "Proposals")
        self.assertNotContains(r, "Create New Cycle")

    def test_pc_home_shows_previous_projects_card(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:home"))
        self.assertContains(r, "Previous Completed FYP Projects")
        self.assertContains(r, "Browse completed FYP projects from recent semesters")

    def test_supervisor_home_hides_previous_projects_card(self):
        c = Client()
        c.force_login(self.sup)
        r = c.get(reverse("final_year_projects:home"))
        self.assertNotContains(r, "Previous Completed FYP Projects")

    def test_upc_home_shows_create_new_cycle(self):
        c = Client()
        c.force_login(self.upc)
        r = c.get(reverse("final_year_projects:home"))
        self.assertContains(r, "Create New Cycle")

    def test_supervisor_sees_cycle_with_assignment(self):
        rows = build_cycle_home_rows(self.sup)
        self.assertTrue(any(row["cycle"].pk == self.cycle.pk for row in rows))

    def test_level_coordinator_sees_cycle(self):
        rows = build_cycle_home_rows(self.coord)
        self.assertTrue(any(row["cycle"].pk == self.cycle.pk for row in rows))

    def test_hou_sees_cycle_read_only(self):
        c = Client()
        c.force_login(self.hou)
        r = c.get(reverse("final_year_projects:home"))
        self.assertContains(r, self.cycle.display_name)
        self.assertNotContains(r, "Create New Cycle")

    def test_hod_sees_cycle(self):
        rows = build_cycle_home_rows(self.hod)
        self.assertTrue(any(row["cycle"].pk == self.cycle.pk for row in rows))

    def test_unrelated_staff_gets_no_cycles(self):
        self.assertEqual(build_cycle_home_rows(self.other), [])

    def test_superuser_sees_create_and_cycles(self):
        c = Client()
        c.force_login(self.su)
        r = c.get(reverse("final_year_projects:home"))
        self.assertContains(r, "Create New Cycle")

    def test_hod_monitoring_lists_branch_templates(self):
        c = Client()
        c.force_login(self.hod)
        r = c.get(reverse("final_year_projects:monitoring"))
        self.assertContains(r, self.tpl.specialization)


class FYPScopeBranchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.pc_m = User.objects.create_user("scope_pc_m", "scope_pc_m@test.edu", "pass")
        cls.upc_m = User.objects.create_user("scope_upc_m", "scope_upc_m@test.edu", "pass")
        cls.upc_s = User.objects.create_user("scope_upc_s", "scope_upc_s@test.edu", "pass")
        _staff(
            cls.pc_m,
            unit="Engineering Unit Alpha",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        _staff(
            cls.upc_m,
            unit="Engineering Unit Alpha",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_upc,
        )
        _staff(
            cls.upc_s,
            unit="Engineering Unit Alpha",
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=cls.role_upc,
        )
        cls.t_m = FYPTemplate.objects.create(
            unit="Engineering Unit Alpha",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc_m,
        )
        cls.t_s = FYPTemplate.objects.create(
            unit="Engineering Unit Alpha",
            branch=UtasBranch.SOHAR,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.upc_s,
        )

    def test_pc_does_not_see_other_branch_in_scope_qs(self):
        pks = set(visible_templates_qs(self.pc_m).values_list("pk", flat=True))
        self.assertIn(self.t_m.pk, pks)
        self.assertNotIn(self.t_s.pk, pks)

    def test_upc_same_branch_sees_template_on_proposals_page(self):
        c = Client()
        c.force_login(self.upc_m)
        r = c.get(reverse("final_year_projects:proposals"))
        self.assertContains(r, reverse("final_year_projects:detail", args=[self.t_m.pk]))
        self.assertNotContains(r, reverse("final_year_projects:detail", args=[self.t_s.pk]))

    def test_upc_other_branch_does_not_see_muscat_template(self):
        c = Client()
        c.force_login(self.upc_s)
        r = c.get(reverse("final_year_projects:proposals"))
        self.assertContains(r, reverse("final_year_projects:detail", args=[self.t_s.pk]))
        self.assertNotContains(r, reverse("final_year_projects:detail", args=[self.t_m.pk]))


class FYPDashboardNavigationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.pc = User.objects.create_user("nav_pc", "nav_pc@test.edu", "pass")
        _staff(
            cls.pc,
            unit="Engineering Unit Alpha",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )

    def test_dashboard_tile_links_to_fyp_home(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("dashboard_home"))
        self.assertContains(r, reverse("final_year_projects:home"))
        self.assertNotContains(r, 'href="' + reverse("final_year_projects:list") + '"')

    def test_list_url_still_works(self):
        c = Client()
        c.force_login(self.pc)
        self.assertEqual(c.get(reverse("final_year_projects:list")).status_code, 200)


@override_settings(FYP_ENABLE_PANEL_REVIEW=False)
class FYPPanelUIHiddenWhenFlagOffTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.pc = User.objects.create_user("panel_ui_pc", "panel_ui_pc@test.edu", "pass")
        _staff(
            cls.pc,
            unit="Engineering Unit Alpha",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        cls.tpl = FYPTemplate.objects.create(
            unit="Engineering Unit Alpha",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_DRAFT,
        )
        cls.su = User.objects.create_superuser("panel_ui_su", "panel_ui_su@test.edu", "pass")

    def test_edit_hides_panel_picker(self):
        c = Client()
        c.force_login(self.su)
        r = c.get(reverse("final_year_projects:edit", args=[self.tpl.pk]))
        self.assertNotContains(r, "Panel members by level")

    def test_detail_hides_panel_members_section(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:detail", args=[self.tpl.pk]))
        self.assertNotContains(r, "Panel members by level")


@override_settings(FYP_ENABLE_SUPERVISOR_PROPOSALS=True, FYP_ENABLE_PANEL_REVIEW=True)
class FYPPanelUIVisibleWhenFlagOnTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.pc = User.objects.create_user("panel_on_pc", "panel_on_pc@test.edu", "pass")
        _staff(
            cls.pc,
            unit="Engineering Unit Alpha",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        cls.tpl = FYPTemplate.objects.create(
            unit="Engineering Unit Alpha",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_DRAFT,
        )
        cls.su = User.objects.create_superuser("panel_on_su", "panel_on_su@test.edu", "pass")

    def test_edit_shows_panel_picker(self):
        c = Client()
        c.force_login(self.su)
        r = c.get(reverse("final_year_projects:edit", args=[self.tpl.pk]))
        self.assertContains(r, "Panel members by level")
