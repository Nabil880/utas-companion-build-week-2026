"""Post-approval CIMS marks verification permissions and display helpers."""

from __future__ import annotations

from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.accounts.models import CommitteeMembership
from apps.accounts.role_policy import has_staff_profile
from apps.accounts.role_resolution import user_effective_role_in
from apps.catalog.models import Course
from apps.final_results.cims_packages import (
    ensure_cims_packages_for_offering,
    package_missing_sections,
    package_uploaded_sections,
)
from apps.final_results.models import FinalResultsCimsVerification, FinalResultsCimsVerificationPackage, FinalResultsOffering
from apps.final_results.section_access import user_display_name, user_is_course_coordinator
from apps.final_results.services import _canonical_engineering_unit_key, offering_delivery_branch, user_may_view_offering

ASSESSMENT_COMMITTEE_KEY = "ASSESSMENT_COMMITTEE"

CIMS_ARTIFACT_TYPE = "FINAL_RESULTS_CIMS_MARKS_PDF"

EXTRACTION_PENDING_SAMPLE_SUMMARY = {
    "blocked": True,
    "pending_official_sample": True,
    "message": "Mark extraction will be enabled after the official CIMS sample format is confirmed.",
}

COMPARISON_PENDING_SAMPLE_SUMMARY = {
    "blocked": True,
    "pending_official_sample": True,
    "message": "Comparison will be enabled after the official CIMS sample format is confirmed.",
}


def blocked_extraction_summary_json() -> dict:
    return dict(EXTRACTION_PENDING_SAMPLE_SUMMARY)


def blocked_comparison_summary_json() -> dict:
    return dict(COMPARISON_PENDING_SAMPLE_SUMMARY)


def _ac_head_scope_pairs_for_user(user) -> list[tuple[str, str]]:
    """Return (normalized_branch, canonical_unit_key) for Assessment Committee HEAD memberships."""
    if not user or not getattr(user, "is_authenticated", False) or not has_staff_profile(user):
        return []
    memberships = (
        CommitteeMembership.objects.filter(
            staff_profile__user=user,
            role="HEAD",
            committee__active=True,
            committee__definition__key=ASSESSMENT_COMMITTEE_KEY,
            committee__definition__active=True,
        )
        .select_related("committee", "committee__definition")
    )
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for membership in memberships:
        branch = normalize_branch_value(membership.committee.branch)
        unit_key = _canonical_engineering_unit_key(membership.committee.unit or "")
        if not branch or not unit_key:
            continue
        key = (branch, unit_key)
        if key in seen:
            continue
        seen.add(key)
        pairs.append(key)
    return pairs


def user_is_cims_ac_head_for_offering(user, offering: FinalResultsOffering) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    off_branch = normalize_branch_value(offering_delivery_branch(offering))
    course_unit = _canonical_engineering_unit_key((offering.course.unit or "") if offering.course_id else "")
    if not off_branch or not course_unit:
        return False
    for branch, unit_key in _ac_head_scope_pairs_for_user(user):
        if branches_equivalent(off_branch, branch) and course_unit == unit_key:
            return True
    return False


def user_may_view_cims_ac_head_table(user) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return bool(_ac_head_scope_pairs_for_user(user))


def visible_cims_packages_for_ac_head(user):
    qs = (
        FinalResultsCimsVerificationPackage.objects.filter(
            status=FinalResultsCimsVerificationPackage.STATUS_SUBMITTED_TO_AC_HEAD,
        )
        .select_related(
            "offering__course",
            "handler",
            "submitted_to_ac_head_by",
        )
        .order_by("-submitted_to_ac_head_at", "-id")
    )
    if getattr(user, "is_superuser", False):
        return qs

    scope_pairs = _ac_head_scope_pairs_for_user(user)
    if not scope_pairs:
        return qs.none()

    unit_keys = {unit_key for _branch, unit_key in scope_pairs}
    matching_course_ids = [
        course.pk
        for course in Course.objects.only("pk", "unit")
        if _canonical_engineering_unit_key(course.unit or "") in unit_keys
    ]
    if not matching_course_ids:
        return qs.none()

    candidate_ids: list[int] = []
    for package in qs.filter(offering__course_id__in=matching_course_ids).iterator():
        off_branch = normalize_branch_value(offering_delivery_branch(package.offering))
        course_unit = _canonical_engineering_unit_key(package.offering.course.unit or "")
        for branch, unit_key in scope_pairs:
            if branches_equivalent(off_branch, branch) and course_unit == unit_key:
                candidate_ids.append(package.pk)
                break
    if not candidate_ids:
        return qs.none()
    return qs.filter(pk__in=candidate_ids)


