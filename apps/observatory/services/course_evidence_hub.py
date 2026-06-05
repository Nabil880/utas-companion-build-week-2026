"""
Course Evidence Hub — scoped approved CDP packs and workflow assurance (Phase CEH-1).
"""

from __future__ import annotations

import io
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser
from django.db.models import Q, QuerySet
from django.urls import reverse
from django.utils import timezone

from apps.catalog.leadership_course_scope import LeadershipCourseScope, LeadershipScopeType
from apps.cdp_builder.access import user_may_access_approved_cdp
from apps.cdp_builder.ai_review_v3_display import structured_display_for_job
from apps.cdp_builder.cdp_docx import build_cdp_docx
from apps.cdp_builder.models import CDPAIApprovalReview, CDPAIReviewJob, CDPDocument
from apps.course_audit.models import CourseAuditRequest
from apps.course_audit.permissions import user_can_view_course_audit_request
from apps.course_audit.result_normalization import normalize_course_audit_result
from apps.course_audit.services import effective_audit_result_json, generate_course_audit_form_docx_bytes
from apps.exam_moderation.models import ExamModerationRequest
from apps.exam_moderation.moderation_form_docx import generate_moderation_form_docx_bytes
from apps.exam_moderation.tos_docx import generate_tos_docx_bytes
from apps.accounts.role_policy import user_effective_role_in
from apps.final_results.docx_exports import render_student_marks_report_docx
from apps.final_results.models import FinalResultsOffering
from apps.final_results.reporting import build_student_marks_report_context
from apps.final_results.services import user_may_view_offering
from apps.observatory.services.course_audit_ai_evidence import has_completed_ai_audit
from apps.observatory.services.filter_context import (
    normalize_observatory_academic_year,
    normalize_observatory_semester,
)
from apps.observatory.services.scope_constellation import observatory_scope_query_for_poll

EXAM_APPROVED_STATUS = "MODERATION_APPROVED"
COURSE_AUDIT_COMPLETE_STATUS = "COMPLETED"
FINAL_RESULTS_APPROVED = FinalResultsOffering.APPROVAL_APPROVED

# Canonical semester buckets only (after Observatory term normalization).
_SEMESTER_SORT = {"Fall": 0, "Spring": 1, "Summer": 2}


@dataclass(frozen=True)
class CourseEvidenceNormalizedTerm:
    """Normalized academic year + semester for CEH grouping and display (Phase CEH-2A)."""

    academic_year: str
    semester: str


def normalize_course_evidence_term(cdp: CDPDocument) -> CourseEvidenceNormalizedTerm | None:
    """
    Map a CDP's raw term fields to canonical CEH display values.

    Returns None when academic year or semester cannot be normalized (e.g. date-like
    legacy testing values such as ``05 Apr 2026``).
    """
    n_ay = normalize_observatory_academic_year(cdp.academic_year)
    n_sem, _ = normalize_observatory_semester(cdp.semester)
    if not n_ay or not n_sem:
        return None
    return CourseEvidenceNormalizedTerm(academic_year=n_ay, semester=n_sem)


def course_evidence_cdp_has_valid_term(cdp: CDPDocument) -> bool:
    """True if this approved CDP should appear in Course Evidence Hub surfaces."""
    return normalize_course_evidence_term(cdp) is not None


class ComponentState(StrEnum):
    DONE = "done"
    MISSING = "missing"
    IN_PROGRESS = "in_progress"
    NOT_FOUND = "not_found"


@dataclass(frozen=True)
class CourseEvidenceComponentStatus:
    key: str
    label: str
    state: ComponentState
    score_points: int
    object_id: int | None = None
    detail_url: str | None = None
    status_note: str = ""


@dataclass(frozen=True)
class CourseEvidenceAIDetailBlock:
    """One expandable subsection (full review text, not raw JSON)."""

    heading: str
    body: str


@dataclass(frozen=True)
class CourseEvidenceAICard:
    """One AI evidence card on the CEH detail page (Phase CEH-2B)."""

    title: str
    status: str
    status_css: str
    summary: str
    priority_label: str
    bullets: tuple[str, ...]
    source_label: str
    available: bool
    priority_css: str = ""
    detail_blocks: tuple[CourseEvidenceAIDetailBlock, ...] = ()


@dataclass(frozen=True)
class CourseEvidenceAISummary:
    """Always-present AI section for a course evidence pack detail view."""

    cdp_card: CourseEvidenceAICard
    course_audit_card: CourseEvidenceAICard
    collapsed_preview: str = ""


@dataclass
class CourseEvidencePack:
    cdp: CDPDocument
    normalized_academic_year: str
    normalized_semester: str
    coordinator_display: str
    assurance_score: int
    components: tuple[CourseEvidenceComponentStatus, ...]
    ai_summary: CourseEvidenceAISummary

    @property
    def cdp_id(self) -> int:
        return self.cdp.pk

    @property
    def course_code(self) -> str:
        return self.cdp.course_code

    @property
    def course_title(self) -> str:
        return self.cdp.course_title

    @property
    def academic_year(self) -> str:
        return self.normalized_academic_year

    @property
    def semester(self) -> str:
        return self.normalized_semester


@dataclass
class CourseEvidenceDownloadManifest:
    course_code: str
    course_title: str
    academic_year: str
    semester: str
    cdp_document_id: int
    generated_by: str
    generated_at: str
    scope_type: str
    scope_label: str
    assurance_completion_score: int = 0
    included: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class CourseEvidenceTermGroup:
    academic_year: str
    semester: str
    packs: tuple[CourseEvidencePack, ...]


