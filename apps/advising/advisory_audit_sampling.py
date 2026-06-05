from __future__ import annotations

from apps.advising.evaluation_persistence import get_latest_evaluation_run
from apps.advising.models import AdvisingStudentProfile, StudentCurrentRegistration

from .advisory_audit_advisors import is_pt_student_id


def is_ojt_only_student(profile: AdvisingStudentProfile) -> bool:
    code = (profile.status_code or "").strip().upper()
    if code == "OJT":
        return True
    freshness = profile.source_freshness_json or {}
    contact = (freshness.get("advisee_contact_type") or "").strip().upper()
    if contact == "OJT" and code != "STD":
        return True
    return False


def has_current_semester_registration(profile: AdvisingStudentProfile) -> bool:
    return StudentCurrentRegistration.objects.filter(profile=profile).exists()


def student_level_bucket(profile: AdvisingStudentProfile) -> str:
    raw = (profile.academic_level or profile.level or "").strip().lower()
    return raw or "unknown"


def student_has_mixing_status(profile: AdvisingStudentProfile) -> bool:
    run = get_latest_evaluation_run(student=profile)
    if not run:
        return False
    for item in run.items.all():
        if item.rule_code != "level_mixing":
            continue
        status = (item.data_used or {}).get("level_mixing_status") or ""
        if status in {"ALLOWED", "PENDING"}:
            return True
        if item.allowed is True:
            return True
    return False


def eligible_students_for_advisor(advisor_id: int) -> list[AdvisingStudentProfile]:
    qs = (
        AdvisingStudentProfile.objects.filter(advisor_id=advisor_id)
        .select_related("latest_transcript_artifact")
        .prefetch_related("current_registrations")
        .order_by("student_name", "student_id")
    )
    out: list[AdvisingStudentProfile] = []
    for profile in qs:
        if is_ojt_only_student(profile):
            continue
        if not has_current_semester_registration(profile):
            continue
        out.append(profile)
    return out


def _pick_one(pool: list[AdvisingStudentProfile], predicate) -> tuple[AdvisingStudentProfile | None, list[AdvisingStudentProfile]]:
    for idx, profile in enumerate(pool):
        if predicate(profile):
            chosen = pool.pop(idx)
            return chosen, pool
    return None, pool


def sample_students_for_advisor(
    advisor_id: int,
    *,
    target_size: int = 5,
) -> list[AdvisingStudentProfile]:
    """
    Stratified sample up to ``target_size`` eligible advisees: prefer probation, mixing, and distinct levels.
    """
    pool = eligible_students_for_advisor(advisor_id)
    if len(pool) <= target_size:
        return pool

    selected: list[AdvisingStudentProfile] = []
    used_levels: set[str] = set()

    chosen, pool = _pick_one(pool, lambda p: bool(p.is_on_probation) or bool((p.probation_label or "").strip()))
    if chosen:
        selected.append(chosen)
        used_levels.add(student_level_bucket(chosen))

    if len(selected) < target_size:
        chosen, pool = _pick_one(pool, student_has_mixing_status)
        if chosen:
            selected.append(chosen)
            used_levels.add(student_level_bucket(chosen))

    while len(selected) < target_size and pool:
        chosen, pool = _pick_one(
            pool,
            lambda p, levels=used_levels: student_level_bucket(p) not in levels,
        )
        if not chosen:
            break
        selected.append(chosen)
        used_levels.add(student_level_bucket(chosen))

    for profile in pool:
        if len(selected) >= target_size:
            break
        if profile.pk not in {s.pk for s in selected}:
            selected.append(profile)

    return selected[:target_size]
