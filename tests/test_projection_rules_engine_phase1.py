"""Integration-style tests for rules-first projection (Phase 1 alignment)."""

from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase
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
    StudentProjectionItem,
)
from apps.advising.policy_registry import DEFAULT_POLICY_PACK_CODE
from apps.advising.policy_services import get_active_policy_version
from apps.advising.projection_engine import ProjectionEngineConfig, _projection_simulation_items
from apps.advising.projection_rules_engine import generate_rules_first_projection
from apps.advising.projection_services import get_projection_settings
from apps.artifacts.models import Artifact
from apps.catalog.models import Course

User = get_user_model()

SPEC = "RulesFirst Phase1 CE"


def _pdf_bytes(lines: list[str]) -> bytes:
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer)
    y = 800
    for line in lines:
        pdf.drawString(72, y, line)
        y -= 18
    pdf.save()
    return buffer.getvalue()


class RulesFirstProjectionPhase1DirectTests(TestCase):
    """Calls ``generate_rules_first_projection`` with a dedicated plan + simulation overrides."""

    @classmethod
    def setUpTestData(cls):
        role, _ = Role.objects.get_or_create(key="LECTURER_RULES1", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(
            username="rules1_phase1",
            email="rules1phase1@test.invalid",
            password="test-pass-123",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Rules1",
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
            curriculum_version="RF1",
            title="Rules-first phase1",
            active=True,
            created_by=cls.advisor,
            updated_by=cls.advisor,
        )
        cls.c_r1 = Course.objects.create(
            code="RFAD1100", title="AD R1", credit_hours=3, specialization=SPEC, unit="EECE"
        )
        cls.c_r2 = Course.objects.create(
            code="RFAD1200", title="AD R2", credit_hours=3, specialization=SPEC, unit="EECE"
        )
        cls.c_r3 = Course.objects.create(
            code="RFAD1300", title="AD R3", credit_hours=3, specialization=SPEC, unit="EECE"
        )
        cls.c_b1 = Course.objects.create(
            code="RFBH2100", title="Bach R1", credit_hours=3, specialization=SPEC, unit="EECE"
        )
        for c in (cls.c_r1, cls.c_r2, cls.c_r3, cls.c_b1):
            CourseAdvisingMeta.objects.create(course=c, offered_in_fall=True, offered_in_spring=True)

        CPC.objects.create(
            plan=cls.plan,
            course=cls.c_r1,
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
            display_order=1,
        )
        CPC.objects.create(
            plan=cls.plan,
            course=cls.c_r2,
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
            display_order=2,
            prerequisite_code="RFAD1100",
        )
        CPC.objects.create(
            plan=cls.plan,
            course=cls.c_r3,
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
            display_order=3,
            prerequisite_code="RFAD1100",
        )
        CPC.objects.create(
            plan=cls.plan,
            course=cls.c_b1,
            level_bucket=CPC.LEVEL_BUCKET_BACHELOR,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
            display_order=10,
        )

        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=cls.advisor,
            file=ContentFile(
                _pdf_bytes(
                    [
                        "Student No : RF1-001 Department : Engineering",
                        f"Student Name : Phase1 Student Specialization : {SPEC}",
                        "Semester : 2025 Fall",
                        "RFAD1100 AD R1 3 B 3.0 P",
                    ]
                ),
                name="RF1-001.pdf",
            ),
            original_name="RF1-001.pdf",
            metadata={"student_id": "RF1-001"},
        )
        cls.student = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="RF1-001",
            student_name="Phase1 Student",
            specialization=SPEC,
            academic_level="Advanced Diploma",
            level="Advanced Diploma",
            status_code="ACTIVE",
            semester_gpa="3.0",
            cumulative_gpa="3.0",
            level_gpa="3.0",
            current_semester_label="2026 Fall",
            latest_transcript_artifact=artifact,
            transcript_summary_json={"program": SPEC, "latest_semester": "2025 Fall"},
            analysis_status="READY",
        )

        artifact_no_grades = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=cls.advisor,
            file=ContentFile(
                _pdf_bytes(
                    [
                        "Student No : RF1-002 Department : Engineering",
                        f"Student Name : No Grades Student Specialization : {SPEC}",
                    ]
                ),
                name="RF1-002.pdf",
            ),
            original_name="RF1-002.pdf",
            metadata={"student_id": "RF1-002"},
        )
        cls.student_no_grades = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="RF1-002",
            student_name="No Grades Student",
            specialization=SPEC,
            academic_level="Advanced Diploma",
            level="Advanced Diploma",
            status_code="ACTIVE",
            semester_gpa="0.0",
            cumulative_gpa="0.0",
            level_gpa="0.0",
            current_semester_label="2026 Fall",
            latest_transcript_artifact=artifact_no_grades,
            transcript_summary_json={"program": SPEC, "latest_semester": "2025 Fall"},
            analysis_status="READY",
        )

    def tearDown(self):
        CPC.objects.filter(plan=self.plan, course=self.c_r1).update(display_order=1)
        CPC.objects.filter(plan=self.plan, course=self.c_r2).update(display_order=2)
        CPC.objects.filter(plan=self.plan, course=self.c_r3).update(display_order=3)

    def _run_rules_first_for(self, student: AdvisingStudentProfile, simulation_overrides: dict | None):
        evaluate_student_profile(student=student, persist=True)
        eval_run = get_latest_evaluation_run(student=student)
        self.assertIsNotNone(eval_run)
        context = AdvisingContextBuilder().build(
            student=student,
            simulation_overrides=simulation_overrides or None,
        )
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

    def _run_rules_first(self, simulation_overrides: dict | None):
        return self._run_rules_first_for(self.student, simulation_overrides)

    def test_mixing_at_level_gpa_three_point_zero_applies_fifteen_credit_band(self):
        data = self._run_rules_first(
            {
                "specialization": SPEC,
                "academic_level": "Advanced Diploma",
                "override_attempts": [
                    {
                        "course_code": "RFAD1100",
                        "course_title": "AD R1",
                        "credit_hours": Decimal("3"),
                        "grade": "B",
                        "passed": True,
                        "failed": False,
                        "withdrawn": False,
                        "semester_label": "2025 Fall",
                        "points": Decimal("3.0"),
                    },
                ],
            }
        )
        pre = (data.get("candidate_summary") or {}).get("projection_rules_engine") or {}
        self.assertEqual(pre.get("mode"), "MIXING_ELIGIBLE")
        self.assertEqual(pre.get("max_credits_applied"), "15")
        self.assertEqual(pre.get("max_courses_applied"), 5)
        mix = (data.get("candidate_summary") or {}).get("mixing_cap") or {}
        self.assertEqual(mix.get("mixing_cap"), 5)

    def test_mixing_at_level_gpa_two_point_nine_nine_applies_twelve_credit_band(self):
        data = self._run_rules_first(
            {
                "specialization": SPEC,
                "academic_level": "Advanced Diploma",
                "override_attempts": [
                    {
                        "course_code": "RFAD1100",
                        "course_title": "AD R1",
                        "credit_hours": Decimal("3"),
                        "grade": "B-",
                        "passed": True,
                        "failed": False,
                        "withdrawn": False,
                        "semester_label": "2025 Fall",
                        "points": Decimal("2.7"),
                    },
                ],
            }
        )
        pre = (data.get("candidate_summary") or {}).get("projection_rules_engine") or {}
        self.assertEqual(pre.get("max_credits_applied"), "12")
        self.assertEqual(pre.get("max_courses_applied"), 4)

    def test_mixing_orders_current_level_before_next_level(self):
        data = self._run_rules_first(
            {
                "specialization": SPEC,
                "academic_level": "Advanced Diploma",
                "override_attempts": [
                    {
                        "course_code": "RFAD1100",
                        "course_title": "AD R1",
                        "credit_hours": Decimal("3"),
                        "grade": "B",
                        "passed": True,
                        "failed": False,
                        "withdrawn": False,
                        "semester_label": "2025 Fall",
                        "points": Decimal("3.0"),
                    },
                ],
            }
        )
        codes = [p["course_code"] for p in data.get("predicted_courses") or []]
        self.assertIn("RFAD1200", codes)
        self.assertIn("RFBH2100", codes)
        self.assertLess(codes.index("RFAD1200"), codes.index("RFBH2100"))
        next_rows = [p for p in data["predicted_courses"] if p.get("source_bucket") == StudentProjectionItem.SOURCE_NEXT_LEVEL]
        self.assertTrue(any(r["course_code"] == "RFBH2100" for r in next_rows))

    def test_prerequisite_missing_blocks_course(self):
        CPC.objects.filter(plan=self.plan, course=self.c_r2).update(display_order=1)
        CPC.objects.filter(plan=self.plan, course=self.c_r1).update(display_order=2)
        CPC.objects.filter(plan=self.plan, course=self.c_r3).update(display_order=3)
        data = self._run_rules_first_for(
            self.student_no_grades,
            {
                "specialization": SPEC,
                "academic_level": "Advanced Diploma",
                "override_attempts": [],
            },
        )
        blocked = data.get("blocked_courses") or []
        self.assertTrue(
            any(
                b.get("course_code") == "RFAD1200"
                and b.get("block_reason_code") == StudentProjectionExclusion.REASON_BLOCKED_PREREQUISITE
                for b in blocked
            )
        )
        tags = next(
            (b.get("advisor_reason_tags") for b in blocked if b.get("course_code") == "RFAD1200"),
            [],
        )
        self.assertIn("deferred_prerequisite", tags)

    def test_prerequisite_satisfied_by_current_registration(self):
        data = self._run_rules_first_for(
            self.student_no_grades,
            {
                "specialization": SPEC,
                "academic_level": "Advanced Diploma",
                "override_attempts": [],
                "currently_registered_codes": ["RFAD1100"],
            },
        )
        codes = {p["course_code"] for p in data.get("predicted_courses") or []}
        self.assertIn("RFAD1200", codes)

    def test_predicted_rows_include_advisor_reason_tags(self):
        data = self._run_rules_first(
            {
                "specialization": SPEC,
                "academic_level": "Advanced Diploma",
                "override_attempts": [
                    {
                        "course_code": "RFAD1100",
                        "course_title": "AD R1",
                        "credit_hours": Decimal("3"),
                        "grade": "B",
                        "passed": True,
                        "failed": False,
                        "withdrawn": False,
                        "semester_label": "2025 Fall",
                        "points": Decimal("3.0"),
                    },
                ],
            }
        )
        for row in data.get("predicted_courses") or []:
            self.assertIsInstance(row.get("advisor_reason_tags"), list)
            self.assertGreater(len(row["advisor_reason_tags"]), 0)
