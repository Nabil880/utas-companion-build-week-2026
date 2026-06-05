"""
Regression: official CE Calculus II is MATH2110. Legacy transcript rows may still use MATH2100;
``canonical_projection_course_code`` normalizes MATH2100 to MATH2110 for identity matching only.
"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import SimpleTestCase, TestCase
from io import BytesIO
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.evaluation_persistence import evaluate_student_profile, get_latest_evaluation_run
from apps.advising.evaluation_resolvers import AdvisingContextBuilder
from apps.advising.models import (
    AdvisingStudentProfile,
    CourseAdvisingMeta,
    CurriculumPlan,
    CurriculumPlanCourse as CPC,
    ProjectionRun,
    RuleValue,
    StudentProjectionExclusion,
)
from apps.advising.policy_registry import DEFAULT_POLICY_PACK_CODE
from apps.advising.policy_services import get_active_policy_version
from apps.advising.projection_engine import ProjectionEngineConfig, _projection_simulation_items, canonical_projection_course_code
from apps.advising.projection_rules_engine import (
    MIXING_GPA_THRESHOLD,
    MIXING_HIGH_GPA_MAX_CREDITS,
    MIXING_LOW_GPA_MAX_CREDITS,
    MODE_MIXING,
    cap_params,
    generate_rules_first_projection,
)
from apps.advising.projection_services import get_projection_settings
from apps.artifacts.models import Artifact
from apps.catalog.models import Course

User = get_user_model()

SPEC = "Regression Calc Alias CE"


def _pdf_bytes(lines: list[str]) -> bytes:
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer)
    y = 800
    for line in lines:
        pdf.drawString(72, y, line)
        y -= 18
    pdf.save()
    return buffer.getvalue()


class CalculusAliasCanonicalTests(SimpleTestCase):
    def test_math2100_maps_to_math2110_canonical(self):
        self.assertEqual(canonical_projection_course_code("MATH2100"), "MATH2110")
        self.assertEqual(canonical_projection_course_code("math 2110"), "MATH2110")


class OptimisticMixingCapTransparencyTests(SimpleTestCase):
    """Optimistic level GPA can exceed profile Level GPA when registrations count as A."""

    def test_cap_params_uses_optimistic_gpa_not_profile_snapshot(self):
        low = Decimal("2.35")
        high = Decimal("3.05")
        mx_lo, _ = cap_params(mode=MODE_MIXING, probation=False, level_gpa=low)
        mx_hi, nc_hi = cap_params(mode=MODE_MIXING, probation=False, level_gpa=high)
        self.assertEqual(mx_lo, MIXING_LOW_GPA_MAX_CREDITS)
        self.assertEqual(mx_hi, MIXING_HIGH_GPA_MAX_CREDITS)
        self.assertEqual(nc_hi, 5)
        self.assertLess(low, MIXING_GPA_THRESHOLD)
        self.assertGreaterEqual(high, MIXING_GPA_THRESHOLD)


class CalculusAliasRegressionProjectionTests(TestCase):
    """Active plan uses MATH2110; registration under MATH2110 must not re-predict Calculus II."""

    @classmethod
    def setUpTestData(cls):
        role, _ = Role.objects.get_or_create(key="LECTURER_CALC_ALIAS", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(
            username="calc_alias_adv",
            email="calc_alias@test.invalid",
            password="test-pass-123",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Calc Alias",
            email=cls.advisor.email,
            role=role,
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        cls.policy = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        RuleValue.objects.filter(
            policy_version=cls.policy,
            rule_definition__group__code="prerequisite_coreg",
        ).update(
            json_value={
                "scope_label": "General",
                "same_semester_prerequisite_exception_allowed": False,
                "theory_practical_advised_together": True,
                "special_approval_required": False,
            },
            needs_review=False,
        )
        cls.plan = CurriculumPlan.objects.create(
            specialization=SPEC,
            curriculum_version="CALC1",
            title="Calc alias regression",
            active=True,
            created_by=cls.advisor,
            updated_by=cls.advisor,
        )
        cls.legacy_calc = Course.objects.create(
            code="MATH2100",
            title="CALCULUS II (legacy code)",
            credit_hours=3,
            specialization=SPEC,
            unit="EECE",
        )
        cls.catalog_calc = Course.objects.create(
            code="MATH2110",
            title="CALCULUS II",
            credit_hours=3,
            specialization=SPEC,
            unit="EECE",
        )
        catalog_calc = cls.catalog_calc
        cls.c_math3121 = Course.objects.create(
            code="MATH3121",
            title="ENGINEERING MATHEMATICS",
            credit_hours=3,
            specialization=SPEC,
            unit="EECE",
        )
        cls.c_egco = Course.objects.create(
            code="EGCO3110",
            title="ADVANCED COMPUTER NETWORKS",
            credit_hours=3,
            specialization=SPEC,
            unit="EECE",
        )
        for c in (
            cls.legacy_calc,
            catalog_calc,
            cls.c_math3121,
            cls.c_egco,
        ):
            CourseAdvisingMeta.objects.create(course=c, offered_in_fall=True, offered_in_spring=True)

        CPC.objects.create(
            plan=cls.plan,
            course=cls.catalog_calc,
            level_bucket=CPC.LEVEL_BUCKET_DSY,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
            display_order=1,
        )
        dsy_scenario_codes = [
            ("EGCO2110", "EGCO2110"),
            ("EGCO2120", "EGCO2120"),
            ("EGCO2130", "EGCO2130"),
            ("EGCO2140", "EGCO2140"),
            ("EGCO2220", "EGCO2220"),
            ("EGEC2110", "EGEC2110"),
            ("EGCO2230", "EGCO2230"),
            ("EGCO2210", "EGCO2210"),
            ("UNEP2109", "UNEP2109"),
            ("UNWE2216", "UNWE2216"),
        ]
        for idx, (code, title) in enumerate(dsy_scenario_codes, start=2):
            co = Course.objects.create(
                code=code,
                title=title,
                credit_hours=3,
                specialization=SPEC,
                unit="EECE",
            )
            CourseAdvisingMeta.objects.create(course=co, offered_in_fall=True, offered_in_spring=True)
            CPC.objects.create(
                plan=cls.plan,
                course=co,
                level_bucket=CPC.LEVEL_BUCKET_DSY,
                semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
                course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
                requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
                display_order=idx,
            )
        CPC.objects.create(
            plan=cls.plan,
            course=cls.c_math3121,
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
            display_order=5,
            prerequisite_code="MATH2110",
        )
        CPC.objects.create(
            plan=cls.plan,
            course=cls.c_egco,
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
            display_order=6,
            prerequisite_code="MATH2110",
        )

        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=cls.advisor,
            file=ContentFile(
                _pdf_bytes(
                    [
                        "Student No : REG-CALC-1 Department : Engineering",
                        f"Student Name : Alias Student Specialization : {SPEC}",
                        "Semester : 2025 Fall",
                        "EGCO2110 BASICS 3 C 2.0 P",
                    ]
                ),
                name="REG-CALC-1.pdf",
            ),
            original_name="REG-CALC-1.pdf",
            metadata={"student_id": "REG-CALC-1"},
        )
        cls.student = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="REG-CALC-1",
            student_name="Alias Student",
            specialization=SPEC,
            academic_level="Diploma Second Year",
            level="Diploma Second Year",
            status_code="ACTIVE",
            cumulative_gpa="2.35",
            level_gpa="2.35",
            current_semester_label="2026 Fall",
            latest_transcript_artifact=artifact,
            transcript_summary_json={"program": SPEC, "latest_semester": "2025 Fall"},
            analysis_status="READY",
        )

    def _run_rules_first(self, student: AdvisingStudentProfile, overrides: dict):
        evaluate_student_profile(student=student, persist=True)
        eval_run = get_latest_evaluation_run(student=student)
        self.assertIsNotNone(eval_run)
        context = AdvisingContextBuilder().build(student=student, simulation_overrides=overrides)
        items_snapshot = list(eval_run.items.all())
        proj_snap = _projection_simulation_items(student, context) or items_snapshot
        settings = get_projection_settings()
        return generate_rules_first_projection(
            student=student,
            settings=settings,
            cfg=ProjectionEngineConfig(target_term=ProjectionRun.TERM_ANY),
            context=context,
            evaluation_run=eval_run,
            items_snapshot=items_snapshot,
            projection_items_snapshot=proj_snap,
        )

    def test_registered_math2110_satisfies_plan_row_not_projected(self):
        """Timetable registration MATH2110 must not re-project the same Calculus II curriculum row."""
        passed_codes = [
            "EGCO2110",
            "EGCO2120",
            "EGCO2130",
            "EGCO2140",
            "EGCO2220",
            "EGEC2110",
            "EGCO2230",
        ]
        attempts = []
        for code in passed_codes:
            attempts.append(
                {
                    "course_code": code,
                    "course_title": code,
                    "credit_hours": Decimal("3"),
                    "grade": "C",
                    "passed": True,
                    "failed": False,
                    "withdrawn": False,
                    "semester_label": "2025 Fall",
                    "points": Decimal("2.0"),
                }
            )
        data = self._run_rules_first(
            self.student,
            {
                "specialization": SPEC,
                "academic_level": "Diploma Second Year",
                "override_attempts": attempts,
                "currently_registered_codes": ["EGCO2210", "MATH2110", "UNEP2109", "UNWE2216"],
            },
        )
        predicted = {row["course_code"] for row in data.get("predicted_courses") or []}
        self.assertNotIn(
            "MATH2110",
            predicted,
            msg="Registered Calculus II (canonical MATH2110) must not be projected again.",
        )
        self.assertNotIn("MATH2100", predicted)
        rules_rows = (data.get("candidate_summary") or {}).get("rules_first_level_rows") or []
        not_done_codes = {
            r.get("canonical_course_code")
            for r in rules_rows
            if r.get("course_state") == "not_done"
        }
        self.assertNotIn(
            "MATH2110",
            not_done_codes,
            msg="Calculus II requirement must not appear as current-level not done when MATH2110 is registered.",
        )
        pre = (data.get("candidate_summary") or {}).get("projection_rules_engine") or {}
        self.assertIn("optimistic_level_gpa", pre)
        self.assertIsInstance(pre.get("optimistic_registered_codes_for_level_gpa"), list)
        opt = pre.get("optimistic_level_gpa")
        self.assertIsNotNone(opt)
        opt_dec = Decimal(opt)
        total_cr = sum(Decimal(str(row.get("credits") or "0")) for row in data.get("predicted_courses") or [])
        max_applied = Decimal(str(pre.get("max_credits_applied") or "18"))
        self.assertLessEqual(total_cr, max_applied)
        self.assertLess(opt_dec, MIXING_GPA_THRESHOLD)
        self.assertLessEqual(total_cr, MIXING_LOW_GPA_MAX_CREDITS)

    def test_math3121_prerequisite_satisfied_by_registered_math2110(self):
        """MATH3121 prerequisite MATH2110 is satisfied when MATH2110 is registered."""
        attempts = [
            {
                "course_code": "EGCO2110",
                "course_title": "x",
                "credit_hours": Decimal("3"),
                "grade": "C",
                "passed": True,
                "failed": False,
                "withdrawn": False,
                "semester_label": "2025 Fall",
                "points": Decimal("2.0"),
            },
        ]
        data = self._run_rules_first(
            self.student,
            {
                "specialization": SPEC,
                "academic_level": "Advanced Diploma",
                "override_attempts": attempts,
                "currently_registered_codes": ["MATH2110"],
            },
        )
        predicted = [row["course_code"] for row in data.get("predicted_courses") or []]
        blocked = data.get("blocked_courses") or []
        blocked_math3121 = [b for b in blocked if (b.get("course_code") or "") == "MATH3121"]
        self.assertFalse(
            any(b.get("block_reason_code") == StudentProjectionExclusion.REASON_BLOCKED_PREREQUISITE for b in blocked_math3121),
            msg=f"MATH3121 should not be prerequisite-blocked when MATH2110 is registered; blocked={blocked_math3121}",
        )
        self.assertIn("MATH3121", predicted)
