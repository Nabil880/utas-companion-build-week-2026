"""FYP C2.4 — DB term resolution, deadline controls, honest progress, delete visibility."""

from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence
from apps.final_year_projects.term_resolution import TERM_OPTION_UNAVAILABLE_MSG
from apps.final_year_projects import cycle_services
from apps.final_year_projects import metrics as fyp_metrics
from apps.final_year_projects.cycle_display import build_cycle_display_name, get_current_fyp_term
from apps.final_year_projects.models import (
    FYPProposal,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    FYPUnitCycle,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.term_resolution import (
    FYP_TERM_NOT_CONFIGURED,
    resolve_active_fyp_term,
)
from apps.workflows.models import AuditLog

EECE_UNIT = "Electrical, Electronics & Computer Engineering"
FALL_2025_SEMESTER_NUMBER = 68
SPRING_2026_SEMESTER_NUMBER = 69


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


class FYPActiveTermFromDBC24Tests(TestCase):
    def test_institutional_rule_resolves_fall_term(self):
        with patch(
            "apps.final_year_projects.term_resolution.timezone.localdate",
            return_value=date(2025, 10, 15),
        ):
            config = resolve_active_fyp_term()
        self.assertIsNotNone(config)
        self.assertEqual(config.semester, "S1")
        self.assertEqual(config.academic_year, "2025-26")
        self.assertEqual(config.display_name, "FYP Fall 2025")
        self.assertEqual(config.source, "institutional_current")

    def test_institutional_rule_resolves_spring_term(self):
        with patch(
            "apps.final_year_projects.term_resolution.timezone.localdate",
            return_value=date(2026, 3, 1),
        ):
            config = resolve_active_fyp_term()
        self.assertEqual(config.semester, "S2")
        self.assertEqual(config.academic_year, "2025-26")
        self.assertEqual(config.display_name, "FYP Spring 2026")

    @override_settings(FYP_CURRENT_SEMESTER_NUMBER=None)
    def test_no_configuration_fails_closed(self):
        with patch(
            "apps.final_year_projects.term_resolution.timezone.localdate",
            return_value=date(2099, 3, 1),
        ):
            self.assertIsNone(resolve_active_fyp_term())
            with self.assertRaises(ValueError) as ctx:
                get_current_fyp_term()
        self.assertIn("No active academic semester is configured", str(ctx.exception))

    def test_upc_create_choose_page_shows_institutional_terms(self):
        role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        upc = User.objects.create_user("c24_db_upc", "c24_db_upc@test.edu", "pass")
        _staff(
            upc,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=role_upc,
        )
        with patch(
            "apps.final_year_projects.term_resolution.timezone.localdate",
            return_value=date(2025, 10, 15),
        ):
            c = Client()
            c.force_login(upc)
            r = c.get(reverse("final_year_projects:cycle_create"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "FYP Fall 2025")
        self.assertContains(r, "Semester 68")

    def test_upc_create_without_catalog_row_shows_unavailable(self):
        role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        upc = User.objects.create_user("c24_no_term", "c24_no_term@test.edu", "pass")
        _staff(
            upc,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=role_upc,
        )
        row = AcademicTermSequence.objects.get(semester_number=FALL_2025_SEMESTER_NUMBER)
        row.is_active = False
        row.save(update_fields=["is_active"])
        try:
            with patch(
                "apps.final_year_projects.term_resolution.timezone.localdate",
                return_value=date(2025, 10, 15),
            ):
                c = Client()
                c.force_login(upc)
                r = c.get(reverse("final_year_projects:cycle_create"))
            self.assertContains(r, "not configured in AcademicTermSequence")
        finally:
            row.is_active = True
            row.save(update_fields=["is_active"])

    @override_settings(FYP_CURRENT_SEMESTER_NUMBER=SPRING_2026_SEMESTER_NUMBER)
    def test_support_fallback_semester_number_when_institutional_unavailable(self):
        with patch(
            "apps.final_year_projects.term_resolution.timezone.localdate",
            return_value=date(2099, 3, 1),
        ):
            config = resolve_active_fyp_term()
        self.assertIsNotNone(config)
        self.assertEqual(config.source, "semester_number")
        self.assertEqual(config.semester, "S2")
        self.assertEqual(config.display_name, "FYP Spring 2026")


class FYPCycleDeadlineC24Tests(TestCase):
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
        cls.pc = User.objects.create_user("c24_pc", "c24_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c24_upc", "c24_upc@test.edu", "pass")
        cls.upc_ibri = User.objects.create_user("c24_upc_ibri", "c24_upc_ibri@test.edu", "pass")
        cls.sup = User.objects.create_user("c24_sup", "c24_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("c24_hou", "c24_hou@test.edu", "pass")
        cls.hou_ibri = User.objects.create_user("c24_hou_ibri", "c24_hou_ibri@test.edu", "pass")
        cls.su = User.objects.create_superuser("c24_su", "c24_su@test.edu", "pass")
        unit = EECE_UNIT
        _staff(cls.pc, unit=unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=cls.role_pc)
        _staff(cls.upc, unit=unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=cls.role_upc)
        _staff(
            cls.upc_ibri,
            unit=unit,
            spec="Computer Engineering",
            branch=UtasBranch.IBRI,
            role=cls.role_upc,
        )
        _staff(cls.sup, unit=unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=cls.role_lec)
        _staff(cls.hou, unit=unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=cls.role_hou)
        _staff(cls.hou_ibri, unit=unit, spec="Computer Engineering", branch=UtasBranch.IBRI, role=cls.role_hou)
        cls.cycle = cycle_services.create_unit_cycle(
            user=cls.upc,
            unit=unit,
            branch=UtasBranch.MUSCAT,
            academic_year="2034-35",
            semester="S1",
            proposal_deadline=None,
        )
        cls.cycle.status = FYPUnitCycle.STATUS_OPEN
        cls.cycle.save(update_fields=["status"])
        cls.tpl = cls.cycle.specialization_records.get(specialization="Computer Engineering")
        cls.tpl.status = FYPTemplate.STATUS_OPEN
        cls.tpl.save(update_fields=["status"])
        FYPSupervisorAssignment.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
            required_proposal_count=2,
        )

    def test_upc_sees_set_proposal_deadline_on_cycle_detail(self):
        c = Client()
        c.force_login(self.upc)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertContains(r, "Set proposal deadline")
        self.assertContains(r, "Not set")

    def test_hou_sees_set_proposal_deadline_on_cycle_detail(self):
        c = Client()
        c.force_login(self.hou)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertContains(r, "Set proposal deadline")

    def test_pc_sees_deadlines_but_no_edit_buttons(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertContains(r, "Deadlines")
        self.assertContains(r, "Proposal deadline")
        self.assertNotContains(r, "Set proposal deadline")
        self.assertNotContains(r, "Update proposal deadline")

    def test_supervisor_sees_deadlines_but_no_edit_buttons(self):
        c = Client()
        c.force_login(self.sup)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertContains(r, "Deadlines")
        self.assertNotContains(r, "Set proposal deadline")

    def test_cross_branch_upc_denied_deadline_edit(self):
        c = Client()
        c.force_login(self.upc_ibri)
        r = c.get(reverse("final_year_projects:cycle_proposal_deadline", args=[self.cycle.pk]))
        self.assertEqual(r.status_code, 403)

    def test_cross_branch_hou_denied_deadline_edit(self):
        c = Client()
        c.force_login(self.hou_ibri)
        r = c.get(reverse("final_year_projects:cycle_hou_deadline", args=[self.cycle.pk]))
        self.assertEqual(r.status_code, 403)

    def test_upc_updates_proposal_deadline_syncs_children_and_audit(self):
        deadline = date(2025, 10, 20)
        c = Client()
        c.force_login(self.upc)
        r = c.post(
            reverse("final_year_projects:cycle_proposal_deadline", args=[self.cycle.pk]),
            {"deadline": deadline.isoformat()},
        )
        self.assertEqual(r.status_code, 302)
        self.cycle.refresh_from_db()
        self.assertEqual(self.cycle.proposal_deadline, deadline)
        for child in self.cycle.specialization_records.all():
            child.refresh_from_db()
            self.assertEqual(child.proposal_deadline, deadline)
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_UNIT_CYCLE_PROPOSAL_DEADLINE_UPDATED",
                entity_id=str(self.cycle.pk),
            ).exists()
        )

    def test_hou_updates_hou_review_deadline_syncs_children_and_audit(self):
        deadline = date(2025, 10, 27)
        c = Client()
        c.force_login(self.hou)
        r = c.post(
            reverse("final_year_projects:cycle_hou_deadline", args=[self.cycle.pk]),
            {"deadline": deadline.isoformat()},
        )
        self.assertEqual(r.status_code, 302)
        self.cycle.refresh_from_db()
        self.assertEqual(self.cycle.hou_review_deadline, deadline)
        for child in self.cycle.specialization_records.all():
            child.refresh_from_db()
            self.assertEqual(child.hou_review_deadline, deadline)
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_UNIT_CYCLE_HOU_DEADLINE_UPDATED",
                entity_id=str(self.cycle.pk),
            ).exists()
        )

    def test_cycle_detail_shows_formatted_deadline_after_set(self):
        proposal = date(2025, 10, 20)
        cycle_services.update_cycle_proposal_deadline(
            cycle=self.cycle, user=self.upc, deadline=proposal
        )
        c = Client()
        c.force_login(self.upc)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertContains(r, "20 Oct 2025")
        self.assertContains(r, "Update proposal deadline")