def user_branch_matches_offering(user, offering: FinalResultsOffering) -> bool:
    if getattr(user, "is_superuser", False):
        return True
    profile = getattr(user, "staff_profile", None)
    if profile is None:
        return False
    offering_branch = normalize_branch_value(offering_delivery_branch(offering))
    profile_branch = normalize_branch_value(getattr(profile, "branch", "") or "")
    if not offering_branch:
        return bool(profile_branch)
    if not profile_branch:
        return False
    return branches_equivalent(offering_branch, profile_branch)


def user_may_view_cims_verification(user, offering: FinalResultsOffering) -> bool:
    if not user_branch_matches_offering(user, offering):
        return False
    if user_may_view_offering(user, offering):
        return True
    if offering.approval_status == FinalResultsOffering.APPROVAL_APPROVED:
        packages = ensure_cims_packages_for_offering(offering)
        if any(package.handler_id == user.id for package in packages):
            return True
    return False


def user_may_manage_cims_packages_for_offering(user, offering: FinalResultsOffering) -> bool:
    """Coordinator/creator/superuser may ensure and view all handler packages."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not user_branch_matches_offering(user, offering):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if user_is_course_coordinator(user, offering):
        return True
    if not offering.source_cdp_id and offering.created_by_id == user.id:
        return True
    return False


def user_may_view_cims_package(user, package: FinalResultsCimsVerificationPackage) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    offering = package.offering
    if getattr(user, "is_superuser", False):
        return True
    if (
        package.status == FinalResultsCimsVerificationPackage.STATUS_SUBMITTED_TO_AC_HEAD
        and user_is_cims_ac_head_for_offering(user, offering)
    ):
        return True
    if not user_branch_matches_offering(user, offering):
        return False
    if package.handler_id == user.id:
        return True
    if not user_may_view_offering(user, offering):
        return False
    if user_may_manage_cims_packages_for_offering(user, offering):
        return True
    return user_effective_role_in(user, "PROGRAM_COORDINATOR", "HOU", "HOD")


def user_may_upload_cims_pdf_to_package(user, package: FinalResultsCimsVerificationPackage) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if package.status == FinalResultsCimsVerificationPackage.STATUS_SUBMITTED_TO_AC_HEAD:
        return False
    offering = package.offering
    if offering.approval_status != FinalResultsOffering.APPROVAL_APPROVED:
        return False
    if not user_branch_matches_offering(user, offering):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return package.handler_id == user.id


def user_may_submit_cims_package_to_ac_head(user, package: FinalResultsCimsVerificationPackage) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    offering = package.offering
    if offering.approval_status != FinalResultsOffering.APPROVAL_APPROVED:
        return False
    if not user_branch_matches_offering(user, offering):
        return False
    if package.status != FinalResultsCimsVerificationPackage.STATUS_MATCHED:
        return False
    summary = package.comparison_summary_json if isinstance(package.comparison_summary_json, dict) else {}
    if not summary.get("can_submit_to_ac_head"):
        return False
    if summary.get("missing_sections"):
        return False
    if summary.get("mismatch_count", 0) != 0:
        return False
    if getattr(user, "is_superuser", False):
        return True
    return package.handler_id == user.id


def user_may_upload_cims_verification(user, offering: FinalResultsOffering) -> bool:
    """Legacy offering-level upload gate; redirects to package upload in R7C2B."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if offering.approval_status != FinalResultsOffering.APPROVAL_APPROVED:
        return False
    if not user_branch_matches_offering(user, offering):
        return False
    packages = ensure_cims_packages_for_offering(offering)
    return any(user_may_upload_cims_pdf_to_package(user, package) for package in packages)


