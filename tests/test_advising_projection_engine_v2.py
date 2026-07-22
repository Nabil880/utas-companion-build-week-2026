"""
Projection Engine v2: active path, curriculum Course Type Name semantics, caps, and obligations.

The active advisor flow uses ``projection_engine.generate_student_projection`` → ``projection_engine_v2.generate_projection_engine_v2``.
"""

from decimal import Decimal
from io import BytesIO
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.evaluation_persistence import evaluate_student_profile, get_latest_evaluation_run
from apps.advising.evaluation_resolvers import AdvisingContextBuilder
from apps.advising.projection_engine import history_passed_course_codes_from_attempts
from apps.advising.models import (
    AdvisingStudentProfile,
    CurriculumPlan,
    CurriculumPlanCourse as CPC,
    ProjectionRun,
    RuleValue,
    StudentCurrentRegistration,
    StudentProjectionExclusion,
    StudentProjectionItem,
)
from apps.advising.policy_registry import DEFAULT_POLICY_PACK_CODE
from apps.advising.policy_services import get_active_policy_version
from apps.advising.projection_course_labels import (
    OFFICIAL_ELECTIVE_COURSE_TYPE_NAMES,
    OFFICIAL_REQUIRED_COURSE_TYPE_NAMES,
    plan_course_row_is_elective_for_projection,
)
from apps.advising.projection_engine import (
    ProjectionEngineConfig,
    canonical_projection_course_code,
    generate_student_projection,
)
from apps.advising.projection_engine_v2 import (
    elective_bucket_key_v2,
    generate_projection_engine_v2,
    is_required_curriculum_row_v2,
    remaining_obligation_count_v2,
)
from apps.advising.projection_rules_engine import (
    cap_params,
    determine_mode,
    generate_rules_first_projection,
    max_elective_slots_for_normalized_level,
)
from apps.advising.projection_engine import _projection_simulation_items
from apps.advising.projection_services import get_projection_settings
from apps.artifacts.models import Artifact
from apps.catalog.models import Course
from django.core.files.base import ContentFile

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


class V2ActivePathTests(TestCase):
    """generate_student_projection must route to Engine v2, not legacy rules-first implementation."""

    def test_generate_student_projection_invokes_engine_v2(self):
        sentinel = {"engine": "v2"}
        student = MagicMock()
        student.latest_transcript_artifact_id = 1
        student.student_id = "MOCK1"
        student.student_name = "Mock"
        student.specialization = "S"
        student.academic_level = "Diploma First Year"
        student.level = "Diploma First Year"
        mock_plan = MagicMock()
        mock_plan.pk = 42
        mock_plan.curriculum_version = "2026"
        mock_plan.updated_at = timezone.now()
        mock_context = MagicMock()
        mock_context.curriculum_plan = mock_plan
        mock_context.curriculum_courses = []
        mock_context.current_level_key = "DIPLOMA"
        mock_context.next_level_key = ""
        mock_context.snapshot_data = {}
        mock_context.latest_attempt_by_course = {}
        mock_context.currently_registered_codes = []
        mock_context.course_attempts = []
        with patch("apps.advising.evaluation_resolvers.AdvisingContextBuilder.build", return_value=mock_context):
            with patch("apps.advising.projection_engine._ensure_baseline_evaluation", return_value=MagicMock(pk=1)):
                with patch(
                    "apps.advising.projection_engine_v2.generate_projection_engine_v2",
                    return_value=sentinel,
                ) as v2:
                    out = generate_student_projection(
                        student=student,
                        settings=get_projection_settings(),
                        engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_ANY),
                    )
        self.assertIs(out, sentinel)
        v2.assert_called_once()

    def test_deprecated_rules_wrapper_calls_same_v2(self):
        """Backward-compat alias should delegate to the same implementation."""
        with patch("apps.advising.projection_engine_v2.generate_projection_engine_v2") as m:
            m.return_value = {"ok": True}
            generate_rules_first_projection(
                student=AdvisingStudentProfile(pk=1),
                settings=get_projection_settings(),
                cfg=ProjectionEngineConfig(target_term=ProjectionRun.TERM_ANY),
                context=AdvisingContextBuilder().build(student=AdvisingStudentProfile(pk=1)),
                evaluation_run=None,
                items_snapshot=[],
                projection_items_snapshot=[],
            )
            m.assert_called_once()


