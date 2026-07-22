"""COURSE-WORKSPACE-H2C-A-B — Course Delivery Follow-up (cf03) services.

Staff record actual topic delivery against the approved CDP weekly topic plan in
eight bi-weekly periods (weeks 2–16). Week 1 start date is set by the Program
Coordinator (or HoU / superuser) and drives derived due dates.
"""

from __future__ import annotations

from datetime import date, timedelta

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.utils import timezone

from apps.accounts.role_policy import has_staff_profile
from apps.accounts.role_resolution import get_effective_role_key
from apps.course_workspace.course_delivery_followup_constants import (
    AUDIT_FOLLOWUP_CREATED,
    AUDIT_FOLLOWUP_SUBMITTED,
    AUDIT_FOLLOWUP_UPDATED,
    AUDIT_FOLLOWUP_WEEK1_SET,
    FOLLOWUP_PERIODS,
)
from apps.course_workspace.models import (
    CourseDeliveryFollowup,
    CourseDeliveryFollowupEntry,
    CourseDeliveryFollowupSchedule,
    CourseDeliveryFollowupSection,
    CourseOffering,
    StaffTimetableCourseLine,
)
from apps.course_workspace.qa_compliance_display import find_approved_cdp_for_offering
from apps.course_workspace.scoping import (
    offering_matches_manage_scope,
    resolve_workspace_manage_scope,
    user_is_assigned_to_offering,
)
from apps.course_workspace.timetable_constants import STATUS_APPROVED
from apps.workflows.audit_log import AuditScopeSnapshot, create_audit_log


class FollowupError(Exception):
    """Domain error for Course Delivery Follow-up operations."""


# --- Due date derivation -------------------------------------------------


def period_due_date(week1_start_date: date, week_no: int) -> date:
    """Last day of the covered follow-up week, relative to Week 1 start.

    Week 1 spans days 0–6, so week ``n`` ends on day ``7*n - 1``.
    """
    return week1_start_date + timedelta(days=7 * week_no - 1)


def get_schedule(offering: CourseOffering) -> CourseDeliveryFollowupSchedule | None:
    return getattr(offering, "delivery_followup_schedule", None) or (
        CourseDeliveryFollowupSchedule.objects.filter(course_offering=offering).first()
    )


# --- Week 1 setup permission + write ------------------------------------


