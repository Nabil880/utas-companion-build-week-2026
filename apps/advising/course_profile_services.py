from __future__ import annotations

from dataclasses import dataclass

from apps.catalog.models import Course
from apps.final_results.schemes import LAB_SUBWEIGHTS, OVERALL_WEIGHTS

from .models import CourseAdvisingMeta


TAG_EXAM_HEAVY = "EXAM_HEAVY"
TAG_LAB_HEAVY = "LAB_HEAVY"
TAG_BALANCED = "BALANCED"
TAG_NO_FINAL = "NO_FINAL"
TAG_NO_LAB = "NO_LAB"
TAG_PRACTICAL_ONLY = "PRACTICAL_ONLY"
TAG_THEORY_DOMINANT = "THEORY_DOMINANT"
TAG_LAB_DOMINANT = "LAB_DOMINANT"
TAG_CONTINUOUS_ASSESSMENT_HEAVY = "CONTINUOUS_ASSESSMENT_HEAVY"
TAG_HIGH_FRAGMENTATION = "HIGH_FRAGMENTATION"
TAG_LOWER_FINAL_PRESSURE = "LOWER_FINAL_PRESSURE"
TAG_HANDS_ON_FRIENDLY = "HANDS_ON_FRIENDLY"
TAG_EXAM_RISK = "EXAM_RISK"
TAG_CONTINUOUS_PERFORMER_FRIENDLY = "CONTINUOUS_PERFORMER_FRIENDLY"
TAG_PAIRED_THEORY_PRACTICAL = "PAIRED_THEORY_PRACTICAL"

TAG_LABELS = {
    TAG_EXAM_HEAVY: "Exam-heavy",
    TAG_LAB_HEAVY: "Lab-heavy",
    TAG_BALANCED: "Balanced",
    TAG_NO_FINAL: "No final",
    TAG_NO_LAB: "No lab",
    TAG_PRACTICAL_ONLY: "Practical only",
    TAG_THEORY_DOMINANT: "Theory-dominant",
    TAG_LAB_DOMINANT: "Lab-dominant",
    TAG_CONTINUOUS_ASSESSMENT_HEAVY: "Continuous-assessment heavy",
    TAG_HIGH_FRAGMENTATION: "High fragmentation",
    TAG_LOWER_FINAL_PRESSURE: "Lower final pressure",
    TAG_HANDS_ON_FRIENDLY: "Hands-on friendly",
    TAG_EXAM_RISK: "Exam-risk",
    TAG_CONTINUOUS_PERFORMER_FRIENDLY: "Continuous-performer friendly",
    TAG_PAIRED_THEORY_PRACTICAL: "Paired workload",
}

TAG_ORDER = [
    TAG_EXAM_HEAVY,
    TAG_LAB_HEAVY,
    TAG_BALANCED,
    TAG_NO_FINAL,
    TAG_NO_LAB,
    TAG_PRACTICAL_ONLY,
    TAG_THEORY_DOMINANT,
    TAG_LAB_DOMINANT,
    TAG_CONTINUOUS_ASSESSMENT_HEAVY,
    TAG_HIGH_FRAGMENTATION,
    TAG_LOWER_FINAL_PRESSURE,
    TAG_HANDS_ON_FRIENDLY,
    TAG_EXAM_RISK,
    TAG_CONTINUOUS_PERFORMER_FRIENDLY,
    TAG_PAIRED_THEORY_PRACTICAL,
]


@dataclass(frozen=True)
class DerivedCourseProfile:
    course_id: int
    course_code: str
    course_title: str
    course_type: int | None
    credit_hours: int | None
    hours_theory: int | None
    hours_practical: int | None
    final_exam_present: bool
    final_exam_weight: int
    theory_test_count: int
    mid_assessment_present: bool
    test2_present: bool
    lab_present: bool
    lab_weight: int
    activity_weight: int
    lab_has_mid: bool
    lab_has_final: bool
    assessment_mode: str
    advisory_tags: list[str]
    derived_summary_text: str
    manual_tags: list[str]
    manual_removed_tags: list[str]
    effective_tags: list[str]
    manual_notes: str