class CourseTypeSemanticsTests(SimpleTestCase):
    def test_university_required_not_elective_bucket(self):
        pc = CPC(
            course_type_name=CPC.COURSE_TYPE_NAME_UNIVERSITY,
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
        )
        self.assertIsNone(elective_bucket_key_v2(pc))
        self.assertTrue(is_required_curriculum_row_v2(pc))

    def test_university_elective_is_elective_not_required(self):
        pc = CPC(
            course_type_name=CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE,
            level_bucket=CPC.LEVEL_BUCKET_DSY,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            requirement_type=CPC.REQUIREMENT_ELECTIVE,
        )
        self.assertEqual(elective_bucket_key_v2(pc), "DSY_UE")
        self.assertFalse(is_required_curriculum_row_v2(pc))

    def test_projection_engine_helpers_align_with_official_sets(self):
        self.assertIn(CPC.COURSE_TYPE_NAME_UNIVERSITY, OFFICIAL_REQUIRED_COURSE_TYPE_NAMES)
        self.assertIn(CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE, OFFICIAL_ELECTIVE_COURSE_TYPE_NAMES)
        pc_univ = CPC(course_type_name=CPC.COURSE_TYPE_NAME_UNIVERSITY, planned_course_code="X", level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA)
        pc_ue = CPC(course_type_name=CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE, planned_course_code="Y", level_bucket=CPC.LEVEL_BUCKET_DSY, semester_in_level=CPC.SEMESTER_IN_LEVEL_1)
        self.assertFalse(plan_course_row_is_elective_for_projection(pc_univ))
        self.assertTrue(plan_course_row_is_elective_for_projection(pc_ue))

    def test_legacy_workbook_support_string_is_not_classified_by_engine_v2(self):
        pc = CPC(
            course_type_name="Support",
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
        )
        self.assertFalse(is_required_curriculum_row_v2(pc))
        self.assertIsNone(elective_bucket_key_v2(pc))


class ElectiveSlotsAndObligationsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role, _ = Role.objects.get_or_create(key="LECTURER_V2SLOT", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(username="v2slot_adv", email="v2slot@test.invalid", password="x")
        StaffProfile.objects.create(
            user=cls.advisor,
            name="V2 Slot",
            email=cls.advisor.email,
            role=role,
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )

    def test_max_slots_by_level(self):
        self.assertEqual(max_elective_slots_for_normalized_level("DIPLOMA"), 0)
        self.assertEqual(max_elective_slots_for_normalized_level("DSY"), 1)
        self.assertEqual(max_elective_slots_for_normalized_level("ADVANCED_DIPLOMA"), 1)
        self.assertEqual(max_elective_slots_for_normalized_level("BACHELOR"), 2)

    def test_remaining_obligations_required_plus_elective_slot(self):
        plan = CurriculumPlan.objects.create(
            specialization="V2 Slot Lab",
            curriculum_version="2026",
            title="v2",
            active=True,
            created_by=self.advisor,
            updated_by=self.advisor,
        )
        ue = Course.objects.create(code="UNEL1", title="UE", credit_hours=3, specialization="V2 Slot Lab", unit="EECE")
        req = Course.objects.create(code="REQ1", title="Req", credit_hours=3, specialization="V2 Slot Lab", unit="EECE")
        rows = [
            CPC(
                plan=plan,
                course=req,
                level_bucket=CPC.LEVEL_BUCKET_DSY,
                semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
                course_type_name=CPC.COURSE_TYPE_NAME_DEPARTMENT,
                requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
                active=True,
                available_for_next_projection_cycle=True,
                display_order=1,
            ),
            CPC(
                plan=plan,
                course=ue,
                level_bucket=CPC.LEVEL_BUCKET_DSY,
                semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
                course_type_name=CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE,
                requirement_type=CPC.REQUIREMENT_ELECTIVE,
                active=True,
                available_for_next_projection_cycle=True,
                display_order=2,
            ),
        ]
        for r in rows:
            r.save()
        n = remaining_obligation_count_v2(rows, passed_codes=set(), registered_codes=set())
        self.assertEqual(n, 2)


class MixingAndCapsTests(SimpleTestCase):
    def test_mixing_mode_thresholds(self):
        self.assertEqual(determine_mode(0), "PROGRESSION")
        self.assertEqual(determine_mode(4), "CURRENT_LEVEL_ONLY")
        self.assertEqual(determine_mode(3), "MIXING_ELIGIBLE")

    def test_mixing_credit_bands(self):
        mx_lo, nc_lo = cap_params(mode="MIXING_ELIGIBLE", probation=False, level_gpa=Decimal("2.99"))
        mx_hi, nc_hi = cap_params(mode="MIXING_ELIGIBLE", probation=False, level_gpa=Decimal("3.00"))
        self.assertEqual(mx_lo, Decimal("12"))
        self.assertEqual(nc_lo, 4)
        self.assertEqual(mx_hi, Decimal("15"))
        self.assertEqual(nc_hi, 5)

    def test_probation_overrides_mixing_band(self):
        mx, _ = cap_params(mode="MIXING_ELIGIBLE", probation=True, level_gpa=Decimal("4.0"))
        self.assertEqual(mx, Decimal("12"))


class V2PayloadIntegrationTests(TestCase):
    """Smoke integration: Engine v2 exposes projection_engine_v2 summary and official types on rows."""

    @classmethod
    def setUpTestData(cls):
        role, _ = Role.objects.get_or_create(key="LECTURER_V2INT", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(username="v2int_adv", email="v2int@test.invalid", password="x")
        StaffProfile.objects.create(
            user=cls.advisor,
            name="V2 Int",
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
            specialization="V2 Integration CE",
            curriculum_version="2026",
            title="V2 Int",
            active=True,
            created_by=cls.advisor,
            updated_by=cls.advisor,
        )
        cls.c1 = Course.objects.create(code="EGCO1001", title="A", credit_hours=3, specialization="V2 Integration CE", unit="EECE")
        cls.c2 = Course.objects.create(code="EGCO1002", title="B", credit_hours=3, specialization="V2 Integration CE", unit="EECE")
        CPC.objects.create(
            plan=cls.plan,
            course=cls.c1,
            level_bucket=CPC.LEVEL_BUCKET_DFY,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name=CPC.COURSE_TYPE_NAME_DEPARTMENT,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
            display_order=1,
        )
        CPC.objects.create(
            plan=cls.plan,
            course=cls.c2,
            level_bucket=CPC.LEVEL_BUCKET_DFY,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name=CPC.COURSE_TYPE_NAME_DEPARTMENT,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
            display_order=2,
        )
        art = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=cls.advisor,
            file=ContentFile(
                _pdf_bytes(
                    [
                        "Student No : V2INT-1 Department : Engineering",
                        "Student Name : V2 Student Specialization : V2 Integration CE",
                        "Semester : 2025 Fall",
                        "EGCO1001 COURSE 3 A 4.0 P",
                    ]
                ),
                name="v2int.pdf",
            ),
            original_name="v2int.pdf",
            metadata={"student_id": "V2INT-1"},
        )
        cls.student = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="V2INT-1",
            student_name="V2 Student",
            specialization="V2 Integration CE",
            academic_level="Diploma First Year",
            level="Diploma First Year",
            cumulative_gpa="3.00",
            level_gpa="3.00",
            latest_transcript_artifact=art,
            transcript_summary_json={"program": "V2 Integration CE"},
            analysis_status="READY",
        )

    def test_candidate_summary_has_projection_engine_v2_block(self):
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
        cs = data.get("candidate_summary") or {}
        self.assertIn("projection_engine_v2", cs)
        self.assertEqual(cs["projection_engine_v2"].get("engine"), "projection_engine_v2")
        for row in cs.get("rules_first_level_rows") or []:
            self.assertIn("course_type_name", row)

    def test_predicted_rows_carry_course_type_and_projection_category(self):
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
        preds = data.get("predicted_courses") or []
        for p in preds:
            self.assertIn("course_type_name", p)
            self.assertIn("projection_category", p)
            self.assertEqual(p.get("recommendation_category"), "projection_engine_v2")

    def test_canonical_code_normalization_stable(self):
        self.assertEqual(canonical_projection_course_code("math2110"), "MATH2110")


