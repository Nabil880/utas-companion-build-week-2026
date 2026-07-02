"""
Academic operations phase 6: academic-term–anchored template batch generation.
"""

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.academic_operations import models as am
from apps.academic_operations import services
from apps.catalog.models import AcademicTermSequence

User = get_user_model()

DEPT_EAT = "Engineering & Technology"
DEPT_PSC = "Preparatory Studies Centre"
UNIT_CE = "Electrical and Computer Engineering"
UNIT_ME = "Mechanical and Mechatronics Engineering"


class AcademicOperationsPhase6Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.r_ops_d, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_DEPARTMENT",
            defaults={"name": "Ops dept"},
        )
        cls.mgr = User.objects.create_user(
            username="p6_mgr", email="m6@e.com", password="pw"
        )
        cls.dept_user = User.objects.create_user(
            username="p6_dept", email="d6@e.com", password="pw"
        )
        StaffProfile.objects.create(
            user=cls.dept_user,
            name="D",
            email=cls.dept_user.email,
            role=cls.r_ops_d,
            department=DEPT_EAT,
            unit=UNIT_CE,
            # Branch required after BS-3 Academic Operations branch scoping.
            branch=UtasBranch.MUSCAT,
        )
        cls.term = AcademicTermSequence.objects.order_by("id").first()
        if cls.term is None:
            cls.term = AcademicTermSequence.objects.create(
                term_label="P6 Test Term",
                year=2026,
                term_code=AcademicTermSequence.TERM_FALL,
                semester_number=70001,
                sort_order=0,
                is_active=True,
            )

    def _dept_tmpl(
        self,
        title: str,
        *,
        start_off: int | None = None,
        due_off: int | None = None,
        **kwargs,
    ) -> am.OperationsTaskTemplate:
        return am.OperationsTaskTemplate.objects.create(
            title=title,
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            default_start_offset_days=start_off,
            default_due_offset_days=due_off,
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
            **kwargs,
        )

    def test_custom_base_date_unchanged_with_metadata(self):
        t = self._dept_tmpl(
            "C",
            start_off=0,
            due_off=7,
            planning_anchor_type=am.OperationsTaskTemplate.PLANNING_ANCHOR_CUSTOM,
        )
        base = date(2026, 2, 1)
        out = services.generate_tasks_from_templates(
            [t.id], self.dept_user, base, mode="offset_based"
        )
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].start_date, base)
        self.assertEqual(out[0].due_date, base + timedelta(days=7))
        meta = out[0].generation_metadata_json
        self.assertIsNotNone(meta)
        self.assertEqual(meta.get("generation_mode"), services.GENERATION_MODE_CUSTOM_BASE_DATE)
        self.assertEqual(meta.get("base_date_resolved"), str(base))
        self.assertIsNone(meta.get("academic_term_id"))

    def test_term_start_mode_anchors_to_term_start(self):
        t = self._dept_tmpl(
            "T",
            start_off=0,
            due_off=0,
            planning_anchor_type=am.OperationsTaskTemplate.PLANNING_ANCHOR_TERM_START,
        )
        ts = date(2026, 9, 1)
        out = services.generate_tasks_from_templates(
            [t.id],
            self.dept_user,
            base_date=None,
            mode="offset_based",
            generation_mode=services.GENERATION_MODE_TERM_START,
            academic_term=self.term,
            term_start_date=ts,
        )
        self.assertEqual(out[0].start_date, ts)
        self.assertEqual(out[0].due_date, ts)
        m = out[0].generation_metadata_json
        self.assertEqual(m.get("term_start_date"), "2026-09-01")
        self.assertEqual(m.get("academic_term_id"), self.term.id)

    def test_academic_week_mode_uses_template_week_when_batch_week_omitted(self):
        t = self._dept_tmpl(
            "WkT",
            start_off=0,
            due_off=0,
            planning_anchor_type=am.OperationsTaskTemplate.PLANNING_ANCHOR_CUSTOM,
        )
        aw = self._dept_tmpl(
            "WkAW",
            start_off=0,
            due_off=0,
            planning_anchor_type=am.OperationsTaskTemplate.PLANNING_ANCHOR_ACADEMIC_WEEK,
            recommended_week_number=2,
        )
        term_start = date(2026, 9, 1)
        w2 = term_start + timedelta(days=7)
        out = services.generate_tasks_from_templates(
            [t.id, aw.id],
            self.dept_user,
            base_date=None,
            mode="offset_based",
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term,
            term_start_date=term_start,
            academic_week_number=None,
        )
        by_title = {x.title: x for x in out}
        self.assertEqual(by_title["WkT"].start_date, w2)
        self.assertEqual(by_title["WkAW"].start_date, w2)
        self.assertEqual(
            by_title["WkAW"].generation_metadata_json.get("effective_academic_week_number"),
            2,
        )

    def test_academic_week_mode_example_due(self):
        """term_start 2026-09-13, week 3, due offset 4 -> due 2026-10-01"""
        t = self._dept_tmpl(
            "Wk",
            start_off=None,
            due_off=4,
            planning_anchor_type=am.OperationsTaskTemplate.PLANNING_ANCHOR_CUSTOM,
        )
        term_start = date(2026, 9, 13)
        week3_start = term_start + timedelta(days=14)
        out = services.generate_tasks_from_templates(
            [t.id],
            self.dept_user,
            base_date=None,
            mode="offset_based",
            generation_mode=services.GENERATION_MODE_ACADEMIC_WEEK,
            academic_term=self.term,
            term_start_date=term_start,
            academic_week_number=3,
        )
        self.assertIsNone(out[0].start_date)
        self.assertEqual(out[0].due_date, week3_start + timedelta(days=4))
        m = out[0].generation_metadata_json
        self.assertEqual(m.get("effective_academic_week_number"), 3)
        self.assertEqual(m.get("base_date_resolved"), str(week3_start))

    def test_recommended_week_used_when_no_batch_override_term_mode(self):
        t = self._dept_tmpl(
            "AW2",
            start_off=0,
            due_off=0,
            planning_anchor_type=am.OperationsTaskTemplate.PLANNING_ANCHOR_ACADEMIC_WEEK,
            recommended_week_number=2,
        )
        ts = date(2026, 9, 1)
        w2 = ts + timedelta(days=7)
        out = services.generate_tasks_from_templates(
            [t.id],
            self.dept_user,
            base_date=None,
            mode="offset_based",
            generation_mode=services.GENERATION_MODE_TERM_START,
            academic_term=self.term,
            term_start_date=ts,
            academic_week_number=None,
        )
        self.assertEqual(out[0].start_date, w2)

    def test_batch_week_override_supersedes_template_in_term_mode(self):
        t = self._dept_tmpl(
            "AW3",
            start_off=0,
            due_off=0,
            planning_anchor_type=am.OperationsTaskTemplate.PLANNING_ANCHOR_ACADEMIC_WEEK,
            recommended_week_number=1,
        )
        ts = date(2026, 9, 1)
        out = services.generate_tasks_from_templates(
            [t.id],
            self.dept_user,
            base_date=None,
            mode="offset_based",
            generation_mode=services.GENERATION_MODE_TERM_START,
            academic_term=self.term,
            term_start_date=ts,
            academic_week_number=2,
        )
        self.assertEqual(
            out[0].start_date, ts + timedelta(days=7)
        )  # week 2, not week 1

    def test_missing_term_or_start_raises(self):
        t = self._dept_tmpl("M", start_off=0, due_off=0)
        with self.assertRaises(ValidationError):
            services.generate_tasks_from_templates(
                [t.id],
                self.dept_user,
                base_date=None,
                mode="offset_based",
                generation_mode=services.GENERATION_MODE_TERM_START,
                academic_term=None,
                term_start_date=date(2026, 1, 1),
            )
        with self.assertRaises(ValidationError):
            services.generate_tasks_from_templates(
                [t.id],
                self.dept_user,
                base_date=None,
                mode="offset_based",
                generation_mode=services.GENERATION_MODE_TERM_START,
                academic_term=self.term,
                term_start_date=None,
            )

    def test_academic_week_template_cannot_resolve_week_raises(self):
        t = self._dept_tmpl(
            "NWeek",
            start_off=0,
            due_off=0,
            planning_anchor_type=am.OperationsTaskTemplate.PLANNING_ANCHOR_ACADEMIC_WEEK,
            recommended_week_number=None,
        )
        with self.assertRaises(ValidationError):
            services.generate_tasks_from_templates(
                [t.id],
                self.dept_user,
                base_date=None,
                mode="offset_based",
                generation_mode=services.GENERATION_MODE_TERM_START,
                academic_term=self.term,
                term_start_date=date(2026, 1, 1),
                academic_week_number=None,
            )

    def test_inactive_rejected(self):
        t = self._dept_tmpl("off", is_active=False)
        with self.assertRaises(ValidationError):
            services.generate_tasks_from_templates(
                [t.id], self.dept_user, date(2026, 1, 1)
            )

    def test_cross_scope_rejected(self):
        t = am.OperationsTaskTemplate.objects.create(
            title="p",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_PSC,
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
        )
        with self.assertRaises(ValidationError):
            services.generate_tasks_from_templates(
                [t.id], self.dept_user, date(2026, 1, 1)
            )

    def test_inactive_rejected_in_unit(self):
        t = am.OperationsTaskTemplate.objects.create(
            title="Uoff",
            scope_type=am.OperationsTask.SCOPE_UNIT,
            target_unit=UNIT_ME,
            is_active=False,
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
        )
        u = User.objects.create_user(
            username="p6_unit", email="u6@e.com", password="pw"
        )
        r_u, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_UNIT", defaults={"name": "O"}
        )
        StaffProfile.objects.create(
            user=u, name="U2", email=u.email, role=r_u, department=DEPT_EAT, unit=UNIT_ME,
            branch=UtasBranch.MUSCAT,
        )
        with self.assertRaises(ValidationError):
            services.generate_tasks_from_templates([t.id], u, date(2026, 1, 1))

    def test_cross_scope_rejected_in_unit(self):
        t = am.OperationsTaskTemplate.objects.create(
            title="Upsc",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_PSC,
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
        )
        u = User.objects.create_user(
            username="p6_ux", email="ux6@e.com", password="pw"
        )
        r_u, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_UNIT", defaults={"name": "O"}
        )
        StaffProfile.objects.create(
            user=u, name="U3", email=u.email, role=r_u, department=DEPT_EAT, unit=UNIT_CE,
            branch=UtasBranch.MUSCAT,
        )
        with self.assertRaises(ValidationError):
            services.generate_tasks_from_templates([t.id], u, date(2026, 1, 1))