def _sort_tags(tags: set[str] | list[str]) -> list[str]:
    unique = {tag for tag in (tags or []) if tag}
    return sorted(unique, key=lambda tag: (TAG_ORDER.index(tag) if tag in TAG_ORDER else len(TAG_ORDER), tag))


def _tag_labels(tags: list[str]) -> list[str]:
    return [TAG_LABELS.get(tag, tag.replace("_", " ").title()) for tag in tags]


def _safe_type(course: Course) -> int | None:
    try:
        return int(course.course_type)
    except (TypeError, ValueError):
        return None


def _weights_for(course: Course) -> tuple[dict[str, int], dict[str, int]]:
    course_type = _safe_type(course)
    overall = OVERALL_WEIGHTS.get(course_type, {"test1": 0, "mid": 0, "test2": 0, "lab_total": 0, "final_exam": 0})
    lab = LAB_SUBWEIGHTS.get(course_type, {"lab_total": 0, "lab_activity": 0, "lab_mid_assessment": 0, "lab_final_assessment": 0})
    return overall, lab


def _assessment_mode(*, final_exam_weight: int, lab_weight: int, theory_test_count: int, mid_present: bool) -> str:
    if final_exam_weight == 0 and lab_weight > 0 and theory_test_count == 0 and not mid_present:
        return TAG_PRACTICAL_ONLY
    if final_exam_weight == 0:
        return TAG_CONTINUOUS_ASSESSMENT_HEAVY
    if lab_weight >= 60:
        return TAG_LAB_HEAVY
    if final_exam_weight >= 40:
        return TAG_EXAM_HEAVY
    return TAG_BALANCED


def _derived_tags(*, course: Course, meta: CourseAdvisingMeta | None, overall: dict[str, int], lab: dict[str, int]) -> set[str]:
    final_exam_weight = int(overall.get("final_exam") or 0)
    lab_weight = int(overall.get("lab_total") or 0)
    theory_weight = int(overall.get("test1") or 0) + int(overall.get("mid") or 0) + int(overall.get("test2") or 0) + final_exam_weight
    theory_test_count = int((overall.get("test1") or 0) > 0) + int((overall.get("test2") or 0) > 0)
    mid_present = int(overall.get("mid") or 0) > 0
    fragment_count = (
        int((overall.get("test1") or 0) > 0)
        + int((overall.get("mid") or 0) > 0)
        + int((overall.get("test2") or 0) > 0)
        + int(final_exam_weight > 0)
        + int((lab.get("lab_activity") or 0) > 0)
        + int((lab.get("lab_mid_assessment") or 0) > 0)
        + int((lab.get("lab_final_assessment") or 0) > 0)
    )
    tags: set[str] = set()

    if final_exam_weight >= 40:
        tags.add(TAG_EXAM_HEAVY)
        tags.add(TAG_EXAM_RISK)
    if lab_weight >= 50:
        tags.add(TAG_LAB_HEAVY)
        tags.add(TAG_HANDS_ON_FRIENDLY)
    if lab_weight == 0:
        tags.add(TAG_NO_LAB)
    if final_exam_weight == 0:
        tags.add(TAG_NO_FINAL)
        tags.add(TAG_LOWER_FINAL_PRESSURE)
        tags.add(TAG_CONTINUOUS_ASSESSMENT_HEAVY)
        tags.add(TAG_CONTINUOUS_PERFORMER_FRIENDLY)
    elif final_exam_weight <= 20:
        tags.add(TAG_LOWER_FINAL_PRESSURE)
        tags.add(TAG_CONTINUOUS_PERFORMER_FRIENDLY)
    if final_exam_weight == 0 and lab_weight > 0 and theory_test_count == 0 and not mid_present:
        tags.add(TAG_PRACTICAL_ONLY)
    if fragment_count >= 4:
        tags.add(TAG_HIGH_FRAGMENTATION)
    if theory_weight and lab_weight and abs(theory_weight - lab_weight) <= 15:
        tags.add(TAG_BALANCED)
    if lab_weight > theory_weight or (course.hours_practical or 0) > (course.hours_theory or 0):
        tags.add(TAG_LAB_DOMINANT)
    if theory_weight >= lab_weight or (course.hours_theory or 0) > (course.hours_practical or 0):
        tags.add(TAG_THEORY_DOMINANT)
    if meta and meta.theory_practical_pairing_group:
        tags.add(TAG_PAIRED_THEORY_PRACTICAL)
    return tags