def course_evidence_list_url(scope_params: dict[str, str] | None) -> str:
    base = reverse("observatory:course_evidence_list")
    q = observatory_scope_query_for_poll(scope_params or {})
    return f"{base}?{q}" if q else base


def course_evidence_detail_url(cdp_id: int, scope_params: dict[str, str] | None) -> str:
    base = reverse("observatory:course_evidence_detail", kwargs={"cdp_id": cdp_id})
    q = observatory_scope_query_for_poll(scope_params or {})
    return f"{base}?{q}" if q else base


def course_evidence_download_url(cdp_id: int, scope_params: dict[str, str] | None) -> str:
    base = reverse("observatory:course_evidence_download", kwargs={"cdp_id": cdp_id})
    q = observatory_scope_query_for_poll(scope_params or {})
    return f"{base}?{q}" if q else base


def _display_name(user) -> str:
    if not user:
        return ""
    return (user.get_full_name() or user.username or "").strip()


def _codes_in_scope(scope: LeadershipCourseScope) -> set[str]:
    if scope.scope_type == LeadershipScopeType.NONE:
        return set()
    return {c.strip().upper() for c in scope.course_codes if (c or "").strip()}


def approved_cdps_queryset_for_scope(scope: LeadershipCourseScope) -> QuerySet[CDPDocument]:
    codes = _codes_in_scope(scope)
    if not codes:
        return CDPDocument.objects.none()
    q = Q()
    for code in codes:
        q |= Q(course_code__iexact=code)
    return (
        CDPDocument.objects.filter(status="APPROVED")
        .filter(q)
        .select_related("owner")
        .order_by("-academic_year", "-updated_at")
    )


