"""
Curriculum plan course_type_name integrity: audit/repair command and Projection Engine v2 behavior.
"""

from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.db.models import Q
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from apps.advising.curriculum_course_type_integrity import (
    OFFICIAL_COURSE_TYPE_NAMES,
    audit_curriculum_plan,
    collect_curriculum_course_type_issues,
    is_official_course_type_name,
    repair_curriculum_plan_course_types_from_canonical,
    validate_course_type_name_value,
)
from apps.advising.computer_engineering_canonical_apply import apply_computer_engineering_canonical_patch
from apps.advising.data.computer_engineering_canonical import (
    COMPUTER_ENGINEERING_CANONICAL_ROWS,
    COMPUTER_ENGINEERING_SPECIALIZATION,
)
from apps.advising.evaluation_persistence import evaluate_student_profile, get_latest_evaluation_run
from apps.advising.evaluation_resolvers import AdvisingContextBuilder
from apps.advising.models import AdvisingStudentProfile, CurriculumPlan, CurriculumPlanCourse as CPC
from apps.advising.projection_engine import ProjectionEngineConfig, _projection_simulation_items
from apps.advising.projection_engine_v2 import generate_projection_engine_v2
from apps.advising.projection_services import get_projection_settings
from apps.advising.models import ProjectionRun, StudentProjectionExclusion
from apps.artifacts.models import Artifact
from apps.catalog.models import Course
from reportlab.pdfgen import canvas

User = get_user_model()


def _pdf_bytes(lines: list[str]) -> bytes:
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer)
    y = 800
    for line in lines:
        pdf.drawString(72, y, line)
        y -= 18
    pdf.save()
    return buffer.getvalue()