def _derived_summary(*, assessment_mode: str, effective_tags: list[str], final_exam_weight: int, lab_weight: int, overall: dict[str, int], lab: dict[str, int], meta: CourseAdvisingMeta | None) -> str:
    summary_parts = [
        f"{TAG_LABELS.get(assessment_mode, assessment_mode.replace('_', ' ').title())} assessment profile.",
        f"Final exam {'present' if final_exam_weight > 0 else 'not used'}",
    ]
    if final_exam_weight > 0:
        summary_parts[-1] += f" ({final_exam_weight}%)."
    else:
        summary_parts[-1] += "."
    if lab_weight > 0:
        summary_parts.append(f"Lab component contributes {lab_weight}% with activity {lab.get('lab_activity') or 0}%.")
    else:
        summary_parts.append("No assessed lab component.")
    if overall.get("test2"):
        summary_parts.append("Includes two theory tests.")
    elif overall.get("test1"):
        summary_parts.append("Includes one theory test.")
    if overall.get("mid"):
        summary_parts.append("Includes a mid assessment.")
    if TAG_EXAM_RISK in effective_tags:
        summary_parts.append("May be risky for weak exam-takers.")
    if TAG_HANDS_ON_FRIENDLY in effective_tags:
        summary_parts.append("Likely suits hands-on learners.")
    if TAG_CONTINUOUS_PERFORMER_FRIENDLY in effective_tags:
        summary_parts.append("Better suited to steady continuous performers.")
    if meta and meta.manual_notes:
        summary_parts.append(f"Advisor note: {meta.manual_notes}")
    return " ".join(summary_parts)