class FYPCreateFlowC24Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.upc = User.objects.create_user("c24_cr_upc", "c24_cr_upc@test.edu", "pass")
        cls.su = User.objects.create_superuser("c24_cr_su", "c24_cr_su@test.edu", "pass")
        _staff(
            cls.upc,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_upc,
        )

    def test_normal_upc_create_has_no_deadline_form(self):
        with patch(
            "apps.final_year_projects.term_resolution.timezone.localdate",
            return_value=date(2025, 10, 15),
        ):
            c = Client()
            c.force_login(self.upc)
            r = c.get(reverse("final_year_projects:cycle_create"))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "proposal_deadline")
        with patch(
            "apps.final_year_projects.term_resolution.timezone.localdate",
            return_value=date(2025, 10, 15),
        ):
            c = Client()
            c.force_login(self.upc)
            r = c.post(reverse("final_year_projects:cycle_create"), {"choice": "current"})
        self.assertEqual(r.status_code, 302)
        cycle = FYPUnitCycle.objects.get(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2025-26",
            semester="S1",
        )
        self.assertIsNone(cycle.proposal_deadline)
        self.assertIsNone(cycle.hou_review_deadline)
        self.assertEqual(cycle.display_name, "FYP Fall 2025")

    def test_duplicate_current_cycle_shows_open_existing(self):
        with patch(
            "apps.final_year_projects.term_resolution.timezone.localdate",
            return_value=date(2025, 10, 15),
        ):
            cycle_services.create_or_get_current_unit_cycle(user=self.upc)
            c = Client()
            c.force_login(self.upc)
            r = c.get(reverse("final_year_projects:cycle_create"))
        self.assertContains(r, "Open existing cycle")

    def test_superuser_manual_create_may_include_deadlines(self):
        c = Client()
        c.force_login(self.su)
        r = c.get(reverse("final_year_projects:cycle_create") + "?manual=1")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Proposal deadline")