class AuditAndRepairCommandLogicTests(TestCase):
    """Materialize a CE 2026 plan from canonical rows, then intentionally corrupt types for audit/repair."""

    @classmethod
    def setUpTestData(cls):
        role, _ = Role.objects.get_or_create(key="LECTURER_CE_AUDIT", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(username="ce_audit_adv", email="ce_audit@test.invalid", password="x")
        StaffProfile.objects.create(
            user=cls.advisor,
            name="CE Audit",
            email=cls.advisor.email,
            role=role,
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        cls.plan, _ = CurriculumPlan.objects.get_or_create(
            specialization=COMPUTER_ENGINEERING_SPECIALIZATION,
            curriculum_version="2026",
            defaults={
                "title": "Computer Engineering · 2026 (audit test)",
                "active": True,
                "created_by": cls.advisor,
                "updated_by": cls.advisor,
            },
        )
        apply_computer_engineering_canonical_patch(active_only=False, curriculum_version="2026")

    def setUp(self):
        self.pc_unen = CPC.objects.filter(plan=self.plan).filter(
            Q(course__code="UNEN3104") | Q(planned_course_code="UNEN3104")
        ).first()
        self.pc_egco = CPC.objects.filter(plan=self.plan).filter(
            Q(course__code="EGCO3130") | Q(planned_course_code="EGCO3130")
        ).first()
        self.assertIsNotNone(self.pc_unen)
        self.assertIsNotNone(self.pc_egco)

    def test_audit_detects_invalid_course_types(self):
        CPC.objects.filter(pk=self.pc_unen.pk).update(course_type_name="Support")
        CPC.objects.filter(pk=self.pc_egco.pk).update(course_type_name="Specialization")
        self.pc_unen.refresh_from_db()
        self.pc_egco.refresh_from_db()
        r = audit_curriculum_plan(self.plan)
        stored = {row.get("stored") for row in r.invalid_rows if row.get("issue") == "invalid_course_type_name"}
        self.assertIn("Support", stored)
        self.assertIn("Specialization", stored)

    def test_repair_aligns_to_canonical_unen_and_egco(self):
        CPC.objects.filter(pk=self.pc_unen.pk).update(course_type_name="Support")
        CPC.objects.filter(pk=self.pc_egco.pk).update(course_type_name="Specialization")
        res = repair_curriculum_plan_course_types_from_canonical(self.plan, dry_run=False)
        self.assertGreater(res.updated, 0)
        self.pc_unen.refresh_from_db()
        self.pc_egco.refresh_from_db()
        self.assertEqual(self.pc_unen.course_type_name, CPC.COURSE_TYPE_NAME_UNIVERSITY)
        self.assertEqual(self.pc_egco.course_type_name, CPC.COURSE_TYPE_NAME_DEPARTMENT)
        r2 = audit_curriculum_plan(self.plan)
        for row in r2.invalid_rows:
            self.assertNotIn(row.get("stored"), {"Support", "Specialization", "Foundation"})

    def test_audit_does_not_flag_math2110_as_unresolved(self):
        r = audit_curriculum_plan(self.plan)
        self.assertNotIn("MATH2110", r.unresolved_codes)
        self.assertNotIn("MATH2100", r.unresolved_codes)

    def test_canonical_includes_math2110_for_computer_engineering(self):
        codes = {r.code for r in COMPUTER_ENGINEERING_CANONICAL_ROWS}
        self.assertIn("MATH2110", codes)
        self.assertNotIn("MATH2100", codes)


class CEPlanMath2110EngineV2Tests(TestCase):
    """Computer Engineering 2026 plan: MATH2110 College row; registered MATH2110 not re-predicted."""

    @classmethod
    def setUpTestData(cls):
        role, _ = Role.objects.get_or_create(key="LECTURER_CE_M2110", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(username="ce_m2110_adv", email="ce_m2110@test.invalid", password="x")
        StaffProfile.objects.create(
            user=cls.advisor,
            name="CE M2110",
            email=cls.advisor.email,
            role=role,
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        cls.plan, _ = CurriculumPlan.objects.get_or_create(
            specialization=COMPUTER_ENGINEERING_SPECIALIZATION,
            curriculum_version="2026",
            defaults={
                "title": "Computer Engineering · 2026 (MATH2110 v2)",
                "active": True,
                "created_by": cls.advisor,
                "updated_by": cls.advisor,
            },
        )
        apply_computer_engineering_canonical_patch(active_only=False, curriculum_version="2026")
        cls.pc_math = (
            CPC.objects.filter(plan=cls.plan)
            .filter(Q(course__code="MATH2110") | Q(planned_course_code="MATH2110"))
            .first()
        )

        art = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=cls.advisor,
            file=ContentFile(
                _pdf_bytes(
                    [
                        "Student No : CE-M2110-1 Department : Engineering",
                        f"Student Name : CE Calc Student Specialization : {COMPUTER_ENGINEERING_SPECIALIZATION}",
                        "Semester : 2025 Fall",
                        "UNEN1203 X 3 A 4.0 P",
                    ]
                ),
                name="ce_m2110.pdf",
            ),
            original_name="ce_m2110.pdf",
            metadata={"student_id": "CE-M2110-1"},
        )
        cls.student = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="CE-M2110-1",
            student_name="CE Calc Student",
            specialization=COMPUTER_ENGINEERING_SPECIALIZATION,
            academic_level="Diploma Second Year",
            level="Diploma Second Year",
            cumulative_gpa="2.60",
            level_gpa="2.92",
            latest_transcript_artifact=art,
            transcript_summary_json={"program": COMPUTER_ENGINEERING_SPECIALIZATION},
            analysis_status="READY",
        )

    def test_math2110_plan_row_is_college_official_type(self):
        self.assertIsNotNone(self.pc_math)
        self.assertEqual(self.pc_math.course_type_name, CPC.COURSE_TYPE_NAME_COLLEGE)

    def test_v2_does_not_predict_registered_math2110(self):
        evaluate_student_profile(student=self.student, persist=True)
        eval_run = get_latest_evaluation_run(student=self.student)
        ctx = AdvisingContextBuilder().build(
            student=self.student,
            simulation_overrides={"currently_registered_codes": ["MATH2110"]},
        )
        items_snapshot = list(eval_run.items.all())
        proj_snap = _projection_simulation_items(self.student, ctx) or items_snapshot
        data = generate_projection_engine_v2(
            student=self.student,
            settings=get_projection_settings(),
            cfg=ProjectionEngineConfig(target_term=ProjectionRun.TERM_ANY),
            context=ctx,
            evaluation_run=eval_run,
            items_snapshot=items_snapshot,
            projection_items_snapshot=proj_snap,
        )
        predicted = {row["course_code"] for row in data.get("predicted_courses") or []}
        self.assertNotIn("MATH2110", predicted)
        self.assertNotIn("MATH2100", predicted)
        rules_rows = (data.get("candidate_summary") or {}).get("rules_first_level_rows") or []
        canonical_codes = {r.get("canonical_course_code") for r in rules_rows}
        self.assertNotIn("MATH2100", canonical_codes)
        m2110_rows = [r for r in rules_rows if r.get("canonical_course_code") == "MATH2110"]
        self.assertTrue(m2110_rows)
        self.assertEqual(m2110_rows[0].get("course_state"), "registered")


class OfficialCourseTypeValidationTests(TestCase):
    def test_validate_rejects_legacy_strings(self):
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            validate_course_type_name_value("Support")


class ProjectionIntegrityWarningsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role, _ = Role.objects.get_or_create(key="LECTURER_CTI2", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(username="cti2_adv", email="cti2@test.invalid", password="x")
        StaffProfile.objects.create(
            user=cls.advisor,
            name="CTI2",
            email=cls.advisor.email,
            role=role,
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        cls.spec = "CTI Integrity Projection"
        cls.plan = CurriculumPlan.objects.create(
            specialization=cls.spec,
            curriculum_version="2026",
            title="CTI2",
            active=True,
            created_by=cls.advisor,
            updated_by=cls.advisor,
        )
        cls.co = Course.objects.create(code="BAD3100", title="Bad Row", credit_hours=3, specialization=cls.spec, unit="EECE")
        CPC.objects.create(
            plan=cls.plan,
            course=cls.co,
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name="Support",
            requirement_type=CPC.REQUIREMENT_SUPPORT,
            active=True,
            available_for_next_projection_cycle=True,
            display_order=1,
        )
        art = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=cls.advisor,
            file=ContentFile(
                _pdf_bytes(
                    [
                        "Student No : CTI2-1 Department : Engineering",
                        f"Student Name : X Specialization : {cls.spec}",
                        "Semester : 2025 Fall",
                        "UNEN1203 X 3 A 4.0 P",
                    ]
                ),
                name="cti2.pdf",
            ),
            original_name="cti2.pdf",
            metadata={"student_id": "CTI2-1"},
        )
        cls.student = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="CTI2-1",
            student_name="CTI2 Student",
            specialization=cls.spec,
            academic_level="Advanced Diploma",
            level="Advanced Diploma",
            cumulative_gpa="2.60",
            level_gpa="2.92",
            latest_transcript_artifact=art,
            transcript_summary_json={"program": cls.spec},
            analysis_status="READY",
        )

    def test_collect_issues_lists_invalid_rows(self):
        ctx = AdvisingContextBuilder().build(student=self.student)
        msgs = collect_curriculum_course_type_issues(list(ctx.curriculum_courses or []))
        self.assertTrue(any("Support" in m or "Invalid curriculum course type" in m for m in msgs))

    def test_projection_warns_and_blocked_lists_invalid_row(self):
        evaluate_student_profile(student=self.student, persist=True)
        eval_run = get_latest_evaluation_run(student=self.student)
        ctx = AdvisingContextBuilder().build(student=self.student)
        items_snapshot = list(eval_run.items.all())
        proj_snap = _projection_simulation_items(self.student, ctx) or items_snapshot
        data = generate_projection_engine_v2(
            student=self.student,
            settings=get_projection_settings(),
            cfg=ProjectionEngineConfig(target_term=ProjectionRun.TERM_ANY),
            context=ctx,
            evaluation_run=eval_run,
            items_snapshot=items_snapshot,
            projection_items_snapshot=proj_snap,
        )
        wf = data.get("warning_flags") or []
        self.assertTrue(any("Invalid curriculum course type" in w or "BAD3100" in w for w in wf))
        blocked = data.get("blocked_courses") or []
        hit = next((b for b in blocked if b.get("course_code") == "BAD3100"), None)
        self.assertIsNotNone(hit)
        self.assertEqual(hit.get("block_reason_code"), StudentProjectionExclusion.REASON_INVALID_CURRICULUM_COURSE_TYPE)


class OfficialClassificationSanityTests(TestCase):
    def test_official_set_matches_model_constants(self):
        self.assertEqual(len(OFFICIAL_COURSE_TYPE_NAMES), 7)
        self.assertTrue(is_official_course_type_name(CPC.COURSE_TYPE_NAME_UNIVERSITY))
        self.assertTrue(is_official_course_type_name(CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE))
        self.assertFalse(is_official_course_type_name("Support"))