def user_can_set_week1(user: AbstractBaseUser | None, offering: CourseOffering) -> bool:
    """PC / HoU / HoD (same branch + unit scope) or superuser may set Week 1."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if not has_staff_profile(user):
        return False
    role = get_effective_role_key(user)
    if role not in {"PROGRAM_COORDINATOR", "HOU", "HOD"}:
        return False
    scope = resolve_workspace_manage_scope(user)
    return offering_matches_manage_scope(offering, scope)


def _scope_for_offering(offering: CourseOffering) -> AuditScopeSnapshot:
    return AuditScopeSnapshot(
        branch=(offering.branch or "").strip(),
        unit=(offering.unit or "").strip(),
        department=(offering.department or "").strip(),
        course_code=(offering.course.code if offering.course_id else "").strip(),
        specialization=(offering.specialization or "").strip(),
    )


@transaction.atomic
def set_week1_start_date(
    user: AbstractBaseUser,
    offering: CourseOffering,
    week1_start_date: date,
) -> CourseDeliveryFollowupSchedule:
    if not user_can_set_week1(user, offering):
        raise FollowupError("You cannot set the follow-up start date for this course.")
    if week1_start_date is None:
        raise FollowupError("Week 1 start date is required.")

    profile = user.staff_profile if has_staff_profile(user) else None
    schedule, _created = CourseDeliveryFollowupSchedule.objects.update_or_create(
        course_offering=offering,
        defaults={
            "week1_start_date": week1_start_date,
            "set_by": profile,
            "set_at": timezone.now(),
        },
    )
    create_audit_log(
        user,
        AUDIT_FOLLOWUP_WEEK1_SET,
        "CourseDeliveryFollowupSchedule",
        schedule.pk,
        after={
            "course_offering_id": offering.pk,
            "week1_start_date": week1_start_date.isoformat(),
        },
        scope=_scope_for_offering(offering),
    )
    return schedule


# --- Section derivation --------------------------------------------------


def derive_sections_for_staff(
    offering: CourseOffering,
    staff_profile,
) -> tuple[list[int], str]:
    """Return ``(section_numbers, source_label)`` derived from Staff Timetable lines.

    Prefers an APPROVED staff timetable; falls back to any current timetable for the
    staff/course/term. Sections are never invented — an empty list means no reliable
    source exists yet.
    """
    if staff_profile is None or not offering.term_id:
        return [], ""

    lines = (
        StaffTimetableCourseLine.objects.filter(
            course_offering=offering,
            timetable__staff_profile=staff_profile,
            timetable__term_id=offering.term_id,
        )
        .select_related("timetable")
        .order_by("-timetable__status", "-timetable__updated_at")
    )
    approved = [ln for ln in lines if ln.timetable.status == STATUS_APPROVED]
    chosen = approved or list(lines)
    for line in chosen:
        nums = _clean_sections(line.sections_normalized)
        if nums:
            label = (
                "Staff Timetable (approved)"
                if line.timetable.status == STATUS_APPROVED
                else "Staff Timetable"
            )
            return nums, label
    return [], ""


def _clean_sections(raw) -> list[int]:
    out: list[int] = []
    if not isinstance(raw, (list, tuple)):
        return out
    for v in raw:
        try:
            n = int(v)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in out:
            out.append(n)
    return sorted(out)


# --- CDP planned topic derivation ---------------------------------------


def _first_int(value) -> int | None:
    s = str(value or "").strip()
    digits = ""
    for ch in s:
        if ch.isdigit():
            digits += ch
        elif digits:
            break
    return int(digits) if digits else None


def build_cdp_topic_choices(cdp, *, source: str = "theory") -> list[dict]:
    """Approved-CDP weekly topic distribution as selectable choices.

    ``source`` is ``\"theory\"`` (default) or ``\"practical\"``.
    Each choice: ``{"key", "week_no", "topic", "label"}``. Keys are stable within a
    CDP (week + position + source) so previously selected actual topics can be re-marked.
    """
    if cdp is None:
        return []
    data = getattr(cdp, "data", None) or {}
    field = "weekly_practical" if (source or "").strip().lower() == "practical" else "weekly_theory"
    rows = data.get(field) or []
    # Keep theory keys as ``wN:i`` for backward compatibility with saved entries;
    # practical keys use ``pwN:i`` so sources never collide.
    key_prefix = "pw" if field == "weekly_practical" else "w"
    choices: list[dict] = []
    per_week: dict[int | None, int] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        topic = str(row.get("topic") or "").strip()
        if not topic:
            continue
        wk = _first_int(row.get("week_no"))
        idx = per_week.get(wk, 0)
        per_week[wk] = idx + 1
        key = f"{key_prefix}{wk if wk is not None else 'x'}:{idx}"
        label = f"Week {wk}: {topic}" if wk is not None else topic
        choices.append({"key": key, "week_no": wk, "topic": topic, "label": label})
    choices.sort(key=lambda c: (c["week_no"] is None, c["week_no"] or 0))
    return choices


MISSING_PRACTICAL_TOPICS_MESSAGE = (
    "Approved CDP practical topic distribution is not available."
)


def has_cdp_topic_distribution(cdp, *, source: str = "theory") -> bool:
    return bool(build_cdp_topic_choices(cdp, source=source))


def topic_source_for_staff_on_offering(offering, staff_profile) -> str:
    from apps.course_workspace.role_display import (
        followup_topic_source_for_role,
        primary_role_for_staff_on_offering,
    )

    role = primary_role_for_staff_on_offering(offering, staff_profile)
    return followup_topic_source_for_role(role)


def _planned_topics_for_period(choices: list[dict], week_start: int, week_end: int) -> str:
    labels = [
        c["label"]
        for c in choices
        if c["week_no"] is not None and week_start <= c["week_no"] <= week_end
    ]
    return "\n".join(labels)


# --- Follow-up record lifecycle -----------------------------------------


def get_followup_for_staff(
    offering: CourseOffering,
    staff_profile,
) -> CourseDeliveryFollowup | None:
    if staff_profile is None:
        return None
    return (
        CourseDeliveryFollowup.objects.filter(
            course_offering=offering,
            staff_profile=staff_profile,
        )
        .select_related("course", "term", "course_offering", "staff_profile")
        .first()
    )


def _scope_for_followup(followup: CourseDeliveryFollowup) -> AuditScopeSnapshot:
    return AuditScopeSnapshot(
        branch=(followup.branch or "").strip(),
        unit=(followup.unit or "").strip(),
        department="",
        course_code=(followup.course.code if followup.course_id else "").strip(),
        specialization=(followup.specialization or "").strip(),
    )


def _ensure_entries(followup: CourseDeliveryFollowup, cdp, *, source: str = "theory") -> None:
    """Create any missing 8-period entries per existing section (idempotent)."""
    choices = build_cdp_topic_choices(cdp, source=source)
    for section in followup.sections.all():
        existing = {e.period_no for e in section.entries.all()}
        for period in FOLLOWUP_PERIODS:
            if period.period_no in existing:
                continue
            planned = _planned_topics_for_period(
                choices, period.cdp_week_start, period.cdp_week_end
            )
            CourseDeliveryFollowupEntry.objects.create(
                followup=followup,
                section=section,
                section_number=section.section_number,
                period_no=period.period_no,
                week_no=period.week_no,
                cdp_week_start=period.cdp_week_start,
                cdp_week_end=period.cdp_week_end,
                planned_topics=planned,
            )


@transaction.atomic
def create_or_get_followup(
    user: AbstractBaseUser,
    offering: CourseOffering,
    staff_profile,
) -> tuple[CourseDeliveryFollowup, bool]:
    """Return ``(followup, created)``.

    Requires an approved CDP and at least one derived section. Snapshots planned
    topics from the approved CDP into each period entry. Idempotent.
    """
    existing = get_followup_for_staff(offering, staff_profile)
    topic_source = topic_source_for_staff_on_offering(offering, staff_profile)
    if existing is not None:
        cdp = find_approved_cdp_for_offering(offering)
        _ensure_entries(existing, cdp, source=topic_source)
        return existing, False

    cdp = find_approved_cdp_for_offering(offering)
    if cdp is None:
        raise FollowupError("An approved CDP is required before starting follow-up.")
    sections, _label = derive_sections_for_staff(offering, staff_profile)
    if not sections:
        raise FollowupError("Handled sections are not available yet.")

    followup = CourseDeliveryFollowup.objects.create(
        course_offering=offering,
        staff_profile=staff_profile,
        term=offering.term,
        course=offering.course,
        branch=offering.branch,
        unit=offering.unit or "",
        specialization=offering.specialization or "",
        status=CourseDeliveryFollowup.Status.DRAFT,
        created_by=user,
    )
    for num in sections:
        CourseDeliveryFollowupSection.objects.create(
            followup=followup,
            section_number=num,
        )
    _ensure_entries(followup, cdp, source=topic_source)
    create_audit_log(
        user,
        AUDIT_FOLLOWUP_CREATED,
        "CourseDeliveryFollowup",
        followup.pk,
        after={
            "course_offering_id": offering.pk,
            "staff_profile_id": staff_profile.pk,
            "sections": sections,
        },
        scope=_scope_for_followup(followup),
    )
    return followup, True


# --- Permissions ---------------------------------------------------------


def user_can_view_followup(user: AbstractBaseUser | None, followup: CourseDeliveryFollowup) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if has_staff_profile(user) and user.staff_profile.pk == followup.staff_profile_id:
        return True
    scope = resolve_workspace_manage_scope(user)
    role = get_effective_role_key(user)
    if role in {"PROGRAM_COORDINATOR", "HOU", "HOD"} and offering_matches_manage_scope(
        followup.course_offering, scope
    ):
        return True
    return False


def user_can_edit_followup(user: AbstractBaseUser | None, followup: CourseDeliveryFollowup) -> bool:
    """Only the follow-up's own staff member (or superuser) may edit entries."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if not has_staff_profile(user):
        return False
    return user.staff_profile.pk == followup.staff_profile_id


