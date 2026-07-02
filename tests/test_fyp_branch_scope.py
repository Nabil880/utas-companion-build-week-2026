"""BS-6A — FYP branch isolation permission polish."""

from datetime import date, timedelta
from types import SimpleNamespace

from django.contrib.auth.models import User
from django.http import QueryDict
from django.test import TestCase, override_settings

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import cycle_services
from apps.final_year_projects import final_presentation_services as fp_services
from apps.final_year_projects import interim_presentation_services as ip_services
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import report_review_services as rr_services
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects import title_bank_services
from apps.final_year_projects.models import (
    FYPFinalPresentationPanelMemberRole,
    FYPInterimPresentationPanelMemberRole,
    FYPPreviousTitle,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    FYPUnitCycle,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.scope import visible_templates_qs, visible_unit_cycles_qs
from apps.final_year_projects.tasks import _hou_user_ids_for_template

EECE_UNIT = "Electrical, Electronics & Computer Engineering"
FYP_FLAGS = {
    "FYP_ENABLE_SUPERVISOR_PROPOSALS": True,
    "FYP_ENABLE_PANEL_REVIEW": False,
    "FYP_ENABLE_AI_PROPOSAL_REVIEW": True,
    "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW": True,
    "FYP_ENABLE_HOU_APPROVAL": True,
    "FYP_ENABLE_STUDENT_ASSIGNMENT": True,
}


def _staff(user, *, unit, spec, branch, role):
    StaffProfile.objects.create(
        user=user,
        name=user.username.replace("_", " ").title(),
        email=user.email,
        unit=unit,
        specialization=spec,
        branch=branch,
        role=role,
    )


class FYPBranchVisibilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.pc_m = User.objects.create_user("bs6_pc_m", "bs6_pc_m@test.edu", "pass")
        cls.pc_blank = User.objects.create_user("bs6_pc_blank", "bs6_pc_blank@test.edu", "pass")
        cls.upc_m = User.objects.create_user("bs6_upc_m", "bs6_upc_m@test.edu", "pass")
        cls.upc_s = User.objects.create_user("bs6_upc_s", "bs6_upc_s@test.edu", "pass")
        _staff(
            cls.pc_m,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        StaffProfile.objects.create(
            user=cls.pc_blank,
            name="Blank Branch PC",
            email=cls.pc_blank.email,
            unit=EECE_UNIT,
            specialization="Computer Engineering",
            branch="",
            role=cls.role_pc,
        )
        _staff(
            cls.upc_m,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_upc,
        )
        _staff(
            cls.upc_s,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=cls.role_upc,
        )
        cls.tpl_m = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc_m,
        )
        cls.tpl_s = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.SOHAR,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.upc_s,
        )

    def test_same_specialization_different_branch_not_cross_visible(self):
        pks_m = set(visible_templates_qs(self.pc_m).values_list("pk", flat=True))
        pks_s = set(visible_templates_qs(self.upc_s).values_list("pk", flat=True))
        self.assertIn(self.tpl_m.pk, pks_m)
        self.assertNotIn(self.tpl_s.pk, pks_m)
        self.assertIn(self.tpl_s.pk, pks_s)
        self.assertNotIn(self.tpl_m.pk, pks_s)

    def test_blank_branch_staff_sees_no_branch_scoped_templates(self):
        pks = set(visible_templates_qs(self.pc_blank).values_list("pk", flat=True))
        self.assertNotIn(self.tpl_m.pk, pks)
        self.assertNotIn(self.tpl_s.pk, pks)

    def test_superuser_sees_all_templates(self):
        admin = User.objects.create_superuser("bs6_admin", "bs6_admin@test.edu", "pass")
        pks = set(visible_templates_qs(admin).values_list("pk", flat=True))
        self.assertIn(self.tpl_m.pk, pks)
        self.assertIn(self.tpl_s.pk, pks)


class FYPBranchHoUAndHoDTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
        cls.hou_m = User.objects.create_user("bs6_hou_m", "bs6_hou_m@test.edu", "pass")
        cls.hod_m = User.objects.create_user("bs6_hod_m", "bs6_hod_m@test.edu", "pass")
        _staff(
            cls.hou_m,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_hou,
        )
        _staff(
            cls.hod_m,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_hod,
        )
        cls.tpl_m = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.hou_m,
        )
        cls.tpl_s = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.SOHAR,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.hou_m,
        )

    def test_hou_same_unit_other_branch_blocked(self):
        self.assertTrue(fyp_perm.user_is_hou_for_template(self.hou_m, self.tpl_m))
        self.assertFalse(fyp_perm.user_is_hou_for_template(self.hou_m, self.tpl_s))

    def test_hou_task_resolution_skips_other_branch(self):
        self.assertIn(self.hou_m.pk, _hou_user_ids_for_template(self.tpl_m))
        self.assertNotIn(self.hou_m.pk, _hou_user_ids_for_template(self.tpl_s))

    def test_hod_same_branch_only_in_scope_cycles(self):
        cycle_m = self.tpl_m.unit_cycle
        cycle_s = self.tpl_s.unit_cycle
        pks = set(visible_unit_cycles_qs(self.hod_m).values_list("pk", flat=True))
        self.assertIn(cycle_m.pk, pks)
        self.assertNotIn(cycle_s.pk, pks)


class FYPBranchAssignmentValidationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.pc = User.objects.create_user("bs6_assign_pc", "bs6_assign_pc@test.edu", "pass")
        cls.sup_m = User.objects.create_user("bs6_sup_m", "bs6_sup_m@test.edu", "pass")
        cls.sup_s = User.objects.create_user("bs6_sup_s", "bs6_sup_s@test.edu", "pass")
        cls.coord_s = User.objects.create_user("bs6_coord_s", "bs6_coord_s@test.edu", "pass")
        _staff(
            cls.pc,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        _staff(
            cls.sup_m,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_lec,
        )
        _staff(
            cls.sup_s,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=cls.role_lec,
        )
        _staff(
            cls.coord_s,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=cls.role_lec,
        )
        cls.tpl = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )

    def test_supervisor_assignment_rejects_cross_branch(self):
        with self.assertRaises(ValueError):
            fyp_services.assign_supervisor(
                template=self.tpl,
                level=ProjectCoordinatorLevel.BTECH_B,
                supervisor=self.sup_s,
                assigned_by=self.pc,
            )

    def test_supervisor_assignment_allows_same_branch(self):
        fyp_services.assign_supervisor(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.sup_m,
            assigned_by=self.pc,
        )
        self.assertTrue(
            FYPSupervisorAssignment.objects.filter(
                template=self.tpl, supervisor=self.sup_m
            ).exists()
        )

    def test_level_coordinator_direct_post_rejected_cross_branch(self):
        from apps.final_year_projects.views import _apply_level_coordinators

        FYPTemplateProjectCoordinator.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            user=self.sup_m,
        )
        post = {f"coord_{ProjectCoordinatorLevel.BTECH_B}": str(self.coord_s.pk)}
        with self.assertRaises(ValueError):
            _apply_level_coordinators(self.tpl, post)
        self.assertTrue(
            FYPTemplateProjectCoordinator.objects.filter(
                template=self.tpl, user=self.sup_m
            ).exists()
        )

    @override_settings(FYP_ENABLE_PANEL_REVIEW=True)
    def test_template_panel_member_rejected_cross_branch(self):
        from apps.final_year_projects.views import _apply_panel_members

        post = QueryDict(mutable=True)
        post.setlist(f"panel_users_{ProjectCoordinatorLevel.BTECH_B}", [str(self.coord_s.pk)])
        with self.assertRaises(ValueError):
            _apply_panel_members(self.tpl, post)

    @override_settings(**FYP_FLAGS)
    def test_interim_panel_member_rejected_cross_branch(self):
        FYPTemplateProjectCoordinator.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            user=self.sup_m,
        )
        panel = ip_services.create_interim_panel(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            name="Interim Panel",
            user=self.sup_m,
        )
        with self.assertRaises(ValueError):
            ip_services.add_interim_panel_member(
                panel=panel,
                user_id=self.coord_s.pk,
                role=FYPInterimPresentationPanelMemberRole.MEMBER,
                display_order=1,
                actor=self.sup_m,
            )

    @override_settings(**FYP_FLAGS)
    def test_final_panel_member_rejected_cross_branch(self):
        FYPTemplateProjectCoordinator.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            user=self.sup_m,
        )
        panel = fp_services.create_final_presentation_panel(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            name="Final Panel",
            user=self.sup_m,
        )
        with self.assertRaises(ValueError):
            fp_services.add_final_presentation_panel_member(
                panel=panel,
                user_id=self.coord_s.pk,
                role=FYPFinalPresentationPanelMemberRole.MEMBER,
                display_order=1,
                actor=self.sup_m,
            )


class FYPBranchReviewerResolutionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.pc_m = User.objects.create_user("bs6_rr_pc_m", "bs6_rr_pc_m@test.edu", "pass")
        cls.pc_s = User.objects.create_user("bs6_rr_pc_s", "bs6_rr_pc_s@test.edu", "pass")
        cls.coord_s = User.objects.create_user("bs6_rr_coord_s", "bs6_rr_coord_s@test.edu", "pass")
        _staff(
            cls.pc_m,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        _staff(
            cls.pc_s,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=cls.role_pc,
        )
        _staff(
            cls.coord_s,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=cls.role_lec,
        )
        cls.tpl = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc_m,
            status=FYPTemplate.STATUS_OPEN,
        )

    def test_reviewer_2_resolution_stays_branch_safe(self):
        self.assertEqual(rr_services.resolve_reviewer_2_user(self.tpl), self.pc_m)
        cross_tpl = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            specialization="Electrical Engineering",
            academic_year="2025-26",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=self.pc_s,
            status=FYPTemplate.STATUS_OPEN,
        )
        self.assertIsNone(rr_services.resolve_reviewer_2_user(cross_tpl))

    def test_reviewer_1_skips_cross_branch_level_coordinator(self):
        FYPTemplateProjectCoordinator.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            user=self.coord_s,
        )
        assign = FYPSupervisorAssignment.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.pc_m,
            assigned_by=self.pc_m,
            required_proposal_count=1,
        )
        fyp_services.ensure_proposal_slots_for_assignment(assign)
        proposal = assign.proposals.get(slot=1)
        workspace = SimpleNamespace(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
        )
        self.assertIsNone(rr_services.resolve_reviewer_1_user(workspace))


class FYPBranchPreviousTitlesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.pc_blank = User.objects.create_user("bs6_pt_blank", "bs6_pt_blank@test.edu", "pass")
        cls.pc_m = User.objects.create_user("bs6_pt_pc_m", "bs6_pt_pc_m@test.edu", "pass")
        StaffProfile.objects.create(
            user=cls.pc_blank,
            name="Blank Branch PC",
            email=cls.pc_blank.email,
            unit=EECE_UNIT,
            specialization="Computer Engineering",
            branch="",
            role=cls.role_pc,
        )
        _staff(
            cls.pc_m,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        cls.entry = FYPPreviousTitle.objects.create(
            title="Muscat Previous Title",
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2025-26",
            semester="S2",
            semester_number=202602,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor_name="Dr Example",
            student_count=2,
            is_active=True,
        )

    def test_blank_branch_staff_sees_no_previous_titles(self):
        qs = title_bank_services.browsable_previous_titles_qs(self.pc_blank, all_history=True)
        self.assertEqual(qs.count(), 0)

    def test_branch_filter_keeps_other_branch_rows_out(self):
        sohar_entry = FYPPreviousTitle.objects.create(
            title="Sohar Previous Title",
            unit=EECE_UNIT,
            branch=UtasBranch.SOHAR,
            specialization="Computer Engineering",
            academic_year="2025-26",
            semester="S2",
            semester_number=202602,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor_name="Dr Sohar",
            student_count=2,
            is_active=True,
        )
        pks = set(
            title_bank_services.browsable_previous_titles_qs(self.pc_m, all_history=True).values_list(
                "pk", flat=True
            )
        )
        self.assertIn(self.entry.pk, pks)
        self.assertNotIn(sohar_entry.pk, pks)


class FYPBranchCycleCreationTests(TestCase):
    def test_upc_blank_branch_cannot_create_cycle(self):
        role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        upc = User.objects.create_user("bs6_cycle_blank", "bs6_cycle_blank@test.edu", "pass")
        StaffProfile.objects.create(
            user=upc,
            name="Blank UPC",
            email=upc.email,
            unit=EECE_UNIT,
            specialization="Computer Engineering",
            branch="",
            role=role_upc,
        )
        with self.assertRaises(ValueError) as ctx:
            cycle_services._upc_scope_from_user(upc)
        self.assertIn("Branch is required", str(ctx.exception))
