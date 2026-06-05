"""Tests for ``advising_projection_preflight`` read-only audit (plans + dry-run v2)."""

import os
import tempfile
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.test import TestCase

from apps.advising.advising_preflight_audit import (
    PreflightResult,
    audit_active_plan_integrity,
    audit_prerequisites_for_plan,
    audit_projection_invariants,
    audit_student_input_confidence,
    parse_term_to_projection_constant,
    write_csv,
)
from apps.advising.models import AdvisingStudentProfile, CurriculumPlan, CurriculumPlanCourse as CPC
from apps.advising.models import ProjectionRun
from apps.advising.projection_rules_engine import MODE_MIXING
from apps.catalog.models import Course


def _add_row(
    plan: CurriculumPlan,
    *,
    code: str,
    title: str,
    ctn: str,
    credit: int = 3,
    level: str = CPC.LEVEL_BUCKET_DSY,
    sem: str = CPC.SEMESTER_IN_LEVEL_1,
    pre: str = "",
    order: int = 0,
):
    co, _ = Course.objects.get_or_create(
        code=code,
        defaults={"title": title, "credit_hours": credit, "specialization": plan.specialization, "unit": "EECE"},
    )
    return CPC.objects.create(
        plan=plan,
        course=co,
        level_bucket=level,
        semester_in_level=sem,
        course_type_name=ctn,
        credit_hours=credit,
        prerequisite_code=pre,
        corequisite_code="",
        requirement_type=CPC.derive_requirement_type(course_type_name=ctn, course_code=code),
        course_type_category=CPC.derive_course_type_category(course_type_name=ctn, course_code=code),
        display_order=order,
        active=True,
        available_for_next_projection_cycle=True,
    )


class PlanIntegrityTests(TestCase):
    def setUp(self):
        self.plan = CurriculumPlan.objects.create(
            specialization="Preflight Test Spec",
            curriculum_version="2026",
            title="t",
            active=True,
        )

    def test_valid_active_plan_passes(self):
        r = PreflightResult()
        _add_row(self.plan, code="UNEN3104", title="X", ctn=CPC.COURSE_TYPE_NAME_UNIVERSITY, order=0)
        _add_row(self.plan, code="EGCO3130", title="Y", ctn=CPC.COURSE_TYPE_NAME_DEPARTMENT, order=1)
        audit_active_plan_integrity(self.plan, result=r)
        self.assertFalse(any(i.severity == "fail" for i in r.issues))

    def test_invalid_course_type_name_fails(self):
        r = PreflightResult()
        _add_row(self.plan, code="UNEN3104", title="X", ctn="Support", order=0)
        audit_active_plan_integrity(self.plan, result=r)
        self.assertTrue(any(i.check_type == "plan_legacy_course_type_name" for i in r.issues))

    def test_duplicate_course_code_fails(self):
        r = PreflightResult()
        _add_row(self.plan, code="EGCO3130", title="A", ctn=CPC.COURSE_TYPE_NAME_DEPARTMENT, order=0)
        _add_row(self.plan, code="EGCO3130", title="B", ctn=CPC.COURSE_TYPE_NAME_DEPARTMENT, order=1)
        audit_active_plan_integrity(self.plan, result=r)
        self.assertTrue(any(i.check_type == "plan_duplicate_course_code" for i in r.issues))

    def test_missing_credit_hours_fails(self):
        r = PreflightResult()
        co, _ = Course.objects.get_or_create(
            code="Z9999",
            defaults={"title": "Z", "credit_hours": 3, "specialization": self.plan.specialization, "unit": "EECE"},
        )
        CPC.objects.create(
            plan=self.plan,
            course=co,
            level_bucket=CPC.LEVEL_BUCKET_DSY,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name=CPC.COURSE_TYPE_NAME_DEPARTMENT,
            credit_hours=None,
            prerequisite_code="",
            corequisite_code="",
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
            course_type_category=CPC.COURSE_TYPE_CATEGORY_DEPARTMENT,
            display_order=0,
            active=True,
            available_for_next_projection_cycle=True,
        )
        audit_active_plan_integrity(self.plan, result=r)
        self.assertTrue(any(i.check_type == "plan_missing_credit_hours" for i in r.issues))

    def test_unknown_prerequisite_warning(self):
        r = PreflightResult()
        _add_row(
            self.plan,
            code="EGCO3130",
            title="Y",
            ctn=CPC.COURSE_TYPE_NAME_DEPARTMENT,
            pre="NOTREAL999",
            order=0,
        )
        audit_prerequisites_for_plan(self.plan, allowed_external_prereq=frozenset({"FPMP0003"}), result=r)
        self.assertTrue(any(i.check_type == "plan_prerequisite_unknown_code" for i in r.issues))


