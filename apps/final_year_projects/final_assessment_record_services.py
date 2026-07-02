"""
Final assessment completion / readiness lock services (C6I).
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from . import final_assessment_summary as fa_summary
from . import permissions as perm
from .assessment_plan_services import get_assessment_plan_for_template
from .audit import log_fyp
from .models import (
    FYPAssessmentTaskPlanStatus,
    FYPAssessmentTaskType,
    FYPProjectFinalAssessmentRecord,
    FYPProjectFinalAssessmentRecordStatus,
    FYPProjectFinalAssessmentStudentTotal,
    FYPProjectWorkspace,
    FYPProjectWorkspaceStatus,
    FINAL_ASSESSMENT_RECORD_TOTAL_MAX,
)

LOCK_CONFIRMATION_PHRASE = "LOCK FINAL ASSESSMENT"
LOCKED_RECORD_MESSAGE = (
    "This final assessment record is locked for future official output. "
    "GPA, grade conversion, and exports are not part of this phase."
)

REQUIRED_PLAN_TASK_TYPES: tuple[tuple[str, str], ...] = (
    (FYPAssessmentTaskType.LOGBOOK, "Project Logbook"),
    (FYPAssessmentTaskType.SUPERVISOR_ASSESSMENT, "Supervisor Assessment"),
    (FYPAssessmentTaskType.INTERIM_PRESENTATION, "Interim Presentation"),
    (FYPAssessmentTaskType.FINAL_PRESENTATION_POSTER, "Final Presentation / Poster"),
    (FYPAssessmentTaskType.REPORT_REVIEW, "Report Review"),
)

COMPONENT_NOT_FINALIZED_MESSAGES = {
    "logbook": "Project Logbook score is not finalized.",
    "supervisor": "Supervisor Assessment is not finalized.",
    "interim": "Interim Presentation is not finalized.",
    "final_presentation": "Final Presentation / Poster is not finalized.",
    "report_review": "Report Review is not finalized.",
}

STUDENT_MARK_LIMITS = {
    "logbook_mark": Decimal("5"),
    "supervisor_mark": Decimal("40"),
    "interim_mark": Decimal("10"),
    "final_presentation_mark": Decimal("30"),
    "report_review_mark": Decimal("15"),
    "total_mark": Decimal(str(FINAL_ASSESSMENT_RECORD_TOTAL_MAX)),
}


def _decimal(value) -> Decimal:
    return Decimal(str(value))


def _status_label(status_code: str | None) -> str:
    if status_code == FYPProjectFinalAssessmentRecordStatus.READY_TO_LOCK:
        return "Ready to Lock"
    if status_code == FYPProjectFinalAssessmentRecordStatus.LOCKED:
        return "Locked"
    if status_code == FYPProjectFinalAssessmentRecordStatus.DRAFT:
        return "Draft"
    return "Not prepared"


def _validate_student_mark(field_name: str, value: Decimal) -> Decimal:
    max_value = STUDENT_MARK_LIMITS[field_name]
    if value < 0 or value > max_value:
        raise ValueError(f"{field_name} must be between 0 and {max_value}.")
    return value


def evaluate_final_assessment_readiness(workspace: FYPProjectWorkspace) -> dict:
    summary = fa_summary.get_project_final_assessment_summary(workspace)
    missing_items: list[str] = []
    checklist: list[dict] = []

    plan = get_assessment_plan_for_template(workspace.template)
    plan_approved = plan is not None and plan.status == FYPAssessmentTaskPlanStatus.APPROVED
    checklist.append(
        {
            "key": "assessment_plan",
            "label": "Assessment task plan approved",
            "ok": plan_approved,
        }
    )
    if not plan_approved:
        missing_items.append("Assessment task plan is not approved.")

    missing_plan_components: list[str] = []
    if plan is not None:
        for task_type, label in REQUIRED_PLAN_TASK_TYPES:
            included = plan.items.filter(task_type=task_type).exists()
            checklist.append(
                {
                    "key": f"plan_{task_type.lower()}",
                    "label": f"Plan includes {label}",
                    "ok": included,
                }
            )
            if not included:
                missing_plan_components.append(label)
    else:
        for _task_type, label in REQUIRED_PLAN_TASK_TYPES:
            checklist.append(
                {
                    "key": f"plan_{label}",
                    "label": f"Plan includes {label}",
                    "ok": False,
                }
            )
            missing_plan_components.append(label)
    if missing_plan_components:
        missing_items.append(
            f"Assessment task plan does not include: {', '.join(missing_plan_components)}."
        )

    for component in summary["components"]:
        ok = component["is_finalized"]
        checklist.append(
            {
                "key": component["key"],
                "label": f"{component['label']} finalized",
                "ok": ok,
            }
        )
        if not ok:
            message = COMPONENT_NOT_FINALIZED_MESSAGES.get(component["key"])
            if message:
                missing_items.append(message)

    students = list(workspace.proposal.students.all())
    all_students_complete = bool(students) and all(
        row["is_full_assessment"] for row in summary["student_rows"]
    )
    checklist.append(
        {
            "key": "student_totals",
            "label": "All assigned students have complete component totals",
            "ok": all_students_complete,
        }
    )
    if students and not all_students_complete:
        missing_items.append(
            "One or more assigned students do not have complete totals for all components."
        )
    if not students:
        missing_items.append("Assign students to this project before locking the record.")

    is_ready = not missing_items
    return {
        "is_ready_to_lock": is_ready,
        "missing_items": missing_items,
        "checklist": checklist,
        "summary": summary,
        "status_code": (
            FYPProjectFinalAssessmentRecordStatus.READY_TO_LOCK
            if is_ready
            else FYPProjectFinalAssessmentRecordStatus.DRAFT
        ),
        "status_label": _status_label(
            FYPProjectFinalAssessmentRecordStatus.READY_TO_LOCK
            if is_ready
            else FYPProjectFinalAssessmentRecordStatus.DRAFT
        ),
        "readiness_message": "\n".join(missing_items),
    }


def build_final_assessment_snapshot_from_summary(workspace: FYPProjectWorkspace) -> dict:
    summary = fa_summary.get_project_final_assessment_summary(workspace)
    student_rows = []
    for row in summary["student_rows"]:
        student_rows.append(
            {
                "proposal_student_id": row["proposal_student_id"],
                "student_id": row["student_id"],
                "student_name": row["student_name"],
                "logbook_mark": str(row["components"]["logbook"]["mark"]),
                "supervisor_mark": str(row["components"]["supervisor"]["mark"]),
                "interim_mark": str(row["components"]["interim"]["mark"]),
                "final_presentation_mark": str(row["components"]["final_presentation"]["mark"]),
                "report_review_mark": str(row["components"]["report_review"]["mark"]),
                "total_mark": str(row["available_total"]),
                "total_max": str(fa_summary.FULL_ASSESSMENT_MAX),
                "total_label": row.get("final_assessment_total_label")
                or row["available_total_label"],
            }
        )
    return {
        "workspace_id": workspace.pk,
        "components": [
            {
                "key": component["key"],
                "label": component["label"],
                "status_label": component["status_label"],
                "is_finalized": component["is_finalized"],
                "max_mark": str(component["max_mark"]),
            }
            for component in summary["components"]
        ],
        "completion_status": summary["workspace_status_label"],
        "student_rows": student_rows,
    }


def _student_total_payload(row: dict) -> dict:
    logbook = _validate_student_mark("logbook_mark", _decimal(row["logbook_mark"]))
    supervisor = _validate_student_mark("supervisor_mark", _decimal(row["supervisor_mark"]))
    interim = _validate_student_mark("interim_mark", _decimal(row["interim_mark"]))
    final_presentation = _validate_student_mark(
        "final_presentation_mark", _decimal(row["final_presentation_mark"])
    )
    report_review = _validate_student_mark(
        "report_review_mark", _decimal(row["report_review_mark"])
    )
    total = _validate_student_mark("total_mark", _decimal(row["total_mark"]))
    expected_total = logbook + supervisor + interim + final_presentation + report_review
    if total != expected_total:
        raise ValueError("Student total must equal the sum of component marks.")
    return {
        "student_id_snapshot": row["student_id"],
        "student_name_snapshot": row["student_name"],
        "logbook_mark": logbook,
        "supervisor_mark": supervisor,
        "interim_mark": interim,
        "final_presentation_mark": final_presentation,
        "report_review_mark": report_review,
        "total_mark": total,
        "total_max": _decimal(row["total_max"]),
    }


def get_or_create_final_assessment_record(
    workspace: FYPProjectWorkspace,
    *,
    user=None,
) -> tuple[FYPProjectFinalAssessmentRecord, bool]:
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        raise ValueError("Final assessment record is only available for active workspaces.")
    existing = getattr(workspace, "final_assessment_record", None)
    if existing is not None:
        return existing, False
    if user is not None and not perm.user_may_prepare_final_assessment_record(user, workspace):
        raise ValueError("You cannot create a final assessment record for this workspace.")
    record = FYPProjectFinalAssessmentRecord.objects.create(
        workspace=workspace,
        status=FYPProjectFinalAssessmentRecordStatus.DRAFT,
        total_max=_decimal(FINAL_ASSESSMENT_RECORD_TOTAL_MAX),
        created_by=user,
    )
    if user is not None:
        log_fyp(
            user,
            "FYP_FINAL_ASSESSMENT_RECORD_CREATED",
            "FYPProjectFinalAssessmentRecord",
            record.pk,
            after={"workspace_id": workspace.pk},
        )
    return record, True


@transaction.atomic
def sync_final_assessment_record_preview(
    record: FYPProjectFinalAssessmentRecord,
    *,
    user=None,
) -> FYPProjectFinalAssessmentRecord:
    if record.status == FYPProjectFinalAssessmentRecordStatus.LOCKED:
        raise ValueError("Locked final assessment records cannot be refreshed.")
    if user is not None and not perm.user_may_prepare_final_assessment_record(user, record):
        raise ValueError("You cannot refresh this final assessment record.")
    workspace = record.workspace
    readiness = evaluate_final_assessment_readiness(workspace)
    snapshot = build_final_assessment_snapshot_from_summary(workspace)
    record.status = readiness["status_code"]
    record.readiness_message = readiness["readiness_message"]
    record.component_snapshot_json = snapshot
    record.save(
        update_fields=[
            "status",
            "readiness_message",
            "component_snapshot_json",
            "updated_at",
        ]
    )
    record.student_totals.all().delete()
    if readiness["is_ready_to_lock"]:
        for row in snapshot["student_rows"]:
            payload = _student_total_payload(row)
            FYPProjectFinalAssessmentStudentTotal.objects.create(
                record=record,
                proposal_student_id=row["proposal_student_id"],
                **payload,
            )
    if user is not None:
        log_fyp(
            user,
            "FYP_FINAL_ASSESSMENT_RECORD_PREVIEW_REFRESHED",
            "FYPProjectFinalAssessmentRecord",
            record.pk,
            after={"workspace_id": workspace.pk, "status": record.status},
        )
    return record


@transaction.atomic
def lock_final_assessment_record(
    record: FYPProjectFinalAssessmentRecord,
    *,
    user,
    notes: str = "",
) -> FYPProjectFinalAssessmentRecord:
    if not perm.user_may_lock_final_assessment_record(user, record):
        raise ValueError("You cannot lock this final assessment record.")
    if record.status == FYPProjectFinalAssessmentRecordStatus.LOCKED:
        raise ValueError("This final assessment record is already locked.")
    readiness = evaluate_final_assessment_readiness(record.workspace)
    if not readiness["is_ready_to_lock"]:
        raise ValueError("Final assessment record is not ready to lock.")
    sync_final_assessment_record_preview(record, user=user)
    record.refresh_from_db()
    if record.status != FYPProjectFinalAssessmentRecordStatus.READY_TO_LOCK:
        raise ValueError("Final assessment record is not ready to lock.")
    now = timezone.now()
    record.status = FYPProjectFinalAssessmentRecordStatus.LOCKED
    record.notes = (notes or "").strip()
    record.locked_by = user
    record.locked_at = now
    record.save(update_fields=["status", "notes", "locked_by", "locked_at", "updated_at"])
    log_fyp(
        user,
        "FYP_FINAL_ASSESSMENT_RECORD_LOCKED",
        "FYPProjectFinalAssessmentRecord",
        record.pk,
        after={"workspace_id": record.workspace_id},
    )
    return record


def get_final_assessment_record_summary(
    workspace: FYPProjectWorkspace,
    *,
    user=None,
) -> dict:
    record = getattr(workspace, "final_assessment_record", None)
    readiness = evaluate_final_assessment_readiness(workspace)
    can_prepare = user is not None and perm.user_may_prepare_final_assessment_record(
        user, workspace
    )
    can_lock = (
        record is not None
        and user is not None
        and perm.user_may_lock_final_assessment_record(user, record)
        and readiness["is_ready_to_lock"]
        and record.status != FYPProjectFinalAssessmentRecordStatus.LOCKED
    )
    if record is None:
        return {
            "record": None,
            "status_code": None,
            "status_label": "Not prepared",
            "readiness": readiness,
            "student_totals": [],
            "can_prepare": can_prepare,
            "can_lock": False,
            "locked_message": "",
            "snapshot_components": readiness["summary"]["components"],
        }
    if record.status == FYPProjectFinalAssessmentRecordStatus.LOCKED:
        student_totals = list(record.student_totals.order_by("student_name_snapshot", "pk"))
        return {
            "record": record,
            "status_code": record.status,
            "status_label": "Locked",
            "readiness": readiness,
            "student_totals": student_totals,
            "can_prepare": False,
            "can_lock": False,
            "locked_message": LOCKED_RECORD_MESSAGE,
            "snapshot_components": record.component_snapshot_json.get("components", []),
        }
    live_status_label = readiness["status_label"]
    preview_totals = list(record.student_totals.order_by("student_name_snapshot", "pk"))
    return {
        "record": record,
        "status_code": record.status,
        "status_label": live_status_label,
        "readiness": readiness,
        "student_totals": preview_totals,
        "can_prepare": can_prepare,
        "can_lock": can_lock,
        "locked_message": "",
        "snapshot_components": record.component_snapshot_json.get("components")
        or readiness["summary"]["components"],
    }
