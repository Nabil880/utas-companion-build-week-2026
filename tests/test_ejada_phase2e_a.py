from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.staff_org import CANONICAL_ENGINEERING_DEPT
from apps.accounts.utas_branches import UtasBranch
from apps.ejada.models import EjadaCycle, EjadaRoleTemplate, EjadaStaffPlan
from apps.ejada.services import plan_services
from apps.ejada.services.roster_readiness_services import build_roster_readiness_report
from apps.workflows.models import Task

User = get_user_model()

EECE_UNIT = "Electrical, Electronics & Computer Engineering"
SHARED_UNIT = "Computer Engineering"


class EjadaPhase2EATests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_ejada_role_templates", stdout=StringIO())

        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.user_hou = User.objects.create_user(
            username="ejada2ea_hou", email="ejada2ea_hou@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="EECE HoU",
            email="ejada2ea_hou@example.com",
            role=cls.role_hou,
            unit=EECE_UNIT,
            department=CANONICAL_ENGINEERING_DEPT,
            branch=UtasBranch.MUSCAT,
            designation="Head of Unit",
        )

        cls.user_hr_import = User.objects.create_user(
            username="hr.import.staff",
            email="hr.import.staff@example.com",
        )
        cls.user_hr_import.set_unusable_password()
        cls.user_hr_import.save()
        cls.profile_hr_import = StaffProfile.objects.create(
            user=cls.user_hr_import,
            name="HR Imported Lecturer",
            email="hr.import.staff@example.com",
            role=cls.role_lecturer,
            unit=EECE_UNIT,
            department=CANONICAL_ENGINEERING_DEPT,
            branch=UtasBranch.MUSCAT,
            designation="",
            office="",
            extension="",
        )

        cls.user_blank_branch = User.objects.create_user(
            username="ejada2ea_blank_branch", email="ejada2ea_blank_branch@example.com", password="x"
        )
        cls.profile_blank_branch = StaffProfile.objects.create(
            user=cls.user_blank_branch,
            name="Blank Branch Staff",
            email="ejada2ea_blank_branch@example.com",
            role=cls.role_lecturer,
            unit=EECE_UNIT,
            department=CANONICAL_ENGINEERING_DEPT,
            branch="",
            designation="Lecturer",
        )

        cls.user_blank_unit = User.objects.create_user(
            username="ejada2ea_blank_unit", email="ejada2ea_blank_unit@example.com", password="x"
        )
        cls.profile_blank_unit = StaffProfile.objects.create(
            user=cls.user_blank_unit,
            name="Blank Unit Staff",
            email="ejada2ea_blank_unit@example.com",
            role=cls.role_lecturer,
            unit="",
            department=CANONICAL_ENGINEERING_DEPT,
            branch=UtasBranch.MUSCAT,
            designation="Lecturer",
        )

        cls.user_no_active = User.objects.create_user(
            username="ejada2ea_inactive", email="ejada2ea_inactive@example.com", password="x", is_active=False
        )
        cls.profile_no_active = StaffProfile.objects.create(
            user=cls.user_no_active,
            name="Inactive User Staff",
            email="ejada2ea_inactive@example.com",
            role=cls.role_lecturer,
            unit=EECE_UNIT,
            department=CANONICAL_ENGINEERING_DEPT,
            branch=UtasBranch.MUSCAT,
            designation="Lecturer",
        )

        cls.user_unmapped = User.objects.create_user(
            username="ejada2ea_unmapped", email="ejada2ea_unmapped@example.com", password="x"
        )
        cls.profile_unmapped = StaffProfile.objects.create(
            user=cls.user_unmapped,
            name="Unmapped Role Staff",
            email="ejada2ea_unmapped@example.com",
            role=None,
            unit=EECE_UNIT,
            department=CANONICAL_ENGINEERING_DEPT,
            branch=UtasBranch.MUSCAT,
            designation="Temporary Analyst",
        )

        cls.cycle = EjadaCycle.objects.create(
            title="EECE Muscat readiness",
            academic_year="2025-26",
            semester="Fall 2025-26",
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            created_by=cls.user_hou,
        )

    def _row_for(self, profile):
        report = build_roster_readiness_report(
            branch=UtasBranch.MUSCAT,
            unit=EECE_UNIT,
            cycle=self.cycle,
        )
        return next(row for row in report.rows if row.profile_id == profile.pk)

    def test_hr_imported_profile_with_blank_optional_fields_is_eligible(self):
        row = self._row_for(self.profile_hr_import)
        self.assertTrue(row.is_eligible)
        self.assertTrue(row.template_resolved)
        self.assertEqual(row.template_key, "lecturer")
        self.assertIn("designation missing", row.warnings_text)

    def test_blank_branch_profile_is_blocked(self):
        row = self._row_for(self.profile_blank_branch)
        self.assertFalse(row.is_eligible)
        self.assertIn("blank branch", row.blockers_text)

    def test_blank_unit_profile_is_blocked(self):
        row = self._row_for(self.profile_blank_unit)
        self.assertFalse(row.is_eligible)
        self.assertIn("blank unit", row.blockers_text)

    def test_inactive_user_is_blocker(self):
        row = self._row_for(self.profile_no_active)
        self.assertFalse(row.is_eligible)
        self.assertIn("no linked active user", row.blockers_text)

    def test_unusable_password_is_warning_not_blocker(self):
        row = self._row_for(self.profile_hr_import)
        self.assertTrue(row.is_eligible)
        self.assertIn("unusable password", row.warnings_text)
        self.assertNotIn("unusable password", row.blockers_text)

    def test_existing_staff_plan_detected(self):
        role_template = EjadaRoleTemplate.objects.get(key="lecturer")
        EjadaStaffPlan.objects.create(
            cycle=self.cycle,
            staff_profile=self.profile_hr_import,
            role_template=role_template,
            status=EjadaStaffPlan.STATUS_AWAITING_STAFF_CONFIRMATION,
        )
        row = self._row_for(self.profile_hr_import)
        self.assertTrue(row.has_staff_plan)

    def test_missing_staff_plan_reported(self):
        report = build_roster_readiness_report(
            branch=UtasBranch.MUSCAT,
            unit=EECE_UNIT,
            cycle=self.cycle,
        )
        self.assertGreaterEqual(report.summary.missing_plans, 1)

    def test_unresolved_template_reported(self):
        row = self._row_for(self.profile_unmapped)
        self.assertFalse(row.template_resolved)
        self.assertIn("role/template cannot be resolved", row.blockers_text)

    def test_issue_objectives_includes_hr_imported_profile(self):
        before_tasks = Task.objects.count()
        result = plan_services.issue_objectives_for_cycle(cycle=self.cycle, actor=self.user_hou)
        self.assertTrue(
            EjadaStaffPlan.objects.filter(
                cycle=self.cycle, staff_profile=self.profile_hr_import
            ).exists()
        )
        self.assertGreaterEqual(result.created_count, 1)
        self.assertGreater(Task.objects.count(), before_tasks)

    def test_issue_objectives_skips_blank_branch_and_blank_unit(self):
        cycle = EjadaCycle.objects.create(
            title="Skip scope cycle",
            academic_year="2025-26",
            semester="Spring 2025-26",
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            created_by=self.user_hou,
        )
        plan_services.issue_objectives_for_cycle(cycle=cycle, actor=self.user_hou)
        self.assertFalse(
            EjadaStaffPlan.objects.filter(cycle=cycle, staff_profile=self.profile_blank_branch).exists()
        )
        self.assertFalse(
            EjadaStaffPlan.objects.filter(cycle=cycle, staff_profile=self.profile_blank_unit).exists()
        )

    def test_no_committee_memberships_created(self):
        from apps.accounts.models import CommitteeMembership

        before = CommitteeMembership.objects.count()
        plan_services.issue_objectives_for_cycle(cycle=self.cycle, actor=self.user_hou)
        self.assertEqual(CommitteeMembership.objects.count(), before)

    def test_management_command_runs(self):
        out = StringIO()
        call_command(
            "report_ejada_roster_readiness",
            branch="Muscat",
            unit=EECE_UNIT,
            cycle_id=self.cycle.pk,
            no_export=True,
            stdout=out,
        )
        self.assertIn("eligible profiles=", out.getvalue())