def cims_package_status_badge_variant(status: str) -> str:
    return {
        FinalResultsCimsVerificationPackage.STATUS_NOT_UPLOADED: "draft",
        FinalResultsCimsVerificationPackage.STATUS_PARTIALLY_UPLOADED: "doing",
        FinalResultsCimsVerificationPackage.STATUS_MATCHED: "approved",
        FinalResultsCimsVerificationPackage.STATUS_DIFFERENCES_FOUND: "todo",
        FinalResultsCimsVerificationPackage.STATUS_SUBMITTED_TO_AC_HEAD: "approved",
        FinalResultsCimsVerificationPackage.STATUS_NEEDS_CORRECTION: "todo",
    }.get(status, "doing")


def cims_comparison_status_badge_variant(status: str) -> str:
    if status == "MATCH":
        return "approved"
    if status in {
        "MISSING_IN_CIMS",
        "MARK_MISMATCH",
        "GRADE_MISMATCH",
        "RESULT_MISMATCH",
        "BLANK_CIMS_MARK",
        "DUPLICATE_CIMS_ROW",
        "WRONG_SECTION_FOR_HANDLER",
        "UNPARSED_ROW",
        "MISSING_IN_CGA",
        "CGA_INCOMPLETE",
    }:
        return "todo"
    return "doing"


def build_cims_package_display_rows(user, offering: FinalResultsOffering) -> list[dict]:
    packages = ensure_cims_packages_for_offering(offering)
    rows: list[dict] = []
    for package in packages:
        if not user_may_view_cims_package(user, package):
            continue
        rows.append(
            {
                "package": package,
                "handler_display": user_display_name(package.handler),
                "assigned_sections_display": ", ".join(package.assigned_sections_json or []) or "—",
                "uploaded_sections_display": ", ".join(package_uploaded_sections(package)) or "—",
                "missing_sections_display": ", ".join(package_missing_sections(package)) or "—",
                "status_badge": cims_package_status_badge_variant(package.status),
                "can_upload": user_may_upload_cims_pdf_to_package(user, package),
            }
        )
    return rows


def build_cims_ac_head_table_rows(packages) -> list[dict]:
    rows: list[dict] = []
    for package in packages:
        summary = package.comparison_summary_json if isinstance(package.comparison_summary_json, dict) else {}
        offering = package.offering
        course = offering.course
        rows.append(
            {
                "package": package,
                "course_code": course.code,
                "course_title": course.title,
                "semester": offering.semester,
                "academic_year": offering.academic_year,
                "branch_display": offering.branch_display(),
                "handler_display": user_display_name(package.handler),
                "assigned_sections_display": ", ".join(package.assigned_sections_json or []) or "—",
                "uploaded_pdf_count": package.uploads.count(),
                "matched_count": summary.get("matched_count", 0),
                "differences_count": summary.get("mismatch_count", 0),
                "submitted_at": package.submitted_to_ac_head_at,
                "status_badge": cims_package_status_badge_variant(package.status),
            }
        )
    return rows


def latest_cims_verification(offering: FinalResultsOffering) -> FinalResultsCimsVerification | None:
    return (
        FinalResultsCimsVerification.objects.filter(offering=offering)
        .select_related("uploaded_by", "uploaded_artifact")
        .order_by("-uploaded_at")
        .first()
    )


def legacy_cims_uploads_for_offering(offering: FinalResultsOffering):
    return (
        FinalResultsCimsVerification.objects.filter(offering=offering, package__isnull=True)
        .select_related("uploaded_by", "uploaded_artifact")
        .order_by("-uploaded_at")
    )