# --- Save / submit -------------------------------------------------------


def _apply_topic_selection(entry: CourseDeliveryFollowupEntry, keys, choices_by_key) -> None:
    clean_keys: list[str] = []
    labels: list[str] = []
    for k in keys or []:
        k = str(k)
        if k in choices_by_key and k not in clean_keys:
            clean_keys.append(k)
            labels.append(choices_by_key[k]["label"])
    entry.actual_topic_keys = clean_keys
    entry.actual_topics_delivered = "\n".join(labels)


@transaction.atomic
def save_followup_entries(
    user: AbstractBaseUser,
    followup: CourseDeliveryFollowup,
    entry_updates: dict[int, dict],
) -> CourseDeliveryFollowup:
    """Save selected actual topics + delay reason per entry.

    ``entry_updates`` maps entry pk -> ``{"topic_keys": [...], "delay_reason": str}``.
    """
    if not user_can_edit_followup(user, followup):
        raise FollowupError("You cannot edit this Course Delivery Follow-up.")
    if followup.status not in (
        CourseDeliveryFollowup.Status.DRAFT,
        CourseDeliveryFollowup.Status.RETURNED,
    ):
        raise FollowupError("This follow-up can no longer be edited.")

    cdp = find_approved_cdp_for_offering(followup.course_offering)
    topic_source = topic_source_for_staff_on_offering(
        followup.course_offering, followup.staff_profile
    )
    choices_by_key = {c["key"]: c for c in build_cdp_topic_choices(cdp, source=topic_source)}

    for entry in followup.entries.all():
        upd = entry_updates.get(entry.pk)
        if upd is None:
            continue
        _apply_topic_selection(entry, upd.get("topic_keys"), choices_by_key)
        entry.delay_reason = (upd.get("delay_reason") or "").strip()
        if entry.actual_topic_keys:
            entry.status = CourseDeliveryFollowupEntry.Status.SAVED
        elif entry.status == CourseDeliveryFollowupEntry.Status.SUBMITTED:
            entry.status = CourseDeliveryFollowupEntry.Status.SAVED
        entry.save(
            update_fields=[
                "actual_topic_keys",
                "actual_topics_delivered",
                "delay_reason",
                "status",
                "updated_at",
            ]
        )
    followup.save(update_fields=["updated_at"])
    create_audit_log(
        user,
        AUDIT_FOLLOWUP_UPDATED,
        "CourseDeliveryFollowup",
        followup.pk,
        after={"course_offering_id": followup.course_offering_id},
        scope=_scope_for_followup(followup),
    )
    return followup


