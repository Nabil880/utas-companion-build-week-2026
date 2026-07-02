"""Department Resources section branch backfill helpers (BS-4D)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from django.db.models import Count

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import branch_from_config_value
from apps.department_resources.models import DepartmentResourceDocument, DepartmentResourceSection

REASON_ALREADY_POPULATED = "already_populated"
REASON_INVALID_EXISTING_BRANCH = "invalid_existing_branch"
REASON_CANDIDATE = "candidate"
REASON_MANUAL_REVIEW = "manual_review_candidate"
REASON_UNRESOLVED = "unresolved"
REASON_CONFLICT = "conflict"


@dataclass
class DepartmentResourceBranchBackfillCandidate:
    """Automatic apply candidate — only when an explicit trusted source exists."""

    pk: int
    title: str
    branch: str
    source: str


@dataclass
class DepartmentResourceManualReviewItem:
    """Blank branch with creator profile branch — manual review only, not auto-applied."""

    pk: int
    title: str
    suggested_branch: str
    created_by_id: int | None
    document_count: int
    detail: str


@dataclass
class DepartmentResourceBranchBackfillReport:
    sections_scanned: int = 0
    already_populated: int = 0
    blank_branch_sections: int = 0
    invalid_existing_branch: int = 0
    candidates: list[DepartmentResourceBranchBackfillCandidate] = field(default_factory=list)
    manual_review: list[DepartmentResourceManualReviewItem] = field(default_factory=list)
    unresolved: list[tuple[int, str]] = field(default_factory=list)
    conflicts: list[tuple[int, str]] = field(default_factory=list)
    applied: int = 0
    documents_affected_if_applied: int = 0
    by_bucket: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    def note(self, bucket: str) -> None:
        self.by_bucket[bucket] += 1


def _recognized_branch(raw: str) -> str:
    if not (raw or "").strip():
        return ""
    return branch_from_config_value(raw) or ""


def _creator_branch_for_user_id(user_id: int | None) -> str:
    if not user_id:
        return ""
    prof = StaffProfile.objects.filter(user_id=user_id).only("branch").first()
    if prof is None:
        return ""
    return _recognized_branch(prof.branch)


def _document_count_for_section(section_id: int) -> int:
    return DepartmentResourceDocument.objects.filter(section_id=section_id).count()


def classify_section_branch_backfill(
    section: DepartmentResourceSection,
    *,
    document_count: int | None = None,
) -> tuple[str, DepartmentResourceBranchBackfillCandidate | None, DepartmentResourceManualReviewItem | None, str]:
    """
    Classify a section for branch backfill.

    Automatic candidates require an explicit trusted source on the section model.
    Creator StaffProfile.branch is reported as manual_review_candidate only.
    """
    doc_count = (
        document_count
        if document_count is not None
        else _document_count_for_section(section.pk)
    )

    existing = _recognized_branch(section.branch)
    if existing:
        return REASON_ALREADY_POPULATED, None, None, ""
    if (section.branch or "").strip():
        return REASON_INVALID_EXISTING_BRANCH, None, None, "unrecognized_existing_branch"

    creator_branch = _creator_branch_for_user_id(section.created_by_id)
    if creator_branch:
        return (
            REASON_MANUAL_REVIEW,
            None,
            DepartmentResourceManualReviewItem(
                pk=section.pk,
                title=(section.title or "")[:120],
                suggested_branch=creator_branch,
                created_by_id=section.created_by_id,
                document_count=doc_count,
                detail="creator_profile_branch_not_auto_applied",
            ),
            "",
        )

    if section.created_by_id and StaffProfile.objects.filter(user_id=section.created_by_id).exists():
        return REASON_UNRESOLVED, None, None, "creator_profile_branch_blank"
    return REASON_UNRESOLVED, None, None, "missing_creator_profile"


def build_department_resources_branch_backfill_report(
    *,
    limit: int | None = None,
) -> DepartmentResourceBranchBackfillReport:
    report = DepartmentResourceBranchBackfillReport()
    section_qs = DepartmentResourceSection.objects.all().order_by("id")
    if limit is not None:
        section_qs = section_qs[:limit]

    doc_counts = dict(
        DepartmentResourceDocument.objects.values("section_id")
        .annotate(count=Count("id"))
        .values_list("section_id", "count")
    )

    for section in section_qs.iterator():
        report.sections_scanned += 1
        reason, candidate, manual, detail = classify_section_branch_backfill(
            section,
            document_count=doc_counts.get(section.pk, 0),
        )
        _record_classification(report, reason, candidate, manual, section.pk, detail)

    report.documents_affected_if_applied = sum(
        item.document_count for item in report.manual_review
    ) + sum(
        _document_count_for_section(c.pk) for c in report.candidates
    )
    # For reporting: documents linked to sections needing attention
    report.blank_branch_sections = (
        len(report.manual_review) + len(report.unresolved) + len(report.candidates)
    )
    return report


def _record_classification(
    report: DepartmentResourceBranchBackfillReport,
    reason: str,
    candidate: DepartmentResourceBranchBackfillCandidate | None,
    manual: DepartmentResourceManualReviewItem | None,
    pk: int,
    detail: str,
) -> None:
    if reason == REASON_ALREADY_POPULATED:
        report.already_populated += 1
        report.note(REASON_ALREADY_POPULATED)
    elif reason == REASON_INVALID_EXISTING_BRANCH:
        report.invalid_existing_branch += 1
        report.note(REASON_INVALID_EXISTING_BRANCH)
        report.unresolved.append((pk, detail or REASON_INVALID_EXISTING_BRANCH))
    elif reason == REASON_UNRESOLVED:
        report.note(REASON_UNRESOLVED)
        report.unresolved.append((pk, detail or REASON_UNRESOLVED))
    elif reason == REASON_CONFLICT:
        report.note(REASON_CONFLICT)
        report.conflicts.append((pk, detail or REASON_CONFLICT))
    elif reason == REASON_CANDIDATE and candidate is not None:
        report.candidates.append(candidate)
        report.note(REASON_CANDIDATE)
    elif reason == REASON_MANUAL_REVIEW and manual is not None:
        report.manual_review.append(manual)
        report.note(REASON_MANUAL_REVIEW)


def apply_department_resources_branch_backfill(
    report: DepartmentResourceBranchBackfillReport,
) -> int:
    """Persist branch only for automatic candidates; never touches documents or audit rows."""
    applied = 0
    for candidate in report.candidates:
        branch = candidate.branch
        if not branch:
            continue
        updated = DepartmentResourceSection.objects.filter(
            pk=candidate.pk, branch=""
        ).update(branch=branch)
        applied += updated
    report.applied = applied
    return applied
