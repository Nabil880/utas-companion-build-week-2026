from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.utils import timezone

from apps.catalog.models import Course

from apps.advising.course_equivalencies import (
    canonicalize_advising_course_code,
    frozenset_advising_identity_codes,
)

from .models import (
    AdvisingStudentProfile,
    CourseAdvisingMeta,
    CurriculumPlan,
    CurriculumPlanCourse,
    PolicyPackVersion,
    RuleValue,
    StudentCurrentRegistration,
)
from .policy_registry import DEFAULT_POLICY_PACK_CODE
from .policy_services import get_active_policy_version, get_active_rule_values, get_curriculum_plan
from .services import _extract_pdf_text
from .timetable_import import merge_current_registration_row_dicts


PASSING_GRADES = {"A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "P"}
FAILING_GRADES = {"F", "FW"}
WITHDRAWN_GRADES = {"W", "WD"}


@dataclass
class CourseAttemptContext:
    course_code: str
    course_title: str
    credit_hours: Decimal | None
    grade: str
    result_status: str
    passed: bool
    failed: bool
    withdrawn: bool
    semester_label: str = ""
    points: Decimal | None = None
    raw_line: str = ""


@dataclass
class AdvisingEvaluationContext:
    student: AdvisingStudentProfile
    policy_version: PolicyPackVersion | None
    curriculum_plan: CurriculumPlan | None
    curriculum_courses: list[CurriculumPlanCourse]
    course_attempts: list[CourseAttemptContext]
    latest_attempt_by_course: dict[str, CourseAttemptContext]
    current_level_key: str
    next_level_key: str
    target_courses: list[Course]
    simulation_mode: bool
    simulation_overrides: dict[str, Any]
    snapshot_data: dict[str, Any]
    missing_inputs: dict[str, str] = field(default_factory=dict)
    target_pairing_groups: dict[str, list[str]] = field(default_factory=dict)
    # Normalized catalog codes from timetable import (in progress — not passed/failed/completed).
    currently_registered_codes: frozenset[str] = field(default_factory=frozenset)


def _clean(value: str) -> str:
    return " ".join((value or "").split()).strip()


def _normalize_level(value: str) -> str:
    text = _clean(value).upper().replace("-", " ").replace("_", " ")
    if "DSY" in text:
        return "DSY"
    if "ADVANCED" in text:
        return "ADVANCED_DIPLOMA"
    if "BACHELOR" in text:
        return "BACHELOR"
    if "DIPLOMA" in text:
        # Policy rows use "DSY" for diploma-second-year mixing; transcripts usually say "Diploma" or
        # "Diploma Second Year" without the DSY token. Treat those as DSY. Keep a separate bucket only
        # for explicit first-year / DFY wording when it appears in the level string.
        if re.search(r"\b(FIRST\s*YEAR|1\s*ST\s*YEAR|DFY)\b", text):
            return "DIPLOMA"
        return "DSY"
    return text or "UNKNOWN"


def _next_level(level_key: str) -> str:
    transitions = {
        "DSY": "ADVANCED_DIPLOMA",
        "DIPLOMA": "ADVANCED_DIPLOMA",
        "ADVANCED_DIPLOMA": "BACHELOR",
    }
    return transitions.get(level_key, "")


def _semester_sort_key(label: str) -> tuple[int, int]:
    text = _clean(label)
    years = re.findall(r"(20\d{2})", text)
    year = int(years[-1]) if years else 0
    lower = text.lower()
    if "spring" in lower or "s2" in lower:
        sem = 1
    elif "summer" in lower:
        sem = 2
    elif "fall" in lower or "autumn" in lower or "s1" in lower:
        sem = 3
    elif "semester 1" in lower:
        sem = 1
    elif "semester 2" in lower:
        sem = 2
    elif "semester 3" in lower:
        sem = 3
    else:
        sem = 0
    return (year, sem)


def _coerce_decimal(value) -> Decimal | None:
    if value in ("", None):
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except Exception:
        return None


# Standard UTAS row: CODE + TITLE + CREDITS + GRADE + (POINTS) + RESULT
_RE_TRANSCRIPT_ROW_STANDARD = re.compile(
    r"^([A-Z]{3,}\d{3,})\s+(.+?)\s+(\d+(?:\.\d+)?)\s+([A-Z][+-]?|F|FW|W)\s+(?:(\d+(?:\.\d+)?)\s+)?([A-Z]+)(?:\s+.*)?$"
)
# PDF text sometimes drops the title (only CODE + CREDITS + GRADE + POINTS + RESULT).
_RE_TRANSCRIPT_ROW_COMPACT = re.compile(
    r"^([A-Z]{3,}\d{3,})\s+(\d+(?:\.\d+)?)\s+([A-Z][+-]?|F|FW|W)\s+(?:(\d+(?:\.\d+)?)\s+)?([A-Z]+)(?:\s+.*)?$"
)
# Title may run into tokens like "LL3" with no separate credit-hour column before the letter grade.
_RE_TRANSCRIPT_ROW_TITLE_GRADE_POINTS = re.compile(
    r"^([A-Z]{3,}\d{3,})\s+(.+?)\s+([A-Z][+-]?|F|FW|W)\s+(\d+(?:\.\d+)?)\s+([A-Z]+)(?:\s+.*)?$"
)


def _course_attempt_context_from_tokens(
    *,
    course_code: str,
    course_title: str,
    credit_hours: Decimal | None,
    grade: str,
    points: Decimal | None,
    result_token: str,
    semester_label: str,
    raw_line: str,
) -> CourseAttemptContext:
    grade = _clean(grade).upper()
    result_token = _clean(result_token).upper()
    withdrawn = grade in WITHDRAWN_GRADES or result_token == "W"
    failed = grade in FAILING_GRADES or result_token == "F"
    passed = grade in PASSING_GRADES or result_token == "P"
    if withdrawn:
        result_status = "WITHDRAWN"
    elif failed:
        result_status = "FAIL"
    elif passed:
        result_status = "PASS"
    else:
        result_status = result_token or "UNKNOWN"
    return CourseAttemptContext(
        course_code=course_code,
        course_title=_clean(course_title),
        credit_hours=credit_hours,
        grade=grade,
        points=points,
        semester_label=semester_label,
        result_status=result_status,
        passed=passed,
        failed=failed,
        withdrawn=withdrawn,
        raw_line=raw_line,
    )


def _extract_course_attempts_from_text(text: str) -> list[CourseAttemptContext]:
    attempts: list[CourseAttemptContext] = []
    current_semester = ""
    for raw_line in text.splitlines():
        line = _clean(raw_line)
        if not line:
            continue
        semester_match = re.match(r"Semester\s*:\s*(.+)$", line, flags=re.IGNORECASE)
        if semester_match:
            current_semester = _clean(semester_match.group(1))
            continue
        legacy_semester_match = re.match(r"^\d{4}\s*-\s*\d{4}\s*\(\s*Semester\s*\d+\s*\)", line, flags=re.IGNORECASE)
        if legacy_semester_match:
            current_semester = line
            continue

        match = _RE_TRANSCRIPT_ROW_STANDARD.match(line)
        if match:
            attempts.append(
                _course_attempt_context_from_tokens(
                    course_code=match.group(1),
                    course_title=match.group(2),
                    credit_hours=_coerce_decimal(match.group(3)),
                    grade=match.group(4),
                    points=_coerce_decimal(match.group(5)),
                    result_token=match.group(6),
                    semester_label=current_semester,
                    raw_line=line,
                )
            )
            continue

        match = _RE_TRANSCRIPT_ROW_COMPACT.match(line)
        if match:
            attempts.append(
                _course_attempt_context_from_tokens(
                    course_code=match.group(1),
                    course_title="",
                    credit_hours=_coerce_decimal(match.group(2)),
                    grade=match.group(3),
                    points=_coerce_decimal(match.group(4)),
                    result_token=match.group(5),
                    semester_label=current_semester,
                    raw_line=line,
                )
            )
            continue

        match = _RE_TRANSCRIPT_ROW_TITLE_GRADE_POINTS.match(line)
        if match:
            tail_title = _clean(match.group(2))
            credit_guess: Decimal | None = None
            m_ll = re.search(r"\bLL\s*(\d)\s*$", tail_title, flags=re.IGNORECASE)
            if m_ll:
                credit_guess = _coerce_decimal(m_ll.group(1))
            attempts.append(
                _course_attempt_context_from_tokens(
                    course_code=match.group(1),
                    course_title=tail_title,
                    credit_hours=credit_guess,
                    grade=match.group(3),
                    points=_coerce_decimal(match.group(4)),
                    result_token=match.group(5),
                    semester_label=current_semester,
                    raw_line=line,
                )
            )
            continue

    return attempts


class PolicyResolver:
    def __init__(self, policy_code: str = DEFAULT_POLICY_PACK_CODE):
        self.policy_code = policy_code
        self._policy_version: PolicyPackVersion | None = None
        self._group_cache: dict[str, list[RuleValue]] = {}

    @property
    def active_version(self) -> PolicyPackVersion | None:
        if self._policy_version is None:
            self._policy_version = get_active_policy_version(self.policy_code)
        return self._policy_version

    def group_values(self, group_code: str) -> list[RuleValue]:
        if group_code not in self._group_cache:
            self._group_cache[group_code] = get_active_rule_values(group_code=group_code, policy_version=self.active_version)
        return self._group_cache[group_code]

    def first_group_value(self, group_code: str) -> RuleValue | None:
        values = self.group_values(group_code)
        return values[0] if values else None

    def progression_rule(self, *, current_level: str) -> RuleValue | None:
        current_level = _normalize_level(current_level)
        for value in self.group_values("english_progression"):
            payload = value.json_value or {}
            rule_current_level = _normalize_level(payload.get("current_level") or value.from_level or value.scope_value)
            if rule_current_level == current_level:
                return value
        return None

    def level_mixing_rule(self, *, from_level: str, to_level: str) -> RuleValue | None:
        from_level = _normalize_level(from_level)
        to_level = _normalize_level(to_level)
        for value in self.group_values("level_mixing"):
            if _normalize_level(value.from_level) == from_level and _normalize_level(value.to_level) == to_level:
                return value
        return None


class CurriculumResolver:
    def get_plan_for_specialization(self, specialization: str) -> CurriculumPlan | None:
        if not specialization:
            return None
        return get_curriculum_plan(specialization=specialization)

    def current_level_courses(self, plan: CurriculumPlan | None, level_key: str) -> list[CurriculumPlanCourse]:
        if not plan:
            return []
        normalized_level = _normalize_level(level_key)
        results = []
        for plan_course in plan.plan_courses.select_related("course", "equivalent_course", "replacement_course").all():
            bucket_key = _normalize_level(plan_course.level_bucket)
            if bucket_key == normalized_level or normalized_level in bucket_key:
                results.append(plan_course)
        return results


class AdvisingContextBuilder:
    def __init__(self, policy_resolver: PolicyResolver | None = None, curriculum_resolver: CurriculumResolver | None = None):
        self.policy_resolver = policy_resolver or PolicyResolver()
        self.curriculum_resolver = curriculum_resolver or CurriculumResolver()

    def build(
        self,
        *,
        student: AdvisingStudentProfile,
        target_course_codes: list[str] | None = None,
        simulation_overrides: dict[str, Any] | None = None,
    ) -> AdvisingEvaluationContext:
        simulation_overrides = simulation_overrides or {}
        summary = dict(student.transcript_summary_json or {})

        snapshot_data = {
            "student_id": student.student_id,
            "student_name": student.student_name,
            "utas_email": simulation_overrides.get("utas_email", student.utas_email),
            "mobile_number": simulation_overrides.get("mobile_number", student.mobile_number),
            "status_code": simulation_overrides.get("status_code", student.status_code),
            "department": simulation_overrides.get("department", student.department or summary.get("department", "")),
            "unit": simulation_overrides.get("unit", student.unit),
            "specialization": simulation_overrides.get("specialization", student.specialization or student.program or summary.get("program", "")),
            "academic_level": simulation_overrides.get("academic_level", student.academic_level or student.level),
            "intake_semester": simulation_overrides.get("intake_semester", student.intake_semester),
            "current_semester_label": simulation_overrides.get("current_semester_label", student.current_semester_label or summary.get("latest_semester", "")),
            "total_advised_current_sem": simulation_overrides.get("total_advised_current_sem", student.total_advised_current_sem),
            "total_registered_current_sem": simulation_overrides.get("total_registered_current_sem", student.total_registered_current_sem),
            "semester_gpa": simulation_overrides.get("semester_gpa", student.semester_gpa),
            "cumulative_gpa": simulation_overrides.get("cumulative_gpa", student.cumulative_gpa),
            "level_gpa": simulation_overrides.get("level_gpa", student.level_gpa),
            "probation_status": simulation_overrides.get("probation_status", student.probation_status or student.probation_label),
            "eligibility_status": simulation_overrides.get("eligibility_status", student.eligibility_status),
            "fdl4_score": simulation_overrides.get("fdl4_score", student.fdl4_score),
            "ielts_score": simulation_overrides.get("ielts_score", student.ielts_score),
            "is_on_probation": simulation_overrides.get("is_on_probation", student.is_on_probation),
        }

        transcript_text = ""
        if student.latest_transcript_artifact_id and student.latest_transcript_artifact and student.latest_transcript_artifact.file:
            transcript_file = student.latest_transcript_artifact.file
            transcript_file.open("rb")
            try:
                transcript_text = _extract_pdf_text(transcript_file.read())
            finally:
                transcript_file.close()

        course_attempts = _extract_course_attempts_from_text(transcript_text)
        for override in simulation_overrides.get("override_attempts", []) or []:
            course_attempts.append(
                CourseAttemptContext(
                    course_code=override.get("course_code", ""),
                    course_title=override.get("course_title", override.get("course_code", "")),
                    credit_hours=_coerce_decimal(override.get("credit_hours")),
                    grade=override.get("grade", ""),
                    result_status=override.get("result_status", ""),
                    passed=bool(override.get("passed")),
                    failed=bool(override.get("failed")),
                    withdrawn=bool(override.get("withdrawn")),
                    semester_label=override.get("semester_label", ""),
                    points=_coerce_decimal(override.get("points")),
                    raw_line=override.get("raw_line", "SIMULATED"),
                )
            )
        latest_attempt_by_course: dict[str, CourseAttemptContext] = {}
        for attempt in sorted(
            course_attempts,
            key=lambda item: (
                _semester_sort_key(item.semester_label),
                canonicalize_advising_course_code(item.course_code),
                item.course_code,
            ),
        ):
            canon_id = canonicalize_advising_course_code(attempt.course_code)
            if canon_id:
                latest_attempt_by_course[canon_id] = attempt

        specialization = snapshot_data["specialization"]
        curriculum_plan = self.curriculum_resolver.get_plan_for_specialization(specialization)
        curriculum_courses = list(curriculum_plan.plan_courses.select_related("course", "equivalent_course", "replacement_course").all()) if curriculum_plan else []
        current_level_key = _normalize_level(snapshot_data["academic_level"])
        next_level_key = _next_level(current_level_key)

        target_course_codes = target_course_codes or simulation_overrides.get("target_course_codes") or []
        target_courses = list(Course.objects.filter(code__in=target_course_codes))
        target_pairing_groups: dict[str, list[str]] = {}
        if target_courses:
            metas = CourseAdvisingMeta.objects.filter(course__in=target_courses).select_related("course")
            for meta in metas:
                if meta.theory_practical_pairing_group:
                    target_pairing_groups.setdefault(meta.theory_practical_pairing_group, []).append(meta.course.code)

        override_regs = simulation_overrides.get("currently_registered_codes")
        if override_regs is not None:
            reg_rows_raw = [
                {"course_code": str(c).strip(), "course_title": "", "section": "", "session_slots": 1, "term_label": ""}
                for c in override_regs
                if str(c).strip()
            ]
            currently_registered_codes = frozenset_advising_identity_codes([r["course_code"] for r in reg_rows_raw])
            reg_rows = merge_current_registration_row_dicts(reg_rows_raw)
        else:
            reg_rows_raw = list(
                StudentCurrentRegistration.objects.filter(profile=student)
                .order_by("course_code", "pk")
                .values("course_code", "course_title", "section", "session_slots", "term_label")
            )
            currently_registered_codes = frozenset_advising_identity_codes(
                (row["course_code"] or "") for row in reg_rows_raw if row.get("course_code")
            )
            reg_rows = merge_current_registration_row_dicts(reg_rows_raw)
        snapshot_data["currently_registered"] = list(reg_rows)
        snapshot_data["currently_registered_course_codes"] = sorted(currently_registered_codes)

        missing_inputs = {}
        for key in ("specialization", "academic_level", "current_semester_label"):
            if not snapshot_data.get(key):
                missing_inputs[key] = f"{key.replace('_', ' ').title()} is not available in the current advising snapshot."

        return AdvisingEvaluationContext(
            student=student,
            policy_version=self.policy_resolver.active_version,
            curriculum_plan=curriculum_plan,
            curriculum_courses=curriculum_courses,
            course_attempts=course_attempts,
            latest_attempt_by_course=latest_attempt_by_course,
            current_level_key=current_level_key,
            next_level_key=next_level_key,
            target_courses=target_courses,
            simulation_mode=bool(simulation_overrides),
            simulation_overrides=simulation_overrides,
            snapshot_data=snapshot_data,
            missing_inputs=missing_inputs,
            target_pairing_groups=target_pairing_groups,
            currently_registered_codes=currently_registered_codes,
        )

    def build_fingerprint(self, context: AdvisingEvaluationContext) -> str:
        curriculum_stamp = ""
        if context.curriculum_plan:
            curriculum_stamp = "|".join(
                [
                    context.curriculum_plan.curriculum_version,
                    context.curriculum_plan.updated_at.isoformat(),
                    str(max((item.updated_at for item in context.curriculum_courses), default=context.curriculum_plan.updated_at).isoformat()),
                ]
            )
        payload = {
            "student_id": context.student.student_id,
            "student_updated_at": context.student.updated_at.isoformat(),
            "latest_import_batch": context.student.latest_import_batch_id,
            "latest_transcript_artifact": context.student.latest_transcript_artifact_id,
            "snapshot": context.snapshot_data,
            "policy_version_id": context.policy_version.pk if context.policy_version else None,
            "policy_version_updated_at": context.policy_version.updated_at.isoformat() if context.policy_version else "",
            "curriculum_stamp": curriculum_stamp,
            "target_courses": [course.code for course in context.target_courses],
            "simulation": context.simulation_mode,
            "simulation_overrides": context.simulation_overrides,
            "attempts": [
                {
                    "course_code": attempt.course_code,
                    "semester_label": attempt.semester_label,
                    "grade": attempt.grade,
                    "result_status": attempt.result_status,
                }
                for attempt in context.course_attempts
            ],
            "current_registrations": sorted(context.currently_registered_codes),
        }
        encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()