def user_may_access_cdp_in_scope(
    user: AbstractBaseUser | None,
    cdp: CDPDocument,
    scope: LeadershipCourseScope,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if cdp.status != "APPROVED":
        return False
    return cdp.course_code.strip().upper() in _codes_in_scope(scope)


def get_cdp_pack_for_scope(
    user: AbstractBaseUser,
    cdp_id: int,
    scope: LeadershipCourseScope,
) -> CourseEvidencePack | None:
    try:
        cdp = CDPDocument.objects.select_related("owner").get(pk=cdp_id, status="APPROVED")
    except CDPDocument.DoesNotExist:
        return None
    if not user_may_access_cdp_in_scope(user, cdp, scope):
        return None
    if not course_evidence_cdp_has_valid_term(cdp):
        return None
    return build_course_evidence_pack(cdp, user=user)


def list_course_evidence_groups(
    scope: LeadershipCourseScope,
    *,
    user: AbstractBaseUser | None = None,
) -> list[CourseEvidenceTermGroup]:
    cdps = [
        cdp
        for cdp in approved_cdps_queryset_for_scope(scope)
        if course_evidence_cdp_has_valid_term(cdp)
    ]
    if not cdps:
        return []
    packs = [build_course_evidence_pack(cdp, user=user) for cdp in cdps]
    grouped: dict[tuple[str, str], list[CourseEvidencePack]] = defaultdict(list)
    for pack in packs:
        grouped[(pack.academic_year, pack.semester)].append(pack)

    def sort_key(item: tuple[tuple[str, str], list[CourseEvidencePack]]) -> tuple:
        (year, sem), _ = item
        sem_key = _SEMESTER_SORT.get((sem or "").strip(), 99)
        year_digits = re.findall(r"\d+", year or "")
        year_num = int(year_digits[0]) if year_digits else 0
        return (-year_num, sem_key, sem or "")

    out: list[CourseEvidenceTermGroup] = []
    for (year, sem), group_packs in sorted(grouped.items(), key=sort_key):
        group_packs.sort(key=lambda p: (p.course_code, p.cdp_id))
        out.append(
            CourseEvidenceTermGroup(
                academic_year=year,
                semester=sem,
                packs=tuple(group_packs),
            )
        )
    return out


def _exam_term_filter(cdp: CDPDocument) -> Q:
    return Q(
        course_code__iexact=cdp.course_code,
        academic_year__iexact=cdp.academic_year,
        semester__iexact=cdp.semester,
    )


def _match_approved_exam_moderations(cdp: CDPDocument) -> list[ExamModerationRequest]:
    """All MODERATION_APPROVED requests for this CDP term (may be MID + FINAL)."""
    return list(
        ExamModerationRequest.objects.filter(
            _exam_term_filter(cdp),
            status=EXAM_APPROVED_STATUS,
        ).order_by("template_used_for", "pk")
    )


def _match_exam_moderation_for_display(cdp: CDPDocument) -> ExamModerationRequest | None:
    """Latest approved request, or latest non-cancelled for in-progress display."""
    approved = _match_approved_exam_moderations(cdp)
    if approved:
        return approved[-1]
    return (
        ExamModerationRequest.objects.filter(_exam_term_filter(cdp))
        .exclude(status="CANCELLED")
        .order_by("-approved_at", "-updated_at")
        .first()
    )


def _match_course_audit(cdp: CDPDocument) -> CourseAuditRequest | None:
    base = CourseAuditRequest.objects.active().select_related("course", "cdp_document")
    linked = base.filter(cdp_document_id=cdp.pk).order_by("-updated_at").first()
    if linked:
        return linked
    return (
        base.filter(
            cdp_document__course_code__iexact=cdp.course_code,
            cdp_document__academic_year__iexact=cdp.academic_year,
            cdp_document__semester__iexact=cdp.semester,
        )
        .order_by("-updated_at")
        .first()
    )


def _match_final_results(cdp: CDPDocument) -> FinalResultsOffering | None:
    return (
        FinalResultsOffering.objects.filter(
            course__code__iexact=cdp.course_code,
            academic_year__iexact=cdp.academic_year,
            semester__iexact=cdp.semester,
        )
        .select_related("course", "created_by")
        .order_by("-updated_at")
        .first()
    )


def _exam_component_state(
    cdp: CDPDocument,
    req: ExamModerationRequest | None,
) -> tuple[ComponentState, str]:
    approved = _match_approved_exam_moderations(cdp)
    if approved:
        types = sorted({(r.template_used_for or "").strip().upper() for r in approved if r.template_used_for})
        if len(approved) == 1:
            note = approved[0].get_status_display()
        elif types:
            note = f"{len(approved)} approved ({', '.join(types)})"
        else:
            note = f"{len(approved)} approved"
        return ComponentState.DONE, note
    if not req:
        return ComponentState.NOT_FOUND, ""
    if req.status == "CANCELLED":
        return ComponentState.MISSING, req.get_status_display()
    return ComponentState.IN_PROGRESS, req.get_status_display()


def _audit_component_state(req: CourseAuditRequest | None) -> tuple[ComponentState, str]:
    if not req:
        return ComponentState.NOT_FOUND, ""
    if req.status == COURSE_AUDIT_COMPLETE_STATUS:
        return ComponentState.DONE, req.get_status_display()
    if req.status == "CANCELLED":
        return ComponentState.MISSING, req.get_status_display()
    return ComponentState.IN_PROGRESS, req.get_status_display()


def _final_component_state(offering: FinalResultsOffering | None) -> tuple[ComponentState, str]:
    if not offering:
        return ComponentState.NOT_FOUND, ""
    if offering.approval_status == FINAL_RESULTS_APPROVED:
        return ComponentState.DONE, offering.get_approval_status_display()
    if offering.approval_status == FinalResultsOffering.APPROVAL_RETURNED_FOR_CORRECTION:
        return ComponentState.MISSING, offering.get_approval_status_display()
    if offering.approval_status != FinalResultsOffering.APPROVAL_DRAFT:
        return ComponentState.IN_PROGRESS, offering.get_approval_status_display()
    return ComponentState.IN_PROGRESS, offering.get_approval_status_display()


def _score_for_state(state: ComponentState) -> int:
    return 25 if state == ComponentState.DONE else 0


def _cdp_detail_url(user, cdp: CDPDocument) -> str | None:
    if not user:
        return None
    if cdp.owner_id == user.id or user_may_access_approved_cdp(user, cdp):
        return reverse("cdp_preview", kwargs={"pk": cdp.pk})
    return None


def _user_can_view_exam_moderation(user) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return user_effective_role_in(user, "PROGRAM_COORDINATOR", "HOU", "HOD")


def _exam_detail_url(user, req: ExamModerationRequest | None) -> str | None:
    if not req or not user:
        return None
    if not _user_can_view_exam_moderation(user):
        return None
    return reverse("exam_moderation_edit", kwargs={"pk": req.pk})


def _audit_detail_url(user, req: CourseAuditRequest | None) -> str | None:
    if not req or not user:
        return None
    if not user_can_view_course_audit_request(user, req):
        return None
    return reverse("course_audit_detail", kwargs={"pk": req.pk})


def _final_detail_url(user, offering: FinalResultsOffering | None) -> str | None:
    if not offering or not user:
        return None
    if not user_may_view_offering(user, offering):
        return None
    return reverse("final_results_offering_detail", kwargs={"pk": offering.pk})


def build_course_evidence_pack(
    cdp: CDPDocument,
    *,
    user: AbstractBaseUser | None = None,
    term: CourseEvidenceNormalizedTerm | None = None,
) -> CourseEvidencePack:
    resolved_term = term or normalize_course_evidence_term(cdp)
    if resolved_term is None:
        raise ValueError(
            f"CDP {cdp.pk} has no valid normalized term for Course Evidence Hub"
        )
    exam = _match_exam_moderation_for_display(cdp)
    audit = _match_course_audit(cdp)
    final = _match_final_results(cdp)

    cdp_state = ComponentState.DONE
    exam_state, exam_note = _exam_component_state(cdp, exam)
    audit_state, audit_note = _audit_component_state(audit)
    final_state, final_note = _final_component_state(final)

    components = (
        CourseEvidenceComponentStatus(
            key="cdp",
            label="CDP",
            state=cdp_state,
            score_points=_score_for_state(cdp_state),
            object_id=cdp.pk,
            detail_url=_cdp_detail_url(user, cdp),
            status_note="Approved",
        ),
        CourseEvidenceComponentStatus(
            key="exam_moderation",
            label="Exam Moderation",
            state=exam_state,
            score_points=_score_for_state(exam_state),
            object_id=exam.pk if exam else None,
            detail_url=_exam_detail_url(user, exam),
            status_note=exam_note,
        ),
        CourseEvidenceComponentStatus(
            key="course_audit",
            label="Course Audit",
            state=audit_state,
            score_points=_score_for_state(audit_state),
            object_id=audit.pk if audit else None,
            detail_url=_audit_detail_url(user, audit),
            status_note=audit_note,
        ),
        CourseEvidenceComponentStatus(
            key="final_grade_analysis",
            label="Final Grade Analysis",
            state=final_state,
            score_points=_score_for_state(final_state),
            object_id=final.pk if final else None,
            detail_url=_final_detail_url(user, final),
            status_note=final_note,
        ),
    )
    score = sum(c.score_points for c in components)
    return CourseEvidencePack(
        cdp=cdp,
        normalized_academic_year=resolved_term.academic_year,
        normalized_semester=resolved_term.semester,
        coordinator_display=_display_name(cdp.owner),
        assurance_score=score,
        components=components,
        ai_summary=build_course_evidence_ai_summary(cdp, audit=audit),
    )


CEH_AI_PREVIEW_LIMIT = 220


def _truncate(text: str, limit: int = 280) -> str:
    t = (text or "").strip()
    if len(t) <= limit:
        return t
    return t[: limit - 1].rstrip() + "…"


def _ceh_ai_priority_css(label: str) -> str:
    """Accent class when AI output signals elevated risk (card stays Available)."""
    p = (label or "").strip().lower()
    if any(token in p for token in ("high", "return", "reject", "revision", "danger", "critical")):
        return "attention"
    if "medium" in p:
        return "attention"
    return ""


def _cdp_ai_key_findings(display: dict[str, Any]) -> tuple[str, ...]:
    findings: list[str] = []
    for key in ("improvement_findings", "critical_findings", "important_findings"):
        for row in display.get(key) or []:
            if not isinstance(row, dict):
                continue
            issue = (row.get("issue") or row.get("area_label") or "").strip()
            if issue:
                findings.append(_truncate(issue, 120))
            if len(findings) >= 4:
                return tuple(findings)
    for row in display.get("priority_weekly_rows") or display.get("priority_rows") or []:
        if not isinstance(row, dict):
            continue
        topic = (row.get("topic") or row.get("reason") or "").strip()
        if topic:
            findings.append(_truncate(topic, 120))
        if len(findings) >= 4:
            break
    return tuple(findings[:4])


def _cdp_bullets_from_display(display: dict[str, Any], *, max_items: int = 3) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for item in _cdp_ai_key_findings(display):
        if item not in seen:
            seen.add(item)
            out.append(item)
    for step in display.get("next_steps") or display.get("next_steps_for_creator") or []:
        if not isinstance(step, str) or not step.strip():
            continue
        line = _truncate(step.strip(), 120)
        if line not in seen:
            seen.add(line)
            out.append(line)
    for action in display.get("pc_enforceable_actions") or []:
        if not isinstance(action, str) or not action.strip():
            continue
        line = _truncate(action.strip(), 120)
        if line not in seen:
            seen.add(line)
            out.append(line)
        if len(out) >= max_items:
            break
    return tuple(out[:max_items])


def _cdp_ai_job_term_filter(cdp: CDPDocument) -> Q:
    """Match CDP AI jobs on sibling CDP rows for the same course term."""
    return Q(
        cdp_document__course_code__iexact=cdp.course_code,
        cdp_document__academic_year__iexact=cdp.academic_year,
        cdp_document__semester__iexact=cdp.semester,
    )


def _latest_completed_cdp_ai_job(
    cdp: CDPDocument,
    purpose: str,
) -> tuple[CDPAIReviewJob | None, bool]:
    """
    Latest completed job for this pack's CDP, else same course_code + year + semester.

    Returns (job, matched_by_term) where matched_by_term means the job is on another
    CDPDocument row for the same offering (e.g. AI run while still Submitted).
    """
    direct = (
        CDPAIReviewJob.objects.filter(
            cdp_document=cdp,
            purpose=purpose,
            status=CDPAIReviewJob.Status.COMPLETED,
        )
        .order_by("-completed_at", "-created_at")
        .first()
    )
    if direct:
        return direct, False
    fallback = (
        CDPAIReviewJob.objects.filter(
            _cdp_ai_job_term_filter(cdp),
            purpose=purpose,
            status=CDPAIReviewJob.Status.COMPLETED,
        )
        .exclude(cdp_document_id=cdp.pk)
        .order_by("-completed_at", "-created_at")
        .first()
    )
    if fallback:
        return fallback, True
    return None, False


def _cdp_ai_plaintext_from_job(job: CDPAIReviewJob) -> str:
    """UI-safe fallback when structured v3 display is unavailable."""
    return _truncate((job.quick_verdict or "").strip() or (job.full_review_text or "").strip())


def _cdp_structured_display_to_text(display: dict[str, Any]) -> str:
    """Render structured v3 display fields as plain text (no JSON)."""
    parts: list[str] = []
    for key in (
        "quick_summary",
        "main_problem",
        "creator_guidance",
        "decision_rationale",
        "final_decision_note",
        "final_note",
    ):
        val = str(display.get(key) or "").strip()
        if val:
            parts.append(val)
    for label, key in (
        ("Strengths", "strengths"),
        ("Next steps", "next_steps"),
        ("Next steps for creator", "next_steps_for_creator"),
        ("PC enforceable actions", "pc_enforceable_actions"),
    ):
        rows = display.get(key) or []
        if not isinstance(rows, list) or not rows:
            continue
        lines = [str(r).strip() for r in rows if isinstance(r, str) and str(r).strip()]
        if lines:
            parts.append(f"{label}:\n" + "\n".join(f"• {line}" for line in lines))
    for findings_key in ("improvement_findings", "critical_findings", "important_findings", "enhancement_findings"):
        rows = display.get(findings_key) or []
        if not isinstance(rows, list):
            continue
        finding_lines: list[str] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            issue = (row.get("issue") or row.get("area_label") or row.get("area") or "").strip()
            fix = (row.get("suggested_fix") or row.get("required_improvement") or "").strip()
            if issue and fix:
                finding_lines.append(f"• {issue} — {fix}")
            elif issue:
                finding_lines.append(f"• {issue}")
        if finding_lines:
            parts.append("\n".join(finding_lines))
    return "\n\n".join(parts).strip()


def _cdp_ai_detail_block_from_job(
    job: CDPAIReviewJob,
    *,
    role_label: str,
    matched_by_term: bool,
) -> CourseEvidenceAIDetailBlock | None:
    heading = f"{role_label} (same course & term)" if matched_by_term else role_label
    body = (job.full_review_text or "").strip()
    if not body:
        display = structured_display_for_job(job)
        if display:
            body = _cdp_structured_display_to_text(display)
    if not body:
        body = (job.quick_verdict or "").strip()
    if not body:
        return None
    return CourseEvidenceAIDetailBlock(heading=heading, body=body)


def _course_audit_detail_blocks(result: dict[str, Any]) -> tuple[CourseEvidenceAIDetailBlock, ...]:
    blocks: list[CourseEvidenceAIDetailBlock] = []
    summary = str(result.get("overall_summary") or "").strip()
    if summary:
        blocks.append(CourseEvidenceAIDetailBlock(heading="Overall summary", body=summary))

    pc_lines: list[str] = []
    for row in result.get("pc_review") or []:
        if not isinstance(row, dict):
            continue
        crit = (row.get("criterion") or "").replace("_", " ").strip()
        rating = str(row.get("rating") or "").strip()
        remarks = str(row.get("remarks") or "").strip()
        evidence = str(row.get("evidence") or "").strip()
        if not crit:
            continue
        chunk = f"{crit}: {rating}" if rating else crit
        if remarks:
            chunk += f"\nRemarks: {remarks}"
        if evidence:
            chunk += f"\nEvidence: {evidence}"
        pc_lines.append(chunk)
    if pc_lines:
        blocks.append(
            CourseEvidenceAIDetailBlock(
                heading="Programme coordinator (PC) review",
                body="\n\n".join(pc_lines),
            )
        )

    cc_lines: list[str] = []
    for row in result.get("cc_review") or []:
        if not isinstance(row, dict):
            continue
        crit = (row.get("criterion") or "").replace("_", " ").strip()
        yn = str(row.get("yes_no") or "").strip()
        remarks = str(row.get("remarks") or "").strip()
        evidence = str(row.get("evidence") or "").strip()
        if not crit:
            continue
        chunk = f"{crit}: {yn}" if yn else crit
        if remarks:
            chunk += f"\nRemarks: {remarks}"
        if evidence:
            chunk += f"\nEvidence: {evidence}"
        cc_lines.append(chunk)
    if cc_lines:
        blocks.append(
            CourseEvidenceAIDetailBlock(
                heading="Course coordinator (CC) checklist",
                body="\n\n".join(cc_lines),
            )
        )

    action_lines = [
        str(item).strip()
        for item in (result.get("action_items") or [])
        if isinstance(item, str) and str(item).strip()
    ]
    if action_lines:
        blocks.append(
            CourseEvidenceAIDetailBlock(
                heading="Action items",
                body="\n".join(f"• {line}" for line in action_lines),
            )
        )
    return tuple(blocks)


def _latest_legacy_cdp_approval_ai(cdp: CDPDocument) -> tuple[CDPAIApprovalReview | None, bool]:
    """Legacy approval AI log: exact CDP first, then same course term."""
    direct = (
        CDPAIApprovalReview.objects.filter(cdp_document=cdp)
        .order_by("-created_at")
        .first()
    )
    if direct:
        return direct, False
    fallback = (
        CDPAIApprovalReview.objects.filter(
            cdp_document__course_code__iexact=cdp.course_code,
            cdp_document__academic_year__iexact=cdp.academic_year,
            cdp_document__semester__iexact=cdp.semester,
        )
        .exclude(cdp_document_id=cdp.pk)
        .order_by("-created_at")
        .first()
    )
    if fallback:
        return fallback, True
    return None, False


def _merge_cdp_ai_job_into_card(
    *,
    job: CDPAIReviewJob,
    matched_by_term: bool,
    role_label: str,
    summaries: list[str],
    bullets: list[str],
    sources: list[str],
    priority_label: str,
) -> str:
    """Apply one completed job to card accumulators; return updated priority_label."""
    source = role_label
    if matched_by_term:
        source = f"{role_label} (same course & term)"
    display = structured_display_for_job(job)
    if display:
        sources.append(source)
        summary = _truncate(
            display.get("quick_summary")
            or display.get("main_problem")
            or display.get("decision_rationale")
            or ""
        )
        if summary:
            summaries.append(summary)
        if job.purpose == CDPAIReviewJob.Purpose.OWNER_REVIEW:
            ip = str(display.get("improvement_priority") or "").strip()
            if ip:
                priority_label = ip
        else:
            priority_label = (
                str(display.get("approval_risk_level") or "").strip()
                or str(display.get("recommendation_label") or "").strip()
                or priority_label
            )
        for b in _cdp_bullets_from_display(display):
            if b not in bullets:
                bullets.append(b)
        return priority_label
    plain = _cdp_ai_plaintext_from_job(job)
    if plain:
        sources.append(source)
        summaries.append(plain)
    return priority_label


def _build_cdp_ai_card(cdp: CDPDocument) -> CourseEvidenceAICard:
    summaries: list[str] = []
    bullets: list[str] = []
    sources: list[str] = []
    detail_blocks: list[CourseEvidenceAIDetailBlock] = []
    priority_label = ""

    creator_job, creator_term = _latest_completed_cdp_ai_job(
        cdp, CDPAIReviewJob.Purpose.OWNER_REVIEW
    )
    if creator_job:
        priority_label = _merge_cdp_ai_job_into_card(
            job=creator_job,
            matched_by_term=creator_term,
            role_label="Creator review",
            summaries=summaries,
            bullets=bullets,
            sources=sources,
            priority_label=priority_label,
        )
        block = _cdp_ai_detail_block_from_job(
            creator_job,
            role_label="Creator review",
            matched_by_term=creator_term,
        )
        if block:
            detail_blocks.append(block)

    approver_job, approver_term = _latest_completed_cdp_ai_job(
        cdp, CDPAIReviewJob.Purpose.APPROVAL_REVIEW
    )
    if approver_job:
        priority_label = _merge_cdp_ai_job_into_card(
            job=approver_job,
            matched_by_term=approver_term,
            role_label="Approver review",
            summaries=summaries,
            bullets=bullets,
            sources=sources,
            priority_label=priority_label,
        )
        block = _cdp_ai_detail_block_from_job(
            approver_job,
            role_label="Approver review",
            matched_by_term=approver_term,
        )
        if block:
            detail_blocks.append(block)

    if not summaries and not bullets:
        legacy, legacy_term = _latest_legacy_cdp_approval_ai(cdp)
        if legacy and (legacy.quick_verdict or legacy.full_review):
            label = "Approval AI log"
            if legacy_term:
                label = f"{label} (same course & term)"
            sources.append(label)
            body = (legacy.full_review or legacy.quick_verdict or "").strip()
            summaries.append(_truncate(body))
            if body:
                detail_blocks.append(CourseEvidenceAIDetailBlock(heading=label, body=body))

    if summaries or bullets or detail_blocks:
        combined_summary = _truncate(" · ".join(s for s in summaries if s), CEH_AI_PREVIEW_LIMIT)
        pl = priority_label
        return CourseEvidenceAICard(
            title="CDP AI Review",
            status="Available",
            status_css="available",
            summary=combined_summary,
            priority_label=pl,
            bullets=tuple(bullets[:3]),
            source_label=" · ".join(sources),
            available=True,
            priority_css=_ceh_ai_priority_css(pl),
            detail_blocks=tuple(detail_blocks),
        )

    return CourseEvidenceAICard(
        title="CDP AI Review",
        status="Not available",
        status_css="unavailable",
        summary="No completed CDP AI review is available for this approved CDP yet.",
        priority_label="",
        bullets=(),
        source_label="",
        available=False,
    )


def _course_audit_key_findings(result: dict[str, Any]) -> tuple[str, ...]:
    out: list[str] = []
    for row in (result.get("pc_review") or [])[:3]:
        if not isinstance(row, dict):
            continue
        crit = (row.get("criterion") or "").replace("_", " ").strip()
        rating = (row.get("rating") or "").strip()
        if crit:
            out.append(_truncate(f"PC {crit}: {rating}".strip(": "), 120))
    for row in (result.get("cc_review") or [])[:3]:
        if not isinstance(row, dict):
            continue
        crit = (row.get("criterion") or "").replace("_", " ").strip()
        yn = (row.get("yes_no") or "").strip()
        if crit:
            out.append(_truncate(f"CC {crit}: {yn}".strip(": "), 120))
    for item in (result.get("action_items") or [])[:2]:
        if isinstance(item, str) and item.strip():
            out.append(_truncate(item.strip(), 120))
    return tuple(out[:4])


def _build_course_audit_ai_card(
    cdp: CDPDocument,
    audit: CourseAuditRequest | None,
) -> CourseEvidenceAICard:
    audit = audit if audit is not None else _match_course_audit(cdp)
    if not audit:
        return CourseEvidenceAICard(
            title="Course Audit AI Review",
            status="Not available",
            status_css="unavailable",
            summary=(
                "No completed Course Audit AI review is available yet. "
                "No Course Audit request is linked to this approved CDP."
            ),
            priority_label="",
            bullets=(),
            source_label="",
            available=False,
        )

    if not has_completed_ai_audit(audit):
        status_label = audit.get_status_display() or audit.status or "Unknown"
        return CourseEvidenceAICard(
            title="Course Audit AI Review",
            status="Not available",
            status_css="unavailable",
            summary=(
                "No completed Course Audit AI review is available yet. "
                f"Current Course Audit status: {status_label}."
            ),
            priority_label="",
            bullets=(),
            source_label="",
            available=False,
        )

    raw = effective_audit_result_json(audit)
    result = normalize_course_audit_result(raw or {})
    summary = _truncate(result.get("overall_summary") or "")
    bullets = list(_course_audit_key_findings(result)[:3])
    if not summary and bullets:
        summary = bullets[0]
    if not summary and not bullets:
        return CourseEvidenceAICard(
            title="Course Audit AI Review",
            status="Not available",
            status_css="unavailable",
            summary=(
                "No completed Course Audit AI review is available yet. "
                f"Current Course Audit status: {audit.get_status_display()}."
            ),
            priority_label="",
            bullets=(),
            source_label="",
            available=False,
        )

    severity = str(result.get("severity") or "").strip() or "medium"
    source = "Course Audit AI result"
    if audit.cdp_document_id == cdp.pk:
        source = "Linked Course Audit request"
    detail_blocks = _course_audit_detail_blocks(result)
    preview = _truncate(summary or "AI audit completed — expand for full review.", CEH_AI_PREVIEW_LIMIT)
    return CourseEvidenceAICard(
        title="Course Audit AI Review",
        status="Available",
        status_css="available",
        summary=preview,
        priority_label=severity.title(),
        bullets=tuple(bullets[:3]),
        source_label=source,
        available=True,
        priority_css=_ceh_ai_priority_css(severity),
        detail_blocks=detail_blocks,
    )


def _ai_summary_collapsed_preview(
    cdp_card: CourseEvidenceAICard,
    course_audit_card: CourseEvidenceAICard,
) -> str:
    parts: list[str] = []
    for card in (cdp_card, course_audit_card):
        if card.available:
            parts.append(f"{card.title}: {card.status}")
        else:
            parts.append(f"{card.title}: not available")
    return " · ".join(parts)


def build_course_evidence_ai_summary(
    cdp: CDPDocument,
    *,
    audit: CourseAuditRequest | None = None,
) -> CourseEvidenceAISummary:
    """Build always-present AI cards for CEH detail (Phase CEH-2B)."""
    resolved_audit = audit if audit is not None else _match_course_audit(cdp)
    cdp_card = _build_cdp_ai_card(cdp)
    course_audit_card = _build_course_audit_ai_card(cdp, resolved_audit)
    return CourseEvidenceAISummary(
        cdp_card=cdp_card,
        course_audit_card=course_audit_card,
        collapsed_preview=_ai_summary_collapsed_preview(cdp_card, course_audit_card),
    )


def _safe_zip_segment(*parts: str) -> str:
    raw = "_".join(p for p in parts if (p or "").strip())
    slug = re.sub(r"[^A-Za-z0-9]+", "_", raw).strip("_").upper()
    return slug or "PACK"


def evidence_pack_zip_filename(pack: CourseEvidencePack) -> str:
    code = _safe_zip_segment(pack.course_code)
    title = _safe_zip_segment(pack.course_title)[:48]
    sem = _safe_zip_segment(pack.semester)
    year = re.sub(r"[^A-Za-z0-9\-]+", "", (pack.academic_year or "").strip()) or "YEAR"
    return f"{code}_{title}_{sem}_{year}_Evidence_Pack.zip"


def build_course_evidence_zip(
    pack: CourseEvidencePack,
    *,
    user: AbstractBaseUser,
    scope: LeadershipCourseScope,
) -> tuple[bytes, CourseEvidenceDownloadManifest]:
    manifest = CourseEvidenceDownloadManifest(
        course_code=pack.course_code,
        course_title=pack.course_title,
        academic_year=pack.academic_year,
        semester=pack.semester,
        cdp_document_id=pack.cdp_id,
        generated_by=_display_name(user) or f"user:{user.pk}",
        generated_at=timezone.now().isoformat(),
        scope_type=str(scope.scope_type),
        scope_label=scope.display_label,
        assurance_completion_score=pack.assurance_score,
    )
    buf = io.BytesIO()
    cdp = pack.cdp
    audit = _match_course_audit(cdp)
    final = _match_final_results(cdp)

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        _zip_add_cdp(zf, cdp, manifest)
        _zip_add_exams(zf, cdp, manifest)
        _zip_add_audit(zf, audit, manifest)
        _zip_add_final(zf, final, manifest)
        zf.writestr("MANIFEST.txt", _render_manifest_text(manifest, pack))

    return buf.getvalue(), manifest


def _render_manifest_text(
    manifest: CourseEvidenceDownloadManifest,
    pack: CourseEvidencePack | None = None,
) -> str:
    lines = [
        "UTAS Companion — Course Evidence Pack",
        "=" * 42,
        f"Course: {manifest.course_code} — {manifest.course_title}",
        f"Term: {manifest.semester} · {manifest.academic_year}",
        f"CDP document id: {manifest.cdp_document_id}",
        f"Assurance Completion Score: {manifest.assurance_completion_score}%",
        f"Generated by: {manifest.generated_by}",
        f"Generated at: {manifest.generated_at}",
        f"Observatory scope: {manifest.scope_type} — {manifest.scope_label}",
        "",
        f"Included files ({len(manifest.included)}):",
    ]
    if manifest.included:
        lines.extend(f"  + {p}" for p in manifest.included)
    else:
        lines.append("  (none)")
    lines.append("")
    lines.append(f"Missing or unavailable ({len(manifest.missing)}):")
    if manifest.missing:
        lines.extend(f"  - {p}" for p in manifest.missing)
    else:
        lines.append("  (none)")
    if pack is not None:
        lines.append("")
        lines.append("Workflow summary (status only — no marks or AI payloads):")
        for comp in pack.components:
            lines.append(f"  · {comp.label}: {comp.state} — {comp.status_note or 'n/a'}")
    return "\n".join(lines) + "\n"


def _zip_write_docx(zf: zipfile.ZipFile, folder: str, filename: str, data: bytes | None, manifest: CourseEvidenceDownloadManifest) -> None:
    path = f"{folder}/{filename}"
    if data:
        zf.writestr(path, data)
        manifest.included.append(path)
    else:
        manifest.missing.append(f"{path} — not generated")


def _zip_add_cdp(zf: zipfile.ZipFile, cdp: CDPDocument, manifest: CourseEvidenceDownloadManifest) -> None:
    try:
        data = build_cdp_docx(cdp)
    except Exception as exc:
        manifest.missing.append(f"01_CDP/approved_cdp.docx — {exc.__class__.__name__}")
        return
    _zip_write_docx(zf, "01_CDP", "approved_cdp.docx", data, manifest)


def _exam_zip_prefix(req: ExamModerationRequest) -> str:
    exam_type = (req.template_used_for or "").strip().upper()
    if exam_type in ("MID", "FINAL"):
        return exam_type
    return f"REQ{req.pk}"


def _zip_add_exams(
    zf: zipfile.ZipFile,
    cdp: CDPDocument,
    manifest: CourseEvidenceDownloadManifest,
) -> None:
    approved = _match_approved_exam_moderations(cdp)
    if not approved:
        pending = (
            ExamModerationRequest.objects.filter(_exam_term_filter(cdp))
            .exclude(status="CANCELLED")
            .exists()
        )
        if pending:
            manifest.missing.append(
                "02_Exam_Moderation/ — matching request(s) exist but none are MODERATION_APPROVED"
            )
        else:
            manifest.missing.append("02_Exam_Moderation/ — no matching exam moderation request")
        return
    for req in approved:
        prefix = _exam_zip_prefix(req)
        for suffix, generator in (
            ("Table_of_Specifications.docx", generate_tos_docx_bytes),
            ("Moderation_Form.docx", generate_moderation_form_docx_bytes),
        ):
            fname = f"{prefix}_{suffix}"
            try:
                data = generator(req)
            except Exception as exc:
                manifest.missing.append(f"02_Exam_Moderation/{fname} — {exc.__class__.__name__}: {exc}")
                data = None
            _zip_write_docx(zf, "02_Exam_Moderation", fname, data, manifest)


def _zip_add_audit(
    zf: zipfile.ZipFile,
    req: CourseAuditRequest | None,
    manifest: CourseEvidenceDownloadManifest,
) -> None:
    if not req:
        manifest.missing.append("03_Course_Audit/ — no matching course audit request")
        return
    if req.is_deleted:
        manifest.missing.append("03_Course_Audit/ — course audit was deleted")
        return
    if req.status != COURSE_AUDIT_COMPLETE_STATUS:
        manifest.missing.append(
            f"03_Course_Audit/ — course audit status is {req.status}, not {COURSE_AUDIT_COMPLETE_STATUS}"
        )
        return
    try:
        data = generate_course_audit_form_docx_bytes(req)
    except Exception as exc:
        manifest.missing.append(f"03_Course_Audit/course_audit_form.docx — {exc.__class__.__name__}")
        return
    _zip_write_docx(zf, "03_Course_Audit", "course_audit_form.docx", data, manifest)


def resolve_student_marks_report_template_path() -> Path | None:
    """
    Locate the Student Marks Report DOCX template under MEDIA_ROOT/final_results.

    Tries common deployment filenames (including legacy merged_report.docx.docx).
    """
    base = Path(settings.MEDIA_ROOT) / "final_results"
    for name in (
        "merged_report.docx",
        "merged_report.docx.docx",
        "student_marks_report.docx",
    ):
        candidate = base / name
        if candidate.is_file():
            return candidate
    return None


def generate_student_marks_report_docx_bytes(offering: FinalResultsOffering) -> bytes:
    """Same pipeline as Final Results DOCX export; raises FileNotFoundError if template missing."""
    template_path = resolve_student_marks_report_template_path()
    if template_path is None:
        raise FileNotFoundError(
            "Student Marks Report DOCX template not found under MEDIA_ROOT/final_results/ "
            "(expected merged_report.docx or merged_report.docx.docx)"
        )
    ctx = build_student_marks_report_context(offering)["docx"]
    return render_student_marks_report_docx(
        template_path=template_path,
        context=ctx,
        offering=offering,
    )


def _zip_add_final(
    zf: zipfile.ZipFile,
    offering: FinalResultsOffering | None,
    manifest: CourseEvidenceDownloadManifest,
) -> None:
    if not offering:
        manifest.missing.append("04_Final_Grade_Analysis/ — no matching final grade analysis offering")
        return
    if offering.approval_status != FINAL_RESULTS_APPROVED:
        manifest.missing.append(
            f"04_Final_Grade_Analysis/ — approval status is {offering.approval_status}, not {FINAL_RESULTS_APPROVED}"
        )
        return
    try:
        data = generate_student_marks_report_docx_bytes(offering)
    except FileNotFoundError as exc:
        manifest.missing.append(f"04_Final_Grade_Analysis/student_marks_report.docx — {exc}")
        return
    except Exception as exc:
        manifest.missing.append(
            f"04_Final_Grade_Analysis/student_marks_report.docx — {exc.__class__.__name__}: {exc}"
        )
        return
    _zip_write_docx(zf, "04_Final_Grade_Analysis", "student_marks_report.docx", data, manifest)


def audit_payload_for_download(
    pack: CourseEvidencePack,
    manifest: CourseEvidenceDownloadManifest,
    *,
    scope: LeadershipCourseScope,
    user_id: int,
) -> dict[str, Any]:
    return {
        "cdp_document_id": pack.cdp_id,
        "course_code": pack.course_code,
        "course_title": pack.course_title,
        "academic_year": pack.academic_year,
        "semester": pack.semester,
        "scope_type": str(scope.scope_type),
        "scope_label": scope.display_label,
        "included_documents": list(manifest.included),
        "missing_documents": list(manifest.missing),
        "included_count": len(manifest.included),
        "missing_count": len(manifest.missing),
        "assurance_completion_score": manifest.assurance_completion_score,
        "triggered_by_user_id": user_id,
    }
