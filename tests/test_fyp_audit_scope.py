"""BS-6B: FYP central AuditLog scope integration (BS-2 alignment)."""

from __future__ import annotations

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.dashboard.audit_scope import get_audit_logs_for_user, user_may_view_scoped_audit_log
from apps.final_year_projects.audit import log_fyp
from apps.final_year_projects.models import (
    FYPPreviousTitle,
    FYPProjectWorkspace,
    FYPProposal,
    FYPTemplate,
    FYPUnitCycle,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.workflows.audit_log import create_audit_log, resolve_audit_scope
from apps.workflows.models import AuditLog

EECE_UNIT = "Electrical, Electronics & Computer Engineering"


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


class FYPAuditScopeResolutionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.pc_m = User.objects.create_user("fyp_aud_pc_m", "fyp_aud_pc_m@test.edu", "pass")
        cls.pc_n = User.objects.create_user("fyp_aud_pc_n", "fyp_aud_pc_n@test.edu", "pass")
        _staff(
            cls.pc_m,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        _staff(
            cls.pc_n,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.NIZWA,
            role=cls.role_pc,
        )
        cls.cycle_m = FYPUnitCycle.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2026-27",
            semester="S1",
            display_name="FYP Fall 2026",
            created_by=cls.pc_m,
        )
        cls.tpl_m = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc_m,
            unit_cycle=cls.cycle_m,
        )
        cls.tpl_n = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.NIZWA,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc_n,
        )
        cls.assign = FYPSupervisorAssignment.objects.create(
            template=cls.tpl_m,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.pc_m,
            assigned_by=cls.pc_m,
            required_proposal_count=1,
        )
        from apps.final_year_projects import services as fyp_services

        fyp_services.ensure_proposal_slots_for_assignment(cls.assign)
        cls.proposal = cls.assign.proposals.get(slot=1)
        cls.proposal.title = "Audit scope workspace project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()
        cls.workspace = FYPProjectWorkspace.objects.create(
            proposal=cls.proposal,
            template=cls.tpl_m,
            unit_cycle=cls.cycle_m,
            title=cls.proposal.title,
            level=ProjectCoordinatorLevel.BTECH_B,
            specialization=cls.tpl_m.specialization,
            unit=cls.tpl_m.unit,
            branch=cls.tpl_m.branch,
            supervisor=cls.pc_m,
            supervisor_name="Audit PC",
        )
        cls.previous = FYPPreviousTitle.objects.create(
            title="Scoped Previous Title",
            normalized_title="scoped previous title",
            specialization="Computer Engineering",
            level=ProjectCoordinatorLevel.BTECH_B,
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2025-26",
            semester="S2",
            semester_number=202602,
            supervisor_name="Dr Example",
            student_count=2,
            is_active=True,
        )

    def test_unit_cycle_scope_from_cycle_branch(self):
        scope = resolve_audit_scope("FYPUnitCycle", self.cycle_m.pk)
        self.assertEqual(scope.branch, UtasBranch.MUSCAT)
        self.assertEqual(scope.unit, EECE_UNIT)
        self.assertEqual(scope.specialization, "")

    def test_template_scope_from_template_fields(self):
        scope = resolve_audit_scope("FYPTemplate", self.tpl_m.pk)
        self.assertEqual(scope.branch, UtasBranch.MUSCAT)
        self.assertEqual(scope.unit, EECE_UNIT)
        self.assertEqual(scope.specialization, "Computer Engineering")

    def test_workspace_scope_from_workspace_fields(self):
        scope = resolve_audit_scope("FYPProjectWorkspace", self.workspace.pk)
        self.assertEqual(scope.branch, UtasBranch.MUSCAT)
        self.assertEqual(scope.unit, EECE_UNIT)
        self.assertEqual(scope.specialization, "Computer Engineering")

    def test_previous_title_scope_from_stored_fields(self):
        scope = resolve_audit_scope("FYPPreviousTitle", self.previous.pk)
        self.assertEqual(scope.branch, UtasBranch.MUSCAT)
        self.assertEqual(scope.unit, EECE_UNIT)
        self.assertEqual(scope.specialization, "Computer Engineering")

    def test_proposal_scope_resolves_via_template(self):
        scope = resolve_audit_scope("FYPProposal", self.proposal.pk)
        self.assertEqual(scope.branch, UtasBranch.MUSCAT)
        self.assertEqual(scope.specialization, "Computer Engineering")

    def test_unknown_fyp_entity_returns_blank_scope(self):
        scope = resolve_audit_scope("FYPUnknownEntity", 1)
        self.assertEqual(scope.branch, "")
        log = create_audit_log(self.pc_m, "FYP_TEST", "FYPUnknownEntity", 1)
        self.assertEqual(log.scope_branch, "")

    def test_blank_entity_branch_returns_blank_scope_branch(self):
        FYPTemplate.objects.filter(pk=self.tpl_m.pk).update(branch="")
        scope = resolve_audit_scope("FYPTemplate", self.tpl_m.pk)
        self.assertEqual(scope.branch, "")

    def test_scope_not_inferred_from_actor_profile(self):
        scope = resolve_audit_scope("FYPTemplate", self.tpl_n.pk)
        self.assertEqual(scope.branch, UtasBranch.NIZWA)
        log = log_fyp(self.pc_m, "FYP_TEMPLATE_CREATED", "FYPTemplate", self.tpl_n.pk)
        self.assertEqual(log.scope_branch, UtasBranch.NIZWA)
        self.assertNotEqual(log.scope_branch, UtasBranch.MUSCAT)


class FYPAuditScopeVisibilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.pc_m = User.objects.create_user("fyp_vis_pc_m", "fyp_vis_pc_m@test.edu", "pass")
        cls.pc_n = User.objects.create_user("fyp_vis_pc_n", "fyp_vis_pc_n@test.edu", "pass")
        cls.hou_m = User.objects.create_user("fyp_vis_hou_m", "fyp_vis_hou_m@test.edu", "pass")
        cls.superuser = User.objects.create_superuser("fyp_vis_su", "fyp_vis_su@test.edu", "pass")
        _staff(
            cls.pc_m,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        _staff(
            cls.pc_n,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.NIZWA,
            role=cls.role_pc,
        )
        _staff(
            cls.hou_m,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_hou,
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
        cls.tpl_n = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.NIZWA,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc_n,
        )

    def _template_log(self, template, *, actor=None):
        return log_fyp(
            actor or self.pc_m,
            "FYP_TEMPLATE_CREATED",
            "FYPTemplate",
            template.pk,
            after={"branch": template.branch, "unit": template.unit},
        )

    def test_log_fyp_populates_scope_fields(self):
        log = self._template_log(self.tpl_m)
        self.assertEqual(log.scope_branch, UtasBranch.MUSCAT)
        self.assertEqual(log.scope_unit, EECE_UNIT)
        self.assertEqual(log.scope_specialization, "Computer Engineering")

    def test_muscat_hou_cannot_see_nizwa_template_audit_same_unit(self):
        log = self._template_log(self.tpl_n, actor=self.pc_n)
        self.assertEqual(log.scope_branch, UtasBranch.NIZWA)
        self.assertFalse(user_may_view_scoped_audit_log(self.hou_m, log))
        visible_ids = {entry.id for entry in get_audit_logs_for_user(self.hou_m, limit=50)}
        self.assertNotIn(log.id, visible_ids)

    def test_same_branch_hou_can_see_template_audit(self):
        log = self._template_log(self.tpl_m)
        self.assertTrue(user_may_view_scoped_audit_log(self.hou_m, log))
        self.assertIn(log.id, {entry.id for entry in get_audit_logs_for_user(self.hou_m, limit=50)})

    def test_superuser_sees_all_branch_fyp_audit_rows(self):
        muscat_log = self._template_log(self.tpl_m)
        nizwa_log = self._template_log(self.tpl_n, actor=self.pc_n)
        self.assertTrue(user_may_view_scoped_audit_log(self.superuser, muscat_log))
        self.assertTrue(user_may_view_scoped_audit_log(self.superuser, nizwa_log))

    def test_legacy_blank_scope_row_uses_entity_helper(self):
        legacy = AuditLog.objects.create(
            actor=self.pc_m,
            action="FYP_TEMPLATE_CREATED",
            entity_type="FYPTemplate",
            entity_id=str(self.tpl_m.pk),
        )
        self.assertEqual(legacy.scope_branch, "")
        self.assertFalse(user_may_view_scoped_audit_log(self.hou_m, legacy))
        visible_ids = {entry.id for entry in get_audit_logs_for_user(self.hou_m, limit=50)}
        self.assertIn(legacy.id, visible_ids)

    @override_settings(FYP_ENABLE_ADVANCED_WORKFLOW=False)
    def test_populated_scope_proposal_hidden_when_advanced_disabled(self):
        """Populated-scope FYP proposal audit must not fall through to PC specialization match.

        After BS-6B the row carries scope_branch/scope_specialization; a same-branch,
        same-specialization PC still must NOT see proposal audit when advanced FYP audit
        visibility is disabled (the FYP entity helper decision is final).
        """
        assign = FYPSupervisorAssignment.objects.create(
            template=self.tpl_m,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.pc_m,
            assigned_by=self.pc_m,
            required_proposal_count=1,
        )
        from apps.final_year_projects import services as fyp_services

        fyp_services.ensure_proposal_slots_for_assignment(assign)
        proposal = assign.proposals.get(slot=1)
        log = log_fyp(
            self.pc_m, "FYP_PROPOSAL_SUBMITTED", "FYPProposal", proposal.pk, after={}
        )
        # Branch-first match holds (same Muscat branch + specialization) but the proposal
        # entity helper returns False with advanced disabled, so visibility must be denied.
        self.assertEqual(log.scope_branch, UtasBranch.MUSCAT)
        self.assertFalse(user_may_view_scoped_audit_log(self.pc_m, log))
        visible_ids = {entry.id for entry in get_audit_logs_for_user(self.pc_m, limit=50)}
        self.assertNotIn(log.id, visible_ids)