def followup_incomplete_entries(followup: CourseDeliveryFollowup) -> list[CourseDeliveryFollowupEntry]:
    """Entries missing at least one selected actual topic."""
    return [e for e in followup.entries.all() if not e.actual_topic_keys]


@transaction.atomic
def submit_followup(
    user: AbstractBaseUser,
    followup: CourseDeliveryFollowup,
) -> CourseDeliveryFollowup:
    if not user_can_edit_followup(user, followup):
        raise FollowupError("You cannot submit this Course Delivery Follow-up.")
    if not followup.entries.exists():
        raise FollowupError("There are no follow-up entries to submit.")
    if followup_incomplete_entries(followup):
        raise FollowupError(
            "Select at least one actual topic delivered for every week and section "
            "before submitting."
        )

    now = timezone.now()
    followup.entries.update(status=CourseDeliveryFollowupEntry.Status.SUBMITTED)
    followup.status = CourseDeliveryFollowup.Status.SUBMITTED
    followup.submitted_at = now
    followup.save(update_fields=["status", "submitted_at", "updated_at"])
    create_audit_log(
        user,
        AUDIT_FOLLOWUP_SUBMITTED,
        "CourseDeliveryFollowup",
        followup.pk,
        after={"course_offering_id": followup.course_offering_id},
        scope=_scope_for_followup(followup),
    )
    return followup


# --- Readiness helper (cf03) --------------------------------------------


def followup_is_complete(followup: CourseDeliveryFollowup | None) -> bool:
    """All entries submitted with at least one selected actual topic."""
    if followup is None:
        return False
    if followup.status not in (
        CourseDeliveryFollowup.Status.SUBMITTED,
        CourseDeliveryFollowup.Status.COMPLETED,
    ):
        return False
    entries = list(followup.entries.all())
    if not entries:
        return False
    return all(
        e.status == CourseDeliveryFollowupEntry.Status.SUBMITTED and e.actual_topic_keys
        for e in entries
    )