class ProjectionInvariantTests(TestCase):
    def setUp(self):
        self.plan = CurriculumPlan.objects.create(
            specialization="Preflight Proj",
            curriculum_version="2026",
            active=True,
        )
        self.student = AdvisingStudentProfile.objects.create(
            student_id="PF-INV-1",
            specialization=self.plan.specialization,
            academic_level="Diploma Second Year",
            level="Diploma Second Year",
        )

    def test_required_row_orphan_fails(self):
        _add_row(self.plan, code="REQ1", title="R", ctn=CPC.COURSE_TYPE_NAME_DEPARTMENT, order=0)
        data = {
            "predicted_courses": [],
            "blocked_courses": [],
            "deferred_courses": [],
            "candidate_summary": {
                "rules_first_level_rows": [
                    {
                        "canonical_course_code": "REQ1",
                        "course_state": "not_done",
                        "resolution": "REQUIRED_REMAINING",
                    }
                ],
                "projection_rules_engine": {"mode": "CURRENT_LEVEL_ONLY"},
            },
        }
        r = PreflightResult()
        with patch("apps.advising.advising_preflight_audit.AdvisingContextBuilder.build") as m:
            ctx = MagicMock()
            ctx.latest_attempt_by_course = {}
            ctx.currently_registered_codes = frozenset()
            m.return_value = ctx
            audit_projection_invariants(student=self.student, plan=self.plan, data=data, result=r)
        self.assertTrue(any(i.check_type == "projection_required_row_orphan" for i in r.issues))

    def test_passed_course_projected_fails(self):
        _add_row(self.plan, code="PAS1", title="P", ctn=CPC.COURSE_TYPE_NAME_DEPARTMENT, order=0)
        data = {
            "predicted_courses": [{"course_code": "PAS1", "course_type_name": "Department", "credits": "3"}],
            "blocked_courses": [],
            "deferred_courses": [],
            "candidate_summary": {"projection_rules_engine": {"mode": "CURRENT_LEVEL_ONLY"}},
        }
        r = PreflightResult()
        att = MagicMock()
        att.passed = True
        with patch("apps.advising.advising_preflight_audit.AdvisingContextBuilder.build") as m:
            ctx = MagicMock()
            ctx.latest_attempt_by_course = {"PAS1": att}
            ctx.currently_registered_codes = frozenset()
            m.return_value = ctx
            audit_projection_invariants(student=self.student, plan=self.plan, data=data, result=r)
        self.assertTrue(any(i.check_type == "projection_duplicate_passed" for i in r.issues))

    def test_registered_course_projected_fails(self):
        _add_row(self.plan, code="REGX", title="R", ctn=CPC.COURSE_TYPE_NAME_DEPARTMENT, order=0)
        data = {
            "predicted_courses": [{"course_code": "REGX", "course_type_name": "Department", "credits": "3"}],
            "blocked_courses": [],
            "deferred_courses": [],
            "candidate_summary": {"projection_rules_engine": {"mode": "CURRENT_LEVEL_ONLY"}},
        }
        r = PreflightResult()
        with patch("apps.advising.advising_preflight_audit.AdvisingContextBuilder.build") as m:
            ctx = MagicMock()
            ctx.latest_attempt_by_course = {}
            ctx.currently_registered_codes = frozenset({"REGX"})
            m.return_value = ctx
            audit_projection_invariants(student=self.student, plan=self.plan, data=data, result=r)
        self.assertTrue(any(i.check_type == "projection_duplicate_registered" for i in r.issues))

    def test_mixing_low_cap_fail(self):
        self.student.is_on_probation = False
        self.student.save(update_fields=["is_on_probation"])
        data = {
            "predicted_courses": [{"course_code": "X", "course_type_name": "Department", "credits": "15"}],
            "blocked_courses": [],
            "deferred_courses": [],
            "candidate_summary": {
                "projection_rules_engine": {
                    "mode": MODE_MIXING,
                    "optimistic_level_gpa": "2.5",
                    "max_credits_applied": "12",
                }
            },
        }
        r = PreflightResult()
        with patch("apps.advising.advising_preflight_audit.AdvisingContextBuilder.build") as m:
            ctx = MagicMock()
            ctx.latest_attempt_by_course = {}
            ctx.currently_registered_codes = frozenset()
            m.return_value = ctx
            audit_projection_invariants(student=self.student, plan=self.plan, data=data, result=r)
        self.assertTrue(any(i.check_type == "projection_mixing_low_cap" for i in r.issues))

    def test_next_level_in_current_only_mode_fails(self):
        _add_row(self.plan, code="NEXT1", title="N", ctn=CPC.COURSE_TYPE_NAME_DEPARTMENT, order=0, level=CPC.LEVEL_BUCKET_ADV_DIPLOMA)
        data = {
            "predicted_courses": [{"course_code": "NEXT1", "course_type_name": "Department", "credits": "3"}],
            "blocked_courses": [],
            "deferred_courses": [],
            "candidate_summary": {"projection_rules_engine": {"mode": "CURRENT_LEVEL_ONLY"}},
        }
        r = PreflightResult()
        with patch("apps.advising.advising_preflight_audit.AdvisingContextBuilder.build") as m:
            ctx = MagicMock()
            ctx.latest_attempt_by_course = {}
            ctx.currently_registered_codes = frozenset()
            m.return_value = ctx
            audit_projection_invariants(student=self.student, plan=self.plan, data=data, result=r)
        self.assertTrue(any(i.check_type == "projection_next_level_while_current_only_mode" for i in r.issues))


