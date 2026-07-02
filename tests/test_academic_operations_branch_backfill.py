"""BS-3D: Academic Operations target_branch backfill command and helpers."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.academic_operations import models as am
from apps.academic_operations.branch_backfill import (
    apply_academic_operations_branch_backfill,
    build_academic_operations_branch_backfill_report,
    classify_task_branch_backfill,
)

User = get_user_model()

DEPT_EAT = "Engineering & Technology"
UNIT_CE = "Electrical and Computer Engineering"


class AcademicOperationsBranchBackfillTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )
        cls.creator_m = User.objects.create_user(
            username="bf_creator_m",
            email="bf_creator_m@example.com",
            password="pw",
        )
        cls.creator_n = User.objects.create_user(
            username="bf_creator_n",
            email="bf_creator_n@example.com",
            password="pw",
        )
        cls.creator_blank = User.objects.create_user(
            username="bf_creator_blank",
            email="bf_creator_blank@example.com",
            password="pw",
        )
        cls.no_profile = User.objects.create_user(
            username="bf_no_profile",
            email="bf_no_profile@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=cls.creator_m,
            name="Muscat Creator",
            email=cls.creator_m.email,
            role=cls.role,
            department=DEPT_EAT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.creator_n,
            name="Nizwa Creator",
            email=cls.creator_n.email,
            role=cls.role,
            department=DEPT_EAT,
            branch=UtasBranch.NIZWA,
        )
        StaffProfile.objects.create(
            user=cls.creator_blank,
            name="Blank Branch",
            email=cls.creator_blank.email,
            role=cls.role,
            department=DEPT_EAT,
            branch="",
        )

    def _task(self, **kwargs):
        defaults = dict(
            title="Backfill task",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch="",
            created_by=self.creator_m,
        )
        defaults.update(kwargs)
        return am.OperationsTask.objects.create(**defaults)

    def _template(self, **kwargs):
        defaults = dict(
            title="Backfill template",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch="",
            created_by=self.creator_m,
        )
        defaults.update(kwargs)
        return am.OperationsTaskTemplate.objects.create(**defaults)

    def test_dry_run_updates_nothing(self):
        task = self._task()
        report = build_academic_operations_branch_backfill_report()
        self.assertGreaterEqual(len(report.candidates), 1)
        task.refresh_from_db()
        self.assertEqual(task.target_branch, "")

    def test_apply_populates_task_from_creator_profile_branch(self):
        task = self._task(created_by=self.creator_n)
        report = build_academic_operations_branch_backfill_report(model="task")
        apply_academic_operations_branch_backfill(report)
        task.refresh_from_db()
        self.assertEqual(task.target_branch, UtasBranch.NIZWA)

    def test_apply_populates_template_from_creator_profile_branch(self):
        tmpl = self._template()
        report = build_academic_operations_branch_backfill_report(model="template")
        apply_academic_operations_branch_backfill(report)
        tmpl.refresh_from_db()
        self.assertEqual(tmpl.target_branch, UtasBranch.MUSCAT)

    def test_blank_creator_profile_branch_unresolved(self):
        task = self._task(created_by=self.creator_blank)
        reason, candidate, detail = classify_task_branch_backfill(task)
        self.assertEqual(reason, "unresolved")
        self.assertIsNone(candidate)
        self.assertIn("blank", detail)

    def test_missing_staff_profile_unresolved(self):
        task = self._task(created_by=self.no_profile)
        reason, candidate, detail = classify_task_branch_backfill(task)
        self.assertEqual(reason, "unresolved")
        self.assertIsNone(candidate)
        self.assertIn("missing", detail)

    def test_existing_populated_branch_not_changed(self):
        task = self._task(target_branch=UtasBranch.SOHAR)
        report = build_academic_operations_branch_backfill_report(model="task")
        candidate_ids = {c.pk for c in report.candidates if c.model_label == "OperationsTask"}
        self.assertNotIn(task.id, candidate_ids)
        apply_academic_operations_branch_backfill(report)
        task.refresh_from_db()
        self.assertEqual(task.target_branch, UtasBranch.SOHAR)

    def test_invalid_existing_branch_reported_not_overwritten(self):
        task = self._task(target_branch="NotARealBranch")
        report = build_academic_operations_branch_backfill_report(model="task")
        self.assertGreaterEqual(report.invalid_existing_branch, 1)
        apply_academic_operations_branch_backfill(report)
        task.refresh_from_db()
        self.assertEqual(task.target_branch, "NotARealBranch")

    def test_no_guess_from_target_department(self):
        """Same dept name in another branch is not used — only creator profile."""
        task = self._task(
            target_department=DEPT_EAT,
            created_by=self.creator_blank,
        )
        reason, candidate, _ = classify_task_branch_backfill(task)
        self.assertEqual(reason, "unresolved")
        self.assertIsNone(candidate)

    def test_task_does_not_use_template_branch_as_source(self):
        tmpl = self._template(
            target_branch=UtasBranch.NIZWA,
            created_by=self.creator_n,
        )
        task = self._task(
            source_template=tmpl,
            created_by=self.creator_m,
        )
        reason, candidate, detail = classify_task_branch_backfill(task)
        self.assertEqual(reason, "conflict")
        self.assertIsNone(candidate)
        self.assertIn("source_template_branch", detail)

    def test_model_task_only_scans_tasks(self):
        self._task()
        self._template()
        report = build_academic_operations_branch_backfill_report(model="task")
        self.assertGreater(report.tasks_scanned, 0)
        self.assertEqual(report.templates_scanned, 0)
        template_candidates = [
            c for c in report.candidates if c.model_label == "OperationsTaskTemplate"
        ]
        self.assertEqual(template_candidates, [])

    def test_model_template_only_scans_templates(self):
        self._task()
        self._template()
        report = build_academic_operations_branch_backfill_report(model="template")
        self.assertEqual(report.tasks_scanned, 0)
        self.assertGreater(report.templates_scanned, 0)
        task_candidates = [c for c in report.candidates if c.model_label == "OperationsTask"]
        self.assertEqual(task_candidates, [])

    def test_limit_restricts_scan(self):
        self._task(title="T1")
        self._task(title="T2")
        report = build_academic_operations_branch_backfill_report(model="task", limit=1)
        self.assertEqual(report.tasks_scanned, 1)

    def test_management_command_dry_run_message(self):
        self._task()
        out = StringIO()
        call_command("report_academic_operations_branch_backfill", stdout=out)
        self.assertIn("DRY RUN", out.getvalue())

    def test_management_command_apply_updates(self):
        task = self._task(created_by=self.creator_m)
        out = StringIO()
        call_command(
            "report_academic_operations_branch_backfill",
            "--apply",
            "--model",
            "task",
            stdout=out,
        )
        task.refresh_from_db()
        self.assertEqual(task.target_branch, UtasBranch.MUSCAT)
        self.assertIn("Applied updates", out.getvalue())
