"""COURSE-WORKSPACE-H2C-A — evidence readiness adapters for Course File Audit rows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from apps.accounts.committee_branch_scope import branches_equivalent
from apps.cdp_builder.course_workspace_create import (
    academic_year_from_offering_term,
    semester_term_from_offering,
)
from apps.course_workspace.course_file_audit_constants import (
    ADAPTER_APPROVED_CDP,
    ADAPTER_APPROVED_CGA,
    ADAPTER_APPROVED_EXAM_MODERATION,
    ADAPTER_ATTENDANCE_SELF_ASSESSMENT,
    ADAPTER_COMING_NEXT,
    ADAPTER_COMPLETED_COURSE_AUDIT,
    ADAPTER_COURSE_AUDIT_MATERIAL_UPDATED,
    ADAPTER_COURSE_DELIVERY_FOLLOWUP,
    ADAPTER_ELEARNING_VERIFICATION,
    ADAPTER_MANUAL_PENDING,
    ADAPTER_OVERALL_COURSE_FILE,
    ADAPTER_STAFF_TIMETABLE,
    COURSE_AUDIT_MATERIAL_UPDATED_CRITERION,
    COURSE_FILE_AUDIT_ROW_DEFS,
    ROW_DEF_BY_KEY,
    SYSTEM_AVAILABLE,
    SYSTEM_COMING_NEXT,
    SYSTEM_NOT_APPLICABLE,
    SYSTEM_NOT_OK,
    SYSTEM_PENDING,
)
from apps.course_workspace.models import CourseOffering, StaffSemesterTimetable
from apps.course_workspace.qa_compliance_display import find_approved_cdp_for_offering
from apps.course_workspace.timetable_constants import STATUS_APPROVED


@dataclass(frozen=True)
class CourseFileReadinessRow:
    item_key: str
    official_number: str
    label: str
    system_status: str
    display_status: str
    source_label: str
    source_module: str
    source_object: Any | None
    remarks: str
    suggested_reviewer_result: str | None = None


def _display_for_system(system_status: str, *, yes_no: bool = False) -> str:
    if system_status == SYSTEM_AVAILABLE:
        return "Yes" if yes_no else "Available"
    if system_status == SYSTEM_NOT_OK:
        return "No" if yes_no else "Not OK"
    if system_status == SYSTEM_COMING_NEXT:
        return "Coming next"
    if system_status == SYSTEM_NOT_APPLICABLE:
        return "Not applicable"
    if system_status == SYSTEM_PENDING:
        return "Pending"
    return "Pending"


def _manual_or_coming_row(row_def) -> CourseFileReadinessRow:
    if row_def.readiness_adapter == ADAPTER_COMING_NEXT:
        status = SYSTEM_COMING_NEXT
        source_module = ADAPTER_COMING_NEXT
    else:
        status = SYSTEM_COMING_NEXT
        source_module = ADAPTER_MANUAL_PENDING
    return CourseFileReadinessRow(
        item_key=row_def.item_key,
        official_number=row_def.official_number,
        label=row_def.label,
        system_status=status,
        display_status=_display_for_system(status),
        source_label=row_def.source_hint,
        source_module=source_module,
        source_object=None,
        remarks=row_def.source_hint,
    )


def find_approved_staff_timetable_for_offering(
    offering: CourseOffering,
    *,
    audited_staff_profile=None,
) -> StaffSemesterTimetable | None:
    """
    Approved Staff Semester Timetable for the audited staff + offering term/branch.

    Prefers ``audited_staff_profile`` when provided; otherwise active offering coordinator.
    """
    profile = audited_staff_profile
    if profile is None:
        coord = (
            offering.staff_assignments.filter(role="COORDINATOR", is_active=True)
            .select_related("staff_profile")
            .first()
        )
        profile = coord.staff_profile if coord else None
    if profile is None or not offering.term_id:
        return None
    qs = StaffSemesterTimetable.objects.filter(
        staff_profile=profile,
        term_id=offering.term_id,
        status=STATUS_APPROVED,
    ).order_by("-updated_at")
    branch = (offering.branch or "").strip()
    for tt in qs:
        if branch and not branches_equivalent(tt.branch or "", branch):
            continue
        unit = (offering.unit or "").strip()
        if unit and (tt.unit or "").strip() and unit.lower() != (tt.unit or "").strip().lower():
            # Soft unit match: prefer same unit when both set; still accept if unit blank on TT.
            continue
        return tt
    # Fallback: branch-matched only (unit blank on timetable is common).
    for tt in qs:
        if branch and not branches_equivalent(tt.branch or "", branch):
            continue
        return tt
    return None


def find_approved_cga_for_offering(offering: CourseOffering):
    """Approved Course Grade Analysis (FinalResultsOffering) for course/term/branch."""
    from apps.final_results.models import FinalResultsOffering

    if not offering or not offering.course_id:
        return None
    year = academic_year_from_offering_term(offering)
    sem = semester_term_from_offering(offering)
    qs = FinalResultsOffering.objects.filter(
        course_id=offering.course_id,
        approval_status=FinalResultsOffering.APPROVAL_APPROVED,
    ).order_by("-updated_at")
    branch = (offering.branch or "").strip()
    for fr in qs:
        if branch and not branches_equivalent(fr.branch or "", branch):
            continue
        if (fr.academic_year or "").strip() != year:
            continue
        fr_sem = (fr.semester or "").strip()
        if fr_sem and sem and fr_sem.lower() != sem.lower() and sem.lower() not in fr_sem.lower():
            continue
        return fr
    return None


def _cdp_assessment_rows_indicate_mid(cdp) -> bool:
    data = getattr(cdp, "data", None) or {}
    buckets = (
        data.get("assessments_theory")
        or data.get("assessment_plan_theory")
        or [],
        data.get("assessments_practical")
        or data.get("assessment_plan_practical")
        or [],
    )
    needles = ("mid", "mid-sem", "mid sem", "midterm", "mid-term", "midsem")
    for rows in buckets:
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                text = str(row).lower()
            else:
                text = " ".join(
                    str(row.get(k) or "")
                    for k in (
                        "type",
                        "assessment_type",
                        "name",
                        "title",
                        "method",
                        "assessment",
                        "component",
                    )
                ).lower()
            if any(n in text for n in needles):
                return True
    return False


def _exam_moderation_qs_for_offering(offering: CourseOffering):
    from apps.exam_moderation.models import ExamModerationRequest

    if not offering or not offering.course_id:
        return ExamModerationRequest.objects.none()
    code = (offering.course.code or "").strip()
    if not code:
        return ExamModerationRequest.objects.none()
    year = academic_year_from_offering_term(offering)
    sem = semester_term_from_offering(offering)
    qs = ExamModerationRequest.objects.filter(course_code__iexact=code).exclude(
        status="CANCELLED"
    )
    branch = (offering.branch or "").strip()
    matched = []
    for req in qs.order_by("-updated_at"):
        if branch and not branches_equivalent(req.branch or "", branch):
            continue
        if year and (req.academic_year or "").strip() != year:
            continue
        req_sem = (req.semester or "").strip()
        if sem and req_sem and req_sem.lower() != sem.lower() and sem.lower() not in req_sem.lower():
            continue
        matched.append(req)
    return matched


def required_exam_moderation_types(offering: CourseOffering) -> tuple[str, ...]:
    """
    Conservative Mid/Final requirement.

    - Always require FINAL.
    - Require MID only when an existing Mid moderation record exists for the
      course/term/branch, or an approved CDP assessment plan indicates Mid.
    Catalog/course-type has no reliable Mid flag today (documented in OPEN_BACKLOG).
    """
    required = ["FINAL"]
    records = _exam_moderation_qs_for_offering(offering)
    if any(r.template_used_for == "MID" for r in records):
        required.insert(0, "MID")
        return tuple(required)
    cdp = find_approved_cdp_for_offering(offering)
    if cdp is not None and _cdp_assessment_rows_indicate_mid(cdp):
        required.insert(0, "MID")
    return tuple(required)


def find_approved_exam_moderation_summary(offering: CourseOffering) -> dict:
    """
    Return readiness summary for required Mid/Final Exam Moderation approvals.
    """
    required = list(required_exam_moderation_types(offering))
    records = _exam_moderation_qs_for_offering(offering)
    approved_by_type: dict[str, Any] = {}
    for req in records:
        if req.status != "MODERATION_APPROVED":
            continue
        t = (req.template_used_for or "").strip().upper()
        if t in ("MID", "FINAL") and t not in approved_by_type:
            approved_by_type[t] = req

    missing = [t for t in required if t not in approved_by_type]
    if not missing:
        if required == ["FINAL"]:
            label = "Exam Moderation: Final approved."
        else:
            label = "Exam Moderation: Mid and Final approved."
        return {
            "system_status": SYSTEM_AVAILABLE,
            "source_label": label,
            "source_object": approved_by_type.get("FINAL") or next(iter(approved_by_type.values()), None),
            "remarks": label,
            "required": tuple(required),
            "missing": (),
        }

    if "FINAL" in missing and "MID" in missing:
        label = "Exam Moderation pending: Mid and Final missing."
    elif "FINAL" in missing:
        label = "Exam Moderation pending: Final missing."
    else:
        label = "Exam Moderation pending: Mid missing."
    return {
        "system_status": SYSTEM_PENDING,
        "source_label": label,
        "source_object": None,
        "remarks": label,
        "required": tuple(required),
        "missing": tuple(missing),
    }


def find_completed_course_audit_for_offering(offering: CourseOffering):
    """Completed Course Audit for course + branch, preferring matching CDP term."""
    from apps.course_audit.models import CourseAuditRequest

    if not offering or not offering.course_id:
        return None
    year = academic_year_from_offering_term(offering)
    sem = semester_term_from_offering(offering)
    qs = (
        CourseAuditRequest.objects.active()
        .filter(course_id=offering.course_id, status="COMPLETED")
        .select_related("cdp_document")
        .order_by("-updated_at")
    )
    branch = (offering.branch or "").strip()
    candidates = []
    for req in qs:
        req_branch = (req.branch or "").strip()
        if not req_branch and req.cdp_document_id:
            req_branch = (req.cdp_document.branch or "").strip()
        if branch and req_branch and not branches_equivalent(req_branch, branch):
            continue
        candidates.append(req)
    if not candidates:
        return None
    for req in candidates:
        doc = req.cdp_document
        if doc is None:
            continue
        if (doc.academic_year or "").strip() != year:
            continue
        doc_sem = (doc.semester or "").strip()
        if sem and doc_sem and doc_sem.lower() != sem.lower() and sem.lower() not in doc_sem.lower():
            continue
        return req
    for req in candidates:
        doc = req.cdp_document
        if doc is not None and (doc.academic_year or "").strip() == year:
            return req
    return candidates[0]


def material_updated_criterion_from_course_audit(req) -> dict:
    """
    Read PC criterion ``updated_vs_previous`` from effective Course Audit results.

    Maps meet/above → Available/Yes; below → Not OK/No; else Pending.
    """
    from apps.course_audit.services import effective_audit_result_json

    if req is None:
        return {
            "system_status": SYSTEM_PENDING,
            "display_status": "Pending",
            "source_label": "Course Audit (criterion pending — no completed audit).",
            "remarks": "No completed Course Audit.",
            "suggested_reviewer_result": None,
            "found": False,
        }
    result = effective_audit_result_json(req)
    row = None
    for r in result.get("pc_review") or []:
        if str((r or {}).get("criterion") or "").strip() == COURSE_AUDIT_MATERIAL_UPDATED_CRITERION:
            row = r
            break
    if row is None:
        # Also check override map keys directly.
        overrides = req.pc_review_override_json or {}
        if COURSE_AUDIT_MATERIAL_UPDATED_CRITERION in overrides:
            row = overrides[COURSE_AUDIT_MATERIAL_UPDATED_CRITERION]
    if row is None:
        return {
            "system_status": SYSTEM_PENDING,
            "display_status": "Pending",
            "source_label": (
                "Course Audit: criterion updated_vs_previous not found "
                "(maps to Course material is updated)."
            ),
            "remarks": "Criterion not found on completed Course Audit.",
            "suggested_reviewer_result": None,
            "found": False,
        }
    rating = str((row or {}).get("rating") or "").strip().lower()
    if rating in {"meet", "above"}:
        return {
            "system_status": SYSTEM_AVAILABLE,
            "display_status": "Yes",
            "source_label": "Course Audit: Course material is updated (Yes).",
            "remarks": "PC criterion updated_vs_previous = " + rating,
            "suggested_reviewer_result": "CHECKED",
            "found": True,
        }
    if rating == "below":
        return {
            "system_status": SYSTEM_NOT_OK,
            "display_status": "No",
            "source_label": "Course Audit: Course material is updated (No).",
            "remarks": "PC criterion updated_vs_previous = below",
            "suggested_reviewer_result": "NOT_OK",
            "found": True,
        }
    return {
        "system_status": SYSTEM_PENDING,
        "display_status": "Pending",
        "source_label": (
            f"Course Audit: updated_vs_previous is {rating or 'blank'} "
            "(not Yes/No)."
        ),
        "remarks": f"Criterion rating={rating or 'blank'}",
        "suggested_reviewer_result": None,
        "found": True,
    }


def _row_cf01(offering, audited_staff_profile) -> CourseFileReadinessRow:
    row_def = COURSE_FILE_AUDIT_ROW_DEFS[0]
    tt = find_approved_staff_timetable_for_offering(
        offering, audited_staff_profile=audited_staff_profile
    )
    if tt is not None:
        return CourseFileReadinessRow(
            item_key=row_def.item_key,
            official_number=row_def.official_number,
            label=row_def.label,
            system_status=SYSTEM_AVAILABLE,
            display_status="Available",
            source_label="Approved Staff Semester Timetable.",
            source_module=ADAPTER_STAFF_TIMETABLE,
            source_object=tt,
            remarks="",
        )
    return CourseFileReadinessRow(
        item_key=row_def.item_key,
        official_number=row_def.official_number,
        label=row_def.label,
        system_status=SYSTEM_PENDING,
        display_status="Pending",
        source_label="Approved Staff Semester Timetable.",
        source_module=ADAPTER_STAFF_TIMETABLE,
        source_object=None,
        remarks="No approved Staff Semester Timetable.",
    )


def _row_cf02(offering) -> CourseFileReadinessRow:
    row_def = COURSE_FILE_AUDIT_ROW_DEFS[1]
    cdp = find_approved_cdp_for_offering(offering)
    if cdp is not None:
        return CourseFileReadinessRow(
            item_key=row_def.item_key,
            official_number=row_def.official_number,
            label=row_def.label,
            system_status=SYSTEM_AVAILABLE,
            display_status="Available",
            source_label="CDP Builder.",
            source_module=ADAPTER_APPROVED_CDP,
            source_object=cdp,
            remarks="",
        )
    return CourseFileReadinessRow(
        item_key=row_def.item_key,
        official_number=row_def.official_number,
        label=row_def.label,
        system_status=SYSTEM_PENDING,
        display_status="Pending",
        source_label="CDP Builder.",
        source_module=ADAPTER_APPROVED_CDP,
        source_object=None,
        remarks="No approved CDP.",
    )


def _row_cf09(offering) -> CourseFileReadinessRow:
    row_def = COURSE_FILE_AUDIT_ROW_DEFS[8]
    fr = find_approved_cga_for_offering(offering)
    if fr is not None:
        return CourseFileReadinessRow(
            item_key=row_def.item_key,
            official_number=row_def.official_number,
            label=row_def.label,
            system_status=SYSTEM_AVAILABLE,
            display_status="Available",
            source_label="Course Grade Analysis.",
            source_module=ADAPTER_APPROVED_CGA,
            source_object=fr,
            remarks="",
        )
    return CourseFileReadinessRow(
        item_key=row_def.item_key,
        official_number=row_def.official_number,
        label=row_def.label,
        system_status=SYSTEM_PENDING,
        display_status="Pending",
        source_label="Course Grade Analysis.",
        source_module=ADAPTER_APPROVED_CGA,
        source_object=None,
        remarks="No approved Course Grade Analysis.",
    )


def _row_cf10(offering) -> CourseFileReadinessRow:
    row_def = COURSE_FILE_AUDIT_ROW_DEFS[9]
    summary = find_approved_exam_moderation_summary(offering)
    return CourseFileReadinessRow(
        item_key=row_def.item_key,
        official_number=row_def.official_number,
        label=row_def.label,
        system_status=summary["system_status"],
        display_status=_display_for_system(summary["system_status"]),
        source_label=summary["source_label"],
        source_module=ADAPTER_APPROVED_EXAM_MODERATION,
        source_object=summary.get("source_object"),
        remarks=summary.get("remarks") or "",
    )


def _row_cf11(offering) -> CourseFileReadinessRow:
    row_def = COURSE_FILE_AUDIT_ROW_DEFS[10]
    req = find_completed_course_audit_for_offering(offering)
    if req is not None:
        return CourseFileReadinessRow(
            item_key=row_def.item_key,
            official_number=row_def.official_number,
            label=row_def.label,
            system_status=SYSTEM_AVAILABLE,
            display_status="Available",
            source_label="Course Audit.",
            source_module=ADAPTER_COMPLETED_COURSE_AUDIT,
            source_object=req,
            remarks="",
        )
    return CourseFileReadinessRow(
        item_key=row_def.item_key,
        official_number=row_def.official_number,
        label=row_def.label,
        system_status=SYSTEM_PENDING,
        display_status="Pending",
        source_label="Course Audit.",
        source_module=ADAPTER_COMPLETED_COURSE_AUDIT,
        source_object=None,
        remarks="No completed Course Audit.",
    )


def _row_cf12(offering) -> CourseFileReadinessRow:
    row_def = COURSE_FILE_AUDIT_ROW_DEFS[11]
    req = find_completed_course_audit_for_offering(offering)
    info = material_updated_criterion_from_course_audit(req)
    return CourseFileReadinessRow(
        item_key=row_def.item_key,
        official_number=row_def.official_number,
        label=row_def.label,
        system_status=info["system_status"],
        display_status=info["display_status"],
        source_label=info["source_label"],
        source_module=ADAPTER_COURSE_AUDIT_MATERIAL_UPDATED,
        source_object=req,
        remarks=info.get("remarks") or "",
        suggested_reviewer_result=info.get("suggested_reviewer_result"),
    )


def _resolve_followup_staff(offering, audited_staff_profile):
    if audited_staff_profile is not None:
        return audited_staff_profile
    coord = (
        offering.staff_assignments.filter(role="COORDINATOR", is_active=True)
        .select_related("staff_profile")
        .first()
    )
    return coord.staff_profile if coord else None


def _row_cf03(offering, audited_staff_profile) -> CourseFileReadinessRow:
    """cf03 Course Delivery Follow-up readiness (see H2C-A-B)."""
    from apps.course_workspace.course_delivery_followup_services import (
        derive_sections_for_staff,
        followup_is_complete,
        get_followup_for_staff,
        get_schedule,
    )

    row_def = COURSE_FILE_AUDIT_ROW_DEFS[2]

    def _row(status, source_label, remarks, obj=None):
        return CourseFileReadinessRow(
            item_key=row_def.item_key,
            official_number=row_def.official_number,
            label=row_def.label,
            system_status=status,
            display_status=_display_for_system(status),
            source_label=source_label,
            source_module=ADAPTER_COURSE_DELIVERY_FOLLOWUP,
            source_object=obj,
            remarks=remarks,
        )

    cdp = find_approved_cdp_for_offering(offering)
    if cdp is None:
        return _row(SYSTEM_PENDING, "Requires approved CDP.", "Requires approved CDP.")

    profile = _resolve_followup_staff(offering, audited_staff_profile)
    followup = get_followup_for_staff(offering, profile) if profile else None
    if followup_is_complete(followup):
        return _row(
            SYSTEM_AVAILABLE,
            "Course Delivery Follow-up complete.",
            "",
            obj=followup,
        )

    sections, _label = derive_sections_for_staff(offering, profile) if profile else ([], "")
    if not sections:
        return _row(
            SYSTEM_PENDING,
            "Complete Staff Timetable first.",
            "Handled sections are not available yet.",
            obj=followup,
        )
    if get_schedule(offering) is None:
        return _row(
            SYSTEM_PENDING,
            "Week 1 start date not set.",
            "Week 1 start date not set.",
            obj=followup,
        )
    return _row(
        SYSTEM_PENDING,
        "Follow-up entries incomplete.",
        "Follow-up entries incomplete.",
        obj=followup,
    )


def _rows_elearning(offering, audited_staff_profile) -> dict[str, CourseFileReadinessRow]:
    """cf13/cf14/cf15 Student E-learning Verification readiness (see H2C-A-C)."""
    from apps.course_workspace.elearning_verification_services import (
        get_elearning_readiness_for_offering,
    )

    profile = _resolve_followup_staff(offering, audited_staff_profile)
    data = get_elearning_readiness_for_offering(offering, profile)
    out: dict[str, CourseFileReadinessRow] = {}
    for item_key, info in data.items():
        row_def = ROW_DEF_BY_KEY[item_key]
        status = info["system_status"]
        out[item_key] = CourseFileReadinessRow(
            item_key=row_def.item_key,
            official_number=row_def.official_number,
            label=row_def.label,
            system_status=status,
            display_status=_display_for_system(status),
            source_label=info["source_label"],
            source_module=ADAPTER_ELEARNING_VERIFICATION,
            source_object=info.get("source_object"),
            remarks=info.get("remarks") or "",
        )
    return out


def _rows_attendance(offering, audited_staff_profile) -> dict[str, CourseFileReadinessRow]:
    """cf04-cf08 readiness, with confirmed QA superseding staff assessment."""
    from apps.course_workspace.attendance_self_assessment_services import (
        get_attendance_readiness_for_offering,
    )
    from apps.course_workspace.models import (
        CourseReviewVerificationEntry,
        CourseReviewVerificationItem,
    )

    profile = _resolve_followup_staff(offering, audited_staff_profile)
    data = get_attendance_readiness_for_offering(offering, profile)
    confirmed_entry = (
        CourseReviewVerificationEntry.objects.filter(
            course_offering=offering,
            staff_profile=profile,
            status=CourseReviewVerificationEntry.Status.CONFIRMED,
        )
        .order_by("-confirmed_at", "-pk")
        .first()
    )
    confirmed_items = {}
    if confirmed_entry is not None:
        confirmed_items = {
            item.item_key: item
            for item in CourseReviewVerificationItem.objects.filter(
                verification_entry=confirmed_entry
            )
            if item.confirmed_value_snapshot
        }
    value_display = {"YES": "Yes", "NO": "No", "NA": "N/A", "BLANK": "Pending"}
    out: dict[str, CourseFileReadinessRow] = {}
    for item_key, info in data.items():
        row_def = ROW_DEF_BY_KEY[item_key]
        status = info["system_status"]
        source_label = info["source_label"]
        source_object = info.get("source_object")
        remarks = info.get("remarks") or ""
        confirmed_item = confirmed_items.get(item_key)
        if confirmed_item is not None:
            qa_value = confirmed_item.confirmed_value_snapshot
            status = {
                "YES": SYSTEM_AVAILABLE,
                "NO": SYSTEM_NOT_OK,
                "NA": SYSTEM_NOT_APPLICABLE,
            }.get(qa_value, status)
            staff_value = value_display.get(confirmed_item.staff_value_snapshot, "Pending")
            source_label = (
                f"QA verification: {value_display.get(qa_value, qa_value)}"
                f" · Staff self-assessment: {staff_value}"
            )
            source_object = confirmed_item
            remarks = confirmed_item.qa_remarks
        out[item_key] = CourseFileReadinessRow(
            item_key=row_def.item_key,
            official_number=row_def.official_number,
            label=row_def.label,
            system_status=status,
            display_status=_display_for_system(status),
            source_label=source_label,
            source_module=ADAPTER_ATTENDANCE_SELF_ASSESSMENT,
            source_object=source_object,
            remarks=remarks,
        )
    return out


def _row_cf16(offering) -> CourseFileReadinessRow:
    """cf16 overall Course File organization — conservative until full checklist lands."""
    row_def = COURSE_FILE_AUDIT_ROW_DEFS[15]
    return CourseFileReadinessRow(
        item_key=row_def.item_key,
        official_number=row_def.official_number,
        label=row_def.label,
        system_status=SYSTEM_COMING_NEXT,
        display_status=_display_for_system(SYSTEM_COMING_NEXT),
        source_label="Overall Course File evidence completion.",
        source_module=ADAPTER_OVERALL_COURSE_FILE,
        source_object=None,
        remarks=(
            "Becomes complete once all required Course File Audit evidence items "
            "are available, checked, or completed."
        ),
    )


def summarize_course_file_audit_readiness(
    course_offering: CourseOffering,
    audited_staff_profile=None,
) -> tuple[CourseFileReadinessRow, ...]:
    """Return fixed cf01–cf16 readiness rows in official order. Does not write AuditLog."""
    rows: list[CourseFileReadinessRow] = []
    elearning_rows = _rows_elearning(course_offering, audited_staff_profile)
    attendance_rows = _rows_attendance(course_offering, audited_staff_profile)
    for row_def in COURSE_FILE_AUDIT_ROW_DEFS:
        adapter = row_def.readiness_adapter
        if adapter == ADAPTER_STAFF_TIMETABLE:
            rows.append(_row_cf01(course_offering, audited_staff_profile))
        elif adapter == ADAPTER_APPROVED_CDP:
            rows.append(_row_cf02(course_offering))
        elif adapter == ADAPTER_COURSE_DELIVERY_FOLLOWUP:
            rows.append(_row_cf03(course_offering, audited_staff_profile))
        elif adapter == ADAPTER_ATTENDANCE_SELF_ASSESSMENT:
            rows.append(attendance_rows[row_def.item_key])
        elif adapter == ADAPTER_ELEARNING_VERIFICATION:
            rows.append(elearning_rows[row_def.item_key])
        elif adapter == ADAPTER_OVERALL_COURSE_FILE:
            rows.append(_row_cf16(course_offering))
        elif adapter == ADAPTER_APPROVED_CGA:
            rows.append(_row_cf09(course_offering))
        elif adapter == ADAPTER_APPROVED_EXAM_MODERATION:
            rows.append(_row_cf10(course_offering))
        elif adapter == ADAPTER_COMPLETED_COURSE_AUDIT:
            rows.append(_row_cf11(course_offering))
        elif adapter == ADAPTER_COURSE_AUDIT_MATERIAL_UPDATED:
            rows.append(_row_cf12(course_offering))
        else:
            rows.append(_manual_or_coming_row(row_def))
    return tuple(rows)


# H2C-A-E role-aware overlays (Lecturer course-level / Instructor N/A).
INSTRUCTOR_NA_ITEM_KEYS = frozenset({"cf09", "cf10", "cf11", "cf12"})
LECTURER_COURSE_LEVEL_ITEM_KEYS = frozenset({"cf10", "cf11", "cf12"})

SOURCE_COURSE_LEVEL = "Course-level evidence."
SOURCE_COURSE_LEVEL_PENDING = "Course-level evidence pending."
SOURCE_INSTRUCTOR_NA = "Not applicable for practical instructor."


def apply_role_aware_readiness_overlays(
    readiness_rows: tuple[CourseFileReadinessRow, ...] | list[CourseFileReadinessRow],
    viewer_role: str | None,
) -> tuple[CourseFileReadinessRow, ...]:
    """
    Adjust readiness for Courses QA by assignment role.

    - Instructor: cf09–cf12 → Not applicable (full score credit via existing N/A rule).
    - Lecturer: cf10–cf12 keep course-level status; source wording becomes course-level.
    - Coordinator: unchanged.
    """
    from apps.course_workspace.role_display import ROLE_INSTRUCTOR, ROLE_LECTURER

    role = (viewer_role or "").strip().upper()
    if not role or role == "COORDINATOR":
        return tuple(readiness_rows)

    out: list[CourseFileReadinessRow] = []
    for row in readiness_rows:
        if role == ROLE_INSTRUCTOR and row.item_key in INSTRUCTOR_NA_ITEM_KEYS:
            out.append(
                CourseFileReadinessRow(
                    item_key=row.item_key,
                    official_number=row.official_number,
                    label=row.label,
                    system_status=SYSTEM_NOT_APPLICABLE,
                    display_status=_display_for_system(SYSTEM_NOT_APPLICABLE),
                    source_label=SOURCE_INSTRUCTOR_NA,
                    source_module=row.source_module,
                    source_object=None,
                    remarks=SOURCE_INSTRUCTOR_NA,
                    suggested_reviewer_result=None,
                )
            )
            continue
        if role == ROLE_LECTURER and row.item_key in LECTURER_COURSE_LEVEL_ITEM_KEYS:
            if row.system_status == SYSTEM_AVAILABLE:
                source = SOURCE_COURSE_LEVEL
                remarks = ""
            elif row.system_status == SYSTEM_PENDING:
                source = SOURCE_COURSE_LEVEL_PENDING
                remarks = SOURCE_COURSE_LEVEL_PENDING
            else:
                source = SOURCE_COURSE_LEVEL
                remarks = row.remarks
            out.append(
                CourseFileReadinessRow(
                    item_key=row.item_key,
                    official_number=row.official_number,
                    label=row.label,
                    system_status=row.system_status,
                    display_status=row.display_status,
                    source_label=source,
                    source_module=row.source_module,
                    source_object=row.source_object,
                    remarks=remarks,
                    suggested_reviewer_result=row.suggested_reviewer_result,
                )
            )
            continue
        out.append(row)
    return tuple(out)
