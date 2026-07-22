from io import BytesIO
from decimal import Decimal
import unittest
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.evaluation_persistence import get_latest_evaluation_run
from apps.advising.evaluation_resolvers import AdvisingContextBuilder
from apps.advising.models import (
    AdvisingStudentProfile,
    CourseAdvisingMeta,
    CurriculumPlan,
    CurriculumPlanCourse,
    ProjectionOverrideLog,
    ProjectionRun,
    ProjectionRunSubmission,
    RegistrarProjectionRequest,
    RuleValue,
    StudentCurrentRegistration,
    StudentProjection,
    StudentProjectionExclusion,
    StudentProjectionItem,
)
from apps.advising.policy_registry import DEFAULT_POLICY_PACK_CODE
from apps.advising.policy_services import get_active_policy_version
from apps.advising.projection_engine import ProjectionEngineConfig, generate_student_projection
from apps.advising.projection_pdf_reports import build_advisor_matrix_pdf_bytes, build_registrar_demand_pdf_bytes
from apps.advising.curriculum_catalog_link import materialize_stub_plan_course_rows
from apps.advising.management.commands.seed_eece_curriculum_plans import requirement_type_for_row
from apps.advising.projection_review_presentation import (
    build_projection_matrix_presentation,
    build_projection_run_student_cards,
    build_registrar_demand_rows,
)
from apps.advising.projection_services import (
    aggregate_accepted_projection_submissions,
    aggregate_projection_run,
    aggregate_projection_run_registrar,
    apply_projection_override,
    build_student_course_matrix,
    current_projection_context_for_user,
    export_projection_run_aggregated_xlsx,
    export_projection_run_detailed_xlsx,
    enrich_projection_for_display,
    export_projection_run_matrix_xlsx,
    generate_projection_run,
    get_projection_run_for_advisor,
    get_projection_settings,
    latest_projection_run_for_advisor,
    mark_projection_staleness,
    run_dashboard_summary,
    update_projection_review_status,
)
from apps.artifacts.models import Artifact
from apps.catalog.models import AcademicTermSequence, Course


User = get_user_model()


def _pdf_bytes(lines):
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer)
    y = 800
    for line in lines:
        pdf.drawString(72, y, line)
        y -= 18
    pdf.save()
    return buffer.getvalue()


class AdvisingProjectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        lecturer_role = Role.objects.create(key="LECTURER_PROJECTION", name="Lecturer")
        registrar_role, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        dept_registrar_role, _ = Role.objects.get_or_create(key="DEPT_REGISTRAR", defaults={"name": "Department Registrar"})
        cls.advisor = User.objects.create_user(
            username="projection_advisor",
            email="projection@example.com",
            password="projection-pass",
            first_name="Projection",
            last_name="Advisor",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Projection Advisor",
            email=cls.advisor.email,
            role=lecturer_role,
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        cls.registrar = User.objects.create_user(
            username="projection_registrar",
            email="projection_registrar@example.com",
            password="projection-registrar-pass",
            first_name="Projection",
            last_name="Registrar",
        )
        StaffProfile.objects.create(
            user=cls.registrar,
            name="Projection Registrar",
            email=cls.registrar.email,
            role=registrar_role,
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        cls.department_registrar = User.objects.create_user(
            username="projection_department_registrar",
            email="projection_department_registrar@example.com",
            password="projection-department-registrar-pass",
            first_name="Department",
            last_name="Registrar",
        )
        StaffProfile.objects.create(
            user=cls.department_registrar,
            name="Projection Department Registrar",
            email=cls.department_registrar.email,
            role=dept_registrar_role,
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        cls.other_advisor = User.objects.create_user(
            username="projection_other",
            email="projection_other@example.com",
            password="projection-other-pass",
            first_name="Other",
            last_name="Advisor",
        )
        StaffProfile.objects.create(
            user=cls.other_advisor,
            name="Other Advisor",
            email=cls.other_advisor.email,
            role=lecturer_role,
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        cls.policy = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        RuleValue.objects.filter(policy_version=cls.policy, rule_definition__group__code="english_progression").update(
            json_value={
                "scope_label": "General progression",
                "minimum_credits_for_progression": 3,
                "minimum_cumulative_gpa": 2.00,
                "english_requirement_type": "NONE",
            },
            needs_review=False,
        )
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
        RuleValue.objects.filter(
            policy_version=cls.policy,
            rule_definition__group__code="level_mixing",
            from_level="DIPLOMA",
            to_level="ADVANCED_DIPLOMA",
        ).update(
            json_value={"allowed": False, "minimum_gpa": 2.0},
            needs_review=False,
        )

        settings = get_projection_settings()
        settings.minimum_target_credits = 3
        settings.normal_target_credits = 6
        settings.upper_caution_credits = 6
        settings.save()

        cls.course_foundation = Course.objects.create(code="EGCO1110", title="Engineering Foundations", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        cls.course_failed = Course.objects.create(code="EGCO1120", title="Circuit Theory", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        cls.course_next = Course.objects.create(code="EGCO2210", title="Computer Networks", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        cls.course_blocked = Course.objects.create(code="EGCO2220", title="Embedded Systems", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        cls.course_not_offered = Course.objects.create(code="EGCO2230", title="Signals", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        cls.course_extra = Course.objects.create(code="MATH2110", title="Calculus II", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        cls.course_next.prerequisites.add(cls.course_foundation)
        cls.course_blocked.prerequisites.add(cls.course_next)

        for course, fall, spring in [
            (cls.course_foundation, True, True),
            (cls.course_failed, True, True),
            (cls.course_next, True, True),
            (cls.course_blocked, True, True),
            (cls.course_not_offered, False, True),
            (cls.course_extra, True, True),
        ]:
            CourseAdvisingMeta.objects.create(course=course, offered_in_fall=fall, offered_in_spring=spring, theory_practical_pairing_group="NETPAIR" if course == cls.course_next else "")
        CourseAdvisingMeta.objects.filter(course=cls.course_blocked).update(theory_practical_pairing_group="NETPAIR")

        cls.plan = CurriculumPlan.objects.create(
            specialization="Computer Engineering",
            curriculum_version="2026",
            title="CE 2026",
            active=True,
            created_by=cls.advisor,
            updated_by=cls.advisor,
        )
        CurriculumPlanCourse.objects.create(plan=cls.plan, course=cls.course_foundation, level_bucket="Diploma", semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1, recommended_semester="Semester 1", requirement_type=CurriculumPlanCourse.REQUIREMENT_FOUNDATION, display_order=1)
        CurriculumPlanCourse.objects.create(plan=cls.plan, course=cls.course_failed, level_bucket="Diploma", semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1, recommended_semester="Semester 1", requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION, display_order=2)
        CurriculumPlanCourse.objects.create(plan=cls.plan, course=cls.course_next, level_bucket="Advanced Diploma", semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1, recommended_semester="Semester 1", requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION, display_order=3)
        CurriculumPlanCourse.objects.create(plan=cls.plan, course=cls.course_blocked, level_bucket="Advanced Diploma", semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1, recommended_semester="Semester 1", requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION, display_order=4)
        CurriculumPlanCourse.objects.create(plan=cls.plan, course=cls.course_not_offered, level_bucket="Diploma", semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1, recommended_semester="Semester 1", requirement_type=CurriculumPlanCourse.REQUIREMENT_SUPPORT, display_order=5)
        CurriculumPlanCourse.objects.create(plan=cls.plan, course=cls.course_extra, level_bucket="Diploma", semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1, recommended_semester="Semester 1", requirement_type=CurriculumPlanCourse.REQUIREMENT_SUPPORT, display_order=6)

        cls.student_clean = cls._make_profile(
            student_id="12J7001",
            name="Clean Student",
            cumulative_gpa="3.00",
            transcript_lines=[
                "Student No : 12J7001 Department : Engineering",
                "Student Name : Clean Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1110 ENGINEERING FOUNDATIONS 3 B 3.0 P",
                "EGCO1120 CIRCUIT THEORY 3 F 0 F",
            ],
        )
        cls.student_blocked = cls._make_profile(
            student_id="12J7002",
            name="Blocked Student",
            cumulative_gpa="1.80",
            level_gpa="1.80",
            transcript_lines=[
                "Student No : 12J7002 Department : Engineering",
                "Student Name : Blocked Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1110 ENGINEERING FOUNDATIONS 3 C 2.0 P",
            ],
        )

    @classmethod
    def _make_profile(cls, *, student_id, name, cumulative_gpa, transcript_lines, level_gpa=None):
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=cls.advisor,
            file=ContentFile(_pdf_bytes(transcript_lines), name=f"{student_id}.pdf"),
            original_name=f"{student_id}.pdf",
            metadata={"student_id": student_id},
        )
        return AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id=student_id,
            student_name=name,
            specialization="Computer Engineering",
            academic_level="Diploma",
            level="Diploma",
            status_code="ACTIVE",
            semester_gpa="2.40",
            cumulative_gpa=cumulative_gpa,
            level_gpa=level_gpa or cumulative_gpa,
            current_semester_label="2026 Fall",
            latest_transcript_artifact=artifact,
            transcript_summary_json={"program": "Computer Engineering", "latest_semester": "2025 Fall"},
            analysis_status="READY",
        )

    def _login(self):
        self.client.login(username="projection_advisor", password="projection-pass")

    def _login_registrar(self):
        self.client.login(username="projection_registrar", password="projection-registrar-pass")

    def _login_department_registrar(self):
        self.client.login(username="projection_department_registrar", password="projection-department-registrar-pass")

    def _login_other(self):
        self.client.login(username="projection_other", password="projection-other-pass")

    def _open_request(
        self,
        *,
        term=ProjectionRun.TERM_ANY,
        status=RegistrarProjectionRequest.STATUS_OPEN,
        unit="Electrical, Electronics & Computer Engineering",
        department_scope=False,
    ):
        return RegistrarProjectionRequest.objects.create(
            title="Registrar projection request",
            target_academic_year="2026-2027",
            target_term_label=term,
            scope_level=RegistrarProjectionRequest.SCOPE_DEPARTMENT if department_scope else RegistrarProjectionRequest.SCOPE_UNIT,
            target_department="Engineering & Technology" if department_scope else "",
            target_unit="" if department_scope else unit,
            due_date=None,
            note="Submit draft projection demand.",
            status=status,
            created_by=self.registrar,
        )

    def _add_plan_course(
        self,
        *,
        code: str,
        title: str,
        level: str = "Diploma",
        display_order: int = 100,
        recommended_semester: str = "",
        requirement_type: str = CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
        course_type_name: str = "",
        semester_in_level: str = "",
    ):
        course = Course.objects.create(
            code=code,
            title=title,
            credit_hours=3,
            specialization="Computer Engineering",
            unit="EECE",
        )
        CourseAdvisingMeta.objects.create(course=course, offered_in_fall=True, offered_in_spring=True)
        pc_kwargs = {
            "plan": self.plan,
            "course": course,
            "level_bucket": level,
            "recommended_semester": recommended_semester,
            "requirement_type": requirement_type,
            "display_order": display_order,
        }
        if course_type_name:
            pc_kwargs["course_type_name"] = course_type_name
        if semester_in_level:
            pc_kwargs["semester_in_level"] = semester_in_level
        CurriculumPlanCourse.objects.create(**pc_kwargs)
        return course

    def _allow_mixing_without_full_progression(self):
        RuleValue.objects.filter(policy_version=self.policy, rule_definition__group__code="english_progression").update(
            json_value={
                "scope_label": "General progression",
                "current_level": "DIPLOMA",
                "target_level": "ADVANCED_DIPLOMA",
                "rule_kind": "progression",
                "minimum_earned_credit_hours": 99,
                "gpa_basis": "level_cgpa",
                "minimum_gpa": 2.00,
                "english_required": False,
                "english_requirement_type": "none",
                "english_operator": "NONE",
            },
            needs_review=False,
        )
        RuleValue.objects.filter(
            policy_version=self.policy,
            rule_definition__group__code="level_mixing",
            from_level="DIPLOMA",
            to_level="ADVANCED_DIPLOMA",
        ).update(
            json_value={
                "scope_label": "Diploma to Advanced Diploma",
                "allowed": True,
                "gpa_basis": "level_cgpa",
                "minimum_gpa": 2.00,
                "english_required": False,
                "english_requirement_type": "none",
                "english_operator": "NONE",
                "intake_scope": "both",
            },
            needs_review=False,
        )

    def test_generate_projection_run_for_clean_student(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=self.student_clean)
        codes = list(projection.items.filter(included=True).values_list("course__code", flat=True))
        self.assertIn("EGCO1120", codes)

    def test_generate_projection_run_skips_incomplete_profiles_without_specialization(self):
        AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id="INV-SPEC-1",
            student_name="Incomplete",
            specialization="",
            academic_level="Diploma",
            level="Diploma",
            latest_transcript_artifact=None,
            transcript_summary_json={},
            analysis_status="READY",
        )
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        self.assertFalse(run.student_projections.filter(student__student_id="INV-SPEC-1").exists())
        skipped = (run.generation_summary_json or {}).get("profiles_skipped_invalid") or []
        self.assertTrue(any(s.get("student_id") == "INV-SPEC-1" for s in skipped))
        self.assertTrue(run.student_projections.filter(student=self.student_clean).exists())

    def test_failed_course_recovery_is_prioritized(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=self.student_clean)
        first_item = projection.items.filter(included=True).order_by("sort_order").first()
        self.assertEqual(first_item.course.code, "EGCO1120")
        self.assertEqual(first_item.reason_code, "FAILED_REQUIRED_RETAKE")

    def test_legacy_english_gate_exclusion_relabelled_in_display(self):
        """Stored REASON_BLOCKED_ENGLISH_GATE rows are presented as legacy advisory, not active blocks."""
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=self.student_clean)
        projection.exclusions.all().delete()
        StudentProjectionExclusion.objects.create(
            projection=projection,
            course=self.course_foundation,
            course_code=self.course_foundation.code,
            course_title=self.course_foundation.title,
            reason_code=StudentProjectionExclusion.REASON_BLOCKED_ENGLISH_GATE,
            reason_text="Historical record.",
            sort_order=1,
        )
        enriched = enrich_projection_for_display(projection)
        row = enriched.exclusion_rows[0]
        self.assertEqual(row.presentation_reason_title, "English advisory (legacy)")
        self.assertIn("Historical record", row.presentation_reason_detail)
        self.assertIn("advisory-only", row.presentation_reason_detail)

    @unittest.skip("Legacy projection contract; superseded by rules-first engine v2.")
    def test_english_gate_warns_without_blocking_projections(self):
        """English BLOCK must not exclude next-level courses or produce an empty projection."""
        generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        eval_run = get_latest_evaluation_run(student=self.student_clean)
        self.assertIsNotNone(eval_run)
        english_item = eval_run.items.get(rule_code="english_requirement")
        english_item.status = "BLOCK"
        english_item.save(update_fields=["status"])

        settings = get_projection_settings()
        cfg = ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL)
        data = generate_student_projection(student=self.student_clean, settings=settings, engine_config=cfg)

        self.assertGreater(len(data["predicted_courses"]), 0)
        self.assertFalse(
            any(
                b.get("block_reason_code") == StudentProjectionExclusion.REASON_BLOCKED_ENGLISH_GATE
                for b in (data.get("blocked_courses") or [])
            )
        )
        self.assertTrue(
            any(
                isinstance(w, str) and w.startswith(f"{StudentProjectionItem.WARNING_ENGLISH_GATE}:")
                for w in (data.get("warning_flags") or [])
            )
        )
        next_rows = [
            p
            for p in data["predicted_courses"]
            if p.get("source_bucket") == StudentProjectionItem.SOURCE_NEXT_LEVEL
        ]
        if next_rows:
            self.assertTrue(
                all(StudentProjectionItem.WARNING_ENGLISH_GATE in (p.get("warning_codes") or []) for p in next_rows),
                msg="Next-level picks should carry ENGLISH_GATE_WARNING when English is not satisfied.",
            )

    @unittest.skip("Legacy projection contract; superseded by rules-first engine v2.")
    def test_currently_registered_course_not_projected(self):
        """Phase 3: timetable-backed current registration excludes course from default recommendations."""
        StudentCurrentRegistration.objects.create(
            profile=self.student_clean,
            course_code="EGCO1120",
            course_title="Circuit Theory",
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=self.student_clean)
        self.assertFalse(projection.items.filter(course__code="EGCO1120", included=True).exists())
        ex = projection.exclusions.filter(course_code="EGCO1120").first()
        self.assertIsNotNone(ex)
        self.assertEqual(ex.reason_code, StudentProjectionExclusion.REASON_CURRENTLY_REGISTERED)

    @unittest.skip("Legacy projection contract; superseded by rules-first engine v2.")
    def test_current_registration_counts_optimistically_for_projection_progression(self):
        """Projection-only progression treats current registrations as passable transcript attempts."""
        RuleValue.objects.filter(policy_version=self.policy, rule_definition__group__code="english_progression").update(
            json_value={
                "scope_label": "General progression",
                "current_level": "DIPLOMA",
                "target_level": "ADVANCED_DIPLOMA",
                "rule_kind": "progression",
                "minimum_earned_credit_hours": 6,
                "gpa_basis": "overall_cgpa",
                "minimum_gpa": 2.50,
                "english_required": False,
                "english_requirement_type": "none",
                "english_operator": "NONE",
            },
            needs_review=False,
        )
        StudentCurrentRegistration.objects.create(
            profile=self.student_clean,
            course_code="EGCO1120",
            course_title="Circuit Theory",
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )
        self.course_next.prerequisites.add(self.course_failed)

        settings = get_projection_settings()
        data = generate_student_projection(
            student=self.student_clean,
            settings=settings,
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        by_code = {row["course_code"]: row for row in data["predicted_courses"]}
        self.assertIn("EGCO2210", by_code)
        self.assertEqual(by_code["EGCO2210"]["source_bucket"], StudentProjectionItem.SOURCE_NEXT_LEVEL)
        self.assertIn("optimistic treatment of current registrations", by_code["EGCO2210"]["short_reason"])
        self.assertFalse(any(row["course_code"] == "EGCO1120" for row in data["predicted_courses"]))

    def _set_projection_progression_threshold(self, credits: int):
        RuleValue.objects.filter(policy_version=self.policy, rule_definition__group__code="english_progression").update(
            json_value={
                "scope_label": "General progression",
                "current_level": "DIPLOMA",
                "target_level": "ADVANCED_DIPLOMA",
                "rule_kind": "progression",
                "minimum_earned_credit_hours": credits,
                "gpa_basis": "overall_cgpa",
                "minimum_gpa": 2.50,
                "english_required": False,
                "english_requirement_type": "none",
                "english_operator": "NONE",
            },
            needs_review=False,
        )

    def _projection_credit_source_for_registration(self, code: str, threshold: int = 6):
        self._set_projection_progression_threshold(threshold)
        CurriculumPlanCourse.objects.filter(plan=self.plan, requirement_type=CurriculumPlanCourse.REQUIREMENT_SUPPORT).update(active=False)
        StudentCurrentRegistration.objects.create(
            profile=self.student_clean,
            course_code=code,
            course_title=code,
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )
        settings = get_projection_settings()
        data = generate_student_projection(
            student=self.student_clean,
            settings=settings,
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )
        sources = {
            row["course_code"]: row
            for row in data.get("optimistic_registered_credit_sources", [])
        }
        return data, sources[code]

    def test_optimistic_current_registration_catalog_credit_source(self):
        """Catalog course credit hours are preferred for optimistic current-registration simulation."""
        self.course_failed.credit_hours = 4
        self.course_failed.save(update_fields=["credit_hours"])

        data, source = self._projection_credit_source_for_registration("EGCO1120", threshold=7)

        self.assertEqual(source["source_label"], "catalog")
        self.assertEqual(source["credit_hours"], "4")
        self.assertIn("EGCO2210", {row["course_code"] for row in data["predicted_courses"]})

    def test_optimistic_current_registration_curriculum_credit_source(self):
        """Plan mapping can provide projection-only credits without creating catalog truth for the unknown code."""
        mapped_course = Course.objects.create(
            code="MAP9999",
            title="Mapped Credit Carrier",
            credit_hours=5,
            specialization="Computer Engineering",
            unit="EECE",
        )
        CurriculumPlanCourse.objects.create(
            plan=self.plan,
            course=None,
            planned_course_code="CURR9999",
            planned_course_title="Curriculum Only Registered Course",
            equivalent_course=mapped_course,
            level_bucket="Diploma",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SUPPORT,
            display_order=90,
        )

        data, source = self._projection_credit_source_for_registration("CURR9999", threshold=8)

        self.assertEqual(source["source_label"], "curriculum")
        self.assertEqual(source["credit_hours"], "5")
        self.assertFalse(Course.objects.filter(code="CURR9999").exists())
        self.assertIn("EGCO2210", {row["course_code"] for row in data["predicted_courses"]})

    def test_optimistic_current_registration_workbook_credit_source(self):
        """Workbook-imported course metadata is consulted before the default fallback."""
        with patch(
            "apps.advising.projection_engine._projection_workbook_credit_map",
            return_value={"WBK9999": Decimal("4")},
        ):
            data, source = self._projection_credit_source_for_registration("WBK9999", threshold=7)

        self.assertEqual(source["source_label"], "workbook")
        self.assertEqual(source["credit_hours"], "4")
        self.assertFalse(Course.objects.filter(code="WBK9999").exists())
        self.assertIn("EGCO2210", {row["course_code"] for row in data["predicted_courses"]})

    def test_unknown_current_registration_uses_default_three_without_overwriting_baseline_truth(self):
        """Unknown current registrations use fallback 3 for projection only, not catalog or baseline evaluation."""
        data, source = self._projection_credit_source_for_registration("UNKN9999", threshold=6)

        self.assertEqual(source["source_label"], "fallback_default_3")
        self.assertEqual(source["credit_hours"], "3")
        self.assertIn("EGCO2210", {row["course_code"] for row in data["predicted_courses"]})
        self.assertFalse(Course.objects.filter(code="UNKN9999").exists())

        eval_run = get_latest_evaluation_run(student=self.student_clean)
        self.assertFalse(eval_run.simulation_mode)
        self.assertEqual(eval_run.simulation_overrides_json, {})
        progression = eval_run.items.get(rule_code="progression_eligibility")
        self.assertEqual(progression.data_used["earned_credit_hours"], "3")

    def test_earlier_stage_required_current_level_courses_remain_projectable(self):
        CurriculumPlanCourse.objects.filter(plan=self.plan).update(active=False)
        self._add_plan_course(code="CHEM1120", title="Chemistry I", display_order=20)
        self._add_plan_course(code="EGCP1130", title="Engineering Computing", display_order=21)
        self._add_plan_course(code="EGGR1100", title="Engineering Graphics", display_order=22)
        self._add_plan_course(code="EGCO1210", title="Diploma Stage Two Anchor", display_order=30)
        self._add_plan_course(code="EGCO1220", title="Diploma Current Stage Course", display_order=31)
        self._add_plan_course(code="EGCO1310", title="Diploma Next Stage Course", display_order=40)
        student = self._make_profile(
            student_id="12J7100",
            name="Later Stage Diploma",
            cumulative_gpa="3.00",
            transcript_lines=[
                "Student No : 12J7100 Department : Engineering",
                "Student Name : Later Stage Diploma Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1210 DIPLOMA STAGE TWO ANCHOR 3 B 3.0 P",
            ],
        )

        data = generate_student_projection(
            student=student,
            settings=get_projection_settings(),
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        projected = {row["course_code"] for row in data["predicted_courses"]}
        self.assertTrue({"CHEM1120", "EGCP1130", "EGGR1100"} & projected)
        non_projectable = {
            row["course_code"]: row
            for row in data["candidate_summary"]["current_level_completion"]["non_projectable_current_level"]
        }
        self.assertNotIn("CHEM1120", non_projectable)

    @unittest.skip("Legacy projection contract; superseded by rules-first engine v2.")
    def test_stage_filter_preserves_next_level_when_progression_allows(self):
        self._add_plan_course(code="EGCO1210", title="Diploma Stage Two Anchor", display_order=30)
        self._add_plan_course(code="EGCO1220", title="Diploma Current Stage Course", display_order=31)
        student = self._make_profile(
            student_id="12J7101",
            name="Later Stage Progressing",
            cumulative_gpa="3.00",
            transcript_lines=[
                "Student No : 12J7101 Department : Engineering",
                "Student Name : Later Stage Progressing Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1110 ENGINEERING FOUNDATIONS 3 B 3.0 P",
                "EGCO1210 DIPLOMA STAGE TWO ANCHOR 3 B 3.0 P",
            ],
        )
        settings = get_projection_settings()
        settings.upper_caution_credits = 12
        settings.save(update_fields=["upper_caution_credits"])

        data = generate_student_projection(
            student=student,
            settings=settings,
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        projected = {row["course_code"] for row in data["predicted_courses"]}
        self.assertIn("EGCO2210", projected)

    @unittest.skip("Legacy projection contract; superseded by rules-first engine v2.")
    def test_stage_filtered_aggregation_excludes_impossible_early_stage_demand(self):
        self._add_plan_course(code="CHEM1120", title="Chemistry I", display_order=20)
        self._add_plan_course(code="EGCO1210", title="Diploma Stage Two Anchor", display_order=30)
        self._add_plan_course(code="EGCO1220", title="Diploma Current Stage Course", display_order=31)
        advisor = User.objects.create_user(username="stage_advisor", password="stage-pass", email="stage@example.com")
        StaffProfile.objects.create(
            user=advisor,
            name="Stage Advisor",
            email=advisor.email,
            role=Role.objects.get(key="LECTURER_PROJECTION"),
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        student = self._make_profile(
            student_id="12J7102",
            name="Later Stage Aggregate",
            cumulative_gpa="3.00",
            transcript_lines=[
                "Student No : 12J7102 Department : Engineering",
                "Student Name : Later Stage Aggregate Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1210 DIPLOMA STAGE TWO ANCHOR 3 B 3.0 P",
            ],
        )
        student.advisor = advisor
        student.save(update_fields=["advisor"])

        run = generate_projection_run(advisor=advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=student)
        self.assertFalse(projection.items.filter(course__code="CHEM1120", included=True).exists())
        rows = {row["course_code"]: row for row in aggregate_projection_run(run)}
        self.assertNotIn("CHEM1120", rows)

    @unittest.skip("Repeat-to-improve out of scope for rules-first engine v2.")
    def test_repeat_to_improve_remains_analytical_when_optimistic_progression_still_fails(self):
        """If GPA progression remains blocked, passed repeats are analyzed but not projected broadly."""
        RuleValue.objects.filter(policy_version=self.policy, rule_definition__group__code="english_progression").update(
            json_value={
                "scope_label": "General progression",
                "current_level": "DIPLOMA",
                "target_level": "ADVANCED_DIPLOMA",
                "rule_kind": "progression",
                "minimum_earned_credit_hours": 3,
                "gpa_basis": "overall_cgpa",
                "minimum_gpa": 3.50,
                "english_required": False,
                "english_requirement_type": "none",
                "english_operator": "NONE",
            },
            needs_review=False,
        )
        settings = get_projection_settings()
        data = generate_student_projection(
            student=self.student_blocked,
            settings=settings,
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        repeat_rows = [
            row
            for row in data["predicted_courses"]
            if row.get("source_bucket") == StudentProjectionItem.SOURCE_REPEAT_TO_IMPROVE
        ]
        self.assertFalse(repeat_rows)
        repeat_summary = data["candidate_summary"]["repeat_to_improve_analytical_candidates"]
        self.assertTrue(repeat_summary)
        self.assertIn("repeat-to-improve", repeat_summary[0]["reason_text"])
        self.assertTrue(
            any(row["block_reason_code"] == StudentProjectionItem.REASON_REPEAT_TO_IMPROVE for row in data["deferred_courses"])
        )

    def test_repeat_to_improve_stays_analytical_when_progression_is_possible(self):
        data = generate_student_projection(
            student=self.student_clean,
            settings=get_projection_settings(),
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )
        self.assertFalse(
            [row for row in data["predicted_courses"] if row.get("source_bucket") == StudentProjectionItem.SOURCE_REPEAT_TO_IMPROVE]
        )
        self.assertEqual(data["candidate_summary"]["repeat_to_improve_analytical_candidates"], [])

    def test_repeat_to_improve_stays_analytical_when_credit_shortfall_blocks_progression(self):
        RuleValue.objects.filter(policy_version=self.policy, rule_definition__group__code="english_progression").update(
            json_value={
                "scope_label": "General progression",
                "current_level": "DIPLOMA",
                "target_level": "ADVANCED_DIPLOMA",
                "rule_kind": "progression",
                "minimum_earned_credit_hours": 99,
                "gpa_basis": "level_cgpa",
                "minimum_gpa": 3.50,
                "english_required": False,
                "english_requirement_type": "none",
                "english_operator": "NONE",
            },
            needs_review=False,
        )
        data = generate_student_projection(
            student=self.student_blocked,
            settings=get_projection_settings(),
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )
        self.assertFalse(
            [row for row in data["predicted_courses"] if row.get("source_bucket") == StudentProjectionItem.SOURCE_REPEAT_TO_IMPROVE]
        )
        self.assertEqual(data["candidate_summary"]["repeat_to_improve_analytical_candidates"], [])

    @unittest.skip("Repeat-to-improve out of scope for rules-first engine v2.")
    def test_repeat_to_improve_promotes_one_current_stage_low_grade_course(self):
        CurriculumPlanCourse.objects.filter(plan=self.plan).update(active=False)
        repeat_course = self._add_plan_course(code="EGCO1210", title="Diploma Stage Two Anchor", display_order=30)
        student = self._make_profile(
            student_id="12J7103",
            name="Repeat Promotion Student",
            cumulative_gpa="1.80",
            level_gpa="1.80",
            transcript_lines=[
                "Student No : 12J7103 Department : Engineering",
                "Student Name : Repeat Promotion Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1210 DIPLOMA STAGE TWO ANCHOR 3 D 1.0 P",
            ],
        )
        RuleValue.objects.filter(policy_version=self.policy, rule_definition__group__code="english_progression").update(
            json_value={
                "scope_label": "General progression",
                "current_level": "DIPLOMA",
                "target_level": "ADVANCED_DIPLOMA",
                "rule_kind": "progression",
                "minimum_earned_credit_hours": 3,
                "gpa_basis": "level_cgpa",
                "minimum_gpa": 2.00,
                "english_required": False,
                "english_requirement_type": "none",
                "english_operator": "NONE",
            },
            needs_review=False,
        )

        data = generate_student_projection(
            student=student,
            settings=get_projection_settings(),
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        repeat_rows = [row for row in data["predicted_courses"] if row["course_code"] == repeat_course.code]
        self.assertEqual(len(repeat_rows), 1)
        self.assertEqual(repeat_rows[0]["course_state"], "next_semester")
        self.assertEqual(repeat_rows[0]["source_bucket"], StudentProjectionItem.SOURCE_REPEAT_TO_IMPROVE)
        self.assertEqual(repeat_rows[0]["reason_code"], StudentProjectionItem.REASON_REPEAT_TO_IMPROVE)
        self.assertIn("Projected repeat-to-improve", repeat_rows[0]["reason_text"])
        summary = data["candidate_summary"]["repeat_to_improve_analytical_candidates"]
        self.assertEqual(summary[0]["promotion_status"], "promoted")

    @unittest.skip("Repeat-to-improve out of scope for rules-first engine v2.")
    def test_repeat_to_improve_promotion_does_not_bypass_stale_lower_stage_filter(self):
        self._add_plan_course(code="CHEM1120", title="Chemistry I", display_order=20)
        self._add_plan_course(code="EGCO1210", title="Diploma Stage Two Anchor", display_order=30)
        student = self._make_profile(
            student_id="12J7104",
            name="Stale Repeat Student",
            cumulative_gpa="1.80",
            level_gpa="1.80",
            transcript_lines=[
                "Student No : 12J7104 Department : Engineering",
                "Student Name : Stale Repeat Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "CHEM1120 CHEMISTRY I 3 D 1.0 P",
                "EGCO1210 DIPLOMA STAGE TWO ANCHOR 3 B 3.0 P",
            ],
        )
        RuleValue.objects.filter(policy_version=self.policy, rule_definition__group__code="english_progression").update(
            json_value={
                "scope_label": "General progression",
                "current_level": "DIPLOMA",
                "target_level": "ADVANCED_DIPLOMA",
                "rule_kind": "progression",
                "minimum_earned_credit_hours": 3,
                "gpa_basis": "level_cgpa",
                "minimum_gpa": 3.50,
                "english_required": False,
                "english_requirement_type": "none",
                "english_operator": "NONE",
            },
            needs_review=False,
        )

        data = generate_student_projection(
            student=student,
            settings=get_projection_settings(),
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        projected = {row["course_code"] for row in data["predicted_courses"]}
        self.assertNotIn("CHEM1120", projected)
        summary = {
            row["course_code"]: row
            for row in data["candidate_summary"]["repeat_to_improve_analytical_candidates"]
        }
        self.assertEqual(summary["CHEM1120"]["promotion_status"], "analytical_only")

    @unittest.skip("Repeat-to-improve out of scope for rules-first engine v2.")
    def test_aggregation_includes_only_promoted_repeat_to_improve_courses(self):
        CurriculumPlanCourse.objects.filter(plan=self.plan).update(active=False)
        repeat_course = self._add_plan_course(code="EGCO1210", title="Diploma Stage Two Anchor", display_order=30)
        self._add_plan_course(code="CHEM1120", title="Chemistry I", display_order=20)
        advisor = User.objects.create_user(username="repeat_advisor", password="repeat-pass", email="repeat@example.com")
        StaffProfile.objects.create(
            user=advisor,
            name="Repeat Advisor",
            email=advisor.email,
            role=Role.objects.get(key="LECTURER_PROJECTION"),
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        student = self._make_profile(
            student_id="12J7105",
            name="Repeat Aggregate Student",
            cumulative_gpa="1.80",
            level_gpa="1.80",
            transcript_lines=[
                "Student No : 12J7105 Department : Engineering",
                "Student Name : Repeat Aggregate Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "CHEM1120 CHEMISTRY I 3 D 1.0 P",
                "EGCO1210 DIPLOMA STAGE TWO ANCHOR 3 D 1.0 P",
            ],
        )
        student.advisor = advisor
        student.save(update_fields=["advisor"])
        RuleValue.objects.filter(policy_version=self.policy, rule_definition__group__code="english_progression").update(
            json_value={
                "scope_label": "General progression",
                "current_level": "DIPLOMA",
                "target_level": "ADVANCED_DIPLOMA",
                "rule_kind": "progression",
                "minimum_earned_credit_hours": 3,
                "gpa_basis": "level_cgpa",
                "minimum_gpa": 2.00,
                "english_required": False,
                "english_requirement_type": "none",
                "english_operator": "NONE",
            },
            needs_review=False,
        )

        run = generate_projection_run(advisor=advisor, target_term=ProjectionRun.TERM_FALL)
        rows = {row["course_code"]: row for row in aggregate_projection_run(run)}
        self.assertIn(repeat_course.code, rows)
        self.assertNotIn("CHEM1120", rows)
        item = run.student_projections.get(student=student).items.get(course=repeat_course)
        self.assertEqual(item.source_bucket, StudentProjectionItem.SOURCE_REPEAT_TO_IMPROVE)

    @unittest.skip("Legacy projection contract; superseded by rules-first engine v2.")
    def test_mixing_student_with_level_cgpa_above_three_is_capped_at_five_courses(self):
        CurriculumPlanCourse.objects.filter(plan=self.plan, level_bucket="Advanced Diploma").update(active=False)
        CurriculumPlanCourse.objects.filter(plan=self.plan, requirement_type=CurriculumPlanCourse.REQUIREMENT_SUPPORT).update(active=False)
        self._add_plan_course(code="EGCO1217", title="Current Mixing Anchor High", display_order=30)
        self._allow_mixing_without_full_progression()
        for idx in range(6):
            self._add_plan_course(
                code=f"MXAD22{idx}",
                title=f"Mixing Advanced Course {idx}",
                level="Advanced Diploma",
                display_order=100 + idx,
            )
        settings = get_projection_settings()
        settings.upper_caution_credits = 30
        settings.max_recommended_courses_per_student = 8
        settings.save(update_fields=["upper_caution_credits", "max_recommended_courses_per_student"])
        student = self._make_profile(
            student_id="12J7200",
            name="High Mixing CGPA",
            cumulative_gpa="3.20",
            level_gpa="3.20",
            transcript_lines=[
                "Student No : 12J7200 Department : Engineering",
                "Student Name : High Mixing CGPA Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1110 ENGINEERING FOUNDATIONS 3 B 3.0 P",
                "EGCO1120 CIRCUIT THEORY 3 B 3.0 P",
            ],
        )

        data = generate_student_projection(
            student=student,
            settings=settings,
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        self.assertEqual(len(data["predicted_courses"]), 5)
        self.assertEqual(data["candidate_summary"]["mixing_cap"]["mixing_cap"], 5)
        self.assertTrue(data["candidate_summary"]["mixing_cap"]["mixing_cap_applies"])

    def test_mixing_student_with_level_cgpa_strictly_below_three_is_capped_at_four_courses(self):
        """Rules-first mixing low band: optimistic level CGPA < 3.0 → max 12 credits / 4 courses."""
        CurriculumPlanCourse.objects.filter(plan=self.plan, level_bucket="Advanced Diploma").update(active=False)
        CurriculumPlanCourse.objects.filter(plan=self.plan, requirement_type=CurriculumPlanCourse.REQUIREMENT_SUPPORT).update(active=False)
        self._add_plan_course(code="EGCO1218", title="Current Mixing Anchor Standard", display_order=30)
        self._allow_mixing_without_full_progression()
        for idx in range(6):
            self._add_plan_course(
                code=f"MXBD22{idx}",
                title=f"Lower Mixing Advanced Course {idx}",
                level="Advanced Diploma",
                display_order=120 + idx,
            )
        settings = get_projection_settings()
        settings.upper_caution_credits = 30
        settings.max_recommended_courses_per_student = 8
        settings.save(update_fields=["upper_caution_credits", "max_recommended_courses_per_student"])
        student = self._make_profile(
            student_id="12J7201",
            name="Standard Mixing CGPA",
            cumulative_gpa="2.70",
            level_gpa="2.70",
            transcript_lines=[
                "Student No : 12J7201 Department : Engineering",
                "Student Name : Standard Mixing CGPA Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1110 ENGINEERING FOUNDATIONS 3 B- 2.7 P",
                "EGCO1120 CIRCUIT THEORY 3 B- 2.7 P",
            ],
        )

        data = generate_student_projection(
            student=student,
            settings=settings,
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        self.assertEqual(len(data["predicted_courses"]), 4)
        self.assertEqual(data["candidate_summary"]["mixing_cap"]["mixing_cap"], 4)

    def test_mixing_student_with_level_cgpa_exactly_three_is_capped_at_five_courses(self):
        """Rules-first mixing high band: optimistic level CGPA >= 3.0 → max 15 credits / 5 courses."""
        CurriculumPlanCourse.objects.filter(plan=self.plan, level_bucket="Advanced Diploma").update(active=False)
        CurriculumPlanCourse.objects.filter(plan=self.plan, requirement_type=CurriculumPlanCourse.REQUIREMENT_SUPPORT).update(active=False)
        self._add_plan_course(code="EGCO1219", title="Current Mixing Anchor High GPA", display_order=31)
        self._allow_mixing_without_full_progression()
        for idx in range(6):
            self._add_plan_course(
                code=f"MXBD23{idx}",
                title=f"High Mixing Advanced Course {idx}",
                level="Advanced Diploma",
                display_order=130 + idx,
            )
        settings = get_projection_settings()
        settings.upper_caution_credits = 30
        settings.max_recommended_courses_per_student = 8
        settings.save(update_fields=["upper_caution_credits", "max_recommended_courses_per_student"])
        student = self._make_profile(
            student_id="12J7202",
            name="Mixing CGPA Three Point Zero",
            cumulative_gpa="3.00",
            level_gpa="3.00",
            transcript_lines=[
                "Student No : 12J7202 Department : Engineering",
                "Student Name : Mixing CGPA Three Point Zero Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1110 ENGINEERING FOUNDATIONS 3 B 3.0 P",
                "EGCO1120 CIRCUIT THEORY 3 B 3.0 P",
            ],
        )

        data = generate_student_projection(
            student=student,
            settings=settings,
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        self.assertEqual(len(data["predicted_courses"]), 5)
        self.assertEqual(data["candidate_summary"]["mixing_cap"]["mixing_cap"], 5)

    def test_unresolved_current_level_required_courses_outrank_next_level_candidates(self):
        CurriculumPlanCourse.objects.filter(plan=self.plan, level_bucket="Advanced Diploma").update(active=False)
        CurriculumPlanCourse.objects.filter(plan=self.plan, requirement_type=CurriculumPlanCourse.REQUIREMENT_SUPPORT).update(active=False)
        current_required = self._add_plan_course(code="EGCO1215", title="Current Level Required", display_order=30)
        self._add_plan_course(code="MXCP2210", title="Mixing Next Level A", level="Advanced Diploma", display_order=40)
        self._add_plan_course(code="MXCP2220", title="Mixing Next Level B", level="Advanced Diploma", display_order=41)
        self._allow_mixing_without_full_progression()
        settings = get_projection_settings()
        settings.upper_caution_credits = 18
        settings.save(update_fields=["upper_caution_credits"])
        student = self._make_profile(
            student_id="12J7206",
            name="Current First Student",
            cumulative_gpa="3.20",
            level_gpa="3.20",
            transcript_lines=[
                "Student No : 12J7206 Department : Engineering",
                "Student Name : Current First Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1110 ENGINEERING FOUNDATIONS 3 B 3.0 P",
                "EGCO1120 CIRCUIT THEORY 3 B 3.0 P",
            ],
        )

        data = generate_student_projection(
            student=student,
            settings=settings,
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        self.assertEqual(data["predicted_courses"][0]["course_code"], current_required.code)
        self.assertTrue(any(row["level_mixing_used"] for row in data["predicted_courses"][1:]))
        states = {
            row["course_code"]: row
            for row in data["candidate_summary"]["current_level_course_states"]
        }
        self.assertTrue(states[current_required.code]["projected_eligible"])

    def test_current_level_unresolved_projectable_courses_are_required_for_mixing_classification(self):
        CurriculumPlanCourse.objects.filter(plan=self.plan, level_bucket="Advanced Diploma").update(active=False)
        CurriculumPlanCourse.objects.filter(plan=self.plan, requirement_type=CurriculumPlanCourse.REQUIREMENT_SUPPORT).update(active=False)
        self._add_plan_course(code="EGCO1216", title="Current Level Required For Mixing", display_order=30)
        self._add_plan_course(code="MXDP2210", title="Mixing Next Level", level="Advanced Diploma", display_order=40)
        self._allow_mixing_without_full_progression()
        settings = get_projection_settings()
        settings.upper_caution_credits = 12
        settings.save(update_fields=["upper_caution_credits"])
        student = self._make_profile(
            student_id="12J7207",
            name="Genuine Mixing Student",
            cumulative_gpa="3.20",
            level_gpa="3.20",
            transcript_lines=[
                "Student No : 12J7207 Department : Engineering",
                "Student Name : Genuine Mixing Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1110 ENGINEERING FOUNDATIONS 3 B 3.0 P",
                "EGCO1120 CIRCUIT THEORY 3 B 3.0 P",
            ],
        )

        data = generate_student_projection(
            student=student,
            settings=settings,
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        self.assertTrue(any(row["level_mixing_used"] for row in data["predicted_courses"]))
        self.assertTrue(data["candidate_summary"]["mixing_cap"]["mixing_cap_applies"])

    def test_alias_registered_current_level_completion_is_non_mixing_and_matches_detail_buckets(self):
        advisor = User.objects.create_user(username="truth_advisor", password="truth-pass", email="truth@example.com")
        StaffProfile.objects.create(
            user=advisor,
            name="Truth Advisor",
            email=advisor.email,
            role=Role.objects.get(key="LECTURER_PROJECTION"),
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        CurriculumPlanCourse.objects.filter(plan=self.plan).update(active=False)
        legacy = Course.objects.create(code="MATH3120", title="Engineering Mathematics Legacy", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        real = Course.objects.create(code="MATH3121", title="Engineering Mathematics", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        next_course = Course.objects.create(code="MXTR2210", title="Truth Next Level", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        for course in [legacy, real, next_course]:
            CourseAdvisingMeta.objects.create(course=course, offered_in_fall=True, offered_in_spring=True)
        CurriculumPlanCourse.objects.create(
            plan=self.plan,
            course=legacy,
            level_bucket="Diploma",
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            display_order=10,
        )
        CurriculumPlanCourse.objects.create(
            plan=self.plan,
            course=next_course,
            level_bucket="Advanced Diploma",
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            display_order=20,
        )
        student = self._make_profile(
            student_id="99J90016",
            name="Truth Reconstruction Student",
            cumulative_gpa="3.20",
            level_gpa="3.20",
            transcript_lines=[
                "Student No : 99J90016 Department : Engineering",
                "Student Name : Truth Reconstruction Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
            ],
        )
        student.advisor = advisor
        student.save(update_fields=["advisor"])
        StudentCurrentRegistration.objects.create(
            profile=student,
            course_code=real.code,
            course_title=real.title,
            term_label="2026 Spring",
        )
        self._set_projection_progression_threshold(3)

        run = generate_projection_run(advisor=advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=student)
        payload = projection.candidate_summary_json
        self.assertTrue(payload["current_level_completion"]["complete"])
        self.assertFalse(payload["mixing_cap"]["mixing_cap_applies"])
        self.assertFalse(any(row.get("level_mixing_used") for row in (projection.engine_payload_json["predicted_courses"] or [])))

        cards = build_projection_run_student_cards(run=run, projections=[projection])
        self.assertEqual(cards[0]["not_done_rows"], [])
        registered_codes = {row["course_code"] for row in cards[0]["registered_rows"]}
        self.assertIn(real.code, registered_codes)

    def test_university_course_type_is_required_while_university_elective_remains_elective(self):
        self.assertEqual(requirement_type_for_row("University", "UNSP1200"), CurriculumPlanCourse.REQUIREMENT_SUPPORT)
        self.assertEqual(requirement_type_for_row("UNIVERSITY ELECTIVE", "UNEL1200"), CurriculumPlanCourse.REQUIREMENT_ELECTIVE)

    def test_required_university_course_is_not_suppressed_by_consumed_elective_slot(self):
        CurriculumPlanCourse.objects.filter(plan=self.plan, level_bucket="Advanced Diploma").update(active=False)
        CurriculumPlanCourse.objects.filter(plan=self.plan, requirement_type=CurriculumPlanCourse.REQUIREMENT_SUPPORT).update(active=False)
        elective_done = self._add_plan_course(
            code="UNEL1210",
            title="University Elective",
            display_order=30,
            requirement_type=CurriculumPlanCourse.REQUIREMENT_ELECTIVE,
            course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE,
        )
        public_speaking = self._add_plan_course(
            code="UNSP1210",
            title="Public Speaking",
            display_order=31,
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SUPPORT,
        )
        student = self._make_profile(
            student_id="12J7202",
            name="University Required Student",
            cumulative_gpa="3.00",
            transcript_lines=[
                "Student No : 12J7202 Department : Engineering",
                "Student Name : University Required Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1110 ENGINEERING FOUNDATIONS 3 B 3.0 P",
                f"{elective_done.code} UNIVERSITY ELECTIVE 3 B 3.0 P",
            ],
        )

        data = generate_student_projection(
            student=student,
            settings=get_projection_settings(),
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        projected = {row["course_code"] for row in data["predicted_courses"]}
        self.assertIn(public_speaking.code, projected)
        self.assertEqual(data["candidate_summary"]["elective_slots"]["remaining_for_projection"], 0)

    def test_university_elective_bucket_defaults_to_one_choice(self):
        CurriculumPlanCourse.objects.filter(plan=self.plan, level_bucket="Advanced Diploma").update(active=False)
        CurriculumPlanCourse.objects.filter(plan=self.plan, requirement_type=CurriculumPlanCourse.REQUIREMENT_SUPPORT).update(active=False)
        CurriculumPlanCourse.objects.filter(plan=self.plan, requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION).update(active=False)
        self._add_plan_course(
            code="UNEL1220",
            title="University Elective A",
            level=CurriculumPlanCourse.LEVEL_BUCKET_DSY,
            display_order=30,
            requirement_type=CurriculumPlanCourse.REQUIREMENT_ELECTIVE,
            course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE,
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
        )
        self._add_plan_course(
            code="UNEL1230",
            title="University Elective B",
            level=CurriculumPlanCourse.LEVEL_BUCKET_DSY,
            display_order=31,
            requirement_type=CurriculumPlanCourse.REQUIREMENT_ELECTIVE,
            course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE,
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
        )
        data = generate_student_projection(
            student=self.student_blocked,
            settings=get_projection_settings(),
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )
        projected = {row["course_code"] for row in data["predicted_courses"]}
        self.assertEqual(len(projected & {"UNEL1220", "UNEL1230"}), 1)
        self.assertEqual(data["candidate_summary"]["elective_slots"]["total_slots"], 1)
        self.assertEqual(data["candidate_summary"]["elective_slots"]["capacity_source"], "default_one_slot_bucket")

    def test_math3120_alias_is_satisfied_by_passed_math3121(self):
        Course.objects.create(code="MATH3120", title="Engineering Mathematics Legacy", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        math_real = Course.objects.create(code="MATH3121", title="Engineering Mathematics", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        for course in Course.objects.filter(code__in=["MATH3120", "MATH3121"]):
            CourseAdvisingMeta.objects.create(course=course, offered_in_fall=True, offered_in_spring=True)
        CurriculumPlanCourse.objects.create(
            plan=self.plan,
            course=Course.objects.get(code="MATH3120"),
            level_bucket="Diploma",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            display_order=80,
        )
        student = self._make_profile(
            student_id="12J7203",
            name="Math Alias Passed",
            cumulative_gpa="3.00",
            transcript_lines=[
                "Student No : 12J7203 Department : Engineering",
                "Student Name : Math Alias Passed Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                f"{math_real.code} ENGINEERING MATHEMATICS 3 B 3.0 P",
            ],
        )

        data = generate_student_projection(
            student=student,
            settings=get_projection_settings(),
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        projected = {row["course_code"] for row in data["predicted_courses"]}
        self.assertNotIn("MATH3120", projected)
        self.assertNotIn("MATH3121", projected)

    def test_math3120_alias_is_satisfied_by_registered_math3121_and_aggregation_uses_canonical_code(self):
        advisor = User.objects.create_user(username="math_alias_advisor", password="math-alias-pass", email="math_alias@example.com")
        StaffProfile.objects.create(
            user=advisor,
            name="Math Alias Advisor",
            email=advisor.email,
            role=Role.objects.get(key="LECTURER_PROJECTION"),
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        legacy = Course.objects.create(code="MATH3120", title="Engineering Mathematics Legacy", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        real = Course.objects.create(code="MATH3121", title="Engineering Mathematics", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        for course in [legacy, real]:
            CourseAdvisingMeta.objects.create(course=course, offered_in_fall=True, offered_in_spring=True)
        CurriculumPlanCourse.objects.filter(plan=self.plan).update(active=False)
        CurriculumPlanCourse.objects.create(
            plan=self.plan,
            course=legacy,
            level_bucket="Diploma",
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            display_order=80,
        )
        CurriculumPlanCourse.objects.create(
            plan=self.plan,
            course=real,
            level_bucket="Diploma",
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            display_order=81,
        )
        student = self._make_profile(
            student_id="12J7204",
            name="Math Alias Registered",
            cumulative_gpa="3.00",
            transcript_lines=[
                "Student No : 12J7204 Department : Engineering",
                "Student Name : Math Alias Registered Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1110 ENGINEERING FOUNDATIONS 3 B 3.0 P",
            ],
        )
        student.advisor = advisor
        student.save(update_fields=["advisor"])
        StudentCurrentRegistration.objects.create(
            profile=student,
            course_code="MATH3121",
            course_title="Engineering Mathematics",
            term_label="2026 Spring",
        )
        run = generate_projection_run(advisor=advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=student)
        self.assertFalse(projection.items.filter(course__code__in=["MATH3120", "MATH3121"]).exists())

        rows = {row["course_code"]: row for row in aggregate_projection_run(run)}
        self.assertNotIn("MATH3120", rows)

    @unittest.skip("Legacy projection contract; superseded by rules-first engine v2.")
    def test_math3120_alias_does_not_inflate_aggregation_when_both_codes_are_in_plan(self):
        advisor = User.objects.create_user(username="math_alias_demand_advisor", password="math-alias-demand-pass", email="math_alias_demand@example.com")
        StaffProfile.objects.create(
            user=advisor,
            name="Math Alias Demand Advisor",
            email=advisor.email,
            role=Role.objects.get(key="LECTURER_PROJECTION"),
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        legacy = Course.objects.create(code="MATH3120", title="Engineering Mathematics Legacy", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        real = Course.objects.create(code="MATH3121", title="Engineering Mathematics", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        for course in [legacy, real]:
            CourseAdvisingMeta.objects.create(course=course, offered_in_fall=True, offered_in_spring=True)
        CurriculumPlanCourse.objects.filter(plan=self.plan).update(active=False)
        CurriculumPlanCourse.objects.create(
            plan=self.plan,
            course=legacy,
            level_bucket="Diploma",
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            display_order=80,
        )
        CurriculumPlanCourse.objects.create(
            plan=self.plan,
            course=real,
            level_bucket="Diploma",
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            display_order=81,
        )
        student = self._make_profile(
            student_id="12J7205",
            name="Math Alias Demand",
            cumulative_gpa="3.00",
            transcript_lines=[
                "Student No : 12J7205 Department : Engineering",
                "Student Name : Math Alias Demand Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1110 ENGINEERING FOUNDATIONS 3 B 3.0 P",
            ],
        )
        student.advisor = advisor
        student.save(update_fields=["advisor"])
        run = generate_projection_run(advisor=advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=student)
        self.assertEqual(projection.items.filter(course__code="MATH3121").count(), 1)
        self.assertFalse(projection.items.filter(course__code="MATH3120").exists())

        rows = {row["course_code"]: row for row in aggregate_projection_run(run)}
        self.assertIn("MATH3121", rows)
        self.assertNotIn("MATH3120", rows)
        self.assertEqual(rows["MATH3121"]["projected_student_count"], 1)

    def test_elective_buckets_are_capped_by_capacity_not_row_count(self):
        CurriculumPlanCourse.objects.filter(plan=self.plan, level_bucket="Advanced Diploma").update(active=False)
        CurriculumPlanCourse.objects.filter(plan=self.plan, requirement_type=CurriculumPlanCourse.REQUIREMENT_SUPPORT).update(active=False)
        elective_done = self._add_plan_course(
            code="ELEC1210",
            title="Department Elective I",
            level=CurriculumPlanCourse.LEVEL_BUCKET_ADV_DIPLOMA,
            display_order=30,
            requirement_type=CurriculumPlanCourse.REQUIREMENT_ELECTIVE,
            course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_DEPT_ELECTIVE_I,
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
        )
        elective_due = self._add_plan_course(
            code="ELEC1220",
            title="Department Elective I Alt",
            level=CurriculumPlanCourse.LEVEL_BUCKET_ADV_DIPLOMA,
            display_order=31,
            requirement_type=CurriculumPlanCourse.REQUIREMENT_ELECTIVE,
            course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_DEPT_ELECTIVE_I,
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
        )
        student = self._make_profile(
            student_id="12J7201",
            name="Elective Cap Student",
            cumulative_gpa="3.00",
            transcript_lines=[
                "Student No : 12J7201 Department : Engineering",
                "Student Name : Elective Cap Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1110 ENGINEERING FOUNDATIONS 3 B 3.0 P",
                "EGCO1120 CIRCUIT THEORY 3 B 3.0 P",
                "ELEC1210 DEPARTMENT ELECTIVE I 3 B 3.0 P",
            ],
        )
        student.academic_level = "Advanced Diploma"
        student.level = "Advanced Diploma"
        student.save(update_fields=["academic_level", "level", "updated_at"])

        data = generate_student_projection(
            student=student,
            settings=get_projection_settings(),
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        projected = {row["course_code"] for row in data["predicted_courses"]}
        self.assertNotIn(elective_done.code, projected)
        self.assertNotIn(elective_due.code, projected)
        slots = data["candidate_summary"]["elective_slots"]
        self.assertEqual(slots["total_slots"], 1)
        self.assertEqual(slots["consumed_passed"], 1)
        self.assertEqual(slots["remaining_for_projection"], 0)

    @unittest.skip("Legacy projection contract; superseded by rules-first engine v2.")
    def test_passed_and_registered_electives_consume_available_slots(self):
        self._add_plan_course(
            code="ELEC1210",
            title="Department Elective I",
            display_order=30,
            requirement_type=CurriculumPlanCourse.REQUIREMENT_ELECTIVE,
        )
        elective_registered = self._add_plan_course(
            code="ELEC1220",
            title="Department Elective II",
            display_order=31,
            requirement_type=CurriculumPlanCourse.REQUIREMENT_ELECTIVE,
        )
        student = self._make_profile(
            student_id="12J7202",
            name="Elective Registered Student",
            cumulative_gpa="3.00",
            transcript_lines=[
                "Student No : 12J7202 Department : Engineering",
                "Student Name : Elective Registered Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1110 ENGINEERING FOUNDATIONS 3 B 3.0 P",
                "EGCO1120 CIRCUIT THEORY 3 B 3.0 P",
                "ELEC1210 DEPARTMENT ELECTIVE I 3 B 3.0 P",
            ],
        )
        StudentCurrentRegistration.objects.create(
            profile=student,
            course_code=elective_registered.code,
            course_title=elective_registered.title,
            section="1",
            term_label="2025 Spring",
        )

        data = generate_student_projection(
            student=student,
            settings=get_projection_settings(),
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        projected_electives = [
            row
            for row in data["predicted_courses"]
            if row["course_code"] in {"ELEC1210", "ELEC1220"}
        ]
        self.assertEqual(projected_electives, [])
        slots = data["candidate_summary"]["elective_slots"]
        self.assertEqual(slots["consumed_passed"], 1)
        self.assertEqual(slots["consumed_registered"], 1)
        self.assertEqual(slots["remaining_for_projection"], 0)

    @unittest.skip("Legacy projection contract; superseded by rules-first engine v2.")
    def test_projected_level_gpa_uses_registered_courses_as_optimistic_a(self):
        student = self._make_profile(
            student_id="12J7203",
            name="Projected GPA Student",
            cumulative_gpa="1.00",
            level_gpa="1.00",
            transcript_lines=[
                "Student No : 12J7203 Department : Engineering",
                "Student Name : Projected GPA Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1110 ENGINEERING FOUNDATIONS 3 D 1.0 P",
            ],
        )
        StudentCurrentRegistration.objects.create(
            profile=student,
            course_code="EGCO1120",
            course_title="Circuit Theory",
            section="1",
            term_label="2025 Spring",
        )
        RuleValue.objects.filter(policy_version=self.policy, rule_definition__group__code="english_progression").update(
            json_value={
                "scope_label": "General progression",
                "current_level": "DIPLOMA",
                "target_level": "ADVANCED_DIPLOMA",
                "rule_kind": "progression",
                "minimum_earned_credit_hours": 6,
                "gpa_basis": "level_cgpa",
                "minimum_gpa": 2.50,
                "english_required": False,
                "english_requirement_type": "none",
                "english_operator": "NONE",
            },
            needs_review=False,
        )

        data = generate_student_projection(
            student=student,
            settings=get_projection_settings(),
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        gpa = data["candidate_summary"]["projected_level_gpa"]
        self.assertEqual(gpa["current_level_gpa_baseline"], "1.00")
        self.assertEqual(gpa["projected_level_gpa_with_registered_as_A"], "2.50")
        self.assertTrue(gpa["threshold_attainable"])
        self.assertIn("EGCO2210", {row["course_code"] for row in data["predicted_courses"]})

    @unittest.skip("Legacy projection contract; superseded by rules-first engine v2.")
    def test_current_level_complete_without_progression_returns_ojt_no_projection(self):
        CurriculumPlanCourse.objects.filter(
            plan=self.plan,
            requirement_type__in=[
                CurriculumPlanCourse.REQUIREMENT_SUPPORT,
                CurriculumPlanCourse.REQUIREMENT_ELECTIVE,
                CurriculumPlanCourse.REQUIREMENT_ENGLISH,
            ],
        ).update(active=False)
        RuleValue.objects.filter(policy_version=self.policy, rule_definition__group__code="english_progression").update(
            json_value={
                "scope_label": "General progression",
                "current_level": "DIPLOMA",
                "target_level": "ADVANCED_DIPLOMA",
                "rule_kind": "progression",
                "minimum_earned_credit_hours": 6,
                "gpa_basis": "level_cgpa",
                "minimum_gpa": 3.50,
                "english_required": False,
                "english_requirement_type": "none",
                "english_operator": "NONE",
            },
            needs_review=False,
        )
        RuleValue.objects.filter(policy_version=self.policy, rule_definition__group__code="repeat_to_improve").update(
            json_value={
                "repeat_passed_course_allowed": False,
                "approval_required": True,
                "undertaking_required": True,
                "repeated_passed_course_withdrawal_blocked": True,
            },
            needs_review=False,
        )
        student = self._make_profile(
            student_id="12J7204",
            name="OJT Student",
            cumulative_gpa="2.00",
            level_gpa="2.00",
            transcript_lines=[
                "Student No : 12J7204 Department : Engineering",
                "Student Name : OJT Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1110 ENGINEERING FOUNDATIONS 3 B 3.0 P",
                "EGCO1120 CIRCUIT THEORY 3 B 3.0 P",
            ],
        )

        data = generate_student_projection(
            student=student,
            settings=get_projection_settings(),
            engine_config=ProjectionEngineConfig(target_term=ProjectionRun.TERM_FALL),
        )

        self.assertEqual(data["predicted_courses"], [])
        self.assertIn("OJT / no ordinary next-semester projection", data["recommendation_reasoning"])
        self.assertTrue(data["candidate_summary"]["current_level_completion"]["complete"])
        self.assertIn("OJT / no ordinary next-semester projection", data["candidate_summary"]["no_projection_reason"])

    def test_aggregation_excludes_electives_when_slots_are_already_consumed(self):
        self._add_plan_course(
            code="ELEC1210",
            title="Department Elective I",
            display_order=30,
            requirement_type=CurriculumPlanCourse.REQUIREMENT_ELECTIVE,
            course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_DEPT_ELECTIVE_I,
            level=CurriculumPlanCourse.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
        )
        elective_registered = self._add_plan_course(
            code="ELEC1220",
            title="Department Elective I Alt",
            display_order=31,
            requirement_type=CurriculumPlanCourse.REQUIREMENT_ELECTIVE,
            course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_DEPT_ELECTIVE_I,
            level=CurriculumPlanCourse.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
        )
        advisor = User.objects.create_user(username="elective_advisor", password="elective-pass", email="elective@example.com")
        StaffProfile.objects.create(
            user=advisor,
            name="Elective Advisor",
            email=advisor.email,
            role=Role.objects.get(key="LECTURER_PROJECTION"),
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        student = self._make_profile(
            student_id="12J7205",
            name="Elective Aggregate Student",
            cumulative_gpa="3.00",
            transcript_lines=[
                "Student No : 12J7205 Department : Engineering",
                "Student Name : Elective Aggregate Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO1110 ENGINEERING FOUNDATIONS 3 B 3.0 P",
                "EGCO1120 CIRCUIT THEORY 3 B 3.0 P",
                "ELEC1210 DEPARTMENT ELECTIVE I 3 B 3.0 P",
            ],
        )
        student.advisor = advisor
        student.save(update_fields=["advisor"])
        StudentCurrentRegistration.objects.create(
            profile=student,
            course_code=elective_registered.code,
            course_title=elective_registered.title,
            section="1",
            term_label="2025 Spring",
        )

        run = generate_projection_run(advisor=advisor, target_term=ProjectionRun.TERM_FALL)
        rows = {row["course_code"]: row for row in aggregate_projection_run(run)}
        self.assertNotIn("ELEC1210", rows)
        self.assertNotIn("ELEC1220", rows)

    @unittest.skip("Legacy projection contract; superseded by rules-first engine v2.")
    def test_duplicate_theory_lab_registration_rows_normalize_for_projection(self):
        """Theory + practical timetable rows for one course must not double-count current registration."""
        StudentCurrentRegistration.objects.filter(profile=self.student_clean).delete()
        StudentCurrentRegistration.objects.create(
            profile=self.student_clean,
            course_code="EGCO1120",
            course_title="Circuit Theory",
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )
        StudentCurrentRegistration.objects.create(
            profile=self.student_clean,
            course_code="EGCO1120P",
            course_title="Circuit Theory Practical",
            section="2",
            session_slots=1,
            term_label="2026 Spring",
        )
        ctx = AdvisingContextBuilder().build(student=self.student_clean)
        self.assertEqual(ctx.currently_registered_codes, frozenset({"EGCO1120"}))
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=self.student_clean)
        self.assertFalse(projection.items.filter(course__code="EGCO1120", included=True).exists())
        ex = projection.exclusions.filter(course_code="EGCO1120").first()
        self.assertIsNotNone(ex)
        self.assertEqual(ex.reason_code, StudentProjectionExclusion.REASON_CURRENTLY_REGISTERED)

    @unittest.skip("Legacy projection contract; superseded by rules-first engine v2.")
    def test_pairing_peer_registered_excludes_partner_course(self):
        """Do not recommend a course whose theory/practical pairing group is already on the timetable."""
        StudentCurrentRegistration.objects.create(
            profile=self.student_clean,
            course_code="EGCO2210",
            course_title="Computer Networks",
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=self.student_clean)
        ex = projection.exclusions.filter(course_code="EGCO2220").first()
        self.assertIsNotNone(ex)
        self.assertEqual(ex.reason_code, StudentProjectionExclusion.REASON_PAIRING_COVERED_BY_REGISTRATION)

    @unittest.skip("Legacy projection contract; superseded by rules-first engine v2.")
    def test_prerequisite_blocker_is_recorded_as_exclusion(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=self.student_clean)
        included_codes = set(projection.items.filter(included=True).values_list("course__code", flat=True))
        self.assertNotIn("EGCO2220", included_codes, "Embedded systems should not be actively recommended for this fixture.")
        ex_qs = projection.exclusions.filter(course_code="EGCO2220")
        self.assertTrue(ex_qs.exists(), msg="Expected a persisted exclusion explaining why EGCO2220 is not in the active set.")
        ex = ex_qs.first()
        self.assertIn(
            ex.reason_code,
            {
                StudentProjectionExclusion.REASON_BLOCKED_PREREQUISITE,
                StudentProjectionExclusion.REASON_BLOCKED_MIXING_RULE,
                StudentProjectionExclusion.REASON_BLOCKED_PROGRESS_RULE,
                StudentProjectionExclusion.REASON_DEFERRED_PROGRESSION_GATE,
                StudentProjectionExclusion.REASON_OUTSIDE_LEVEL_ENVELOPE,
            },
            msg="Exclusion should reflect engine policy routing (prerequisite, mixing/progression deferral, or envelope).",
        )

    @unittest.skip("Legacy projection contract; superseded by rules-first engine v2.")
    def test_next_level_inclusion_only_happens_when_progression_allows(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        blocked_projection = run.student_projections.get(student=self.student_blocked)
        self.assertFalse(blocked_projection.items.filter(course__code="EGCO2210", included=True).exists())
        self.assertTrue(
            blocked_projection.exclusions.filter(
                course_code="EGCO2210", reason_code=StudentProjectionExclusion.REASON_DEFERRED_PROGRESSION_GATE
            ).exists()
        )

    def test_term_offering_does_not_create_exclusions(self):
        """Engine ignores catalog term-offering flags; NOT_OFFERED_THIS_TERM is not used."""
        run = generate_projection_run(advisor=self.advisor)
        projection = run.student_projections.get(student=self.student_clean)
        self.assertFalse(
            projection.exclusions.filter(reason_code=StudentProjectionExclusion.REASON_NOT_OFFERED_THIS_TERM).exists()
        )

    def test_manual_override_persists(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=self.student_clean)
        manual_course = self._add_plan_course(
            code="OVRD1210",
            title="Override Current Course",
            display_order=96,
        )
        apply_projection_override(
            projection=projection,
            actor=self.advisor,
            course=manual_course,
            action="add",
            override_reason="Advisor requested support maths.",
        )
        self.assertTrue(projection.items.filter(course=manual_course, included=True, manually_added=True).exists())

    def test_aggregation_counts_across_cohort(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        rows = aggregate_projection_run(run)
        by_code = {row["course_code"]: row for row in rows}
        self.assertIn("EGCO1120", by_code)
        self.assertGreaterEqual(by_code["EGCO1120"]["projected_student_count"], 1)

    def test_export_creation_returns_xlsx(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        detailed = export_projection_run_detailed_xlsx(run)
        aggregated = export_projection_run_aggregated_xlsx(run)
        self.assertEqual(detailed["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertEqual(aggregated["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertTrue(detailed.content.startswith(b"PK"))
        self.assertTrue(aggregated.content.startswith(b"PK"))

    def test_staleness_flag_when_student_changes(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=self.student_clean)
        self.assertFalse(projection.stale)
        self.student_clean.cumulative_gpa = "2.10"
        self.student_clean.save(update_fields=["cumulative_gpa", "updated_at"])
        mark_projection_staleness(run)
        projection.refresh_from_db()
        self.assertTrue(projection.stale)

    def test_hub_shows_review_students_button(self):
        self._login()
        generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        r = self.client.get(reverse("advising_projection_dashboard"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Review students")

    def test_projection_dashboard_landing_does_not_refresh_staleness_or_aggregation(self):
        generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        self._login()
        with patch("apps.advising.views.mark_projection_staleness") as stale_mock, patch(
            "apps.advising.views.aggregate_projection_run"
        ) as aggregate_mock:
            response = self.client.get(reverse("advising_projection_dashboard"))

        self.assertEqual(response.status_code, 200)
        stale_mock.assert_not_called()
        aggregate_mock.assert_not_called()
        self.assertContains(response, "Aggregation is available on demand")
        self.assertContains(response, "Load aggregation")

    def test_projection_dashboard_uses_stored_generation_summary(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        run.generation_summary_json = {
            "total_students": 123,
            "students_with_warnings": 7,
            "students_blocked_by_policy": 5,
        }
        run.save(update_fields=["generation_summary_json"])
        self._login()

        response = self.client.get(reverse("advising_projection_dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "123")
        self.assertContains(response, "7")
        self.assertContains(response, "5")

    def test_run_dashboard_summary_accepts_legacy_advisor_argument_without_staleness_refresh(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        run.generation_summary_json = {
            "total_students": 44,
            "students_with_warnings": 3,
            "students_blocked_by_policy": 2,
        }
        run.save(update_fields=["generation_summary_json"])

        with patch("apps.advising.projection_services.mark_projection_staleness") as stale_mock:
            summary = run_dashboard_summary(self.advisor)

        stale_mock.assert_not_called()
        self.assertEqual(summary["run"], run)
        self.assertEqual(summary["total_students"], 44)
        self.assertEqual(summary["students_with_warnings"], 3)
        self.assertEqual(summary["students_blocked_by_policy"], 2)

    def test_projection_dashboard_loads_aggregation_only_when_requested(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        self._login()
        with patch("apps.advising.views.aggregate_projection_run", return_value=[{"course_code": "EGCO1120", "title": "Circuit Theory", "projected_student_count": 1, "source_breakdown": {}, "total_credit_demand": "3.00"}]) as aggregate_mock:
            response = self.client.get(f"{reverse('advising_projection_dashboard')}?show_aggregation=1")

        self.assertEqual(response.status_code, 200)
        aggregate_mock.assert_called_once()
        self.assertEqual(aggregate_mock.call_args.args[0].pk, run.pk)
        self.assertContains(response, "EGCO1120")

    def test_projection_dashboard_no_longer_exposes_all_terms_target_selector(self):
        self._login()
        response = self.client.get(reverse("advising_projection_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "All terms")
        self.assertNotContains(response, 'name="target_term"', html=False)
        self.assertContains(response, "Target semester:")
        self.assertContains(response, "Current semester:")
        self.assertContains(response, "<strong>2026 Spring</strong>", html=False)
        self.assertContains(response, "Target semester:")
        self.assertContains(response, "<strong>2026 Fall</strong>", html=False)
        self.assertContains(response, "Generate 2026 Fall projections")

    def test_projection_dashboard_shows_request_management_link_to_registrar_only(self):
        self._login_registrar()
        response = self.client.get(reverse("advising_projection_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Create / manage registrar requests")
        self.assertContains(response, reverse("advising_registrar_projection_hub"))

    def test_projection_dashboard_hides_request_management_link_from_advisor_and_department_registrar(self):
        self._login()
        advisor_response = self.client.get(reverse("advising_projection_dashboard"))
        self.assertEqual(advisor_response.status_code, 200)
        self.assertNotContains(advisor_response, "Create / manage registrar requests")

        self.client.logout()
        self._login_department_registrar()
        department_response = self.client.get(reverse("advising_projection_dashboard"))
        self.assertEqual(department_response.status_code, 200)
        self.assertNotContains(department_response, "Create / manage registrar requests")

    def test_projection_context_uses_institutional_current_semester_69(self):
        AdvisingStudentProfile.objects.filter(advisor=self.advisor).update(current_semester_label="2025 Fall")
        ctx = current_projection_context_for_user(self.advisor)
        self.assertEqual(ctx["current_term_label"], "2026 Spring")
        self.assertEqual(ctx["current_term_code"], ProjectionRun.TERM_SPRING)

    def test_projection_context_targets_next_regular_term_and_skips_summer(self):
        ctx = current_projection_context_for_user(self.advisor)
        summer = AcademicTermSequence.objects.get(semester_number=70)
        target = AcademicTermSequence.objects.get(semester_number=71)
        self.assertEqual(summer.term_code, ProjectionRun.TERM_SUMMER)
        self.assertEqual(target.term_label, "2026 Fall")
        self.assertEqual(ctx["target_term_code"], ProjectionRun.TERM_FALL)
        self.assertEqual(ctx["target_term_label"], "2026 Fall")

    def test_advisor_can_generate_draft_without_registrar_request(self):
        self._login()
        response = self.client.post(
            reverse("advising_projection_dashboard"),
            {"action": "generate_run", "target_term": ProjectionRun.TERM_ANY},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(ProjectionRun.objects.filter(advisor=self.advisor).exists())
        self.assertNotEqual(ProjectionRun.objects.latest("id").target_term, ProjectionRun.TERM_ANY)
        self.assertContains(response, "Projection drafting is available")

    def test_advisor_cannot_submit_without_active_request(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        self._login()
        response = self.client.post(
            reverse("advising_projection_dashboard_run", args=[run.pk]),
            {"action": "submit_projection_run"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(ProjectionRunSubmission.objects.filter(projection_run=run).exists())
        self.assertContains(response, "No active registrar projection request matches this run")

    def test_registrar_can_create_open_projection_request(self):
        self._login_registrar()
        response = self.client.post(
            reverse("advising_registrar_projection_hub"),
            {
                "action": "create_projection_request",
                "due_date": "2026-05-15",
                "note": "Submit fall projection demand.",
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        req = RegistrarProjectionRequest.objects.get()
        self.assertEqual(req.title, "2026 Fall Projections — Electrical, Electronics & Computer Engineering")
        self.assertEqual(req.target_academic_year, "2026")
        self.assertEqual(req.target_term_label, ProjectionRun.TERM_FALL)
        self.assertEqual(req.status, RegistrarProjectionRequest.STATUS_OPEN)
        self.assertEqual(req.scope_level, RegistrarProjectionRequest.SCOPE_UNIT)
        self.assertEqual(req.target_unit, "Electrical, Electronics & Computer Engineering")
        self.assertContains(response, "2026 Fall Projections")

    def test_registrar_request_form_exposes_only_due_date_and_note(self):
        self._login_registrar()
        response = self.client.get(reverse("advising_registrar_projection_hub"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="due_date"', html=False)
        self.assertContains(response, 'name="note"', html=False)
        self.assertNotContains(response, 'name="title"', html=False)
        self.assertNotContains(response, 'name="target_academic_year"', html=False)
        self.assertNotContains(response, 'name="target_term_label"', html=False)
        self.assertNotContains(response, 'name="status"', html=False)

    def test_department_registrar_creates_department_scoped_request(self):
        self._login_department_registrar()
        response = self.client.post(
            reverse("advising_registrar_projection_hub"),
            {
                "action": "create_projection_request",
                "due_date": "2026-05-15",
                "note": "Submit department projection demand.",
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        req = RegistrarProjectionRequest.objects.get()
        self.assertEqual(req.title, "2026 Fall Projections — Engineering & Technology")
        self.assertEqual(req.target_academic_year, "2026")
        self.assertEqual(req.target_term_label, ProjectionRun.TERM_FALL)
        self.assertEqual(req.status, RegistrarProjectionRequest.STATUS_OPEN)
        self.assertEqual(req.scope_level, RegistrarProjectionRequest.SCOPE_DEPARTMENT)
        self.assertEqual(req.target_department, "Engineering & Technology")
        self.assertEqual(req.target_unit, "")
        self.assertContains(response, "DEPARTMENT")

    def test_registrar_hub_has_no_delete_action_and_renamed_draft_runs_section(self):
        self._login_registrar()
        response = self.client.get(reverse("advising_registrar_projection_hub"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Advisor draft projections in your scope")
        self.assertContains(response, "Formal review starts after an advisor submits")
        self.assertNotContains(response, 'value="delete_projection_request"', html=False)
        self.assertNotContains(response, ">Delete<", html=False)

    def test_registrar_can_close_open_projection_request(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL, unit="Electrical, Electronics & Computer Engineering")
        self._login_registrar()
        response = self.client.post(
            reverse("advising_registrar_projection_hub"),
            {"action": "close_projection_request", "request_id": req.pk},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        req.refresh_from_db()
        self.assertEqual(req.status, RegistrarProjectionRequest.STATUS_CLOSED)
        self.assertContains(response, "closed")

    def test_unit_registrar_sees_only_own_unit_request_scope(self):
        own = self._open_request(term=ProjectionRun.TERM_FALL, unit="Electrical, Electronics & Computer Engineering")
        RegistrarProjectionRequest.objects.create(
            title="Other unit request",
            target_academic_year="2026-2027",
            target_term_label=ProjectionRun.TERM_FALL,
            scope_level=RegistrarProjectionRequest.SCOPE_UNIT,
            target_unit="Mechanical and Industrial Engineering",
            note="Other unit only.",
            status=RegistrarProjectionRequest.STATUS_OPEN,
            created_by=self.department_registrar,
        )
        self._login_registrar()
        response = self.client.get(reverse("advising_registrar_projection_hub"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, own.title)
        self.assertNotContains(response, "Other unit request")

    def test_department_registrar_sees_department_scoped_request_management(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL, department_scope=True)
        self._login_department_registrar()
        response = self.client.get(reverse("advising_registrar_projection_hub"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, req.title)
        self.assertContains(response, "Submission status summary")

    def test_advisor_sees_matching_active_request_banner(self):
        self._open_request(term=ProjectionRun.TERM_FALL, unit="Electrical, Electronics & Computer Engineering")
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        self._login()
        response = self.client.get(reverse("advising_projection_dashboard_run", args=[run.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Registrar request is open")
        self.assertContains(response, "Submit current run to registrar")

    def test_advisor_can_submit_when_matching_open_request_exists(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL, unit="Electrical, Electronics & Computer Engineering")
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        self._login()
        response = self.client.post(
            reverse("advising_projection_dashboard_run", args=[run.pk]),
            {"action": "submit_projection_run"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        submission = ProjectionRunSubmission.objects.get(request=req, projection_run=run)
        self.assertEqual(submission.status, ProjectionRunSubmission.STATUS_SUBMITTED)
        self.assertContains(response, "Submitted as")

    def test_advisor_cannot_submit_to_closed_request(self):
        self._open_request(term=ProjectionRun.TERM_FALL, status=RegistrarProjectionRequest.STATUS_CLOSED)
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        self._login()
        response = self.client.post(
            reverse("advising_projection_dashboard_run", args=[run.pk]),
            {"action": "submit_projection_run"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(ProjectionRunSubmission.objects.filter(projection_run=run).exists())

    def test_duplicate_submission_for_same_request_is_blocked(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        ProjectionRunSubmission.objects.create(request=req, advisor=self.advisor, projection_run=run)
        self._login()
        response = self.client.post(
            reverse("advising_projection_dashboard_run", args=[run.pk]),
            {"action": "submit_projection_run"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ProjectionRunSubmission.objects.filter(request=req, advisor=self.advisor).count(), 1)
        self.assertContains(response, "already has a submission")

    def test_registrar_sees_submitted_items_in_inbox(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        ProjectionRunSubmission.objects.create(request=req, advisor=self.advisor, projection_run=run)
        self._login_registrar()

        response = self.client.get(reverse("advising_registrar_projection_hub"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Submission status summary")
        self.assertContains(response, "SUBMITTED")
        self.assertContains(response, "Review submission")

    def test_registrar_page_shows_request_submission_summary_fields(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        ProjectionRunSubmission.objects.create(request=req, advisor=self.advisor, projection_run=run)
        self._login_registrar()
        response = self.client.get(reverse("advising_registrar_projection_hub"))
        self.assertEqual(response.status_code, 200)
        for text in ["Expected advisors", "Submitted", "Pending", "Returned", "Accepted"]:
            self.assertContains(response, text)

    def test_registrar_can_open_submission_review_page(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        submission = ProjectionRunSubmission.objects.create(request=req, advisor=self.advisor, projection_run=run)
        self._login_registrar()

        response = self.client.get(reverse("advising_projection_submission_review", args=[submission.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Registrar submission review")
        self.assertContains(response, "Return for revision")
        self.assertContains(response, "Accept submission")

    def test_registrar_can_return_submission_with_note(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        submission = ProjectionRunSubmission.objects.create(request=req, advisor=self.advisor, projection_run=run)
        self._login_registrar()

        response = self.client.post(
            reverse("advising_projection_submission_review", args=[submission.pk]),
            {"action": "return_submission", "return_note": "Please revise repeat recommendations."},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        submission.refresh_from_db()
        self.assertEqual(submission.status, ProjectionRunSubmission.STATUS_RETURNED)
        self.assertEqual(submission.return_note, "Please revise repeat recommendations.")
        self.assertIsNotNone(submission.reviewed_at)
        self.assertEqual(submission.reviewed_by, self.registrar)
        self.assertEqual(submission.activity_log_json[-1]["action"], "returned")

    def test_registrar_can_accept_submission(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        submission = ProjectionRunSubmission.objects.create(request=req, advisor=self.advisor, projection_run=run)
        self._login_registrar()

        response = self.client.post(
            reverse("advising_projection_submission_review", args=[submission.pk]),
            {"action": "accept_submission"},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        submission.refresh_from_db()
        self.assertEqual(submission.status, ProjectionRunSubmission.STATUS_ACCEPTED)
        self.assertIsNotNone(submission.reviewed_at)
        self.assertEqual(submission.reviewed_by, self.registrar)
        self.assertEqual(submission.activity_log_json[-1]["action"], "accepted")

    def test_advisor_sees_returned_status_and_note(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        ProjectionRunSubmission.objects.create(
            request=req,
            advisor=self.advisor,
            projection_run=run,
            status=ProjectionRunSubmission.STATUS_RETURNED,
            return_note="Revise projected load.",
        )
        self._login()

        response = self.client.get(reverse("advising_projection_dashboard_run", args=[run.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "RETURNED")
        self.assertContains(response, "Revise projected load.")
        self.assertContains(response, "Resubmit current run to registrar")

    def test_advisor_resubmits_returned_submission_by_updating_existing_row(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        old_run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        new_run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        submission = ProjectionRunSubmission.objects.create(
            request=req,
            advisor=self.advisor,
            projection_run=old_run,
            status=ProjectionRunSubmission.STATUS_RETURNED,
            return_note="Revise and resubmit.",
            reviewed_by=self.registrar,
        )
        original_pk = submission.pk
        self._login()

        response = self.client.post(
            reverse("advising_projection_dashboard_run", args=[new_run.pk]),
            {"action": "submit_projection_run"},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(ProjectionRunSubmission.objects.filter(request=req, advisor=self.advisor).count(), 1)
        submission.refresh_from_db()
        self.assertEqual(submission.pk, original_pk)
        self.assertEqual(submission.projection_run, new_run)
        self.assertEqual(submission.status, ProjectionRunSubmission.STATUS_SUBMITTED)
        self.assertEqual(submission.return_note, "")
        self.assertIsNone(submission.reviewed_at)
        self.assertIsNone(submission.reviewed_by)
        self.assertEqual(submission.activity_log_json[-1]["action"], "resubmitted")

    def test_submission_snapshot_created_on_initial_submission(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        self._login()

        self.client.post(
            reverse("advising_projection_dashboard_run", args=[run.pk]),
            {"action": "submit_projection_run"},
            follow=True,
        )

        submission = ProjectionRunSubmission.objects.get(request=req, advisor=self.advisor)
        self.assertIsNotNone(submission.snapshot_refreshed_at)
        self.assertEqual(submission.snapshot_json["run"]["id"], run.pk)
        self.assertTrue(submission.snapshot_json["students"])
        self.assertIn("projected_courses", submission.snapshot_json["students"][0])

    def test_submission_snapshot_refreshed_on_resubmission(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        old_run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        new_run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        submission = ProjectionRunSubmission.objects.create(
            request=req,
            advisor=self.advisor,
            projection_run=old_run,
            status=ProjectionRunSubmission.STATUS_RETURNED,
            snapshot_json={"run": {"id": old_run.pk}, "students": []},
            return_note="Revise.",
        )
        self._login()

        self.client.post(
            reverse("advising_projection_dashboard_run", args=[new_run.pk]),
            {"action": "submit_projection_run"},
            follow=True,
        )

        submission.refresh_from_db()
        self.assertEqual(submission.projection_run, new_run)
        self.assertEqual(submission.snapshot_json["run"]["id"], new_run.pk)
        self.assertIsNotNone(submission.snapshot_refreshed_at)

    def test_accepted_only_aggregation_excludes_submitted_and_returned(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        accepted_run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        submitted_run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        accepted = ProjectionRunSubmission.objects.create(
            request=req,
            advisor=self.advisor,
            projection_run=accepted_run,
            status=ProjectionRunSubmission.STATUS_ACCEPTED,
        )
        from apps.advising.projection_services import refresh_submission_snapshot

        refresh_submission_snapshot(submission=accepted, actor=self.registrar)
        other_req = RegistrarProjectionRequest.objects.create(
            title="Other",
            target_term_label=ProjectionRun.TERM_FALL,
            status=RegistrarProjectionRequest.STATUS_OPEN,
            created_by=self.registrar,
        )
        returned_req = RegistrarProjectionRequest.objects.create(
            title="Returned",
            target_term_label=ProjectionRun.TERM_FALL,
            status=RegistrarProjectionRequest.STATUS_OPEN,
            created_by=self.registrar,
        )
        submitted = ProjectionRunSubmission.objects.create(
            request=other_req,
            advisor=self.advisor,
            projection_run=submitted_run,
            status=ProjectionRunSubmission.STATUS_SUBMITTED,
        )
        refresh_submission_snapshot(submission=submitted, actor=self.registrar)
        returned = ProjectionRunSubmission.objects.create(
            request=returned_req,
            advisor=self.advisor,
            projection_run=generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL),
            status=ProjectionRunSubmission.STATUS_RETURNED,
        )
        refresh_submission_snapshot(submission=returned, actor=self.registrar)

        rows = aggregate_accepted_projection_submissions()

        self.assertTrue(rows)
        self.assertTrue(all(row["projected_student_count"] >= 1 for row in rows))
        self.assertEqual({row["status_breakdown"].get("ACCEPTED") for row in rows}, {row["projected_student_count"] for row in rows})

    def test_later_advisor_draft_edits_do_not_mutate_accepted_snapshot_aggregation(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        submission = ProjectionRunSubmission.objects.create(
            request=req,
            advisor=self.advisor,
            projection_run=run,
            status=ProjectionRunSubmission.STATUS_SUBMITTED,
        )
        self._login_registrar()
        self.client.post(reverse("advising_projection_submission_review", args=[submission.pk]), {"action": "accept_submission"}, follow=True)
        before = {row["course_code"]: row["projected_student_count"] for row in aggregate_accepted_projection_submissions()}

        projection = run.student_projections.get(student=self.student_clean)
        item = projection.items.filter(included=True).first()
        item.included = False
        item.manually_removed = True
        item.save(update_fields=["included", "manually_removed", "updated_at"])
        after = {row["course_code"]: row["projected_student_count"] for row in aggregate_accepted_projection_submissions()}

        self.assertEqual(after, before)

    def test_registrar_edit_is_reflected_in_snapshot_before_acceptance(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        submission = ProjectionRunSubmission.objects.create(request=req, advisor=self.advisor, projection_run=run)
        target_projection = run.student_projections.get(student=self.student_clean)
        registrar_added_course = self._add_plan_course(
            code="RGAD1210",
            title="Registrar Added Current Course",
            display_order=95,
        )
        target_projection.candidate_summary_json["current_level_course_states"].append(
            {
                "course_code": registrar_added_course.code,
                "display_code": registrar_added_course.code,
                "title": registrar_added_course.title,
                "requirement_type": CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
                "passed": False,
                "registered": False,
                "not_done": True,
                "projected_eligible": True,
                "not_projectable_reason": "",
            }
        )
        target_projection.save(update_fields=["candidate_summary_json"])
        self._login_registrar()

        self.client.post(
            reverse("advising_projection_submission_review", args=[submission.pk]),
            {
                "action": "add_next_semester_course",
                "projection_id": target_projection.pk,
                f"p{target_projection.pk}-course": registrar_added_course.pk,
                f"p{target_projection.pk}-override_reason": "Registrar adjustment.",
            },
            follow=True,
        )

        submission.refresh_from_db()
        student_rows = {row["student_id"]: row for row in submission.snapshot_json["students"]}
        clean_courses = {row["course_code"] for row in student_rows[self.student_clean.student_id]["projected_courses"]}
        self.assertIn(registrar_added_course.code, clean_courses)
        self.assertEqual(submission.activity_log_json[-1]["action"], "registrar_edit")

    def test_registrar_demand_page_and_pdf_use_snapshot_backed_accepted_data(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        submission = ProjectionRunSubmission.objects.create(request=req, advisor=self.advisor, projection_run=run)
        self._login_registrar()
        self.client.post(reverse("advising_projection_submission_review", args=[submission.pk]), {"action": "accept_submission"}, follow=True)

        page = self.client.get(reverse("advising_projection_run_registrar_demand", args=[run.pk]))
        pdf = self.client.get(reverse("advising_projection_run_pdf_registrar", args=[run.pk]))

        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Accepted submissions")
        self.assertContains(page, "Built from frozen snapshots")
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf["Content-Type"], "application/pdf")

    def test_accepted_aggregation_uses_snapshot_without_live_run_recalculation(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        submission = ProjectionRunSubmission.objects.create(request=req, advisor=self.advisor, projection_run=run)
        self._login_registrar()
        self.client.post(reverse("advising_projection_submission_review", args=[submission.pk]), {"action": "accept_submission"}, follow=True)

        with patch("apps.advising.projection_engine.generate_student_projection") as mocked:
            rows = aggregate_accepted_projection_submissions()

        self.assertTrue(rows)
        mocked.assert_not_called()

    def test_submission_uniqueness_still_holds_after_resubmission_logic(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        ProjectionRunSubmission.objects.create(request=req, advisor=self.advisor, projection_run=run)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ProjectionRunSubmission.objects.create(request=req, advisor=self.advisor, projection_run=run)

    def test_unauthorized_user_cannot_access_submission_review_actions(self):
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        submission = ProjectionRunSubmission.objects.create(request=req, advisor=self.advisor, projection_run=run)
        self._login_other()

        get_response = self.client.get(reverse("advising_projection_submission_review", args=[submission.pk]))
        post_response = self.client.post(
            reverse("advising_projection_submission_review", args=[submission.pk]),
            {"action": "accept_submission"},
        )

        self.assertEqual(get_response.status_code, 403)
        self.assertEqual(post_response.status_code, 403)

    def test_main_academic_advising_page_does_not_show_projection_request_ui(self):
        self._open_request(term=ProjectionRun.TERM_ANY)
        self._login()
        response = self.client.get(reverse("advising_list"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Projection drafting is available")
        self.assertNotContains(response, "Submit current run to registrar")

    def test_run_review_renders_collapsible_student_section(self):
        self._login()
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        r = self.client.get(reverse("advising_projection_run_review", kwargs={"run_id": run.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Student projections")
        self.assertContains(r, "Next semester")
        self.assertContains(r, "<th>#</th>", html=False)
        self.assertContains(r, "<th>Credits</th>", html=False)
        self.assertContains(r, "<th>Notes</th>", html=False)
        self.assertContains(r, "Total projected credits:")
        self.assertNotContains(r, "<th>Source</th>", html=False)
        self.assertNotContains(r, "<th>Warnings</th>", html=False)
        self.assertContains(r, "Not done")
        self.assertContains(r, "Registered")
        self.assertContains(r, "Passed")
        self.assertContains(r, self.student_clean.student_id)
        # Curriculum rows with legacy SUPPORT requirement_type render as workbook "University"
        self.assertContains(r, "University")
        self.assertNotContains(r, "· Support")

    def test_run_review_remove_next_semester_preserves_engine_payload(self):
        self._login()
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        proj = run.student_projections.get(student=self.student_clean)
        pred_before = list((proj.engine_payload_json or {}).get("predicted_courses") or [])
        codes_before = [x.get("course_code") for x in pred_before]
        self.assertIn("EGCO1120", codes_before)
        remove_target = proj.items.filter(course__code="EGCO1120", included=True).first()
        self.assertIsNotNone(remove_target)
        self.client.post(
            reverse("advising_projection_run_review", kwargs={"run_id": run.pk}),
            {
                "action": "remove_next_semester_course",
                "projection_id": proj.pk,
                "course_id": remove_target.course.pk,
            },
            follow=True,
        )
        proj.refresh_from_db()
        pred_after = list((proj.engine_payload_json or {}).get("predicted_courses") or [])
        self.assertEqual([x.get("course_code") for x in pred_after], codes_before)
        self.assertFalse(proj.items.filter(course__code="EGCO1120", included=True, manually_removed=False).exists())
        self.assertTrue(
            ProjectionOverrideLog.objects.filter(projection=proj, action=ProjectionOverrideLog.ACTION_MANUAL_REMOVE).exists()
        )

    def test_run_review_add_manual_course(self):
        self._login()
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        proj = run.student_projections.get(student=self.student_clean)
        manual_course = self._add_plan_course(
            code="ADMN1210",
            title="Advisor Manual Current Course",
            display_order=96,
        )
        proj.candidate_summary_json["current_level_course_states"].append(
            {
                "course_code": manual_course.code,
                "display_code": manual_course.code,
                "title": manual_course.title,
                "requirement_type": CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
                "passed": False,
                "registered": False,
                "not_done": True,
                "projected_eligible": True,
                "not_projectable_reason": "",
            }
        )
        proj.save(update_fields=["candidate_summary_json"])
        prefix = f"p{proj.pk}"
        resp = self.client.post(
            reverse("advising_projection_run_review", kwargs={"run_id": run.pk}),
            {
                "action": "add_next_semester_course",
                "projection_id": proj.pk,
                "review_filters": "",
                "open_student": proj.student.student_id,
                f"{prefix}-course": manual_course.pk,
            },
            follow=False,
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("open_student=", resp["Location"])
        proj.refresh_from_db()
        self.assertTrue(proj.items.filter(course=manual_course, manually_added=True, included=True).exists())

    def test_run_review_add_remove_posts_skip_staleness_refresh(self):
        self._login()
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        proj = run.student_projections.get(student=self.student_clean)
        remove_target = proj.items.filter(included=True).first()
        self.assertIsNotNone(remove_target)
        with patch("apps.advising.views.mark_projection_staleness") as stale_mock:
            resp = self.client.post(
                reverse("advising_projection_run_review", kwargs={"run_id": run.pk}),
                {
                    "action": "remove_next_semester_course",
                    "projection_id": proj.pk,
                    "course_id": remove_target.course.pk,
                },
                follow=False,
            )
        self.assertEqual(resp.status_code, 302)
        stale_mock.assert_not_called()

    def test_run_review_invalid_add_renders_inline_errors(self):
        self._login()
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        proj = run.student_projections.get(student=self.student_clean)
        prefix = f"p{proj.pk}"
        resp = self.client.post(
            reverse("advising_projection_run_review", kwargs={"run_id": run.pk}),
            {
                "action": "add_next_semester_course",
                "projection_id": proj.pk,
                "review_filters": "",
                "open_student": proj.student.student_id,
                f"{prefix}-course": "",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "errorlist")
        self.assertContains(resp, proj.student.student_id)

    def test_run_review_invalid_manual_add_shows_clear_validation_prompt(self):
        self._login()
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        proj = run.student_projections.get(student=self.student_clean)
        already_projected = proj.items.filter(included=True).first()
        self.assertIsNotNone(already_projected)
        prefix = f"p{proj.pk}"
        resp = self.client.post(
            reverse("advising_projection_run_review", kwargs={"run_id": run.pk}),
            {
                "action": "add_next_semester_course",
                "projection_id": proj.pk,
                "review_filters": "",
                "open_student": proj.student.student_id,
                f"{prefix}-course": already_projected.course.pk,
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "not currently addable")

    def test_run_review_matrix_and_student_cards_share_filtered_student_set(self):
        self.student_blocked.academic_level = "Bachelor"
        self.student_blocked.level = "Bachelor"
        self.student_blocked.save(update_fields=["academic_level", "level", "updated_at"])
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        pres = build_projection_matrix_presentation(run=run, level_filter="Bachelor")
        cards = build_projection_run_student_cards(run=run, level_filter="Bachelor")
        self.assertEqual(len(pres["rows"]), len(cards))
        self.assertEqual(pres["student_cards_filtered"], len(cards))
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["student"].student_id, self.student_blocked.student_id)

    def test_run_review_level_filter_matches_normalized_exact_level(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        pres = build_projection_matrix_presentation(run=run, level_filter="Diploma")
        # Diploma should not match "Advanced Diploma" and should match only the clean student in this fixture.
        self.assertGreaterEqual(pres["filtered_count"], 1)
        self.assertTrue(all(r["academic_level"] == "Diploma" for r in pres["rows"]))

    def test_invalid_add_forces_target_student_card_visible_even_if_filtered_out(self):
        self._login()
        # Exclude clean student by filtering to Advanced Diploma via POST review_filters
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        proj = run.student_projections.get(student=self.student_clean)
        prefix = f"p{proj.pk}"
        resp = self.client.post(
            reverse("advising_projection_run_review", kwargs={"run_id": run.pk}),
            {
                "action": "add_next_semester_course",
                "projection_id": proj.pk,
                "review_filters": "level=Advanced%20Diploma",
                "open_student": proj.student.student_id,
                f"{prefix}-course": "",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "errorlist")
        self.assertContains(resp, self.student_clean.student_id)

    def test_materialize_stub_plan_course_links_row_to_catalog(self):
        pc = CurriculumPlanCourse.objects.create(
            plan=self.plan,
            course=None,
            planned_course_code="ZZPLN999",
            planned_course_title="Plan only row",
            level_bucket="Diploma",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SUPPORT,
            display_order=99,
        )
        stats = materialize_stub_plan_course_rows(CurriculumPlanCourse.objects.filter(pk=pc.pk))
        self.assertGreaterEqual(stats["linked"], 1)
        pc.refresh_from_db()
        self.assertIsNotNone(pc.course_id)
        self.assertEqual(pc.course.code, "ZZPLN999")

    def test_projection_student_detail_shows_merged_current_registrations(self):
        """Theory + lab rows must not appear as duplicate course lines on projection review (Phase 9)."""
        StudentCurrentRegistration.objects.create(
            profile=self.student_clean,
            course_code="EGCO1120",
            course_title="Circuit Theory",
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )
        StudentCurrentRegistration.objects.create(
            profile=self.student_clean,
            course_code="EGCO1120P",
            course_title="Circuit Theory Practical",
            section="2",
            session_slots=1,
            term_label="2026 Spring",
        )
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=self.student_clean)
        self._login()
        response = self.client.get(
            reverse(
                "advising_projection_student_detail",
                kwargs={"run_id": run.pk, "projection_id": projection.pk},
            )
        )
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Current term registrations", body)
        self.assertIn("<th>#</th>", body)
        self.assertIn("<th>Credits</th>", body)
        self.assertIn("<th>Notes</th>", body)
        self.assertIn("Total projected credits:", body)
        self.assertNotIn("<th>Bucket</th>", body)
        self.assertNotIn("<th>Warnings</th>", body)
        self.assertEqual(body.count("<td>EGCO1120</td>"), 1)
        self.assertNotIn("EGCO1120P", body)

    def _card_for(self, cards, student_id: str):
        for c in cards:
            if c["student"].student_id == student_id:
                return c
        self.fail(f"Missing card for {student_id}")

    def test_run_review_current_level_registered_excludes_not_done(self):
        """Registered current-level curriculum course should not also appear under not done."""
        StudentCurrentRegistration.objects.create(
            profile=self.student_clean,
            course_code="EGCO2230",
            course_title="Signals",
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        cards = build_projection_run_student_cards(run=run)
        card = self._card_for(cards, self.student_clean.student_id)
        reg_codes = {r.get("course_code") for r in card["registered_rows"]}
        not_done_codes = {r.get("code") for r in card["not_done_rows"]}
        self.assertIn("EGCO2230", reg_codes)
        self.assertNotIn("EGCO2230", not_done_codes)

    def test_run_review_current_level_passed_excludes_registered_and_not_done(self):
        """Passed current-level curriculum course appears only in passed bucket."""
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        cards = build_projection_run_student_cards(run=run)
        card = self._card_for(cards, self.student_clean.student_id)
        passed_codes = {r.get("code") for r in card["passed_level_rows"]}
        reg_codes = {r.get("course_code") for r in card["registered_rows"]}
        not_done_codes = {r.get("code") for r in card["not_done_rows"]}
        self.assertIn("EGCO1110", passed_codes)
        self.assertNotIn("EGCO1110", reg_codes)
        self.assertNotIn("EGCO1110", not_done_codes)

    def test_run_review_current_level_neither_passed_nor_registered_is_not_done(self):
        """Current-level curriculum course that is neither passed nor registered appears only in not done."""
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        cards = build_projection_run_student_cards(run=run)
        card = self._card_for(cards, self.student_clean.student_id)
        passed_codes = {r.get("code") for r in card["passed_level_rows"]}
        reg_codes = {r.get("course_code") for r in card["registered_rows"]}
        not_done_codes = {r.get("code") for r in card["not_done_rows"]}
        self.assertIn("MATH2110", not_done_codes)
        self.assertNotIn("MATH2110", passed_codes)
        self.assertNotIn("MATH2110", reg_codes)

    def test_run_review_course_rows_expose_canonical_projection_states(self):
        """Review payload exposes the four conceptual Excel workflow states."""
        StudentCurrentRegistration.objects.create(
            profile=self.student_clean,
            course_code="EGCO2230",
            course_title="Signals",
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        cards = build_projection_run_student_cards(run=run)
        card = self._card_for(cards, self.student_clean.student_id)

        self.assertTrue(all(row.get("course_state") == "passed" for row in card["passed_level_rows"]))
        self.assertTrue(all(row.get("course_state") == "registered" for row in card["registered_rows"]))
        self.assertTrue(all(row.get("course_state") == "not_done" for row in card["not_done_rows"]))
        self.assertTrue(all(getattr(item, "course_state", None) == "next_semester" for item in card["next_semester_items"]))

    @unittest.skip("Legacy projection contract; superseded by rules-first engine v2.")
    def test_add_course_choices_exclude_passed_registered_projected_and_invalid_courses(self):
        extra_valid = self._add_plan_course(code="ADCH1210", title="Addable Current Course", display_order=95)
        settings = get_projection_settings()
        settings.max_recommended_courses_per_student = 1
        settings.save(update_fields=["max_recommended_courses_per_student"])
        StudentCurrentRegistration.objects.create(
            profile=self.student_clean,
            course_code="EGCO2230",
            course_title="Signals",
            term_label="2026 Spring",
        )
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=self.student_clean)
        projection.candidate_summary_json["current_level_course_states"].append(
            {
                "course_code": extra_valid.code,
                "display_code": extra_valid.code,
                "title": extra_valid.title,
                "requirement_type": CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
                "passed": False,
                "registered": False,
                "not_done": True,
                "projected_eligible": True,
                "not_projectable_reason": "",
            }
        )
        projection.save(update_fields=["candidate_summary_json"])
        card = self._card_for(build_projection_run_student_cards(run=run), self.student_clean.student_id)
        choices = set(card["add_course_form"].fields["course"].queryset.values_list("code", flat=True))
        projected_codes = {item.course.code for item in card["next_semester_items"]}

        self.assertIn(extra_valid.code, choices)
        self.assertFalse(projected_codes & choices)
        self.assertNotIn("EGCO1110", choices)  # passed
        self.assertNotIn("EGCO2230", choices)  # registered
        self.assertNotIn("EGCO2210", choices)  # next-level, not current-level addable

    def test_run_review_registered_theory_lab_variant_excludes_not_done(self):
        """Practical/timetable variants (e.g. EGCO1120P) count as registered for excluding from not done."""
        StudentCurrentRegistration.objects.create(
            profile=self.student_clean,
            course_code="EGCO1120P",
            course_title="Circuit Theory Practical",
            section="2",
            session_slots=1,
            term_label="2026 Spring",
        )
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        cards = build_projection_run_student_cards(run=run)
        card = self._card_for(cards, self.student_clean.student_id)
        # Not done should not contain the base course code if registered via practical row.
        not_done_codes = {r.get("code") for r in card["not_done_rows"]}
        self.assertNotIn("EGCO1120", not_done_codes)

    def test_projection_dashboard_view_and_review_flow(self):
        self._login()
        response = self.client.post(
            reverse("advising_projection_dashboard"),
            {"action": "generate_run", "target_term": "FALL"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Current Run")
        run = ProjectionRun.objects.latest("id")
        projection = run.student_projections.get(student=self.student_clean)
        response = self.client.post(
            reverse(
                "advising_projection_student_detail",
                kwargs={"run_id": run.pk, "projection_id": projection.pk},
            ),
            {
                "action": "review_projection",
                f"review-{projection.pk}-status": "REVIEWED",
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        projection.refresh_from_db()
        self.assertEqual(projection.status, "REVIEWED")

    def test_registrar_aggregate_includes_repeat_and_first_time_columns(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        rows = aggregate_projection_run_registrar(run)
        self.assertTrue(rows)
        sample = rows[0]
        self.assertIn("predicted_repeat_count", sample)
        self.assertIn("predicted_first_time_count", sample)
        self.assertIn("warning_count", sample)

    def test_student_course_matrix_has_rows(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        matrix = build_student_course_matrix(run)
        self.assertTrue(matrix["course_columns"])
        self.assertEqual(len(matrix["rows"]), run.student_projections.count())

    def test_matrix_export_returns_xlsx(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        resp = export_projection_run_matrix_xlsx(run)
        self.assertEqual(resp["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertTrue(resp.content.startswith(b"PK"))

    @unittest.skip("Legacy projection contract; superseded by rules-first engine v2.")
    def test_engine_respects_max_recommended_courses(self):
        settings = get_projection_settings()
        settings.max_recommended_courses_per_student = 1
        settings.save()
        cfg = ProjectionEngineConfig(
            target_term=ProjectionRun.TERM_FALL,
            max_recommended_courses_per_student=1,
            include_mixed_level_if_allowed=False,
        )
        data = generate_student_projection(student=self.student_clean, settings=settings, engine_config=cfg)
        self.assertLessEqual(len(data["predicted_courses"]), 1)
        settings.max_recommended_courses_per_student = 8
        settings.save()

    def test_student_projection_stores_engine_payload(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=self.student_clean)
        self.assertTrue(projection.engine_payload_json)
        self.assertTrue(projection.recommendation_status)

    def test_projection_matrix_presentation_orders_metadata_before_courses(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        pres = build_projection_matrix_presentation(run=run)
        meta_keys = [c.key for c in pres["metadata_columns"]]
        course_keys = [c.key for c in pres["course_columns"]]
        self.assertEqual(meta_keys[0], "student_id")
        self.assertTrue(course_keys)
        self.assertTrue(all(k not in meta_keys for k in course_keys))
        # Deterministic: two runs produce same course column order for same data
        pres2 = build_projection_matrix_presentation(run=run)
        self.assertEqual([c.key for c in pres2["course_columns"]], course_keys)

    def test_projection_review_page_renders_matrix(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        self._login()
        url = reverse("advising_projection_run_review", args=[run.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Student × course matrix")
        self.assertContains(response, "EGCO1120")

    def test_registrar_demand_page_renders(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        req = self._open_request(term=ProjectionRun.TERM_FALL)
        submission = ProjectionRunSubmission.objects.create(
            request=req,
            advisor=self.advisor,
            projection_run=run,
            status=ProjectionRunSubmission.STATUS_ACCEPTED,
        )
        from apps.advising.projection_services import refresh_submission_snapshot

        refresh_submission_snapshot(submission=submission, actor=self.registrar)
        self._login()
        url = reverse("advising_projection_run_registrar_demand", args=[run.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Registrar demand summary")
        self.assertContains(response, "EGCO1120")

    def test_pdf_matrix_and_registrar_responses(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        self._login()
        murl = reverse("advising_projection_run_pdf_matrix", args=[run.pk])
        rurl = reverse("advising_projection_run_pdf_registrar", args=[run.pk])
        mresp = self.client.get(murl)
        rresp = self.client.get(rurl)
        self.assertEqual(mresp.status_code, 200)
        self.assertEqual(rresp.status_code, 200)
        self.assertEqual(mresp["Content-Type"], "application/pdf")
        self.assertEqual(rresp["Content-Type"], "application/pdf")
        self.assertGreater(len(mresp.content), 500)
        self.assertGreater(len(rresp.content), 500)

    def test_pdf_build_helpers_non_empty(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        pres = build_projection_matrix_presentation(run=run)
        pdf_m = build_advisor_matrix_pdf_bytes(presentation=pres)
        demand = build_registrar_demand_rows(run)
        pdf_r = build_registrar_demand_pdf_bytes(run_header=pres["run_header"], demand_rows=demand)
        self.assertTrue(pdf_m.startswith(b"%PDF"))
        self.assertTrue(pdf_r.startswith(b"%PDF"))

    def test_presentation_graceful_when_no_eval_items(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        pres = build_projection_matrix_presentation(run=run)
        row = pres["rows"][0]
        self.assertIn("progression", row)
        self.assertIn("english", row)

    # --- Regeneration / default-run scoping (Projection Engine v2 persistence) ---

    def test_generate_redirects_to_run_scoped_dashboard(self):
        self._login()
        response = self.client.post(
            reverse("advising_projection_dashboard"),
            {"action": "generate_run"},
            follow=False,
        )
        self.assertEqual(response.status_code, 302)
        run = ProjectionRun.objects.latest("id")
        self.assertEqual(response.url, reverse("advising_projection_dashboard_run", args=[run.pk]))

    def test_superuser_dashboard_defaults_to_own_latest_run_not_other_advisor(self):
        self.advisor.is_superuser = True
        self.advisor.save(update_fields=["is_superuser"])

        other_student = AdvisingStudentProfile.objects.create(
            advisor=self.other_advisor,
            student_id="99Z8888",
            student_name="Other Advisee",
            specialization="Computer Engineering",
            academic_level="Diploma",
            level="Diploma",
            status_code="ACTIVE",
            cumulative_gpa="3.00",
            level_gpa="3.00",
            current_semester_label="2026 Fall",
            transcript_summary_json={"program": "Computer Engineering"},
            analysis_status="READY",
        )
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.other_advisor,
            file=ContentFile(_pdf_bytes(["Student No : 99Z8888", "EGCO1110 ENGINEERING FOUNDATIONS 3 B 3.0 P"]), name="99Z8888.pdf"),
            original_name="99Z8888.pdf",
            metadata={"student_id": "99Z8888"},
        )
        other_student.latest_transcript_artifact = artifact
        other_student.save(update_fields=["latest_transcript_artifact"])

        run_mine = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        run_other = generate_projection_run(advisor=self.other_advisor, target_term=ProjectionRun.TERM_FALL)
        self.assertGreater(run_other.pk, run_mine.pk)

        current = get_projection_run_for_advisor(user=self.advisor, run_id=None)
        self.assertIsNotNone(current)
        self.assertEqual(current.pk, run_mine.pk)

        self._login()
        response = self.client.get(reverse("advising_projection_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f"Current Run #{run_mine.pk}")
        self.assertNotContains(response, f"Current Run #{run_other.pk}")

    def test_regenerate_replaces_engine_snapshot_payload(self):
        from apps.advising import projection_services as ps

        AdvisingStudentProfile.objects.filter(advisor=self.advisor).exclude(pk=self.student_clean.pk).delete()

        real_gen = ps.generate_student_projection
        phase = {"n": 0}

        def wrapped(*args, **kwargs):
            phase["n"] += 1
            base = real_gen(*args, **kwargs)
            if phase["n"] == 1:
                return {
                    **base,
                    "predicted_courses": [
                        {
                            "course_code": "EGCO2210",
                            "source_bucket": "CURRICULUM_DUE",
                            "reason_code": "CURRICULUM_DUE_NOW",
                            "reason_text": "Due",
                            "warning_codes": [],
                        },
                    ],
                }
            return {
                **base,
                "predicted_courses": [
                    {
                        "course_code": "MATH2110",
                        "source_bucket": "CURRICULUM_DUE",
                        "reason_code": "CURRICULUM_DUE_NOW",
                        "reason_text": "Due",
                        "warning_codes": [],
                    },
                    {
                        "course_code": "EGCO2210",
                        "source_bucket": "CURRICULUM_DUE",
                        "reason_code": "CURRICULUM_DUE_NOW",
                        "reason_text": "Due",
                        "warning_codes": [],
                    },
                ],
            }

        with patch.object(ps, "generate_student_projection", side_effect=wrapped):
            run_a = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
            run_b = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)

        proj_a = run_a.student_projections.get(student=self.student_clean)
        proj_b = run_b.student_projections.get(student=self.student_clean)

        codes_a = [r.get("course_code") for r in (proj_a.engine_payload_json or {}).get("predicted_courses") or []]
        codes_b = [r.get("course_code") for r in (proj_b.engine_payload_json or {}).get("predicted_courses") or []]

        self.assertEqual(codes_a, ["EGCO2210"])
        self.assertEqual(codes_b, ["MATH2110", "EGCO2210"])

    def test_older_run_review_shows_newer_draft_banner(self):
        old_run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        new_run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)

        self._login()
        response = self.client.get(reverse("advising_projection_run_review", args=[old_run.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Newer draft available")
        self.assertContains(response, f"Open run #{new_run.pk}")

    def test_blocked_deferred_rows_on_run_review_cards(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        proj = run.student_projections.get(student=self.student_clean)
        StudentProjectionExclusion.objects.create(
            projection=proj,
            course=None,
            course_code="UNEN3104",
            course_title="PUBLIC SPEAKING",
            reason_code=StudentProjectionExclusion.REASON_BLOCKED_PREREQUISITE,
            reason_text="Prerequisite not satisfied: UNEN1203",
            sort_order=1,
        )
        cards = build_projection_run_student_cards(run=run)
        card = next(c for c in cards if c["student"].student_id == self.student_clean.student_id)
        codes = [ex.course_code for ex in card["blocked_deferred_rows"]]
        self.assertIn("UNEN3104", codes)
        self.assertIn("UNEN1203", card["blocked_deferred_rows"][0].reason_text)

    def test_latest_projection_run_for_advisor_matches_dashboard_default(self):
        r1 = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        r2 = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        self.assertEqual(latest_projection_run_for_advisor(self.advisor).pk, r2.pk)
        self.assertEqual(get_projection_run_for_advisor(user=self.advisor, run_id=None).pk, r2.pk)
        self.assertEqual(get_projection_run_for_advisor(user=self.advisor, run_id=r1.pk).pk, r1.pk)
