"""FYP C2.3 — superuser-only purge for legacy/test cycles."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import cycle_services
from apps.final_year_projects.forms import FYP_CYCLE_PURGE_CONFIRMATION_PHRASE
from apps.final_year_projects.models import (
    FYPCorrectionRequest,
    FYPCorrectionRequestStatus,
    FYPCorrectionRequestType,
    FYPPanelReview,
    FYPProposal,
    FYPProposalStudent,
    FYPSupervisorAssignment,
    FYPUnitCycle,
    PanelDecision,
    ProjectCoordinatorLevel,
)
from apps.workflows.models import AuditLog

EECE_UNIT = "Electrical, Electronics & Computer Engineering"
PURGE_ON = {"FYP_ENABLE_SUPERUSER_CYCLE_PURGE": True}
PURGE_OFF = {"FYP_ENABLE_SUPERUSER_CYCLE_PURGE": False, "DEBUG": False}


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


@override_settings(**PURGE_ON)
class FYPCyclePurgeC23Tests(TestCase):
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
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
        cls.pc = User.objects.create_user("purge_pc", "purge_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("purge_upc", "purge_upc@test.edu", "pass")
        cls.sup = User.objects.create_user("purge_sup", "purge_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("purge_hou", "purge_hou@test.edu", "pass")
        cls.hod = User.objects.create_user("purge_hod", "purge_hod@test.edu", "pass")
        cls.su = User.objects.create_superuser("purge_su", "purge_su@test.edu", "pass")
        unit = EECE_UNIT
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.sup, cls.role_lec),
            (cls.hou, cls.role_hou),
            (cls.hod, cls.role_hod),
        ):
            _staff(u, unit=unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=role)
        cls.cycle = cycle_services.create_unit_cycle(
            user=cls.upc,
            unit=unit,
            branch=UtasBranch.MUSCAT,
            academic_year="2034-35",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=60),
        )
        cls.other_cycle = cycle_services.create_unit_cycle(
            user=cls.upc,
            unit=unit,
            branch=UtasBranch.MUSCAT,
            academic_year="2035-36",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=60),
        )
        cls.tpl = cls.cycle.specialization_records.get(specialization="Computer Engineering")
        cls.assignment = FYPSupervisorAssignment.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
            required_proposal_count=1,
        )
        cls.proposal = FYPProposal.objects.create(
            assignment=cls.assignment,
            slot=1,
            title="Test legacy proposal",
            status=FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
        )
        FYPProposalStudent.objects.create(
            proposal=cls.proposal,
            student_id="S900",
            student_name="Test Student",
        )
        FYPPanelReview.objects.create(
            proposal=cls.proposal,
            panelist=cls.pc,
            decision=PanelDecision.APPROVED,
        )
        FYPCorrectionRequest.objects.create(
            template=cls.tpl,
            proposal=cls.proposal,
            requested_by=cls.sup,
            request_type=FYPCorrectionRequestType.STUDENT_CORRECTION,
            reason="Test correction",
            status=FYPCorrectionRequestStatus.REQUESTED,
        )

    def test_superuser_sees_purge_on_contaminated_cycle(self):
        c = Client()
        c.force_login(self.su)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertContains(r, "Purge test cycle")
        self.assertContains(r, reverse("final_year_projects:cycle_purge", args=[self.cycle.pk]))

    @override_settings(**PURGE_OFF)
    def test_superuser_no_purge_when_disabled(self):
        c = Client()
        c.force_login(self.su)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertNotContains(r, "Purge test cycle")

    def test_non_superusers_do_not_see_purge(self):
        for user in (self.upc, self.pc, self.sup, self.hou, self.hod):
            c = Client()
            c.force_login(user)
            r = c.get(reverse("final_year_projects:home"))
            self.assertNotContains(r, reverse("final_year_projects:cycle_purge", args=[self.cycle.pk]))

    def test_purge_get_shows_summary(self):
        c = Client()
        c.force_login(self.su)
        r = c.get(reverse("final_year_projects:cycle_purge", args=[self.cycle.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, self.cycle.display_name)
        self.assertContains(r, "supervisor assignment")
        self.assertContains(r, FYP_CYCLE_PURGE_CONFIRMATION_PHRASE)

    def test_wrong_confirmation_does_not_delete(self):
        cycle_pk = self.cycle.pk
        c = Client()
        c.force_login(self.su)
        r = c.post(
            reverse("final_year_projects:cycle_purge", args=[cycle_pk]),
            {"confirmation": "WRONG"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertTrue(FYPUnitCycle.objects.filter(pk=cycle_pk).exists())
        self.assertTrue(FYPProposal.objects.filter(pk=self.proposal.pk).exists())

    def test_successful_purge_deletes_cycle_and_fyp_data(self):
        cycle_pk = self.cycle.pk
        tpl_pk = self.tpl.pk
        proposal_pk = self.proposal.pk
        user_count = User.objects.count()
        staff_count = StaffProfile.objects.count()
        audit_before = AuditLog.objects.count()
        c = Client()
        c.force_login(self.su)
        r = c.post(
            reverse("final_year_projects:cycle_purge", args=[cycle_pk]),
            {"confirmation": FYP_CYCLE_PURGE_CONFIRMATION_PHRASE},
        )
        self.assertEqual(r.status_code, 302)
        self.assertFalse(FYPUnitCycle.objects.filter(pk=cycle_pk).exists())
        self.assertFalse(self.cycle.specialization_records.model.objects.filter(pk=tpl_pk).exists())
        self.assertFalse(FYPProposal.objects.filter(pk=proposal_pk).exists())
        self.assertFalse(FYPSupervisorAssignment.objects.filter(pk=self.assignment.pk).exists())
        self.assertFalse(FYPProposalStudent.objects.filter(proposal_id=proposal_pk).exists())
        self.assertFalse(FYPCorrectionRequest.objects.filter(template_id=tpl_pk).exists())
        self.assertFalse(FYPPanelReview.objects.filter(proposal_id=proposal_pk).exists())
        self.assertEqual(User.objects.count(), user_count)
        self.assertEqual(StaffProfile.objects.count(), staff_count)
        self.assertGreater(AuditLog.objects.count(), audit_before)
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_UNIT_CYCLE_PURGED",
                entity_id=str(cycle_pk),
            ).exists()
        )
        audit = AuditLog.objects.filter(action="FYP_UNIT_CYCLE_PURGED", entity_id=str(cycle_pk)).first()
        self.assertIn("proposal_count", audit.after)
        self.assertIn("purged_by", audit.after)

    def test_unrelated_cycle_untouched(self):
        other_pk = self.other_cycle.pk
        c = Client()
        c.force_login(self.su)
        c.post(
            reverse("final_year_projects:cycle_purge", args=[self.cycle.pk]),
            {"confirmation": FYP_CYCLE_PURGE_CONFIRMATION_PHRASE},
        )
        self.assertTrue(FYPUnitCycle.objects.filter(pk=other_pk).exists())

    def test_safe_delete_still_works_for_empty_cycle(self):
        empty = cycle_services.create_unit_cycle(
            user=self.upc,
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2036-37",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=60),
        )
        pk = empty.pk
        cycle_services.delete_empty_unit_cycle(cycle=empty, user=self.su)
        self.assertFalse(FYPUnitCycle.objects.filter(pk=pk).exists())

    def test_archive_still_works(self):
        arch = cycle_services.create_unit_cycle(
            user=self.upc,
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2037-38",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=60),
        )
        child = arch.specialization_records.first()
        child.status = child.STATUS_OPEN
        child.save(update_fields=["status"])
        cycle_services.archive_unit_cycle(cycle=arch, user=self.su, remarks="Done")
        arch.refresh_from_db()
        self.assertEqual(arch.status, FYPUnitCycle.STATUS_ARCHIVED)