class CourseAdvisingProfileService:
    def _build_profile(self, *, course: Course, meta: CourseAdvisingMeta | None) -> DerivedCourseProfile:
        overall, lab = _weights_for(course)
        final_exam_weight = int(overall.get("final_exam") or 0)
        lab_weight = int(overall.get("lab_total") or 0)
        theory_test_count = int((overall.get("test1") or 0) > 0) + int((overall.get("test2") or 0) > 0)
        mid_assessment_present = int((overall.get("mid") or 0) > 0) > 0
        test2_present = int((overall.get("test2") or 0) > 0) > 0
        assessment_mode = _assessment_mode(
            final_exam_weight=final_exam_weight,
            lab_weight=lab_weight,
            theory_test_count=theory_test_count,
            mid_present=mid_assessment_present,
        )
        derived_tags = _sort_tags(_derived_tags(course=course, meta=meta, overall=overall, lab=lab))
        manual_tags = _sort_tags((meta.advisory_tags if meta else []) or [])
        manual_removed_tags = _sort_tags((meta.manual_removed_tags if meta else []) or [])
        effective_tags = _sort_tags((set(derived_tags) | set(manual_tags)) - set(manual_removed_tags))
        return DerivedCourseProfile(
            course_id=course.pk,
            course_code=course.code,
            course_title=course.title,
            course_type=_safe_type(course),
            credit_hours=course.credit_hours,
            hours_theory=course.hours_theory,
            hours_practical=course.hours_practical,
            final_exam_present=final_exam_weight > 0,
            final_exam_weight=final_exam_weight,
            theory_test_count=theory_test_count,
            mid_assessment_present=mid_assessment_present,
            test2_present=test2_present,
            lab_present=lab_weight > 0,
            lab_weight=lab_weight,
            activity_weight=int(lab.get("lab_activity") or 0),
            lab_has_mid=int(lab.get("lab_mid_assessment") or 0) > 0,
            lab_has_final=int(lab.get("lab_final_assessment") or 0) > 0,
            assessment_mode=assessment_mode,
            advisory_tags=derived_tags,
            derived_summary_text=_derived_summary(
                assessment_mode=assessment_mode,
                effective_tags=effective_tags,
                final_exam_weight=final_exam_weight,
                lab_weight=lab_weight,
                overall=overall,
                lab=lab,
                meta=meta,
            ),
            manual_tags=manual_tags,
            manual_removed_tags=manual_removed_tags,
            effective_tags=effective_tags,
            manual_notes=(meta.manual_notes if meta else "") or "",
        )

    def get_course_profile(self, course_id: int) -> dict | None:
        course = Course.objects.filter(pk=course_id).first()
        if not course:
            return None
        meta = CourseAdvisingMeta.objects.filter(course=course).first()
        return self.serialize(self._build_profile(course=course, meta=meta))

    def get_course_profile_by_code(self, code: str) -> dict | None:
        course = Course.objects.filter(code__iexact=(code or "").strip()).first()
        if not course:
            return None
        meta = CourseAdvisingMeta.objects.filter(course=course).first()
        return self.serialize(self._build_profile(course=course, meta=meta))

    def get_bulk_course_profiles(self, courses: list[Course]) -> dict[str, dict]:
        if not courses:
            return {}
        metas = CourseAdvisingMeta.objects.filter(course__in=courses).select_related("course")
        meta_map = {meta.course_id: meta for meta in metas}
        return {
            course.code: self.serialize(self._build_profile(course=course, meta=meta_map.get(course.pk)))
            for course in courses
        }

    def summarize_semester_load(self, courses: list[Course]) -> dict:
        profile_map = self.get_bulk_course_profiles(courses)
        profiles = [profile_map[course.code] for course in courses if course.code in profile_map]
        counts = {
            "exam_heavy": sum(TAG_EXAM_HEAVY in profile["effective_tags"] for profile in profiles),
            "lab_heavy": sum(TAG_LAB_HEAVY in profile["effective_tags"] for profile in profiles),
            "no_final": sum(TAG_NO_FINAL in profile["effective_tags"] for profile in profiles),
            "practical_only": sum(TAG_PRACTICAL_ONLY in profile["effective_tags"] for profile in profiles),
            "balanced": sum(TAG_BALANCED in profile["effective_tags"] for profile in profiles),
            "high_fragmentation": sum(TAG_HIGH_FRAGMENTATION in profile["effective_tags"] for profile in profiles),
        }
        if counts["exam_heavy"] > counts["lab_heavy"] and counts["exam_heavy"] >= 2:
            load_shape = "Exam-dominant"
        elif counts["lab_heavy"] > counts["exam_heavy"] and counts["lab_heavy"] >= 2:
            load_shape = "Lab-dominant"
        else:
            load_shape = "Balanced"
        warnings = []
        if counts["exam_heavy"] >= 3:
            warnings.append("High final-exam concentration")
        if counts["lab_heavy"] >= 3:
            warnings.append("Heavy lab commitment")
        if counts["high_fragmentation"] >= 3:
            warnings.append("Many fragmented assessment courses")
        return {
            "counts": counts,
            "load_shape": load_shape,
            "warnings": warnings,
            "summary_badges": [
                f"{counts['exam_heavy']} exam-heavy courses",
                f"{counts['lab_heavy']} lab-heavy courses",
                f"{counts['no_final']} no-final courses",
            ],
        }

    @staticmethod
    def serialize(profile: DerivedCourseProfile) -> dict:
        payload = profile.__dict__.copy()
        payload["advisory_tag_labels"] = _tag_labels(profile.advisory_tags)
        payload["manual_tag_labels"] = _tag_labels(profile.manual_tags)
        payload["effective_tag_labels"] = _tag_labels(profile.effective_tags)
        payload["assessment_mode_label"] = TAG_LABELS.get(profile.assessment_mode, profile.assessment_mode.replace("_", " ").title())
        return payload


course_advising_profile_service = CourseAdvisingProfileService()