class FYPCycleProgressCardC24Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.pc = User.objects.create_user("c24_prog_pc", "c24_prog_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c24_prog_upc", "c24_prog_upc@test.edu", "pass")
        cls.sup = User.objects.create_user("c24_prog_sup", "c24_prog_sup@test.edu", "pass")
        _staff(cls.pc, unit=EECE_UNIT, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=cls.role_pc)
        _staff(cls.upc, unit=EECE_UNIT, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=cls.role_upc)
        _staff(cls.sup, unit=EECE_UNIT, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=cls.role_lec)
        cls.cycle = cycle_services.create_unit_cycle(
            user=cls.upc,
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2037-38",
            semester="S1",
        )
        cls.tpl = cls.cycle.specialization_records.get(specialization="Computer Engineering")

    def test_cycle_detail_shows_progress_percentage(self):
        c = Client()
        c.force_login(self.upc)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertContains(r, "0% progress")

    def test_empty_specialization_shows_zero_progress(self):
        card = fyp_metrics.build_cycle_specialization_card(self.tpl)
        self.assertEqual(card["progress_percent"], 0)

    def test_submitted_proposal_increases_progress_on_card(self):
        assignment = FYPSupervisorAssignment.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.sup,
            assigned_by=self.pc,
            required_proposal_count=2,
        )
        FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="Submitted",
            status=FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
        )
        card = fyp_metrics.build_cycle_specialization_card(self.tpl)
        self.assertGreater(card["progress_percent"], 0)


class FYPDeleteArchiveVisibilityC24Tests(TestCase):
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
        cls.pc = User.objects.create_user("c24_del_pc", "c24_del_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c24_del_upc", "c24_del_upc@test.edu", "pass")
        cls.sup = User.objects.create_user("c24_del_sup", "c24_del_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("c24_del_hou", "c24_del_hou@test.edu", "pass")
        cls.su = User.objects.create_superuser("c24_del_su", "c24_del_su@test.edu", "pass")
        unit = EECE_UNIT
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.sup, cls.role_lec),
            (cls.hou, cls.role_hou),
        ):
            _staff(u, unit=unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=role)
        cls.visible_cycle = cycle_services.create_unit_cycle(
            user=cls.upc,
            unit=unit,
            branch=UtasBranch.MUSCAT,
            academic_year="2035-36",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=60),
        )
        cls.visible_cycle.status = FYPUnitCycle.STATUS_OPEN
        cls.visible_cycle.save(update_fields=["status"])
        tpl = cls.visible_cycle.specialization_records.get(specialization="Computer Engineering")
        tpl.status = FYPTemplate.STATUS_OPEN
        tpl.save(update_fields=["status"])
        FYPSupervisorAssignment.objects.create(
            template=tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
            required_proposal_count=2,
        )
        cls.empty_cycle = cycle_services.create_unit_cycle(
            user=cls.upc,
            unit=unit,
            branch=UtasBranch.MUSCAT,
            academic_year="2036-37",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=60),
        )

    def test_upc_does_not_see_delete_or_archive_on_cycle_detail(self):
        c = Client()
        c.force_login(self.upc)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.empty_cycle.pk]))
        self.assertNotContains(r, "Delete cycle")
        self.assertNotContains(r, "Archive cycle")

    def test_superuser_sees_delete_on_empty_cycle_detail(self):
        c = Client()
        c.force_login(self.su)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.empty_cycle.pk]))
        self.assertContains(r, "Delete cycle")

    def test_pc_supervisor_hou_do_not_see_delete_or_archive(self):
        for user in (self.pc, self.sup, self.hou):
            c = Client()
            c.force_login(user)
            r = c.get(reverse("final_year_projects:cycle_detail", args=[self.visible_cycle.pk]))
            self.assertEqual(r.status_code, 200)
            self.assertNotContains(r, "Delete cycle")
            self.assertNotContains(r, "Archive cycle")
