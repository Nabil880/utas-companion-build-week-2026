"""FYP C1 — unit cycle foundation and cycle-first home."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.db import IntegrityError
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import cycle_services
from apps.final_year_projects.cycle_display import build_cycle_display_name
from apps.final_year_projects.home import build_cycle_home_rows
from apps.final_year_projects.models import (
    FYPProposal,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    FYPUnitCycle,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.scope import visible_unit_cycles_qs
from apps.workflows.models import AuditLog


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


EECE_UNIT = "Electrical, Electronics & Computer Engineering"


class FYPUnitCycleModelTests(TestCase):
    def test_unique_scope_enforced(self):
        role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        upc = User.objects.create_user("cyc_upc1", "cyc_upc1@test.edu", "pass")
        _staff(
            upc,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=role_upc,
        )
        FYPUnitCycle.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2026-27",
            semester="S2",
            display_name="FYP Spring 2027",
            created_by=upc,
        )
        with self.assertRaises(IntegrityError):
            FYPUnitCycle.objects.create(
                unit=EECE_UNIT,
                branch=UtasBranch.MUSCAT,
                academic_year="2026-27",
                semester="S2",
                display_name="Duplicate",
                created_by=upc,
            )

    def test_display_name_helper(self):
        self.assertEqual(build_cycle_display_name(semester="S1", academic_year="2025-26"), "FYP Fall 2025")
        self.assertEqual(build_cycle_display_name(semester="S2", academic_year="2025-26"), "FYP Spring 2026")
        self.assertEqual(build_cycle_display_name(semester="S1", academic_year="2026-27"), "FYP Fall 2026")
        self.assertEqual(build_cycle_display_name(semester="S2", academic_year="2026-27"), "FYP Spring 2027")


class FYPUnitCycleBackfillTests(TestCase):
    def test_existing_template_linked_after_migrate(self):
        role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        pc = User.objects.create_user("bf_pc", "bf_pc@test.edu", "pass")
        _staff(
            pc,
            unit="Engineering Unit Alpha",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=role_pc,
        )
        tpl = FYPTemplate.objects.create(
            unit="Engineering Unit Alpha",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=pc,
        )
        tpl.refresh_from_db()
        self.assertIsNotNone(tpl.unit_cycle_id)
        cycle = tpl.unit_cycle
        self.assertEqual(cycle.unit, tpl.unit)
        self.assertEqual(cycle.branch, tpl.branch)


class FYPUnitCycleCreateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.upc = User.objects.create_user("create_upc", "create_upc@test.edu", "pass")
        _staff(
            cls.upc,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_upc,
        )

    def test_upc_creates_cycle_with_specialization_children(self):
        cycle = cycle_services.create_unit_cycle(
            user=self.upc,
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2027-28",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=40),
        )
        self.assertEqual(cycle.specialization_records.count(), 3)
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_UNIT_CYCLE_CREATED",
                entity_type="FYPUnitCycle",
                entity_id=str(cycle.pk),
            ).exists()
        )

    def test_duplicate_cycle_blocked(self):
        cycle_services.create_unit_cycle(
            user=self.upc,
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2028-29",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=40),
        )
        with self.assertRaises(ValueError):
            cycle_services.create_unit_cycle(
                user=self.upc,
                unit=EECE_UNIT,
                branch=UtasBranch.MUSCAT,
                academic_year="2028-29",
                semester="S2",
                proposal_deadline=date.today() + timedelta(days=40),
            )


class FYPUnitCycleDeleteArchiveTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.upc = User.objects.create_user("del_upc", "del_upc@test.edu", "pass")
        cls.su = User.objects.create_superuser("del_su", "del_su@test.edu", "pass")
        _staff(
            cls.upc,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_upc,
        )

    def test_empty_draft_deleted(self):
        cycle = cycle_services.create_unit_cycle(
            user=self.upc,
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2029-30",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=40),
        )
        pk = cycle.pk
        cycle_services.delete_empty_unit_cycle(cycle=cycle, user=self.su)
        self.assertFalse(FYPUnitCycle.objects.filter(pk=pk).exists())
        self.assertTrue(
            AuditLog.objects.filter(action="FYP_UNIT_CYCLE_DELETED", entity_id=str(pk)).exists()
        )

    def test_non_empty_open_status_alone_still_deletable(self):
        cycle = cycle_services.create_unit_cycle(
            user=self.upc,
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2030-31",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=40),
        )
        child = cycle.specialization_records.first()
        child.status = FYPTemplate.STATUS_OPEN
        child.save(update_fields=["status"])
        cycle.status = FYPUnitCycle.STATUS_OPEN
        cycle.save(update_fields=["status"])
        self.assertTrue(cycle_services.cycle_is_empty(cycle))

    def test_non_empty_with_supervisor_assignment_cannot_delete(self):
        role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        pc = User.objects.create_user("del_pc", "del_pc@test.edu", "pass")
        sup = User.objects.create_user("del_sup", "del_sup@test.edu", "pass")
        _staff(
            pc,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=role_pc,
        )
        role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        _staff(
            sup,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=role_lec,
        )
        cycle = cycle_services.create_unit_cycle(
            user=self.upc,
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2030-32",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=40),
        )
        child = cycle.specialization_records.first()
        FYPSupervisorAssignment.objects.create(
            template=child,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=sup,
            assigned_by=pc,
        )
        with self.assertRaises(ValueError):
            cycle_services.delete_empty_unit_cycle(cycle=cycle, user=self.upc)

    def test_archive_preserves_children(self):
        cycle = cycle_services.create_unit_cycle(
            user=self.upc,
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2031-32",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=40),
        )
        child = cycle.specialization_records.first()
        child.status = FYPTemplate.STATUS_OPEN
        child.save(update_fields=["status"])
        cycle_services.archive_unit_cycle(cycle=cycle, user=self.upc, remarks="Done")
        cycle.refresh_from_db()
        child.refresh_from_db()
        self.assertEqual(cycle.status, FYPUnitCycle.STATUS_ARCHIVED)
        self.assertEqual(child.status, FYPTemplate.STATUS_LOCKED)
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_UNIT_CYCLE_ARCHIVED",
                entity_id=str(cycle.pk),
            ).exists()
        )


class FYPCycleHomeVisibilityTests(TestCase):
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
        cls.pc = User.objects.create_user("home_c_pc", "home_c_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("home_c_upc", "home_c_upc@test.edu", "pass")
        cls.upc_s = User.objects.create_user("home_c_upc_s", "home_c_upc_s@test.edu", "pass")
        cls.sup = User.objects.create_user("home_c_sup", "home_c_sup@test.edu", "pass")
        cls.coord = User.objects.create_user("home_c_coord", "home_c_coord@test.edu", "pass")
        cls.hou = User.objects.create_user("home_c_hou", "home_c_hou@test.edu", "pass")
        cls.hod = User.objects.create_user("home_c_hod", "home_c_hod@test.edu", "pass")
        cls.other = User.objects.create_user("home_c_other", "home_c_other@test.edu", "pass")
        cls.su = User.objects.create_superuser("home_c_su", "home_c_su@test.edu", "pass")
        unit = "Engineering Unit Alpha"
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.upc_s, cls.role_upc),
            (cls.sup, cls.role_lec),
            (cls.coord, cls.role_lec),
            (cls.hou, cls.role_hou),
            (cls.hod, cls.role_hod),
            (cls.other, cls.role_lec),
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
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.BTECH_B, user=cls.coord
        )
        FYPSupervisorAssignment.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
        )
        cls.tpl_s = FYPTemplate.objects.create(
            unit=unit,
            branch=UtasBranch.SOHAR,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.upc_s,
        )

    def test_upc_home_shows_create_new_cycle(self):
        c = Client()
        c.force_login(self.upc)
        r = c.get(reverse("final_year_projects:home"))
        self.assertContains(r, "Create New Cycle")
        self.assertNotContains(r, "FYP Templates")
        self.assertContains(r, self.cycle.display_name)

    def test_pc_home_no_create_button(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:home"))
        self.assertNotContains(r, "Create New Cycle")
        self.assertContains(r, self.cycle.display_name)

    def test_supervisor_sees_assigned_cycle(self):
        ids = list(visible_unit_cycles_qs(self.sup).values_list("pk", flat=True))
        self.assertIn(self.cycle.pk, ids)

    def test_level_coordinator_sees_assigned_cycle(self):
        ids = list(visible_unit_cycles_qs(self.coord).values_list("pk", flat=True))
        self.assertIn(self.cycle.pk, ids)

    def test_hou_sees_unit_cycle(self):
        ids = list(visible_unit_cycles_qs(self.hou).values_list("pk", flat=True))
        self.assertIn(self.cycle.pk, ids)

    def test_hod_sees_branch_cycle(self):
        ids = list(visible_unit_cycles_qs(self.hod).values_list("pk", flat=True))
        self.assertIn(self.cycle.pk, ids)

    def test_cross_branch_upc_hidden(self):
        ids = list(visible_unit_cycles_qs(self.upc_s).values_list("pk", flat=True))
        self.assertNotIn(self.cycle.pk, ids)

    def test_unrelated_staff_no_cycles(self):
        self.assertEqual(build_cycle_home_rows(self.other), [])

    def test_superuser_sees_cycles_and_create(self):
        c = Client()
        c.force_login(self.su)
        r = c.get(reverse("final_year_projects:home"))
        self.assertContains(r, "Create New Cycle")


class FYPLegacyCycleSuperuserDeleteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.pc = User.objects.create_user("leg_pc", "leg_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("leg_upc", "leg_upc@test.edu", "pass")
        cls.sup = User.objects.create_user("leg_sup", "leg_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("leg_hou", "leg_hou@test.edu", "pass")
        cls.su = User.objects.create_superuser("leg_su", "leg_su@test.edu", "pass")
        cls.unit = "Engineering Unit Alpha"
        _staff(cls.pc, unit=cls.unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=cls.role_pc)
        _staff(cls.upc, unit=cls.unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=cls.role_upc)
        _staff(cls.sup, unit=cls.unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=cls.role_lec)
        role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        _staff(cls.hou, unit=cls.unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=role_hou)

    def _legacy_open_cycle(self, *, academic_year: str):
        tpl = FYPTemplate.objects.create(
            unit=self.unit,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year=academic_year,
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        tpl.refresh_from_db()
        cycle = tpl.unit_cycle
        cycle.status = FYPUnitCycle.STATUS_OPEN
        cycle.save(update_fields=["status"])
        return cycle, tpl

    def test_legacy_one_spec_cycle_is_empty(self):
        cycle, _tpl = self._legacy_open_cycle(academic_year="2018-19")
        self.assertEqual(cycle.specialization_records.count(), 1)
        self.assertTrue(cycle_services.cycle_is_empty(cycle))

    def test_superuser_sees_delete_on_home(self):
        cycle, _tpl = self._legacy_open_cycle(academic_year="2019-20")
        c = Client()
        c.force_login(self.su)
        r = c.get(reverse("final_year_projects:home"))
        self.assertContains(r, "Delete")
        self.assertContains(r, reverse("final_year_projects:cycle_delete", args=[cycle.pk]))

    def test_superuser_deletes_via_confirmation_post(self):
        cycle, tpl = self._legacy_open_cycle(academic_year="2020-21")
        cycle_pk = cycle.pk
        tpl_pk = tpl.pk
        c = Client()
        c.force_login(self.su)
        r = c.get(reverse("final_year_projects:cycle_delete", args=[cycle_pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "permanently delete")
        self.assertContains(r, "specialization record")
        self.assertContains(r, "<strong>1</strong>")
        r2 = c.post(reverse("final_year_projects:cycle_delete", args=[cycle_pk]))
        self.assertEqual(r2.status_code, 302)
        self.assertFalse(FYPUnitCycle.objects.filter(pk=cycle_pk).exists())
        self.assertFalse(FYPTemplate.objects.filter(pk=tpl_pk).exists())
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_UNIT_CYCLE_DELETED",
                entity_id=str(cycle_pk),
            ).exists()
        )

    def test_upc_cannot_delete_open_legacy_cycle(self):
        cycle, _tpl = self._legacy_open_cycle(academic_year="2021-22")
        c = Client()
        c.force_login(self.upc)
        r = c.get(reverse("final_year_projects:cycle_delete", args=[cycle.pk]))
        self.assertEqual(r.status_code, 403)
        r2 = c.post(reverse("final_year_projects:cycle_delete", args=[cycle.pk]))
        self.assertEqual(r2.status_code, 403)
        self.assertTrue(FYPUnitCycle.objects.filter(pk=cycle.pk).exists())

    def test_pc_supervisor_hou_do_not_see_delete(self):
        cycle, _tpl = self._legacy_open_cycle(academic_year="2022-23")
        for user in (self.pc, self.sup, self.hou):
            c = Client()
            c.force_login(user)
            r = c.get(reverse("final_year_projects:home"))
            self.assertNotContains(r, reverse("final_year_projects:cycle_delete", args=[cycle.pk]))

    def test_direct_delete_blocked_when_cycle_has_proposal(self):
        cycle, tpl = self._legacy_open_cycle(academic_year="2023-24")
        assignment = FYPSupervisorAssignment.objects.create(
            template=tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.sup,
            assigned_by=self.pc,
        )
        FYPProposal.objects.create(assignment=assignment, slot=1, title="Legacy proposal")
        c = Client()
        c.force_login(self.su)
        r = c.get(reverse("final_year_projects:cycle_delete", args=[cycle.pk]))
        self.assertEqual(r.status_code, 302)
        self.assertTrue(FYPUnitCycle.objects.filter(pk=cycle.pk).exists())
