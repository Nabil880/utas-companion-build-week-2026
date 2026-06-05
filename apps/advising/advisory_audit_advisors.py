from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth import get_user_model
from django.db.models import Count

from apps.accounts.models import StaffProfile
from apps.accounts.staff_org import resolve_unit_for_org_chart

from .advisory_audit_access import user_is_excluded_advisor_candidate
from .models import AdvisingStudentProfile

User = get_user_model()


@dataclass(frozen=True)
class AdvisoryAuditAdvisorCandidate:
    user_id: int
    display_name: str
    unit: str
    advisee_count: int
    has_pt_advisees: bool
    excluded_reason: str = ""

    @property
    def is_selectable(self) -> bool:
        return not self.excluded_reason and self.advisee_count > 0


def is_pt_student_id(student_id: str) -> bool:
    return (student_id or "").strip().upper().startswith("PT")


def advisor_has_pt_advisees(advisor_id: int) -> bool:
    return AdvisingStudentProfile.objects.filter(advisor_id=advisor_id, student_id__istartswith="PT").exists()


def _advisor_unit(user) -> str:
    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        return ""
    return resolve_unit_for_org_chart((profile.unit or "").strip())


def _unit_matches_scope(profile_unit: str, scope_unit: str) -> bool:
    if not scope_unit:
        return True
    resolved_profile = resolve_unit_for_org_chart((profile_unit or "").strip())
    resolved_scope = resolve_unit_for_org_chart((scope_unit or "").strip())
    return bool(resolved_profile and resolved_profile == resolved_scope)


def eligible_advisor_candidates(*, scope_unit: str) -> list[AdvisoryAuditAdvisorCandidate]:
    """
    Advisors in unit scope with at least one advisee profile, excluding HoU/HoD/VC/AVC role holders.
    """
    advisee_counts = {
        row["advisor_id"]: row["total"]
        for row in AdvisingStudentProfile.objects.filter(advisor_id__isnull=False)
        .values("advisor_id")
        .annotate(total=Count("id"))
    }
    if not advisee_counts:
        return []

    advisor_ids = list(advisee_counts.keys())
    users = (
        User.objects.filter(pk__in=advisor_ids)
        .select_related("staff_profile", "staff_profile__role")
        .order_by("first_name", "last_name", "username")
    )

    out: list[AdvisoryAuditAdvisorCandidate] = []
    for user in users:
        excluded = ""
        if user_is_excluded_advisor_candidate(user):
            excluded = "Leadership role (HoU, HoD, VC, or AVC) — excluded from audit sampling."
        unit = _advisor_unit(user)
        if scope_unit and not _unit_matches_scope(unit, scope_unit):
            continue
        count = advisee_counts.get(user.pk, 0)
        display = user.get_full_name().strip() or user.username
        out.append(
            AdvisoryAuditAdvisorCandidate(
                user_id=user.pk,
                display_name=display,
                unit=unit,
                advisee_count=count,
                has_pt_advisees=advisor_has_pt_advisees(user.pk),
                excluded_reason=excluded,
            )
        )
    return out


def selectable_advisor_candidates(*, scope_unit: str) -> list[AdvisoryAuditAdvisorCandidate]:
    return [c for c in eligible_advisor_candidates(scope_unit=scope_unit) if c.is_selectable]
