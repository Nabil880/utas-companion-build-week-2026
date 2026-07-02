"""Certificates & Recognition branch backfill helpers (BS-5D)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from django.db.models import Count

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import branch_from_config_value
from apps.certificates.models import CertificateRecipient, CertificateRequest

REASON_ALREADY_POPULATED = "already_populated"
REASON_INVALID_EXISTING_BRANCH = "invalid_existing_branch"
REASON_CANDIDATE = "candidate"
REASON_MANUAL_REVIEW = "manual_review_candidate"
REASON_UNRESOLVED = "unresolved"
REASON_CONFLICT = "conflict"


@dataclass
class CertificateBranchBackfillCandidate:
    """Automatic apply candidate — only when an explicit trusted source exists on the request."""

    pk: int
    reference: str
    branch: str
    source: str


@dataclass
class CertificateManualReviewItem:
    """Blank branch_snapshot with creator profile branch — manual review only."""

    pk: int
    reference: str
    suggested_branch: str
    created_by_id: int | None
    recipient_count: int
    generated_file_count: int
    detail: str


@dataclass
class CertificateBranchBackfillReport:
    requests_scanned: int = 0
    already_populated: int = 0
    blank_branch_requests: int = 0
    invalid_existing_branch: int = 0
    candidates: list[CertificateBranchBackfillCandidate] = field(default_factory=list)
    manual_review: list[CertificateManualReviewItem] = field(default_factory=list)
    unresolved: list[tuple[int, str]] = field(default_factory=list)
    conflicts: list[tuple[int, str]] = field(default_factory=list)
    applied: int = 0
    recipients_affected_if_applied: int = 0
    generated_files_attached: int = 0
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


def _reference_label(req: CertificateRequest) -> str:
    if req.reference_number:
        return req.reference_number
    return f"#{req.pk}"


def _generated_file_count(req: CertificateRequest) -> int:
    count = 0
    for field_name in (
        "supporting_evidence",
        "preview_docx",
        "final_docx",
        "preview_pdf",
        "final_pdf",
    ):
        field = getattr(req, field_name, None)
        if field and getattr(field, "name", ""):
            count += 1
    return count


def classify_certificate_branch_backfill(
    req: CertificateRequest,
    *,
    recipient_count: int | None = None,
) -> tuple[str, CertificateBranchBackfillCandidate | None, CertificateManualReviewItem | None, str]:
    """
    Classify a certificate request for branch_snapshot backfill.

    Automatic candidates require an explicit trusted branch source on the request model.
    Creator StaffProfile.branch is reported as manual_review_candidate only.
    """
    rec_count = (
        recipient_count
        if recipient_count is not None
        else CertificateRecipient.objects.filter(request_id=req.pk).count()
    )
    gen_count = _generated_file_count(req)

    existing = _recognized_branch(req.branch_snapshot)
    if existing:
        return REASON_ALREADY_POPULATED, None, None, ""
    if (req.branch_snapshot or "").strip():
        return REASON_INVALID_EXISTING_BRANCH, None, None, "unrecognized_existing_branch"

    creator_branch = _creator_branch_for_user_id(req.created_by_id)
    if creator_branch:
        return (
            REASON_MANUAL_REVIEW,
            None,
            CertificateManualReviewItem(
                pk=req.pk,
                reference=_reference_label(req),
                suggested_branch=creator_branch,
                created_by_id=req.created_by_id,
                recipient_count=rec_count,
                generated_file_count=gen_count,
                detail="creator_profile_branch_not_auto_applied",
            ),
            "",
        )

    if req.created_by_id and StaffProfile.objects.filter(user_id=req.created_by_id).exists():
        return REASON_UNRESOLVED, None, None, "creator_profile_branch_blank"
    return REASON_UNRESOLVED, None, None, "missing_creator_profile"


def build_certificates_branch_backfill_report(
    *,
    limit: int | None = None,
) -> CertificateBranchBackfillReport:
    report = CertificateBranchBackfillReport()
    request_qs = CertificateRequest.objects.all().order_by("id")
    if limit is not None:
        request_qs = request_qs[:limit]

    recipient_counts = dict(
        CertificateRecipient.objects.values("request_id")
        .annotate(count=Count("id"))
        .values_list("request_id", "count")
    )

    for req in request_qs.iterator():
        report.requests_scanned += 1
        reason, candidate, manual, detail = classify_certificate_branch_backfill(
            req,
            recipient_count=recipient_counts.get(req.pk, 0),
        )
        _record_classification(report, reason, candidate, manual, req.pk, detail)
        report.generated_files_attached += _generated_file_count(req)

    report.blank_branch_requests = (
        len(report.manual_review) + len(report.unresolved) + len(report.candidates)
    )
    report.recipients_affected_if_applied = sum(
        item.recipient_count for item in report.manual_review
    ) + sum(
        recipient_counts.get(c.pk, 0) for c in report.candidates
    )
    return report


def _record_classification(
    report: CertificateBranchBackfillReport,
    reason: str,
    candidate: CertificateBranchBackfillCandidate | None,
    manual: CertificateManualReviewItem | None,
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


def apply_certificates_branch_backfill(
    report: CertificateBranchBackfillReport,
) -> int:
    """Persist branch_snapshot only for automatic candidates; never touches other fields."""
    applied = 0
    for candidate in report.candidates:
        branch = candidate.branch
        if not branch:
            continue
        updated = CertificateRequest.objects.filter(
            pk=candidate.pk,
            branch_snapshot="",
        ).update(branch_snapshot=branch)
        applied += updated
    report.applied = applied
    return applied