class AdvDipUniversityRequiredProjectionTests(TestCase):
    """Advanced Diploma + UNEN3104-style mandatory University row — prerequisite satisfied vs blocked."""

    @classmethod
    def setUpTestData(cls):
        role, _ = Role.objects.get_or_create(key="LECTURER_UNEN_ADV", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(username="unen_adv_adv", email="unen_adv@test.invalid", password="x")
        StaffProfile.objects.create(
            user=cls.advisor,
            name="UNEN Adv",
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
        cls.spec = "V2 Adv Dip UNEN CE"
        cls.plan = CurriculumPlan.objects.create(
            specialization=cls.spec,
            curriculum_version="2026",
            title="UNEN Adv Dip",
            active=True,
            created_by=cls.advisor,
            updated_by=cls.advisor,
        )
        cls.c_unen1203 = Course.objects.create(
            code="UNEN1203", title="Prereq EN", credit_hours=3, specialization=cls.spec, unit="EECE"
        )
        cls.c_unen3104 = Course.objects.create(
            code="UNEN3104", title="Public Speaking", credit_hours=3, specialization=cls.spec, unit="EECE"
        )
        cls.c_egco3130 = Course.objects.create(
            code="EGCO3130", title="Computer Organization", credit_hours=3, specialization=cls.spec, unit="EECE"
        )
        cls.c_egco4110 = Course.objects.create(
            code="EGCO4110", title="Next Level Placeholder", credit_hours=3, specialization=cls.spec, unit="EECE"
        )
        cls.c_math3121 = Course.objects.create(
            code="MATH3121", title="Engineering Mathematics", credit_hours=3, specialization=cls.spec, unit="EECE"
        )
        cls.c_egco3260 = Course.objects.create(
            code="EGCO3260", title="IoT Systems", credit_hours=3, specialization=cls.spec, unit="EECE"
        )
        CPC.objects.create(
            plan=cls.plan,
            course=cls.c_unen3104,
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name=CPC.COURSE_TYPE_NAME_UNIVERSITY,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
            prerequisite_code="UNEN1203",
            corequisite_code="NONE",
            active=True,
            available_for_next_projection_cycle=True,
            display_order=10,
        )
        CPC.objects.create(
            plan=cls.plan,
            course=cls.c_egco3130,
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_2,
            course_type_name=CPC.COURSE_TYPE_NAME_DEPARTMENT,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
            prerequisite_code="",
            corequisite_code="NONE",
            active=True,
            available_for_next_projection_cycle=True,
            display_order=20,
        )
        CPC.objects.create(
            plan=cls.plan,
            course=cls.c_egco4110,
            level_bucket=CPC.LEVEL_BUCKET_BACHELOR,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name=CPC.COURSE_TYPE_NAME_DEPARTMENT,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
            prerequisite_code="",
            corequisite_code="NONE",
            active=True,
            available_for_next_projection_cycle=True,
            display_order=5,
        )
        CPC.objects.create(
            plan=cls.plan,
            course=cls.c_math3121,
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
            requirement_type=CPC.REQUIREMENT_FOUNDATION,
            active=True,
            available_for_next_projection_cycle=True,
            display_order=1,
        )
        CPC.objects.create(
            plan=cls.plan,
            course=cls.c_egco3260,
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_2,
            course_type_name=CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_I,
            requirement_type=CPC.REQUIREMENT_ELECTIVE,
            active=True,
            available_for_next_projection_cycle=True,
            display_order=30,
        )

    def _make_student(self, *, pdf_lines: list[str]) -> AdvisingStudentProfile:
        art = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor,
            file=ContentFile(_pdf_bytes(pdf_lines), name="unen_adv.pdf"),
            original_name="unen_adv.pdf",
            metadata={"student_id": "UNEN-ADV-1"},
        )
        return AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id="UNEN-ADV-1",
            student_name="UNEN Adv Student",
            specialization=self.spec,
            academic_level="Advanced Diploma",
            level="Advanced Diploma",
            cumulative_gpa="2.60",
            level_gpa="2.92",
            latest_transcript_artifact=art,
            transcript_summary_json={"program": self.spec},
            analysis_status="READY",
        )

    def _run_v2(self, student: AdvisingStudentProfile) -> dict:
        evaluate_student_profile(student=student, persist=True)
        eval_run = get_latest_evaluation_run(student=student)
        ctx = AdvisingContextBuilder().build(student=student)
        items_snapshot = list(eval_run.items.all())
        proj_snap = _projection_simulation_items(student, ctx) or items_snapshot
        return generate_projection_engine_v2(
            student=student,
            settings=get_projection_settings(),
            cfg=ProjectionEngineConfig(target_term=ProjectionRun.TERM_ANY),
            context=ctx,
            evaluation_run=eval_run,
            items_snapshot=items_snapshot,
            projection_items_snapshot=proj_snap,
        )

    def _run_v2_with_context(self, student: AdvisingStudentProfile, ctx) -> dict:
        evaluate_student_profile(student=student, persist=True)
        eval_run = get_latest_evaluation_run(student=student)
        items_snapshot = list(eval_run.items.all())
        proj_snap = _projection_simulation_items(student, ctx) or items_snapshot
        return generate_projection_engine_v2(
            student=student,
            settings=get_projection_settings(),
            cfg=ProjectionEngineConfig(target_term=ProjectionRun.TERM_ANY),
            context=ctx,
            evaluation_run=eval_run,
            items_snapshot=items_snapshot,
            projection_items_snapshot=proj_snap,
        )

    def test_unen3104_projects_when_prerequisite_passed_before_mixing_courses(self):
        lines = [
            "Student No : UNEN-ADV-1 Department : Engineering",
            "Student Name : UNEN Adv Student Specialization : V2 Adv Dip UNEN CE",
            "Semester : 2025 Fall",
            "UNEN1203 TECHNICAL WRITING 3 A 4.0 P",
            "MATH3121 ENGINEERING MATHEMATICS 3 B 3.0 P",
            "EGCO3110 NETWORKS 3 B 3.0 P",
            "EGCO3140 DATA STRUCTURES 3 B 3.0 P",
        ]
        student = self._make_student(pdf_lines=lines)
        StudentCurrentRegistration.objects.create(
            profile=student,
            course_code="EGCO3120",
            course_title="Database",
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )
        StudentCurrentRegistration.objects.create(
            profile=student,
            course_code="EGCO3210",
            course_title="OSS Admin",
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )
        StudentCurrentRegistration.objects.create(
            profile=student,
            course_code="EGCO3230",
            course_title="OOP",
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )
        StudentCurrentRegistration.objects.create(
            profile=student,
            course_code="EGCO3260",
            course_title="IoT",
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )
        data = self._run_v2(student)
        predicted = data.get("predicted_courses") or []
        codes = [p["course_code"] for p in predicted]
        self.assertIn("UNEN3104", codes)
        self.assertEqual(predicted[codes.index("UNEN3104")].get("projection_category"), "current_level_required")
        mixing_next = [p for p in predicted if p.get("source_bucket") == StudentProjectionItem.SOURCE_NEXT_LEVEL]
        if mixing_next:
            self.assertLess(codes.index("UNEN3104"), codes.index(mixing_next[0]["course_code"]))
        total_cr = sum(Decimal(str(p.get("credits") or "0")) for p in predicted)
        self.assertGreaterEqual(total_cr, Decimal("3"))

    def test_unen3104_blocked_with_reason_when_prerequisite_not_met(self):
        lines = [
            "Student No : UNEN-ADV-1 Department : Engineering",
            "Student Name : UNEN Adv Student Specialization : V2 Adv Dip UNEN CE",
            "Semester : 2025 Fall",
            "MATH3121 ENGINEERING MATHEMATICS 3 B 3.0 P",
        ]
        student = self._make_student(pdf_lines=lines)
        data = self._run_v2(student)
        predicted_codes = {p["course_code"] for p in (data.get("predicted_courses") or [])}
        self.assertNotIn("UNEN3104", predicted_codes)
        blocked = data.get("blocked_courses") or []
        hit = next((b for b in blocked if b.get("course_code") == "UNEN3104"), None)
        self.assertIsNotNone(hit, msg="UNEN3104 must appear in blocked_courses when prereq missing")
        self.assertEqual(hit.get("block_reason_code"), StudentProjectionExclusion.REASON_BLOCKED_PREREQUISITE)
        self.assertIn("UNEN1203", (hit.get("block_reason_text") or ""))
        self.assertIn("Prerequisite not satisfied", (hit.get("block_reason_text") or ""))
        self.assertIn("approved equivalents", (hit.get("block_reason_text") or "").lower())

    def test_unen3104_projects_when_entw1200_passed_legacy_equivalent(self):
        lines = [
            "Student No : UNEN-ADV-1 Department : Engineering",
            "Student Name : UNEN Adv Student Specialization : V2 Adv Dip UNEN CE",
            "Semester : 2025 Fall",
            "MATH3121 ENGINEERING MATHEMATICS 3 B 3.0 P",
            "ENTW1200 TECHNICAL WRITING II 3 A 4.0 P",
        ]
        student = self._make_student(pdf_lines=lines)
        data = self._run_v2(student)
        codes = [p["course_code"] for p in (data.get("predicted_courses") or [])]
        self.assertIn("UNEN3104", codes)
        for b in data.get("blocked_courses") or []:
            if b.get("course_code") == "UNEN3104":
                self.fail("UNEN3104 should not be prerequisite-blocked when ENTW1200 maps to UNEN1203 pass")

    def test_regression_12j2056_style_passed_egco_and_entw_shape(self):
        """Passed EGCO3130/3240 excluded from predictions; ENTW1200 satisfies UNEN1203 for UNEN3104."""
        co3240, _ = Course.objects.get_or_create(
            code="EGCO3240",
            defaults={
                "title": "Embedded Systems Course",
                "credit_hours": 3,
                "specialization": self.spec,
                "unit": "EECE",
            },
        )
        CPC.objects.create(
            plan=self.plan,
            course=co3240,
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_2,
            course_type_name=CPC.COURSE_TYPE_NAME_DEPARTMENT,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
            prerequisite_code="",
            corequisite_code="NONE",
            active=True,
            available_for_next_projection_cycle=True,
            display_order=25,
        )
        lines = [
            "Student No : 99J90018 Department : Engineering",
            "Student Name : Reg Student Specialization : V2 Adv Dip UNEN CE",
            "Semester : 2025 Fall",
            "MATH3121 ENGINEERING MATHEMATICS 3 B 3.0 P",
            "EGCO3130 COMPUTER ORGANIZATION 3 A 4.0 P",
            "EGCO3240 EMBEDDED SYSTEMS 3 A 4.0 P",
            "ENTW1200 TECHNICAL WRITING II 3 A 4.0 P",
        ]
        student = self._make_student(pdf_lines=lines)
        data = self._run_v2(student)
        predicted = {p["course_code"] for p in (data.get("predicted_courses") or [])}
        self.assertNotIn("EGCO3130", predicted)
        self.assertNotIn("EGCO3240", predicted)
        for b in data.get("blocked_courses") or []:
            if b.get("course_code") == "UNEN3104":
                self.fail("UNEN3104 should not be prerequisite-blocked when ENTW1200 maps to UNEN1203 pass")
        self.assertIn("UNEN3104", predicted)
        cs = data.get("candidate_summary") or {}
        md = (cs.get("projection_engine_v2") or {}).get("mixing_decision") or {}
        self.assertEqual(md.get("projection_mode"), "mixing")
        self.assertIsNotNone(md.get("cap_explanation"))
        opt_dec = Decimal(str(md.get("optimistic_level_gpa_for_mixing") or "0"))
        preds = data.get("predicted_courses") or []
        if opt_dec >= Decimal("3"):
            self.assertLessEqual(len(preds), 5)
        else:
            self.assertLessEqual(len(preds), 4)

    def test_latest_attempt_merges_phys1211_and_phys1220_under_phys1220_identity(self):
        student = self._make_student(
            pdf_lines=[
                "Student No : UNEN-ADV-1 Department : Engineering",
                "Semester : 2026 Spring",
                "MATH3121 ENGINEERING MATHEMATICS 3 B 3.0 P",
            ]
        )
        overrides = [
            {
                "course_code": "PHYS1211",
                "course_title": "Physics 2",
                "credit_hours": "3",
                "grade": "F",
                "passed": False,
                "failed": True,
                "withdrawn": False,
                "semester_label": "2023 Fall",
                "raw_line": "SIM",
            },
            {
                "course_code": "PHYS1220",
                "course_title": "Physics 2 Eng",
                "credit_hours": "3",
                "grade": "B",
                "passed": True,
                "failed": False,
                "withdrawn": False,
                "semester_label": "2024 Fall",
                "raw_line": "SIM",
            },
        ]
        ctx = AdvisingContextBuilder().build(
            student=student,
            simulation_overrides={"override_attempts": overrides},
        )
        self.assertIn("PHYS1220", ctx.latest_attempt_by_course)
        self.assertTrue(ctx.latest_attempt_by_course["PHYS1220"].passed)

    def test_unen3104_projects_when_unen1203_passed_earlier_but_latest_attempt_fails(self):
        """Prereq satisfaction uses any historical pass; latest-attempt pass set can omit the code."""
        base_pdf = [
            "Student No : UNEN-ADV-1 Department : Engineering",
            "Student Name : UNEN Adv Student Specialization : V2 Adv Dip UNEN CE",
            "Semester : 2026 Spring",
            "MATH3121 ENGINEERING MATHEMATICS 3 B 3.0 P",
        ]
        student = self._make_student(pdf_lines=base_pdf)
        overrides = [
            {
                "course_code": "UNEN1203",
                "course_title": "Technical Writing",
                "credit_hours": "3",
                "grade": "C",
                "result_status": "",
                "passed": True,
                "failed": False,
                "withdrawn": False,
                "semester_label": "2023 Fall",
                "raw_line": "SIM_PASS",
            },
            {
                "course_code": "UNEN1203",
                "course_title": "Technical Writing",
                "credit_hours": "3",
                "grade": "F",
                "result_status": "",
                "passed": False,
                "failed": True,
                "withdrawn": False,
                "semester_label": "2025 Fall",
                "raw_line": "SIM_FAIL",
            },
        ]
        ctx = AdvisingContextBuilder().build(
            student=student,
            simulation_overrides={"override_attempts": overrides},
        )
        self.assertIn("UNEN1203", history_passed_course_codes_from_attempts(ctx.course_attempts))
        latest = ctx.latest_attempt_by_course.get("UNEN1203")
        self.assertIsNotNone(latest)
        self.assertFalse(latest.passed)
        data = self._run_v2_with_context(student, ctx)
        codes = [p["course_code"] for p in (data.get("predicted_courses") or [])]
        self.assertIn("UNEN3104", codes)

    def test_unen3104_stays_blocked_when_only_failed_or_withdrawn_unen1203(self):
        student = self._make_student(
            pdf_lines=[
                "Student No : UNEN-ADV-1 Department : Engineering",
                "Student Name : UNEN Adv Student Specialization : V2 Adv Dip UNEN CE",
                "Semester : 2025 Fall",
                "MATH3121 ENGINEERING MATHEMATICS 3 B 3.0 P",
            ]
        )
        overrides = [
            {
                "course_code": "UNEN1203",
                "course_title": "Technical Writing",
                "credit_hours": "3",
                "grade": "W",
                "result_status": "",
                "passed": False,
                "failed": False,
                "withdrawn": True,
                "semester_label": "2024 Fall",
                "raw_line": "SIM_W",
            },
        ]
        ctx = AdvisingContextBuilder().build(
            student=student,
            simulation_overrides={"override_attempts": overrides},
        )
        self.assertNotIn("UNEN1203", history_passed_course_codes_from_attempts(ctx.course_attempts))
        evaluate_student_profile(student=student, persist=True)
        eval_run = get_latest_evaluation_run(student=student)
        items_snapshot = list(eval_run.items.all())
        proj_snap = _projection_simulation_items(student, ctx) or items_snapshot
        data = generate_projection_engine_v2(
            student=student,
            settings=get_projection_settings(),
            cfg=ProjectionEngineConfig(target_term=ProjectionRun.TERM_ANY),
            context=ctx,
            evaluation_run=eval_run,
            items_snapshot=items_snapshot,
            projection_items_snapshot=proj_snap,
        )
        self.assertNotIn("UNEN3104", {p["course_code"] for p in (data.get("predicted_courses") or [])})

    def test_unen3104_projects_after_failed_then_passed_unen1203(self):
        student = self._make_student(
            pdf_lines=[
                "Student No : UNEN-ADV-1 Department : Engineering",
                "Student Name : UNEN Adv Student Specialization : V2 Adv Dip UNEN CE",
                "Semester : 2026 Spring",
                "MATH3121 ENGINEERING MATHEMATICS 3 B 3.0 P",
            ]
        )
        overrides = [
            {
                "course_code": "UNEN1203",
                "course_title": "Technical Writing",
                "credit_hours": "3",
                "grade": "F",
                "passed": False,
                "failed": True,
                "withdrawn": False,
                "semester_label": "2024 Fall",
                "raw_line": "SIM",
            },
            {
                "course_code": "UNEN1203",
                "course_title": "Technical Writing",
                "credit_hours": "3",
                "grade": "B",
                "passed": True,
                "failed": False,
                "withdrawn": False,
                "semester_label": "2025 Spring",
                "raw_line": "SIM",
            },
        ]
        ctx = AdvisingContextBuilder().build(
            student=student,
            simulation_overrides={"override_attempts": overrides},
        )
        data = self._run_v2_with_context(student, ctx)
        self.assertIn(
            "UNEN3104",
            [p["course_code"] for p in (data.get("predicted_courses") or [])],
        )

    def test_unen3104_prerequisite_satisfied_by_registered_unen1203(self):
        student = self._make_student(
            pdf_lines=[
                "Student No : UNEN-ADV-1 Department : Engineering",
                "Student Name : UNEN Adv Student Specialization : V2 Adv Dip UNEN CE",
                "Semester : 2025 Fall",
                "MATH3121 ENGINEERING MATHEMATICS 3 B 3.0 P",
            ]
        )
        StudentCurrentRegistration.objects.create(
            profile=student,
            course_code="UNEN1203",
            course_title="Technical Writing",
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )
        data = self._run_v2(student)
        self.assertIn(
            "UNEN3104",
            [p["course_code"] for p in (data.get("predicted_courses") or [])],
        )

    def test_rules_first_level_passed_row_uses_latest_attempt_not_history_pass(self):
        """UI/list completion stays latest-attempt; prerequisite logic is tested separately."""
        student = self._make_student(
            pdf_lines=[
                "Student No : UNEN-ADV-1 Department : Engineering",
                "Student Name : UNEN Adv Student Specialization : V2 Adv Dip UNEN CE",
                "Semester : 2026 Spring",
            ]
        )
        overrides = [
            {
                "course_code": "MATH3121",
                "course_title": "Math",
                "credit_hours": "3",
                "grade": "B",
                "passed": True,
                "failed": False,
                "withdrawn": False,
                "semester_label": "2023 Fall",
                "raw_line": "SIM",
            },
            {
                "course_code": "MATH3121",
                "course_title": "Math",
                "credit_hours": "3",
                "grade": "F",
                "passed": False,
                "failed": True,
                "withdrawn": False,
                "semester_label": "2025 Fall",
                "raw_line": "SIM",
            },
        ]
        ctx = AdvisingContextBuilder().build(
            student=student,
            simulation_overrides={"override_attempts": overrides},
        )
        self.assertIn("MATH3121", history_passed_course_codes_from_attempts(ctx.course_attempts))
        data = self._run_v2_with_context(student, ctx)
        rows = (data.get("candidate_summary") or {}).get("rules_first_level_rows") or []
        math_row = next((r for r in rows if r.get("canonical_course_code") == "MATH3121"), None)
        self.assertIsNotNone(math_row)
        self.assertNotEqual(math_row.get("course_state"), "passed")

    def test_regression_adv_dip_shape_unen3104_included_in_projected_credits(self):
        lines = [
            "Student No : UNEN-ADV-1 Department : Engineering",
            "Student Name : UNEN Adv Student Specialization : V2 Adv Dip UNEN CE",
            "Semester : 2025 Fall",
            "UNEN1203 TECHNICAL WRITING 3 A 4.0 P",
            "MATH3121 ENGINEERING MATHEMATICS 3 B 3.0 P",
            "EGCO3110 NETWORKS 3 B 3.0 P",
            "EGCO3140 DATA STRUCTURES 3 B 3.0 P",
        ]
        student = self._make_student(pdf_lines=lines)
        for code, title in (
            ("EGCO3120", "Database"),
            ("EGCO3210", "OSS Admin"),
            ("EGCO3230", "OOP"),
            ("EGCO3260", "IoT"),
        ):
            StudentCurrentRegistration.objects.create(
                profile=student,
                course_code=code,
                course_title=title,
                section="1",
                session_slots=1,
                term_label="2026 Spring",
            )
        data = self._run_v2(student)
        predicted = data.get("predicted_courses") or []
        codes = [p["course_code"] for p in predicted]
        self.assertIn("UNEN3104", codes)
        unen_row = next((p for p in predicted if p.get("course_code") == "UNEN3104"), None)
        self.assertIsNotNone(unen_row)
        self.assertEqual(Decimal(str(unen_row.get("credits") or "0")), Decimal("3"))
        total_cr = sum(Decimal(str(p.get("credits") or "0")) for p in predicted)
        self.assertGreaterEqual(total_cr, Decimal("3"))


class AvailabilityWarningTests(SimpleTestCase):
    def test_engine_v2_module_importable(self):
        import apps.advising.projection_engine_v2 as v2

        self.assertTrue(hasattr(v2, "generate_projection_engine_v2"))
