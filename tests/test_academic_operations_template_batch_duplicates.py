"""
Academic operations: academic-week batch generation duplicate prevention + metadata.
"""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.academic_operations import models as am
from apps.academic_operations import services
from apps.catalog.models import AcademicTermSequence

User = get_user_model()

DEPT_EAT = "Engineering & Technology"
UNIT_CE = "Electrical and Computer Engineering"


class TemplateBatchDuplicateProtectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.r_ops_d, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_DEPARTMENT",
            defaults={"name": "Ops dept"},
        )
        cls.coord = User.objects.create_user(
            username="dup_coord", email="dup@e.com", password="pw"
        )
        StaffProfile.objects.create(
            user=cls.coord,
            name="C",
            email=cls.coord.email,
            role=cls.r_ops_d,
            department=DEPT_EAT,
            unit=UNIT_CE,
        )
        # Use high IDs so setUpTestData does not collide with catalog migration seed rows.
        cls.term1 = AcademicTermSequence.objects.create(
            term_label="AY2026 Term 1",
            year=2099,
            term_code=AcademicTermSequence.TERM_SPRING,
            semester_number=9001,
            sort_order=9001,
            is_active=True,
        )
        cls.term2 = AcademicTermSequence.objects.create(
            term_label="AY2026 Term 2",
            year=2100,
            term_code=AcademicTermSequence.TERM_FALL,
            semester_number=9002,
            sort_order=9002,
            is_active=True,
        )
        cls.tmpl = am.OperationsTaskTemplate.objects.create(
            title="Weekly checklist",
            description="",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_unit="",
            target_branch=UtasBranch.MUSCAT,
            priority=am.OperationsTask.PRIORITY_MEDIUM,
            default_requires_acknowledgement=False,
            is_active=True,
            planning_anchor_type=am.OperationsTaskTemplate.PLANNING_ANCHOR_ACADEMIC_WEEK,
            recommended_week_number=None,
            recommended_day_offset_within_week=0,
            default_start_offset_days=0,
            default_due_offset_days=2,
            sort_order=1,
            created_by=cls.coord,
            updated_by=cls.coord,
        )

    def test_week_start_is_deterministic(self):
        term_start = date(2026, 2, 2)  # Monday
        ad, w_eff = services.resolve_generation_base_date(
            self.tmpl,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            form_base_date=None,
            term_start_date=term_start,
            batch_academic_week_number=3,
        )
        self.assertEqual(ad, date(2026, 2, 16))
        self.assertEqual(w_eff, 3)

    def test_duplicate_generation_skipped_same_term_week_template_scope(self):
        term_start = date(2026, 2, 2)
        res1 = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term1,
            term_start_date=term_start,
            academic_week_number=3,
        )
        self.assertEqual(res1["created_count"], 1)
        self.assertEqual(res1["skipped_count"], 0)

        res2 = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term1,
            term_start_date=term_start,
            academic_week_number=3,
        )
        self.assertEqual(res2["created_count"], 0)
        self.assertEqual(res2["skipped_count"], 1)
        self.assertEqual(res2["skipped"][0]["reason"], "duplicate_for_term_week")

    def test_inactive_prior_generated_task_does_not_block(self):
        term_start = date(2026, 2, 2)
        res1 = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term1,
            term_start_date=term_start,
            academic_week_number=3,
        )
        self.assertEqual(res1["created_count"], 1)
        t = res1["created_tasks"][0]
        t.is_active = False
        t.save()
        res2 = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term1,
            term_start_date=term_start,
            academic_week_number=3,
        )
        self.assertEqual(res2["created_count"], 1)
        self.assertEqual(res2["skipped_count"], 0)

    def test_cancelled_prior_generated_task_does_not_block(self):
        term_start = date(2026, 2, 2)
        res1 = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term1,
            term_start_date=term_start,
            academic_week_number=3,
        )
        t = res1["created_tasks"][0]
        t.status = am.OperationsTask.STATUS_CANCELLED
        t.save()
        res2 = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term1,
            term_start_date=term_start,
            academic_week_number=3,
        )
        self.assertEqual(res2["created_count"], 1)
        self.assertEqual(res2["skipped_count"], 0)

    def test_done_prior_generated_task_does_not_block(self):
        term_start = date(2026, 2, 2)
        res1 = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term1,
            term_start_date=term_start,
            academic_week_number=3,
        )
        t = res1["created_tasks"][0]
        t.status = am.OperationsTask.STATUS_DONE
        t.save()
        res2 = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term1,
            term_start_date=term_start,
            academic_week_number=3,
        )
        self.assertEqual(res2["created_count"], 1)
        self.assertEqual(res2["skipped_count"], 0)

    def test_in_progress_prior_generated_task_still_blocks(self):
        term_start = date(2026, 2, 2)
        res1 = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term1,
            term_start_date=term_start,
            academic_week_number=3,
        )
        t = res1["created_tasks"][0]
        t.status = am.OperationsTask.STATUS_IN_PROGRESS
        t.save()
        res2 = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term1,
            term_start_date=term_start,
            academic_week_number=3,
        )
        self.assertEqual(res2["created_count"], 0)
        self.assertEqual(res2["skipped_count"], 1)

    def test_new_prior_generated_task_still_blocks(self):
        term_start = date(2026, 2, 2)
        res1 = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term1,
            term_start_date=term_start,
            academic_week_number=3,
        )
        t = res1["created_tasks"][0]
        t.status = am.OperationsTask.STATUS_NEW
        t.save()
        res2 = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term1,
            term_start_date=term_start,
            academic_week_number=3,
        )
        self.assertEqual(res2["created_count"], 0)
        self.assertEqual(res2["skipped_count"], 1)

    def test_can_generate_different_week(self):
        term_start = date(2026, 2, 2)
        res1 = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term1,
            term_start_date=term_start,
            academic_week_number=3,
        )
        self.assertEqual(res1["created_count"], 1)

        res2 = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term1,
            term_start_date=term_start,
            academic_week_number=4,
        )
        self.assertEqual(res2["created_count"], 1)

    def test_can_generate_different_term(self):
        term_start = date(2026, 2, 2)
        res1 = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term1,
            term_start_date=term_start,
            academic_week_number=3,
        )
        self.assertEqual(res1["created_count"], 1)

        res2 = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term2,
            term_start_date=term_start,
            academic_week_number=3,
        )
        self.assertEqual(res2["created_count"], 1)

    def test_metadata_written_for_term_week(self):
        term_start = date(2026, 2, 2)
        res = services.generate_tasks_from_templates_safely(
            [self.tmpl.id],
            self.coord,
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term1,
            term_start_date=term_start,
            academic_week_number=3,
        )
        t = res["created_tasks"][0]
        meta = t.generation_metadata_json
        self.assertEqual(meta.get("generation_mode"), services.GENERATION_MODE_ACADEMIC_WEEK)
        self.assertEqual(meta.get("academic_term_id"), self.term1.id)
        self.assertEqual(meta.get("effective_academic_week_number"), 3)
        self.assertEqual(meta.get("term_start_date"), term_start.isoformat())
        self.assertEqual(meta.get("base_date_resolved"), date(2026, 2, 16).isoformat())
