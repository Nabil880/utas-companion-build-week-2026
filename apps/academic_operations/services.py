from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.accounts.role_resolution import get_effective_role_key
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence
from apps.workflows.audit_log import create_audit_log

from . import models

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractUser


DUE_SOON_DAYS = 7

# Batch generation modes (semester-aware; not RRULE)
GENERATION_MODE_CUSTOM_BASE_DATE = "custom_base_date"
GENERATION_MODE_TERM_START = "term_start"
GENERATION_MODE_ACADEMIC_WEEK = "academic_week"
GENERATION_MODE_CHOICES = [
    (GENERATION_MODE_CUSTOM_BASE_DATE, "Custom base date"),
    (GENERATION_MODE_TERM_START, "Term start"),
    (GENERATION_MODE_ACADEMIC_WEEK, "Academic week"),
]


def log_academic_operations_audit(
    actor,
    action: str,
    entity_type: str,
    entity_id: str | int,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    """Append one central AuditLog row (dashboard scope applies separately)."""
    if not actor or not getattr(actor, "is_authenticated", False):
        return
    create_audit_log(
        actor,
        action,
        entity_type,
        entity_id,
        before=before,
        after=after,
    )


def compact_operations_task_audit_fields(
    task: models.OperationsTask,
) -> dict[str, Any]:
    """Compact task fields for AuditLog JSON (no description bodies)."""
    return {
        "title": (task.title or "")[:200],
        "status": task.status,
        "priority": task.priority,
        "is_active": bool(task.is_active),
        "due_date": task.due_date.isoformat() if task.due_date else None,
        "scope_type": task.scope_type,
        "target_branch": (task.target_branch or "").strip(),
        "created_by_id": task.created_by_id,
        "source_template_id": task.source_template_id,
    }


def compact_operations_task_template_audit_fields(
    template: models.OperationsTaskTemplate,
) -> dict[str, Any]:
    """Compact template fields for AuditLog JSON (no description bodies)."""
    return {
        "title": (template.title or "")[:200],
        "is_active": bool(template.is_active),
        "scope_type": template.scope_type,
        "target_branch": (template.target_branch or "").strip(),
        "priority": template.priority,
    }


def _day_offset_within_week(template: models.OperationsTaskTemplate) -> int:
    o = template.recommended_day_offset_within_week
    return 0 if o is None else int(o)


def resolve_generation_base_date(
    template: models.OperationsTaskTemplate,
    *,
    generation_mode: str,
    form_base_date: date | None,
    term_start_date: date | None,
    batch_academic_week_number: int | None,
) -> tuple[date, int | None]:
    """
    Per-template anchor date for default_start_offset_days / default_due_offset_days.

    Returns (resolved_anchor_date, effective_academic_week_number or None for metadata).
    """
    t = template
    pa = t.planning_anchor_type
    dayw = _day_offset_within_week(t)
    w_from_batch = batch_academic_week_number
    w_from_template = t.recommended_week_number
    w_effective: int | None = None

    if generation_mode == GENERATION_MODE_CUSTOM_BASE_DATE:
        if form_base_date is None:
            raise ValidationError(
                "A base date is required for custom base date generation."
            )
        if pa in (
            models.OperationsTaskTemplate.PLANNING_ANCHOR_CUSTOM,
            models.OperationsTaskTemplate.PLANNING_ANCHOR_TERM_START,
        ):
            return form_base_date, None
        if pa == models.OperationsTaskTemplate.PLANNING_ANCHOR_ACADEMIC_WEEK:
            return form_base_date + timedelta(days=dayw), None

    if generation_mode == GENERATION_MODE_TERM_START:
        if term_start_date is None:
            raise ValidationError(
                "A term start date is required for term-anchored generation."
            )
        if pa in (
            models.OperationsTaskTemplate.PLANNING_ANCHOR_CUSTOM,
            models.OperationsTaskTemplate.PLANNING_ANCHOR_TERM_START,
        ):
            return term_start_date, None
        if pa == models.OperationsTaskTemplate.PLANNING_ANCHOR_ACADEMIC_WEEK:
            w_effective = w_from_batch if w_from_batch is not None else w_from_template
            if w_effective is None:
                raise ValidationError(
                    f"Template “{t.title}” uses academic week anchoring; set a "
                    "week in the batch form or a recommended week on the template."
                )
            w = w_effective
            week_start = term_start_date + timedelta(days=(w - 1) * 7)
            return week_start + timedelta(days=dayw), w

    if generation_mode == GENERATION_MODE_ACADEMIC_WEEK:
        if term_start_date is None:
            raise ValidationError(
                "A term start date is required for academic week generation."
            )
        w_effective = w_from_batch if w_from_batch is not None else w_from_template
        if w_effective is None:
            raise ValidationError(
                "Set the academic week for this run (or use a template with a "
                "recommended week number)."
            )
        w = w_effective
        week_start = term_start_date + timedelta(days=(w - 1) * 7)
        if pa in (
            models.OperationsTaskTemplate.PLANNING_ANCHOR_CUSTOM,
            models.OperationsTaskTemplate.PLANNING_ANCHOR_TERM_START,
        ):
            return week_start, w
        if pa == models.OperationsTaskTemplate.PLANNING_ANCHOR_ACADEMIC_WEEK:
            return week_start + timedelta(days=dayw), w

    raise ValidationError("Unknown generation mode.")


def build_task_generation_metadata(
    *,
    generation_mode: str,
    academic_term: AcademicTermSequence | None,
    term_start_date: date | None,
    batch_academic_week_number: int | None,
    effective_academic_week_number: int | None,
    base_date_resolved: date,
) -> dict[str, Any]:
    term_label = str(academic_term) if academic_term is not None else None
    return {
        "generation_mode": generation_mode,
        "academic_term_id": academic_term.id if academic_term is not None else None,
        "academic_term_label": term_label,
        "term_start_date": term_start_date.isoformat()
        if term_start_date is not None
        else None,
        "batch_academic_week_number": batch_academic_week_number,
        "effective_academic_week_number": effective_academic_week_number,
        "base_date_resolved": base_date_resolved.isoformat(),
    }


# --- Provenance (presentation / staff UI) ----------------------------------


_GENERATION_MODE_DISPLAY = {
    GENERATION_MODE_CUSTOM_BASE_DATE: "Custom base date",
    GENERATION_MODE_TERM_START: "Term start",
    GENERATION_MODE_ACADEMIC_WEEK: "Academic week",
}


def _format_stored_date_for_display(value: Any) -> str:
    """Readable date string from metadata (ISO or other)."""
    if value is None:
        return ""
    s = str(value).strip()
    if not s:
        return ""
    if len(s) >= 10 and s[4:5] == "-" and s[7:8] == "-":
        return s[:10]
    return s


def task_provenance_display_rows(
    task: models.OperationsTask,
) -> list[dict[str, str]]:
    """
    Ordered label/value rows for the task detail page. Omits empty values.
    Safe with missing or partial generation_metadata_json.
    """
    rows: list[dict[str, str]] = []
    st = getattr(task, "source_template", None)
    if st is not None:
        rows.append({"label": "Source template", "value": (st.title or "").strip() or "—"})

    meta = task.generation_metadata_json
    if not meta or not isinstance(meta, dict):
        return rows

    mode = meta.get("generation_mode")
    if mode:
        label = _GENERATION_MODE_DISPLAY.get(
            str(mode), str(mode).replace("_", " ").title()
        )
        rows.append({"label": "Generation mode", "value": label})

    term_lbl = meta.get("academic_term_label")
    if term_lbl is not None and str(term_lbl).strip():
        rows.append({"label": "Academic term", "value": str(term_lbl).strip()})

    tsd = meta.get("term_start_date")
    if tsd:
        fd = _format_stored_date_for_display(tsd)
        if fd:
            rows.append({"label": "Term start date", "value": fd})

    wk = meta.get("effective_academic_week_number")
    if wk is None:
        wk = meta.get("batch_academic_week_number")
    if wk is not None:
        try:
            rows.append({"label": "Academic week", "value": str(int(wk))})
        except (TypeError, ValueError):
            pass

    bdr = meta.get("base_date_resolved")
    if bdr:
        fd = _format_stored_date_for_display(bdr)
        if fd:
            rows.append({"label": "Resolved base date", "value": fd})

    return rows


def task_has_provenance_for_display(task: models.OperationsTask) -> bool:
    """True if the task detail should show a provenance block."""
    return len(task_provenance_display_rows(task)) > 0


def task_card_provenance_hints(task: models.OperationsTask) -> dict[str, Any]:
    """
    Hints for board/notification list rows: at most a template line and a week badge.
    """
    from_template = bool(getattr(task, "source_template_id", None))
    week_badge: str | None = None
    meta = task.generation_metadata_json
    if meta and isinstance(meta, dict):
        w = meta.get("effective_academic_week_number")
        if w is None:
            w = meta.get("batch_academic_week_number")
        if w is not None:
            try:
                week_badge = f"Week {int(w)}"
            except (TypeError, ValueError):
                week_badge = None
    return {
        "from_template": from_template,
        "week_badge": week_badge,
    }


def user_can_create_department_scoped_tasks(user: AbstractUser | None) -> bool:
    """Whether this user may create department-scoped operational tasks."""
    from apps.accounts import role_policy

    return role_policy.user_may_create_academic_operations_task_department(user)


def user_can_create_unit_scoped_tasks(user: AbstractUser | None) -> bool:
    """Whether this user may create unit-scoped operational tasks."""
    from apps.accounts import role_policy

    return role_policy.user_may_create_academic_operations_task_unit(user)


def get_staff_profile_for_user(user) -> StaffProfile | None:
    if not user or not getattr(user, "is_authenticated", False):
        return None
    return StaffProfile.objects.filter(user=user).first()


def resolve_target_branch_for_creator(user) -> str:
    """
    Branch stamp for non-superuser academic operations creates.
    Superusers must select target_branch explicitly in forms.
    """
    if not user or not getattr(user, "is_authenticated", False):
        raise ValidationError("Authentication required.")
    if getattr(user, "is_superuser", False):
        return ""
    prof = get_staff_profile_for_user(user)
    if prof is None:
        raise ValidationError("A staff profile is required for this action.")
    branch = (prof.branch or "").strip()
    if not branch:
        raise ValidationError(
            "Your staff profile has no branch set. Contact an administrator "
            "before creating academic operations records."
        )
    if branch not in dict(UtasBranch.choices):
        raise ValidationError(
            "Your staff profile branch is not recognized. Contact an administrator."
        )
    return branch


def _scoped_branch_q(branch: str) -> Q:
    """
    Match records with non-blank target_branch equal to branch (case-insensitive).
    Legacy blank target_branch rows never match (no dept/unit-only fallback).
    """
    normalized = normalize_branch_value(branch)
    if not normalized:
        return Q(pk__in=[])
    return Q(target_branch__iexact=normalized) & ~Q(target_branch="")


def _manageable_scope_q_for_profile(profile: StaffProfile, role_key: str) -> Q | None:
    """Branch + department/unit Q for coordinator manage lists; None if no access."""
    branch = normalize_branch_value(profile.branch)
    if not branch:
        return None
    branch_q = _scoped_branch_q(branch)
    dept = (profile.department or "").strip()
    unit = (profile.unit or "").strip()
    if role_key == "OPERATIONS_COORDINATOR_DEPARTMENT":
        if not dept:
            return None
        return branch_q & Q(
            scope_type=models.OperationsTask.SCOPE_DEPARTMENT,
            target_department=dept,
        )
    if role_key in ("OPERATIONS_COORDINATOR_UNIT", "HOU"):
        if not unit:
            return None
        return branch_q & Q(
            scope_type=models.OperationsTask.SCOPE_UNIT,
            target_unit=unit,
        )
    return None


def _visibility_filter_for_profile(
    profile: StaffProfile, *, is_active: bool = True
) -> Q:
    """
    Branch + department or branch + unit visibility for staff recipients.
    Requires non-blank profile.branch. Legacy blank target_branch is excluded.
    """
    branch = normalize_branch_value(profile.branch)
    if not branch:
        return Q(pk__in=[])
    dept = (profile.department or "").strip()
    unit = (profile.unit or "").strip()
    branch_q = _scoped_branch_q(branch)
    cond = Q()
    if dept:
        cond |= branch_q & Q(
            scope_type=models.OperationsTask.SCOPE_DEPARTMENT,
            target_department=dept,
        )
    if unit:
        cond |= branch_q & Q(
            scope_type=models.OperationsTask.SCOPE_UNIT,
            target_unit=unit,
        )
    if not cond:
        return Q(pk__in=[])
    return Q(is_active=is_active) & cond


def _visible_tasks_base_qs() -> QuerySet[models.OperationsTask]:
    return models.OperationsTask.objects.all()


def list_visible_tasks_for_user(
    user, *, is_active: bool = True
) -> QuerySet[models.OperationsTask]:
    """
    Branch + department/unit scoped tasks visible to staff recipients.
    No StaffProfile or blank profile.branch => no tasks.
  """
    prof = get_staff_profile_for_user(user)
    if prof is None:
        return _visible_tasks_base_qs().none()
    q = _visibility_filter_for_profile(prof, is_active=is_active)
    return _visible_tasks_base_qs().filter(q)


def count_unread_tasks_for_user(user) -> int:
    visible = list_visible_tasks_for_user(user)
    read_exists = models.OperationsTaskRead.objects.filter(
        task_id=OuterRef("pk"), user_id=user.id
    )
    return visible.annotate(_has_read=Exists(read_exists)).filter(_has_read=False).count()


def count_overdue_visible_tasks_for_user(
    user, *, today: date | None = None
) -> int:
    if today is None:
        today = timezone.localdate()
    vis = list_visible_tasks_for_user(user)
    return (
        vis.filter(due_date__isnull=False, due_date__lt=today)
        .exclude(
            status__in=[
                models.OperationsTask.STATUS_DONE,
                models.OperationsTask.STATUS_CANCELLED,
            ]
        )
        .count()
    )


def count_due_soon_visible_tasks_for_user(
    user, *, today: date | None = None, within_days: int = DUE_SOON_DAYS
) -> int:
    """
    Tasks that are not terminal, have a due date in [today, today + within_days] inclusive
    and are not already overdue.
    """
    if today is None:
        today = timezone.localdate()
    end = today + timedelta(days=within_days)
    vis = list_visible_tasks_for_user(user)
    return (
        vis.filter(
            due_date__isnull=False,
            due_date__gte=today,
            due_date__lte=end,
        )
        .exclude(
            status__in=[
                models.OperationsTask.STATUS_DONE,
                models.OperationsTask.STATUS_CANCELLED,
            ]
        )
        .count()
    )


def list_manageable_tasks_for_user(
    user, *, include_inactive: bool = True
) -> QuerySet[models.OperationsTask]:
    """
    Tasks the current user may list and edit in the coordinator management UI.
    Superusers: all tasks. Department ops coord: department-scoped for their department.
    Unit ops coord or HOU: unit-scoped for their unit only.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return _visible_tasks_base_qs().none()
    if user.is_superuser:
        qs = _visible_tasks_base_qs().order_by("-created_at", "-id")
        if not include_inactive:
            qs = qs.filter(is_active=True)
        return qs
    prof = get_staff_profile_for_user(user)
    if prof is None:
        return _visible_tasks_base_qs().none()
    key = get_effective_role_key(user)
    cond = _manageable_scope_q_for_profile(prof, key)
    if cond is None:
        return _visible_tasks_base_qs().none()
    qs = _visible_tasks_base_qs().filter(cond).order_by("-created_at", "-id")
    if not include_inactive:
        qs = qs.filter(is_active=True)
    return qs


def validate_task_scope_for_creator(
    user,
    *,
    scope_type: str,
    target_department: str = "",
    target_unit: str = "",
    target_branch: str = "",
) -> None:
    """
    Enforce that the user may create or save a task with the given scope targets.
    Superusers: allowed (subject to model field rules in forms).
    Centralizes the same rules as the management list queryset.
    Raises django.core.exceptions.ValidationError on violation.
    """
    td = (target_department or "").strip()
    tu = (target_unit or "").strip()
    if not user or not getattr(user, "is_authenticated", False):
        raise ValidationError("Authentication required.")
    if user.is_superuser:
        return
    prof = get_staff_profile_for_user(user)
    if prof is None:
        raise ValidationError("A staff profile is required for this action.")
    profile_branch = normalize_branch_value(prof.branch)
    if not profile_branch:
        raise ValidationError(
            "Your staff profile has no branch set; contact an administrator."
        )
    record_branch = normalize_branch_value(target_branch)
    if (target_branch or "").strip():
        if not record_branch:
            raise ValidationError(
                "This record has no branch assigned and cannot be managed until reviewed."
            )
        if not branches_equivalent(profile_branch, record_branch):
            raise ValidationError(
                "You cannot manage academic operations for another branch."
            )
    key = get_effective_role_key(user)
    pd = (prof.department or "").strip()
    pu = (prof.unit or "").strip()
    if key == "OPERATIONS_COORDINATOR_DEPARTMENT":
        if scope_type != models.OperationsTask.SCOPE_DEPARTMENT:
            raise ValidationError(
                "Department operations coordinators may only use department-scoped tasks."
            )
        if td != pd:
            raise ValidationError(
                "You may only create or edit tasks for your own department."
            )
        if tu:
            raise ValidationError("Unit must be empty for department-scoped tasks.")
        return
    if key in ("OPERATIONS_COORDINATOR_UNIT", "HOU"):
        if scope_type != models.OperationsTask.SCOPE_UNIT:
            raise ValidationError(
                "You may only use unit-scoped tasks for your own unit."
            )
        if not pu:
            raise ValidationError("Your staff profile has no unit; contact an administrator.")
        if tu != pu:
            raise ValidationError("You may only create or edit tasks for your own unit.")
        if td:
            raise ValidationError("Department must be empty for unit-scoped tasks.")
        return
    raise ValidationError("You are not allowed to create or edit academic operations tasks.")


def user_can_manage_task(user, task: models.OperationsTask) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not (task.target_branch or "").strip():
        return False
    try:
        validate_task_scope_for_creator(
            user,
            scope_type=task.scope_type,
            target_department=task.target_department,
            target_unit=task.target_unit,
            target_branch=task.target_branch,
        )
    except ValidationError:
        return False
    return True


def _template_base_qs() -> QuerySet[models.OperationsTaskTemplate]:
    return models.OperationsTaskTemplate.objects.all()


def list_manageable_templates_for_user(
    user, *, include_inactive: bool = True
) -> QuerySet[models.OperationsTaskTemplate]:
    """
    Same scope rules as list_manageable_tasks_for_user, for OperationsTaskTemplate.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return _template_base_qs().none()
    if user.is_superuser:
        qs = _template_base_qs().order_by("sort_order", "title", "-id")
        if not include_inactive:
            qs = qs.filter(is_active=True)
        return qs
    prof = get_staff_profile_for_user(user)
    if prof is None:
        return _template_base_qs().none()
    key = get_effective_role_key(user)
    cond = _manageable_scope_q_for_profile(prof, key)
    if cond is None:
        return _template_base_qs().none()
    qs = _template_base_qs().filter(cond).order_by("sort_order", "title", "-id")
    if not include_inactive:
        qs = qs.filter(is_active=True)
    return qs


def user_can_manage_template(
    user, template: models.OperationsTaskTemplate
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not (template.target_branch or "").strip():
        return False
    try:
        validate_task_scope_for_creator(
            user,
            scope_type=template.scope_type,
            target_department=template.target_department,
            target_unit=template.target_unit,
            target_branch=template.target_branch,
        )
    except ValidationError:
        return False
    return True


def generate_task_from_template(
    template: models.OperationsTaskTemplate,
    creator,
    *,
    start_date: date | None = None,
    due_date: date | None = None,
    title_override: str | None = None,
    description_override: str | None = None,
    base_date: date | None = None,
    generation_metadata: dict[str, Any] | None = None,
) -> models.OperationsTask:
    """
    Create a new OperationsTask from a template. Sets source_template for provenance.
    Dates: explicit start_date/due_date win; else base_date + default_*_offset_days when set; else null.
    """
    if not user_can_manage_template(creator, template):
        raise ValidationError("You cannot generate tasks from this template.")
    if not template.is_active:
        raise ValidationError("This template is inactive.")
    st: date | None
    du: date | None
    if start_date is not None:
        st = start_date
    elif base_date is not None and template.default_start_offset_days is not None:
        st = base_date + timedelta(days=template.default_start_offset_days)
    else:
        st = None
    if due_date is not None:
        du = due_date
    elif base_date is not None and template.default_due_offset_days is not None:
        du = base_date + timedelta(days=template.default_due_offset_days)
    else:
        du = None
    if st is not None and du is not None and du < st:
        raise ValidationError(
            "Calculated or supplied due date cannot be before the start date."
        )
    task = models.OperationsTask(
        title=(template.title if title_override is None else title_override),
        description=(
            template.description if description_override is None else description_override
        ),
        scope_type=template.scope_type,
        target_department=template.target_department,
        target_unit=template.target_unit,
        target_branch=template.target_branch,
        priority=template.priority,
        status=models.OperationsTask.STATUS_NEW,
        start_date=st,
        due_date=du,
        requires_acknowledgement=template.default_requires_acknowledgement,
        is_active=True,
        source_template=template,
        created_by=creator,
        updated_by=creator,
    )
    if generation_metadata is not None:
        task.generation_metadata_json = generation_metadata
    task.full_clean()
    task.save()
    append_system_task_update(
        task,
        f"Task generated from template: {template.title}.",
    )
    return task


def generate_tasks_from_templates(
    template_ids: list[int],
    creator,
    base_date: date | None = None,
    *,
    mode: str = "offset_based",
    generation_mode: str = GENERATION_MODE_CUSTOM_BASE_DATE,
    academic_term: AcademicTermSequence | None = None,
    term_start_date: date | None = None,
    academic_week_number: int | None = None,
) -> list[models.OperationsTask]:
    """
    Backwards-compatible wrapper: returns only created tasks.
    Uses duplicate-protected generation when term/week metadata is present.
    """
    res = generate_tasks_from_templates_safely(
        template_ids,
        creator,
        base_date=base_date,
        mode=mode,
        generation_mode=generation_mode,
        academic_term=academic_term,
        term_start_date=term_start_date,
        academic_week_number=academic_week_number,
    )
    return list(res["created_tasks"])


def _generation_duplicate_exists(
    *,
    template: models.OperationsTaskTemplate,
    academic_term: AcademicTermSequence,
    effective_academic_week_number: int,
) -> bool:
    """
    True if an active task already exists for this template + scope target + term + week.
    This is a lightweight safety guard to prevent accidental double-generation.
    """
    qs = models.OperationsTask.objects.filter(
        is_active=True,
        status__in=[
            models.OperationsTask.STATUS_NEW,
            models.OperationsTask.STATUS_IN_PROGRESS,
        ],
        source_template_id=template.id,
        scope_type=template.scope_type,
        target_department=template.target_department,
        target_unit=template.target_unit,
        generation_metadata_json__academic_term_id=academic_term.id,
        generation_metadata_json__effective_academic_week_number=effective_academic_week_number,
    )
    template_branch = normalize_branch_value(template.target_branch)
    if template_branch:
        qs = qs.filter(target_branch__iexact=template_branch)
    else:
        qs = qs.filter(target_branch="")
    return qs.exists()


def generate_tasks_from_templates_safely(
    template_ids: list[int],
    creator,
    base_date: date | None = None,
    *,
    mode: str = "offset_based",
    generation_mode: str = GENERATION_MODE_CUSTOM_BASE_DATE,
    academic_term: AcademicTermSequence | None = None,
    term_start_date: date | None = None,
    academic_week_number: int | None = None,
) -> dict[str, Any]:
    """
    Generate tasks from templates, returning structured results.

    Duplicate-protection:
    - Hard-block exact duplicates when term + effective academic week are known:
      same source_template + scope target + academic term + effective academic week,
      where an existing task is still active.
    """
    if mode != "offset_based":
        raise ValueError("Only offset_based is supported.")
    if generation_mode == GENERATION_MODE_CUSTOM_BASE_DATE and base_date is None:
        raise ValidationError("A base date is required for custom base date generation.")
    if generation_mode in (
        GENERATION_MODE_TERM_START,
        GENERATION_MODE_ACADEMIC_WEEK,
    ):
        if term_start_date is None or academic_term is None:
            raise ValidationError("Select an academic term and enter a term start date.")

    req: set[int] = set(int(x) for x in template_ids) if template_ids else set()
    if not req:
        return {
            "created_tasks": [],
            "created_count": 0,
            "skipped": [],
            "skipped_reasons": [],
            "skipped_count": 0,
        }

    base_qs = list_manageable_templates_for_user(
        creator, include_inactive=False
    ).filter(is_active=True)
    found_qs = base_qs.filter(pk__in=req)
    found_ids: set[int] = set(found_qs.values_list("pk", flat=True))
    if found_ids != req:
        raise ValidationError("One or more selected templates are invalid or inactive.")

    ordered = list(found_qs.order_by("sort_order", "title", "id"))

    # When form omits week in "academic week" mode, use a single unique recommended_week_number
    # across templates if all agree; otherwise per-template resolution errors apply.
    week_for_batch: int | None = academic_week_number
    if generation_mode == GENERATION_MODE_ACADEMIC_WEEK and week_for_batch is None:
        wset = {
            t.recommended_week_number
            for t in ordered
            if t.recommended_week_number is not None
        }
        if len(wset) == 1:
            week_for_batch = wset.pop()

    created: list[models.OperationsTask] = []
    skipped: list[dict[str, Any]] = []

    for tmpl in ordered:
        w_for_resolve = (
            academic_week_number
            if generation_mode == GENERATION_MODE_TERM_START
            else week_for_batch
        )
        ad, w_eff = resolve_generation_base_date(
            tmpl,
            generation_mode=generation_mode,
            form_base_date=base_date,
            term_start_date=term_start_date,
            batch_academic_week_number=w_for_resolve,
        )

        # Duplicate protection applies only when term + effective week are known.
        if academic_term is not None and w_eff is not None:
            if _generation_duplicate_exists(
                template=tmpl,
                academic_term=academic_term,
                effective_academic_week_number=int(w_eff),
            ):
                skipped.append(
                    {
                        "template_id": tmpl.id,
                        "template_title": tmpl.title,
                        "reason": "duplicate_for_term_week",
                        "effective_academic_week_number": int(w_eff),
                    }
                )
                continue

        gmeta = build_task_generation_metadata(
            generation_mode=generation_mode,
            academic_term=academic_term,
            term_start_date=term_start_date,
            batch_academic_week_number=week_for_batch
            if generation_mode == GENERATION_MODE_ACADEMIC_WEEK
            else academic_week_number,
            effective_academic_week_number=w_eff,
            base_date_resolved=ad,
        )
        created.append(
            generate_task_from_template(
                tmpl,
                creator,
                base_date=ad,
                generation_metadata=gmeta,
            )
        )

    anchor_id = min(found_ids)
    due_iso: str | None = None
    if created and created[0].due_date:
        due_iso = created[0].due_date.isoformat()
    summ = ""
    if created:
        ft = created[0]
        if ft.scope_type == models.OperationsTask.SCOPE_DEPARTMENT:
            summ = f"dept:{(ft.target_department or '').strip()[:80]}"
        else:
            summ = f"unit:{(ft.target_unit or '').strip()[:80]}"
    log_academic_operations_audit(
        creator,
        "ACADEMIC_OPS_BATCH_TASKS_GENERATED",
        "OperationsTaskTemplate",
        anchor_id,
        after={
            "created_count": len(created),
            "skipped_count": len(skipped),
            "template_ids": sorted(found_ids),
            "due_date": due_iso,
            "assignment_summary": summ,
        },
    )

    return {
        "created_tasks": created,
        "created_count": len(created),
        "skipped": skipped,
        "skipped_reasons": skipped,
        "skipped_count": len(skipped),
    }


# --- Staff board (visible tasks, read/ack) ---------------------------------


def user_can_view_task(user, task: models.OperationsTask) -> bool:
    """True when branch + dept/unit scope matches the staff profile (superuser: all)."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not (task.target_branch or "").strip():
        return False
    return list_visible_tasks_for_user(
        user, is_active=True
    ).filter(pk=task.pk).exists()


def user_can_post_task_update(user, task: models.OperationsTask) -> bool:
    """Coordinators / HoU who may manage this task, or superuser."""
    from apps.accounts.role_policy import user_may_manage_academic_operations

    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not user_may_manage_academic_operations(user):
        return False
    return user_can_manage_task(user, task)


def list_task_updates_for_user(
    user, task: models.OperationsTask
) -> list[models.OperationsTaskUpdate]:
    """Oldest first. Empty if the user cannot view the task."""
    if not user_can_view_task(user, task):
        return []
    return list(
        models.OperationsTaskUpdate.objects.filter(task_id=task.pk)
        .select_related("created_by")
        .order_by("created_at", "id")
    )


def create_task_update(
    task: models.OperationsTask,
    user,
    body: str,
    *,
    is_system_generated: bool = False,
) -> models.OperationsTaskUpdate:
    """
    Manual update (user must be allowed) or system line (user ignored, created_by null).
    """
    text = (body or "").strip()
    if not text:
        raise ValidationError("Update text cannot be empty.")
    if is_system_generated:
        row = models.OperationsTaskUpdate(
            task=task,
            body=text,
            is_system_generated=True,
            created_by=None,
        )
    else:
        if user is None or not getattr(user, "is_authenticated", False):
            raise ValidationError("You must be signed in to add an update.")
        if not user_can_post_task_update(user, task):
            raise ValidationError("You cannot post updates on this task.")
        row = models.OperationsTaskUpdate(
            task=task,
            body=text,
            is_system_generated=False,
            created_by=user,
        )
    row.full_clean()
    row.save()
    if not is_system_generated:
        log_academic_operations_audit(
            user,
            "ACADEMIC_OPS_TASK_UPDATE_POSTED",
            "OperationsTask",
            task.pk,
            after={"update_id": row.pk},
        )
    return row


def append_system_task_update(
    task: models.OperationsTask, body: str
) -> models.OperationsTaskUpdate:
    """Deterministic system activity line."""
    return create_task_update(
        task, None, body, is_system_generated=True
    )


STATUS_CHANGE_NOTE_MAX_LEN = 500

_STATUS_ORDER_FOR_UI = (
    models.OperationsTask.STATUS_NEW,
    models.OperationsTask.STATUS_IN_PROGRESS,
    models.OperationsTask.STATUS_DONE,
    models.OperationsTask.STATUS_CANCELLED,
)

_STATUS_CHANGE_LABELS = {
    models.OperationsTask.STATUS_NEW: "Mark new",
    models.OperationsTask.STATUS_IN_PROGRESS: "Mark in progress",
    models.OperationsTask.STATUS_DONE: "Mark done",
    models.OperationsTask.STATUS_CANCELLED: "Cancel task",
}


def user_can_change_task_status(user, task: models.OperationsTask) -> bool:
    """Coordinators / HoU who may manage this task, or superuser (same as posting updates)."""
    return user_can_post_task_update(user, task)


def allowed_task_status_transitions(
    task: models.OperationsTask, user
) -> list[str]:
    """
    Target statuses allowed for this task and user (excludes current status).
    Inactive tasks or users without permission => empty list.
    """
    if not task.is_active:
        return []
    if not user_can_change_task_status(user, task):
        return []
    cur = task.status
    return [s for s in _STATUS_ORDER_FOR_UI if s != cur]


def task_status_change_options(
    task: models.OperationsTask, user
) -> list[dict[str, str]]:
    """Stable-ordered rows for compact UI: [{"code": str, "label": str}, ...]."""
    allowed = set(allowed_task_status_transitions(task, user))
    return [
        {"code": s, "label": _STATUS_CHANGE_LABELS[s]}
        for s in _STATUS_ORDER_FOR_UI
        if s in allowed
    ]


def _system_message_for_status_change(new_status: str) -> str:
    if new_status == models.OperationsTask.STATUS_IN_PROGRESS:
        return "Task marked in progress."
    if new_status == models.OperationsTask.STATUS_DONE:
        return "Task marked done."
    if new_status == models.OperationsTask.STATUS_CANCELLED:
        return "Task cancelled."
    if new_status == models.OperationsTask.STATUS_NEW:
        return "Task marked new."
    raise ValidationError("Invalid status.")


def change_task_status(
    task: models.OperationsTask,
    user,
    new_status: str,
    *,
    note: str | None = None,
) -> models.OperationsTask:
    """
    Validate permission and transition, set status + updated_by, append system update.
    Optional note adds a second, user-authored update (not system-generated).
    Raises ValidationError on no-op, invalid target, inactive task, or permission denial.
    """
    if not task.is_active:
        raise ValidationError("Status cannot be changed on an inactive task.")
    if not user_can_change_task_status(user, task):
        raise ValidationError("You cannot change the status of this task.")
    raw = (new_status or "").strip()
    valid = {c[0] for c in models.OperationsTask.STATUS_CHOICES}
    if raw not in valid:
        raise ValidationError("Invalid status.")
    if raw == task.status:
        raise ValidationError("Task is already in this status.")
    if raw not in allowed_task_status_transitions(task, user):
        raise ValidationError("That status change is not allowed.")
    note_text = (note or "").strip()
    if len(note_text) > STATUS_CHANGE_NOTE_MAX_LEN:
        raise ValidationError(
            f"Note must be at most {STATUS_CHANGE_NOTE_MAX_LEN} characters."
        )
    prev_status = task.status
    task.status = raw
    task.updated_by = user
    task.save()
    log_academic_operations_audit(
        user,
        "ACADEMIC_OPS_TASK_STATUS_CHANGED",
        "OperationsTask",
        task.pk,
        before={"status": prev_status},
        after={"status": task.status},
    )
    append_system_task_update(task, _system_message_for_status_change(raw))
    if note_text:
        create_task_update(task, user, note_text, is_system_generated=False)
    return task


BUCKET_THIS_WEEK = "this_week"
BUCKET_NEXT_WEEK = "next_week"
BUCKET_LATER = "later"
BUCKET_COMPLETED = "completed"


def _start_of_iso_week(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _bucket_incomplete_task(
    task: models.OperationsTask, today: date
) -> tuple[str, bool]:
    """
    Return (board_bucket_key, is_overdue) for a non-terminal active task.
    Overdue and not completed go to BUCKET_THIS_WEEK with is_overdue True.
    Weeks are ISO (Monday start).
    """
    s0 = _start_of_iso_week(today)
    e0 = s0 + timedelta(days=6)
    s1 = e0 + timedelta(days=1)
    e1 = s1 + timedelta(days=6)
    d = task.due_date
    if d is None:
        return (BUCKET_LATER, False)
    if d < today:
        return (BUCKET_THIS_WEEK, True)
    if s0 <= d <= e0:
        return (BUCKET_THIS_WEEK, False)
    if s1 <= d <= e1:
        return (BUCKET_NEXT_WEEK, False)
    return (BUCKET_LATER, False)


def board_column_for_task(
    task: models.OperationsTask, today: date | None = None
) -> tuple[str, bool]:
    """
    Return (column_key, is_overdue) for a visible active task.
    """
    if today is None:
        today = timezone.localdate()
    if task.status in (
        models.OperationsTask.STATUS_DONE,
        models.OperationsTask.STATUS_CANCELLED,
    ):
        return (BUCKET_COMPLETED, False)
    return _bucket_incomplete_task(task, today)


def get_task_read_state(
    user, task: models.OperationsTask
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    return models.OperationsTaskRead.objects.filter(
        task_id=task.pk, user_id=user.id
    ).exists()


def get_task_ack_state(
    user, task: models.OperationsTask
) -> str:
    """
    Return 'not_required' | 'acknowledged' | 'not_acknowledged' for the current user.
    """
    if not task.requires_acknowledgement:
        return "not_required"
    if not user or not getattr(user, "is_authenticated", False):
        return "not_acknowledged"
    has = models.OperationsTaskAcknowledgement.objects.filter(
        task_id=task.pk, user_id=user.id
    ).exists()
    return "acknowledged" if has else "not_acknowledged"


def record_task_read_if_missing(user, task: models.OperationsTask) -> bool:
    """
    Create OperationsTaskRead if needed. Returns True if a new row was created.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    _obj, created = models.OperationsTaskRead.objects.get_or_create(
        task=task, user=user
    )
    return bool(created)


def record_task_acknowledgement_if_missing(
    user, task: models.OperationsTask
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not task.requires_acknowledgement:
        return False
    _obj, created = models.OperationsTaskAcknowledgement.objects.get_or_create(
        task=task, user=user
    )
    if created:
        append_system_task_update(task, "Acknowledgement recorded.")
        log_academic_operations_audit(
            user,
            "ACADEMIC_OPS_TASK_ACKNOWLEDGED",
            "OperationsTask",
            task.pk,
            after={"acknowledged_by_id": user.id},
        )
    return bool(created)


def _description_snippet(task: models.OperationsTask, max_len: int = 140) -> str:
    text = (task.description or "").strip()
    if not text:
        return ""
    if len(text) <= max_len:
        return text
    return text[: max_len - 1] + "…"


def bucket_visible_tasks_for_user(
    user, *, reference_date: date | None = None
) -> dict[str, list[dict]]:
    """
    Return board columns: this_week, next_week, later, completed.
    Each item is a dict: task, is_overdue, is_read, description_snippet, target_label.
    """
    today = reference_date if reference_date is not None else timezone.localdate()
    qs = (
        list_visible_tasks_for_user(user, is_active=True)
        .select_related("created_by", "source_template")
        .order_by("due_date", "-created_at", "-id")
    )
    task_ids = [t.id for t in qs]
    read_set = set()
    if task_ids and user and getattr(user, "is_authenticated", False):
        read_set = set(
            models.OperationsTaskRead.objects.filter(
                user_id=user.id, task_id__in=task_ids
            ).values_list("task_id", flat=True)
        )
    out: dict[str, list[dict]] = {
        BUCKET_THIS_WEEK: [],
        BUCKET_NEXT_WEEK: [],
        BUCKET_LATER: [],
        BUCKET_COMPLETED: [],
    }
    dmax = date(9999, 12, 31)

    def _sort_key(it: dict) -> tuple:
        t = it["task"]
        du = t.due_date or dmax
        return (0 if it.get("is_overdue") else 1, du, -t.id)

    for t in qs:
        col, overdue = board_column_for_task(t, today)
        if t.scope_type == models.OperationsTask.SCOPE_DEPARTMENT:
            target = (t.target_department or "").strip() or "—"
        else:
            target = (t.target_unit or "").strip() or "—"
        out[col].append(
            {
                "task": t,
                "is_overdue": bool(overdue),
                "is_read": t.id in read_set,
                "description_snippet": _description_snippet(t),
                "target_label": target,
            }
        )
    for k in out:
        out[k].sort(key=_sort_key)
    return {
        "reference_date": today,
        "columns": out,
    }


def _target_label_task(task: models.OperationsTask) -> str:
    if task.scope_type == models.OperationsTask.SCOPE_DEPARTMENT:
        return (task.target_department or "").strip() or "—"
    return (task.target_unit or "").strip() or "—"


def build_academic_operations_notification_summary(user) -> dict:
    """
    Compact counts for header/dashboard. No StaffProfile => all zeros (cheap).
    total_attention_count: distinct visible tasks that need attention
    (unread OR incomplete overdue OR incomplete due within the due-soon window).
    """
    empty = {
        "unread_count": 0,
        "overdue_count": 0,
        "due_soon_count": 0,
        "total_attention_count": 0,
        "has_any_notifications": False,
    }
    if not user or not getattr(user, "is_authenticated", False):
        return empty
    if get_staff_profile_for_user(user) is None:
        return empty
    today = timezone.localdate()
    unread = count_unread_tasks_for_user(user)
    overdue = count_overdue_visible_tasks_for_user(user, today=today)
    due_soon = count_due_soon_visible_tasks_for_user(
        user, today=today, within_days=DUE_SOON_DAYS
    )
    vis = list_visible_tasks_for_user(user, is_active=True)
    term = {models.OperationsTask.STATUS_DONE, models.OperationsTask.STATUS_CANCELLED}
    overdue_ids = set(
        vis.filter(
            due_date__isnull=False, due_date__lt=today
        )
        .exclude(status__in=term)
        .values_list("id", flat=True)
    )
    end = today + timedelta(days=DUE_SOON_DAYS)
    due_soon_ids = set(
        vis.filter(
            due_date__isnull=False,
            due_date__gte=today,
            due_date__lte=end,
        )
        .exclude(status__in=term)
        .values_list("id", flat=True)
    )
    read_exists = models.OperationsTaskRead.objects.filter(
        task_id=OuterRef("pk"), user_id=user.id
    )
    unread_ids = set(
        vis.annotate(_has_read=Exists(read_exists))
        .filter(_has_read=False)
        .values_list("id", flat=True)
    )
    total_unique = len(overdue_ids | due_soon_ids | unread_ids)
    return {
        "unread_count": unread,
        "overdue_count": overdue,
        "due_soon_count": due_soon,
        "total_attention_count": total_unique,
        "has_any_notifications": total_unique > 0,
    }


def build_academic_operations_notification_sections(
    user,
    *,
    reference_date: date | None = None,
    due_soon_days: int = DUE_SOON_DAYS,
) -> dict:
    """
    Group visible tasks for the notification center without duplicate rows.
    Precedence: overdue, then due soon, then unread (not already above),
    then other incomplete work. Done/cancelled are omitted.
    """
    today = reference_date if reference_date is not None else timezone.localdate()
    end = today + timedelta(days=due_soon_days)
    if get_staff_profile_for_user(user) is None:
        return {
            "reference_date": today,
            "due_soon_days": due_soon_days,
            "overdue": [],
            "due_soon": [],
            "unread": [],
            "other": [],
        }
    vis = list_visible_tasks_for_user(user, is_active=True).select_related(
        "created_by", "source_template"
    )
    tasks = list(vis.order_by("due_date", "-created_at", "-id"))
    read_set = set()
    ids_ = [t.id for t in tasks]
    if ids_ and getattr(user, "is_authenticated", False):
        read_set = set(
            models.OperationsTaskRead.objects.filter(
                user_id=user.id, task_id__in=ids_
            ).values_list("task_id", flat=True)
        )
    term = {models.OperationsTask.STATUS_DONE, models.OperationsTask.STATUS_CANCELLED}
    seen: set[int] = set()
    overdue_l: list[dict] = []
    due_soon_l: list[dict] = []
    unread_l: list[dict] = []
    other_l: list[dict] = []

    def row(t: models.OperationsTask, **kw) -> dict:
        d = {
            "task": t,
            "target_label": _target_label_task(t),
            "description_snippet": _description_snippet(t),
            "is_read": t.id in read_set,
        }
        d.update(kw)
        return d

    for t in tasks:
        if t.status in term:
            continue
        if t.due_date and t.due_date < today:
            overdue_l.append(
                row(t, is_overdue=True, is_due_soon=False, is_unread=t.id not in read_set)
            )
            seen.add(t.id)
    for t in tasks:
        if t.id in seen or t.status in term:
            continue
        d = t.due_date
        if d and d >= today and d <= end:
            due_soon_l.append(
                row(t, is_overdue=False, is_due_soon=True, is_unread=t.id not in read_set)
            )
            seen.add(t.id)
    for t in tasks:
        if t.id in seen or t.status in term:
            continue
        if t.id not in read_set:
            unread_l.append(
                row(t, is_overdue=False, is_due_soon=False, is_unread=True)
            )
            seen.add(t.id)
    for t in tasks:
        if t.id in seen or t.status in term:
            continue
        other_l.append(
            row(t, is_overdue=False, is_due_soon=False, is_unread=False)
        )
        seen.add(t.id)
    return {
        "reference_date": today,
        "due_soon_days": due_soon_days,
        "overdue": overdue_l,
        "due_soon": due_soon_l,
        "unread": unread_l,
        "other": other_l,
    }


# --- Board / notification: GET filters & sort (UI only; no visibility change) --

BOARD_FILTER_BUCKET_ALL = "all"
_VALID_BOARD_BUCKETS = frozenset(
    {BOARD_FILTER_BUCKET_ALL, "this_week", "next_week", "later", "completed"}
)
_BOARD_GET_TO_KEY: dict[str, str] = {
    "this_week": BUCKET_THIS_WEEK,
    "next_week": BUCKET_NEXT_WEEK,
    "later": BUCKET_LATER,
    "completed": BUCKET_COMPLETED,
}
_ACK_FILTER_ALL = "all"
_ACK_FILTER_YES = "yes"
_ACK_FILTER_NO = "no"
_VALID_ACK_FILTER = frozenset(
    {_ACK_FILTER_ALL, _ACK_FILTER_YES, _ACK_FILTER_NO}
)
_UNREAD_FILTER_ALL = "all"
_UNREAD_FILTER_UNREAD_ONLY = "unread_only"
_VALID_UNREAD_FILTER = frozenset(
    {_UNREAD_FILTER_ALL, _UNREAD_FILTER_UNREAD_ONLY}
)
_SCOPE_FILTER_ALL = "all"
_SCOPE_FILTER_DEPARTMENT = "department"
_SCOPE_FILTER_UNIT = "unit"
_VALID_SCOPE_FILTER = frozenset(
    {
        _SCOPE_FILTER_ALL,
        _SCOPE_FILTER_DEPARTMENT,
        _SCOPE_FILTER_UNIT,
    }
)
_PRIORITY_FILTER_ALL = "all"
_PRIORITY_FILTER_LOW = "low"
_PRIORITY_FILTER_MEDIUM = "medium"
_PRIORITY_FILTER_HIGH = "high"
_VALID_PRIORITY_FILTER = frozenset(
    {
        _PRIORITY_FILTER_ALL,
        _PRIORITY_FILTER_LOW,
        _PRIORITY_FILTER_MEDIUM,
        _PRIORITY_FILTER_HIGH,
    }
)
_SORT_DUE_ASC = "due_asc"
_SORT_DUE_DESC = "due_desc"
_SORT_PRIORITY_DESC = "priority_desc"
_SORT_NEWEST = "newest"
_NOTIF_FOCUS_ALL = "all"
_NOTIF_FOCUS_OVERDUE = "overdue"
_NOTIF_FOCUS_DUE_SOON = "due_soon"
_NOTIF_FOCUS_UNREAD = "unread"
# GET param "everything_else" in spec; maps to internal "other" section.
_NOTIF_FOCUS_EVERYTHING_ELSE = "everything_else"
_NOTIF_KEY_OTHER = "other"
_VALID_NOTIF_FOCUS = frozenset(
    {
        _NOTIF_FOCUS_ALL,
        _NOTIF_FOCUS_OVERDUE,
        _NOTIF_FOCUS_DUE_SOON,
        _NOTIF_FOCUS_UNREAD,
        _NOTIF_FOCUS_EVERYTHING_ELSE,
    }
)
_NOTIF_GET_TO_KEY: dict[str, str] = {
    _NOTIF_FOCUS_OVERDUE: "overdue",
    _NOTIF_FOCUS_DUE_SOON: "due_soon",
    _NOTIF_FOCUS_UNREAD: "unread",
    _NOTIF_FOCUS_EVERYTHING_ELSE: _NOTIF_KEY_OTHER,
}
_PRIORITY_ORDER_DESC = {
    models.OperationsTask.PRIORITY_LOW: 0,
    models.OperationsTask.PRIORITY_MEDIUM: 1,
    models.OperationsTask.PRIORITY_HIGH: 2,
    models.OperationsTask.PRIORITY_URGENT: 3,
}
_DEFAULT_BOARD_DMAX = date(9999, 12, 31)


def _default_board_entry_sort_key(entry: dict[str, Any]) -> tuple[Any, ...]:
    t = entry["task"]
    du = t.due_date or _DEFAULT_BOARD_DMAX
    return (0 if entry.get("is_overdue") else 1, du, -t.id)


def _board_entry_passes_filters(
    entry: dict[str, Any],
    *,
    require_ack: str,
    unread: str,
    scope: str,
    priority: str,
) -> bool:
    t = entry["task"]
    if require_ack == _ACK_FILTER_YES and not t.requires_acknowledgement:
        return False
    if require_ack == _ACK_FILTER_NO and t.requires_acknowledgement:
        return False
    if unread == _UNREAD_FILTER_UNREAD_ONLY and entry.get("is_read", True):
        return False
    if scope == _SCOPE_FILTER_DEPARTMENT and t.scope_type != models.OperationsTask.SCOPE_DEPARTMENT:
        return False
    if scope == _SCOPE_FILTER_UNIT and t.scope_type != models.OperationsTask.SCOPE_UNIT:
        return False
    if priority == _PRIORITY_FILTER_LOW and t.priority != models.OperationsTask.PRIORITY_LOW:
        return False
    if priority == _PRIORITY_FILTER_MEDIUM and t.priority != models.OperationsTask.PRIORITY_MEDIUM:
        return False
    if priority == _PRIORITY_FILTER_HIGH and t.priority != models.OperationsTask.PRIORITY_HIGH:
        return False
    return True


def _notification_item_passes_filters(
    item: dict[str, Any],
    *,
    require_ack: str,
    unread: str,
    priority: str,
) -> bool:
    t = item["task"]
    if require_ack == _ACK_FILTER_YES and not t.requires_acknowledgement:
        return False
    if require_ack == _ACK_FILTER_NO and t.requires_acknowledgement:
        return False
    if unread == _UNREAD_FILTER_UNREAD_ONLY and item.get("is_read", True):
        return False
    if priority == _PRIORITY_FILTER_LOW and t.priority != models.OperationsTask.PRIORITY_LOW:
        return False
    if priority == _PRIORITY_FILTER_MEDIUM and t.priority != models.OperationsTask.PRIORITY_MEDIUM:
        return False
    if priority == _PRIORITY_FILTER_HIGH and t.priority != models.OperationsTask.PRIORITY_HIGH:
        return False
    return True


def _sort_due_desc_entries(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Null due dates last; non-nulls descending by date, then by id."""
    if not items:
        return items

    def k(e: dict[str, Any]) -> tuple:
        t = e["task"]
        d = t.due_date
        if d is None:
            return (1, 0, 0)
        return (0, -d.toordinal(), -t.id)

    out = list(items)
    out.sort(key=k)
    return out


def sort_task_list(
    items: list[dict[str, Any]], sort_key: str
) -> list[dict[str, Any]]:
    """
    Sort board/notification row dicts (shared shape). Empty sort_key returns input order
    (caller should pass pre-ordered lists).
    """
    if not items or not sort_key:
        return list(items)
    if sort_key not in (
        _SORT_DUE_ASC,
        _SORT_DUE_DESC,
        _SORT_PRIORITY_DESC,
        _SORT_NEWEST,
    ):
        return list(items)
    out = list(items)

    def k_due_asc(e: dict[str, Any]) -> tuple:
        t = e["task"]
        d = t.due_date
        if d is None:
            return (1, _DEFAULT_BOARD_DMAX, t.id)
        return (0, d, t.id)

    def k_pri_desc(e: dict[str, Any]) -> tuple:
        t = e["task"]
        r = _PRIORITY_ORDER_DESC.get(t.priority, 0)
        return (-r, -t.id)

    def k_newest(e: dict[str, Any]) -> tuple:
        t = e["task"]
        return (-t.created_at.timestamp(), -t.id)

    if sort_key == _SORT_DUE_ASC:
        out.sort(key=k_due_asc)
    elif sort_key == _SORT_DUE_DESC:
        out = _sort_due_desc_entries(out)
    elif sort_key == _SORT_PRIORITY_DESC:
        out.sort(key=k_pri_desc)
    else:
        out.sort(key=k_newest)
    return out


def _default_board_column_order(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(items, key=_default_board_entry_sort_key)


def filter_board_data(
    data: dict[str, Any],
    *,
    bucket: str = BOARD_FILTER_BUCKET_ALL,
    require_ack: str = _ACK_FILTER_ALL,
    unread: str = _UNREAD_FILTER_ALL,
    scope: str = _SCOPE_FILTER_ALL,
    priority: str = _PRIORITY_FILTER_ALL,
    sort: str = "",
) -> dict[str, Any]:
    """
    Subset/reshape bucket_visible_tasks_for_user() output. Does not change visibility;
    only filters and reorders already-built column entries.
    """
    cols = data.get("columns") or {}
    out_cols: dict[str, list[dict[str, Any]]] = {
        BUCKET_THIS_WEEK: [],
        BUCKET_NEXT_WEEK: [],
        BUCKET_LATER: [],
        BUCKET_COMPLETED: [],
    }
    for bkey, entries in cols.items():
        if bkey not in out_cols:
            continue
        filt = [
            e
            for e in entries
            if _board_entry_passes_filters(
                e,
                require_ack=require_ack,
                unread=unread,
                scope=scope,
                priority=priority,
            )
        ]
        if sort:
            filt = sort_task_list(filt, sort)
        else:
            filt = _default_board_column_order(filt)
        out_cols[bkey] = filt
    if (
        bucket
        and bucket != BOARD_FILTER_BUCKET_ALL
        and bucket in _BOARD_GET_TO_KEY
    ):
        only = _BOARD_GET_TO_KEY[bucket]
        for k in list(out_cols.keys()):
            if k != only:
                out_cols[k] = []
    return {
        "reference_date": data.get("reference_date"),
        "columns": out_cols,
    }


def filter_notification_sections(
    notif: dict[str, Any],
    *,
    focus: str = _NOTIF_FOCUS_ALL,
    require_ack: str = _ACK_FILTER_ALL,
    unread: str = _UNREAD_FILTER_ALL,
    priority: str = _PRIORITY_FILTER_ALL,
    sort: str = "",
) -> dict[str, Any]:
    """
    After build_academic_operations_notification_sections. Does not reassign tasks
    between sections; optional focus shows only one section. Preserves no duplicates.
    """
    keys = ("overdue", "due_soon", "unread", "other")
    out: dict[str, Any] = {k: [] for k in keys}
    out["reference_date"] = notif.get("reference_date")
    out["due_soon_days"] = notif.get("due_soon_days")
    for k in keys:
        raw = notif.get(k) or []
        out[k] = [
            item
            for item in raw
            if _notification_item_passes_filters(
                item,
                require_ack=require_ack,
                unread=unread,
                priority=priority,
            )
        ]
        if sort:
            out[k] = sort_task_list(out[k], sort)
    if (
        focus
        and focus != _NOTIF_FOCUS_ALL
        and focus in _NOTIF_GET_TO_KEY
    ):
        only = _NOTIF_GET_TO_KEY[focus]
        for k in keys:
            if k != only:
                out[k] = []
    return out


def _parse_sort(get_dict: Any) -> str:
    if not get_dict:
        return ""
    s = (get_dict.get("sort") or "").strip()
    if s in (_SORT_DUE_ASC, _SORT_DUE_DESC, _SORT_PRIORITY_DESC, _SORT_NEWEST):
        return s
    return ""


def parse_board_filter_params(get_dict: Any) -> dict[str, str]:
    g = get_dict
    b = (g.get("bucket") or BOARD_FILTER_BUCKET_ALL).strip()
    if b not in _VALID_BOARD_BUCKETS:
        b = BOARD_FILTER_BUCKET_ALL
    a = (g.get("ack") or _ACK_FILTER_ALL).strip()
    if a not in _VALID_ACK_FILTER:
        a = _ACK_FILTER_ALL
    u = (g.get("unread") or _UNREAD_FILTER_ALL).strip()
    if u not in _VALID_UNREAD_FILTER:
        u = _UNREAD_FILTER_ALL
    sc = (g.get("scope") or _SCOPE_FILTER_ALL).strip()
    if sc not in _VALID_SCOPE_FILTER:
        sc = _SCOPE_FILTER_ALL
    pr = (g.get("priority") or _PRIORITY_FILTER_ALL).strip()
    if pr not in _VALID_PRIORITY_FILTER:
        pr = _PRIORITY_FILTER_ALL
    so = _parse_sort(g)
    return {
        "bucket": b,
        "ack": a,
        "unread": u,
        "scope": sc,
        "priority": pr,
        "sort": so,
    }


def parse_notification_filter_params(get_dict: Any) -> dict[str, str]:
    g = get_dict
    f = (g.get("focus") or _NOTIF_FOCUS_ALL).strip()
    if f not in _VALID_NOTIF_FOCUS:
        f = _NOTIF_FOCUS_ALL
    a = (g.get("ack") or _ACK_FILTER_ALL).strip()
    if a not in _VALID_ACK_FILTER:
        a = _ACK_FILTER_ALL
    u = (g.get("unread") or _UNREAD_FILTER_ALL).strip()
    if u not in _VALID_UNREAD_FILTER:
        u = _UNREAD_FILTER_ALL
    pr = (g.get("priority") or _PRIORITY_FILTER_ALL).strip()
    if pr not in _VALID_PRIORITY_FILTER:
        pr = _PRIORITY_FILTER_ALL
    so = _parse_sort(g)
    return {
        "focus": f,
        "ack": a,
        "unread": u,
        "priority": pr,
        "sort": so,
    }


def filter_params_non_default(
    which: str, d: dict[str, str] | None
) -> bool:
    """True if the user has applied any non-default filter or sort."""
    if not d:
        return False
    if which == "board":
        return d.get("bucket", BOARD_FILTER_BUCKET_ALL) != BOARD_FILTER_BUCKET_ALL or d.get(
            "ack", _ACK_FILTER_ALL
        ) != _ACK_FILTER_ALL or d.get("unread", _UNREAD_FILTER_ALL) != _UNREAD_FILTER_ALL or d.get(
            "scope", _SCOPE_FILTER_ALL
        ) != _SCOPE_FILTER_ALL or d.get("priority", _PRIORITY_FILTER_ALL) != _PRIORITY_FILTER_ALL or bool(
            d.get("sort", "").strip()
        )
    if which == "notif":
        return d.get("focus", _NOTIF_FOCUS_ALL) != _NOTIF_FOCUS_ALL or d.get(
            "ack", _ACK_FILTER_ALL
        ) != _ACK_FILTER_ALL or d.get("unread", _UNREAD_FILTER_ALL) != _UNREAD_FILTER_ALL or d.get(
            "priority", _PRIORITY_FILTER_ALL
        ) != _PRIORITY_FILTER_ALL or bool(d.get("sort", "").strip())
    return False
