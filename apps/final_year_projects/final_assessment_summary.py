"""
Final FYP assessment summary / rollup preview (C6G/C6H).

Computed read-only summary — no stored rollup model.
"""

from __future__ import annotations

from decimal import Decimal

from . import final_presentation_services as fp_services
from . import interim_presentation_services as ip_services
from . import logbook_assessment_services as la_services
from . import logbook_services
from . import report_review_services as rr_services
from . import supervisor_assessment_services as sa_services
from .models import (
    FYPFinalPresentationAssignmentStatus,
    FYPInterimPresentationAssignmentStatus,
    FYPProjectFinalPresentationAssessmentStatus,
    FYPProjectInterimPresentationAssessmentStatus,
    FYPProjectLogbookAssessmentStatus,
    FYPProjectReportReviewStatus,
    FYPProjectSupervisorAssessmentStatus,
    FYPProjectWorkspace,
    INTERIM_PRESENTATION_TOTAL_MAX,
    LOGBOOK_ASSESSMENT_TOTAL_MAX,
    REPORT_REVIEW_TOTAL_MAX,
)

LOGBOOK_WEIGHT = Decimal(str(LOGBOOK_ASSESSMENT_TOTAL_MAX))
SUPERVISOR_WEIGHT = Decimal("40")
INTERIM_WEIGHT = Decimal("10")
FINAL_PRESENTATION_WEIGHT = Decimal("30")
REPORT_REVIEW_WEIGHT = Decimal("15")
FULL_ASSESSMENT_MAX = Decimal("100")

LOGBOOK_MARK_SCORING_AVAILABLE = True


def format_assessment_component_status(component: dict) -> str:
    return component.get("status_label") or "Not started"


def _decimal(value) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value))


