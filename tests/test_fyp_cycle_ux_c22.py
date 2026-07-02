"""FYP C2.2 — cycle UX cleanup and legacy page isolation."""

from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import cycle_services
from apps.final_year_projects.cycle_display import (
    build_cycle_display_name,
    get_current_fyp_term,
)
from apps.final_year_projects.models import (
    FYPTemplate,
    FYPSupervisorAssignment,
    FYPUnitCycle,
    ProjectCoordinatorLevel,
)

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


class FYPSemesterMappingC22Tests(TestCase):
    def test_official_semester_display_names(self):
        self.assertEqual(build_cycle_display_name(semester="S1", academic_year="2025-26"), "FYP Fall 2025")
        self.assertEqual(build_cycle_display_name(semester="S2", academic_year="2025-26"), "FYP Spring 2026")
        self.assertEqual(build_cycle_display_name(semester="S1", academic_year="2026-27"), "FYP Fall 2026")
        self.assertEqual(build_cycle_display_name(semester="S2", academic_year="2026-27"), "FYP Spring 2027")

    def test_current_term_fall_from_db(self):
        with patch(
            "apps.final_year_projects.term_resolution.timezone.localdate",
            return_value=date(2025, 10, 1),
        ):
            semester, academic_year = get_current_fyp_term()
        self.assertEqual(semester, "S1")
        self.assertEqual(academic_year, "2025-26")

    def test_current_term_spring_from_db(self):
        with patch(
            "apps.final_year_projects.term_resolution.timezone.localdate",
            return_value=date(2026, 3, 1),
        ):
            semester, academic_year = get_current_fyp_term()
        self.assertEqual(semester, "S2")
        self.assertEqual(academic_year, "2025-26")


class FYPAutoCreateCycleC22Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.upc = User.objects.create_user("c22_upc", "c22_upc@test.edu", "pass")
        cls.su = User.objects.create_superuser("c22_su", "c22_su@test.edu", "pass")
        _staff(
            cls.upc,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_upc,
        )

    def test_upc_sees_create_choose_page(self):
        c = Client()
        c.force_login(self.upc)
        r = c.get(reverse("final_year_projects:cycle_create"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Current semester")
        self.assertContains(r, "Next semester")

    def test_duplicate_current_cycle_shows_open_existing(self):
        cycle_services.create_unit_cycle(
            user=self.upc,
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2033-34",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=60),
        )
        c = Client()
        c.force_login(self.upc)
        r = c.get(reverse("final_year_projects:cycle_create"))
        self.assertEqual(r.status_code, 200)

    def test_superuser_sees_manual_create_form(self):
        c = Client()
        c.force_login(self.su)
        r = c.get(reverse("final_year_projects:cycle_create") + "?manual=1")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "manual")
        self.assertContains(r, "Academic year")


class FYPCycleUICleanupC22Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.pc = User.objects.create_user("c22_pc", "c22_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c22_upc2", "c22_upc2@test.edu", "pass")
        cls.sup = User.objects.create_user("c22_sup", "c22_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("c22_hou", "c22_hou@test.edu", "pass")
        cls.su = User.objects.create_superuser("c22_su2", "c22_su2@test.edu", "pass")
        unit = EECE_UNIT
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.sup, cls.role_lec),
            (cls.hou, cls.role_hou),
        ):
            _staff(u, unit=unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=role)
        cls.cycle = cycle_services.create_unit_cycle(
            user=cls.upc,
            unit=unit,
            branch=UtasBranch.MUSCAT,
            academic_year="2033-34",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=60),
        )
        cls.tpl = cls.cycle.specialization_records.get(specialization="Computer Engineering")
        cls.tpl.status = FYPTemplate.STATUS_OPEN
        cls.tpl.save(update_fields=["status"])
        cls.cycle.status = FYPUnitCycle.STATUS_OPEN
        cls.cycle.save(update_fields=["status"])
        FYPSupervisorAssignment.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
            required_proposal_count=2,
        )

    def test_upc_home_hides_draft_and_archive(self):
        c = Client()
        c.force_login(self.upc)
        r = c.get(reverse("final_year_projects:home"))
        self.assertNotContains(r, "Draft")
        self.assertNotContains(r, "Archive")

    def test_upc_cycle_detail_hides_archive_and_legacy_setup(self):
        c = Client()
        c.force_login(self.upc)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertNotContains(r, "Delete cycle")
        self.assertNotContains(r, "Archive cycle")
        self.assertNotContains(r, "Cycle setup")
        self.assertNotContains(r, "Legacy template")

    def test_superuser_sees_admin_tools_on_cycle_detail(self):
        c = Client()
        c.force_login(self.su)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertContains(r, "Admin tools")
        self.assertContains(r, "Legacy template list")

    def test_pc_no_legacy_setup_on_dashboard(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(
            reverse(
                "final_year_projects:specialization_dashboard",
                args=[self.cycle.pk, self.tpl.pk],
            )
        )
        self.assertNotContains(r, "Cycle setup")
        self.assertNotContains(r, "Legacy template")

    def test_specialization_card_shows_progress_and_counts(self):
        c = Client()
        c.force_login(self.upc)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertContains(r, "% progress")
        self.assertContains(r, "proposal request")
        self.assertContains(r, "submitted")
        self.assertContains(r, "approved")