class StudentConfidenceTests(TestCase):
    def test_unknown_transcript_codes_warn_without_touching_curriculum(self):
        plan = CurriculumPlan.objects.create(specialization="PF Conf", curriculum_version="2026", active=True)
        _add_row(plan, code="ONLY1", title="O", ctn=CPC.COURSE_TYPE_NAME_DEPARTMENT, order=0)
        st = AdvisingStudentProfile.objects.create(
            student_id="PF-CODE-1",
            specialization="PF Conf",
            academic_level="Diploma Second Year",
        )
        before = CPC.objects.filter(plan=plan).count()
        r = PreflightResult()
        with patch("apps.advising.advising_preflight_audit.AdvisingContextBuilder.build") as m:
            ctx = MagicMock()
            ctx.course_attempts = [MagicMock(course_code="ZZUNKNOWN")]
            ctx.currently_registered_codes = frozenset()
            m.return_value = ctx
            audit_student_input_confidence(st, plan, result=r)
        self.assertTrue(any("transcript_code_not_on_plan" in i.check_type for i in r.issues))
        self.assertEqual(CPC.objects.filter(plan=plan).count(), before)


class ParseTermTests(TestCase):
    def test_parse_term_maps_fall(self):
        self.assertEqual(parse_term_to_projection_constant("2026 Fall"), ProjectionRun.TERM_FALL)


class CsvAndCommandTests(TestCase):
    def test_output_csv_created(self):
        r = PreflightResult()
        r.add(check_type="t", severity="warning", message="m")
        fd, path = tempfile.mkstemp(suffix=".csv")
        os.close(fd)
        try:
            write_csv(path, r.issues)
            self.assertTrue(os.path.getsize(path) > 10)
        finally:
            os.unlink(path)

    def test_fail_on_warning_exits(self):
        p = CurriculumPlan.objects.create(
            specialization="PF Warn Only",
            curriculum_version="2026",
            active=True,
        )
        _add_row(
            p,
            code="W1",
            title="w",
            ctn=CPC.COURSE_TYPE_NAME_DEPARTMENT,
            pre="MISSINGPR99",
            order=0,
        )
        out = StringIO()
        err = StringIO()
        with self.assertRaises(SystemExit) as cm:
            call_command(
                "advising_projection_preflight",
                "--all-active-plans",
                "--specialization",
                "PF Warn Only",
                "--fail-on-warning",
                stdout=out,
                stderr=err,
            )
        self.assertEqual(cm.exception.code, 1)