def _format_mark_display(mark: Decimal) -> str:
    text = format(mark, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _logbook_finalized_score(workspace: FYPProjectWorkspace) -> Decimal | None:
    assessment = getattr(workspace, "logbook_assessment", None)
    if assessment is None or assessment.status != FYPProjectLogbookAssessmentStatus.FINALIZED:
        return None
    return _decimal(assessment.score)


def _logbook_component(workspace: FYPProjectWorkspace) -> dict:
    summary = la_services.get_workspace_logbook_assessment_summary(workspace)
    evidence = summary["evidence"]
    assessment = summary.get("assessment")
    if assessment and assessment.status == FYPProjectLogbookAssessmentStatus.FINALIZED:
        status_label = "Finalized"
        is_finalized = True
        is_scored = True
    elif assessment is None:
        status_label = "Not started"
        is_finalized = False
        is_scored = False
    else:
        status_label = "Draft"
        is_finalized = False
        is_scored = False
    if not is_scored and evidence["total_entries"]:
        status_label = f"Evidence recorded / {status_label.lower()}"
    return {
        "key": "logbook",
        "label": "Project Logbook",
        "weight_label": "5%",
        "max_mark": LOGBOOK_WEIGHT,
        "status_label": status_label,
        "mark_status": "FINALIZED" if is_finalized else "NOT_SCORED",
        "is_finalized": is_finalized,
        "is_scored": is_scored,
        "mark_available": is_scored,
        "finalized_at": summary.get("finalized_at"),
        "entries_count": evidence["total_entries"],
        "latest_entry_date": evidence["latest_entry_date"],
        "note": "",
    }


def _supervisor_component(workspace: FYPProjectWorkspace) -> dict:
    summary = sa_services.get_workspace_supervisor_assessment_summary(workspace)
    assessment = summary.get("assessment")
    if assessment is None:
        status_label = "Not started"
        is_finalized = False
    elif assessment.status == FYPProjectSupervisorAssessmentStatus.FINALIZED:
        status_label = "Finalized"
        is_finalized = True
    elif summary.get("assessed_students", 0) > 0:
        status_label = "In progress"
        is_finalized = False
    else:
        status_label = "Draft"
        is_finalized = False
    return {
        "key": "supervisor",
        "label": "Supervisor Assessment",
        "weight_label": "40%",
        "max_mark": SUPERVISOR_WEIGHT,
        "status_label": status_label,
        "mark_status": "FINALIZED" if is_finalized else "MISSING",
        "is_finalized": is_finalized,
        "is_scored": is_finalized,
        "mark_available": is_finalized,
        "finalized_at": summary.get("finalized_at"),
        "note": "",
    }


def _panel_component(*, key: str, label: str, weight_label: str, max_mark: Decimal, summary: dict) -> dict:
    assessment = summary.get("assessment")
    assignment = summary.get("assignment")
    if assessment and assessment.status in (
        FYPProjectInterimPresentationAssessmentStatus.FINALIZED,
        FYPProjectFinalPresentationAssessmentStatus.FINALIZED,
    ):
        status_label = "Finalized"
        is_finalized = True
        finalized_at = summary.get("finalized_at")
    elif assignment is None:
        status_label = "Not scheduled"
        is_finalized = False
        finalized_at = None
    elif assignment.status in (
        FYPInterimPresentationAssignmentStatus.TASKS_ISSUED,
        FYPFinalPresentationAssignmentStatus.TASKS_ISSUED,
    ):
        status_label = "Tasks issued"
        is_finalized = False
        finalized_at = None
    elif assignment.status in (
        FYPInterimPresentationAssignmentStatus.MARKING_IN_PROGRESS,
        FYPInterimPresentationAssignmentStatus.READY_TO_FINALIZE,
        FYPFinalPresentationAssignmentStatus.MARKING_IN_PROGRESS,
        FYPFinalPresentationAssignmentStatus.READY_TO_FINALIZE,
    ):
        status_label = "In progress"
        is_finalized = False
        finalized_at = None
    else:
        status_label = summary.get("status_label") or "In progress"
        is_finalized = False
        finalized_at = summary.get("finalized_at")
    return {
        "key": key,
        "label": label,
        "weight_label": weight_label,
        "max_mark": max_mark,
        "status_label": status_label,
        "mark_status": "FINALIZED" if is_finalized else "MISSING",
        "is_finalized": is_finalized,
        "is_scored": is_finalized,
        "mark_available": is_finalized,
        "finalized_at": finalized_at,
        "note": "",
    }


def _report_review_component(workspace: FYPProjectWorkspace) -> dict:
    summary = rr_services.get_workspace_report_review_summary(workspace)
    report_review = summary.get("report_review")
    if report_review is None:
        status_label = "Not started"
        is_finalized = False
    elif report_review.status == FYPProjectReportReviewStatus.FINALIZED:
        status_label = "Finalized"
        is_finalized = True
    elif report_review.status == FYPProjectReportReviewStatus.REVIEWER_1_SUBMITTED:
        status_label = "Reviewer 1 submitted"
        is_finalized = False
    elif report_review.status in (
        FYPProjectReportReviewStatus.AI_REVIEW_COMPLETED,
        FYPProjectReportReviewStatus.REVIEWER_1_IN_PROGRESS,
    ):
        status_label = "AI completed"
        is_finalized = False
    elif report_review.status in (FYPProjectReportReviewStatus.REVIEWER_2_IN_PROGRESS,):
        status_label = "In progress"
        is_finalized = False
    elif report_review.ai_requested_at:
        status_label = summary.get("ai_status_label") or "In progress"
        is_finalized = False
    else:
        status_label = summary.get("status_label") or "Not started"
        is_finalized = False
    return {
        "key": "report_review",
        "label": "Report Review",
        "weight_label": "15%",
        "max_mark": REPORT_REVIEW_WEIGHT,
        "status_label": status_label,
        "mark_status": "FINALIZED" if is_finalized else "MISSING",
        "is_finalized": is_finalized,
        "is_scored": is_finalized,
        "mark_available": is_finalized,
        "finalized_at": summary.get("finalized_at"),
        "note": "",
    }


def get_component_statuses(workspace: FYPProjectWorkspace) -> list[dict]:
    ip_summary = ip_services.get_workspace_interim_presentation_summary(workspace)
    fp_summary = fp_services.get_workspace_final_presentation_summary(workspace)
    return [
        _logbook_component(workspace),
        _supervisor_component(workspace),
        _panel_component(
            key="interim",
            label="Interim Presentation",
            weight_label="10%",
            max_mark=INTERIM_WEIGHT,
            summary=ip_summary,
        ),
        _panel_component(
            key="final_presentation",
            label="Final Presentation / Poster",
            weight_label="30%",
            max_mark=FINAL_PRESENTATION_WEIGHT,
            summary=fp_summary,
        ),
        _report_review_component(workspace),
    ]


def _student_mark_maps(workspace: FYPProjectWorkspace) -> dict[str, dict[int, Decimal | None]]:
    maps: dict[str, dict[int, Decimal | None]] = {
        "supervisor": {},
        "interim": {},
        "final_presentation": {},
        "report_review": {},
    }
    sa = getattr(workspace, "supervisor_assessment", None)
    if sa and sa.status == FYPProjectSupervisorAssessmentStatus.FINALIZED:
        for row in sa.student_marks.all():
            maps["supervisor"][row.proposal_student_id] = _decimal(row.total_mark)
    ip = getattr(workspace, "interim_presentation_assessment", None)
    if ip and ip.status == FYPProjectInterimPresentationAssessmentStatus.FINALIZED:
        for row in ip.student_marks.all():
            maps["interim"][row.proposal_student_id] = _decimal(row.total_mark)
    fp = getattr(workspace, "final_presentation_assessment", None)
    if fp and fp.status == FYPProjectFinalPresentationAssessmentStatus.FINALIZED:
        for row in fp.student_marks.all():
            maps["final_presentation"][row.proposal_student_id] = _decimal(row.total_mark)
    rr = getattr(workspace, "report_review", None)
    if rr and rr.status == FYPProjectReportReviewStatus.FINALIZED:
        for row in rr.student_marks.all():
            maps["report_review"][row.proposal_student_id] = _decimal(row.total_mark)
    return maps


def _component_cell(*, mark: Decimal | None, max_mark: Decimal, pending: bool) -> dict:
    if mark is None or pending:
        return {
            "display": "Pending",
            "mark": None,
            "max_mark": max_mark,
            "status_label": "Pending",
            "is_scored": False,
        }
    return {
        "display": _format_mark_display(mark),
        "mark": mark,
        "max_mark": max_mark,
        "status_label": "Finalized",
        "is_scored": True,
    }


def calculate_student_available_total(row: dict) -> tuple[Decimal, Decimal, bool]:
    total = Decimal("0")
    available_max = Decimal("0")
    for key in ("logbook", "supervisor", "interim", "final_presentation", "report_review"):
        cell = row["components"][key]
        if cell.get("is_scored") and cell.get("mark") is not None:
            total += cell["mark"]
            available_max += cell["max_mark"]
    is_full = available_max == FULL_ASSESSMENT_MAX
    return total, available_max, is_full


def get_student_final_assessment_rows(workspace: FYPProjectWorkspace) -> list[dict]:
    logbook_summary = logbook_services.get_workspace_logbook_summary(workspace)
    logbook_score = _logbook_finalized_score(workspace)
    mark_maps = _student_mark_maps(workspace)
    rows: list[dict] = []
    for student in workspace.proposal.students.order_by("student_name", "pk"):
        if logbook_score is not None:
            logbook_cell = {
                "display": _format_mark_display(logbook_score),
                "mark": logbook_score,
                "max_mark": LOGBOOK_WEIGHT,
                "status_label": "Finalized",
                "is_scored": True,
                "evidence_note": (
                    f"{logbook_summary['total_entries']} entries recorded"
                    if logbook_summary["total_entries"]
                    else ""
                ),
            }
        else:
            logbook_cell = {
                "display": "Pending",
                "mark": None,
                "max_mark": LOGBOOK_WEIGHT,
                "status_label": "Pending",
                "is_scored": False,
                "evidence_note": (
                    f"{logbook_summary['total_entries']} entries recorded"
                    if logbook_summary["total_entries"]
                    else ""
                ),
            }
        components = {
            "logbook": logbook_cell,
            "supervisor": _component_cell(
                mark=mark_maps["supervisor"].get(student.pk),
                max_mark=SUPERVISOR_WEIGHT,
                pending=student.pk not in mark_maps["supervisor"],
            ),
            "interim": _component_cell(
                mark=mark_maps["interim"].get(student.pk),
                max_mark=INTERIM_WEIGHT,
                pending=student.pk not in mark_maps["interim"],
            ),
            "final_presentation": _component_cell(
                mark=mark_maps["final_presentation"].get(student.pk),
                max_mark=FINAL_PRESENTATION_WEIGHT,
                pending=student.pk not in mark_maps["final_presentation"],
            ),
            "report_review": _component_cell(
                mark=mark_maps["report_review"].get(student.pk),
                max_mark=REPORT_REVIEW_WEIGHT,
                pending=student.pk not in mark_maps["report_review"],
            ),
        }
        row = {
            "student_id": student.student_id,
            "student_name": student.student_name,
            "proposal_student_id": student.pk,
            "components": components,
        }
        available_total, available_max, is_full = calculate_student_available_total(row)
        row["available_total"] = available_total
        row["available_max"] = available_max
        row["is_full_assessment"] = is_full
        row["available_total_label"] = (
            f"{_format_mark_display(available_total)} / {_format_mark_display(available_max)}"
        )
        row["final_assessment_total_label"] = (
            f"{_format_mark_display(available_total)} / {_format_mark_display(FULL_ASSESSMENT_MAX)}"
            if is_full
            else ""
        )
        row["completion_status"] = "Complete" if is_full else "Incomplete"
        rows.append(row)
    return rows


def calculate_workspace_completion_status(workspace: FYPProjectWorkspace) -> dict:
    components = get_component_statuses(workspace)
    finalized_components = [c for c in components if c["is_finalized"]]
    missing = [c["label"] for c in components if not c["is_finalized"]]
    is_complete = len(finalized_components) == 5
    status_label = "Complete" if is_complete else "Incomplete"
    notes = []
    if not is_complete:
        logbook = next(c for c in components if c["key"] == "logbook")
        if not logbook["is_finalized"]:
            notes.append("Project Logbook mark is not finalized.")
        if missing:
            notes.append(f"Missing finalized components: {', '.join(missing)}.")
    return {
        "status_label": status_label,
        "status_code": "COMPLETE" if is_complete else "INCOMPLETE",
        "is_complete": is_complete,
        "finalized_component_count": len(finalized_components),
        "total_scorable_components": 5,
        "missing_components": missing,
        "logbook_scoring_deferred": False,
        "notes": notes,
    }


def get_project_final_assessment_summary(workspace: FYPProjectWorkspace) -> dict:
    components = get_component_statuses(workspace)
    student_rows = get_student_final_assessment_rows(workspace)
    completion = calculate_workspace_completion_status(workspace)
    return {
        "components": components,
        "student_rows": student_rows,
        "completion": completion,
        "workspace_status_label": completion["status_label"],
        "finalized_component_count": completion["finalized_component_count"],
        "missing_components": completion["missing_components"],
        "logbook_scoring_deferred": False,
        "incomplete_note": completion["notes"][0] if completion["notes"] else "",
        "available_total_note": "",
        "full_assessment_max": FULL_ASSESSMENT_MAX,
        "interim_max": Decimal(str(INTERIM_PRESENTATION_TOTAL_MAX)),
        "report_review_max": Decimal(str(REPORT_REVIEW_TOTAL_MAX)),
    }
