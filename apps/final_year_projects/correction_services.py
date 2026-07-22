from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from . import permissions as perm
from .audit import log_fyp
from .models import (
    FYPCorrectionRequest,
    FYPCorrectionRequestItem,
    FYPCorrectionRequestItemOperation,
    FYPCorrectionRequestStatus,
    FYPCorrectionRequestType,
    FYPProposal,
    FYPProposalStudent,
)
from . import services as fyp_services

PENDING_LEVEL_REVIEW_STATUSES = frozenset({FYPCorrectionRequestStatus.REQUESTED})
# LPC-first: PC/UPC apply only after level recommend (H3A).
PENDING_APPLY_STATUSES = frozenset({FYPCorrectionRequestStatus.LEVEL_RECOMMENDED})
PENDING_DECISION_STATUSES = frozenset(
    {
        FYPCorrectionRequestStatus.REQUESTED,
        FYPCorrectionRequestStatus.LEVEL_RECOMMENDED,
        FYPCorrectionRequestStatus.LEVEL_NOT_RECOMMENDED,
    }
)
SUPERVISOR_ACTIVE_STATUSES = frozenset(
    {
        FYPCorrectionRequestStatus.REQUESTED,
        FYPCorrectionRequestStatus.RETURNED,
    }
)

_OP_ALIASES = {
    "add": FYPCorrectionRequestItemOperation.ADD,
    "remove": FYPCorrectionRequestItemOperation.REMOVE,
    "update": FYPCorrectionRequestItemOperation.UPDATE,
    "ADD": FYPCorrectionRequestItemOperation.ADD,
    "REMOVE": FYPCorrectionRequestItemOperation.REMOVE,
    "UPDATE": FYPCorrectionRequestItemOperation.UPDATE,
}


def build_proposal_student_snapshot(proposal: FYPProposal) -> dict:
    return {
        "students": [
            {
                "pk": row.pk,
                "student_id": row.student_id,
                "student_name": row.student_name,
            }
            for row in proposal.students.order_by("student_name", "pk")
        ]
    }


def correction_item_count(request_obj: FYPCorrectionRequest) -> int:
    items = getattr(request_obj, "_prefetched_objects_cache", {}).get("items")
    if items is not None:
        return len(items)
    count = request_obj.items.count()
    if count:
        return count
    change = request_obj.requested_change or {}
    if change.get("operation"):
        return 1
    return 0


def correction_operations_summary(request_obj: FYPCorrectionRequest) -> list[str]:
    items = list(request_obj.items.all())
    if items:
        return [item.operation for item in items]
    change = request_obj.requested_change or {}
    op = (change.get("operation") or "").strip().upper()
    return [op] if op else []


def build_correction_items_display(request_obj: FYPCorrectionRequest) -> list[dict]:
    """Staff-readable rows for correction detail / queues."""
    rows: list[dict] = []
    items = list(request_obj.items.select_related("existing_student").all())
    if items:
        for idx, item in enumerate(items, start=1):
            existing = item.existing_student
            existing_label = ""
            if existing:
                existing_label = f"{existing.student_id} — {existing.student_name}"
            if item.operation == FYPCorrectionRequestItemOperation.ADD:
                summary = (
                    f"Add student — {item.proposed_student_id} — {item.proposed_student_name}"
                )
            elif item.operation == FYPCorrectionRequestItemOperation.REMOVE:
                summary = f"Remove student — {existing_label or 'selected student'}"
            else:
                new_bits = " / ".join(
                    p
                    for p in (
                        (item.proposed_student_id or "").strip(),
                        (item.proposed_student_name or "").strip(),
                    )
                    if p
                )
                summary = (
                    f"Update student — {existing_label or 'selected student'}"
                    + (f" → {new_bits}" if new_bits else "")
                )
            rows.append(
                {
                    "index": idx,
                    "operation": item.operation,
                    "operation_label": item.get_operation_display(),
                    "summary": summary,
                    "note": (item.note or "").strip(),
                }
            )
        return rows

    change = request_obj.requested_change or {}
    op = (change.get("operation") or "").strip().lower()
    if not op:
        return rows
    if op == "add":
        summary = (
            f"Add student — {change.get('student_id') or ''} — {change.get('student_name') or ''}"
        )
    elif op == "remove":
        student = request_obj.student
        label = (
            f"{student.student_id} — {student.student_name}"
            if student
            else f"student #{change.get('student_pk') or ''}"
        )
        summary = f"Remove student — {label}"
    else:
        student = request_obj.student
        label = (
            f"{student.student_id} — {student.student_name}"
            if student
            else f"student #{change.get('student_pk') or ''}"
        )
        new_bits = " / ".join(
            p
            for p in (
                (change.get("student_id") or "").strip(),
                (change.get("student_name") or "").strip(),
            )
            if p
        )
        summary = f"Update student — {label}" + (f" → {new_bits}" if new_bits else "")
    rows.append(
        {
            "index": 1,
            "operation": op.upper(),
            "operation_label": op.title(),
            "summary": summary,
            "note": "",
        }
    )
    return rows


def _templates_user_may_decide_corrections(user) -> list[int]:
    from .scope import visible_templates_qs

    ids: list[int] = []
    for template in visible_templates_qs(user)[:500]:
        if user.is_superuser:
            ids.append(template.pk)
            continue
        if perm.user_is_program_coordinator_for_template(user, template) or perm.user_is_upc_for_template(
            user, template
        ):
            ids.append(template.pk)
    return ids


def correction_requests_for_pc_upc_qs(user):
    template_ids = _templates_user_may_decide_corrections(user)
    if not template_ids:
        return FYPCorrectionRequest.objects.none()
    return (
        FYPCorrectionRequest.objects.filter(template_id__in=template_ids)
        .select_related("template", "proposal", "student", "requested_by")
        .prefetch_related("items")
        .order_by("-created_at", "-pk")
    )


def correction_requests_for_level_coordinator_qs(user):
    from .models import FYPTemplateProjectCoordinator

    coord_rows = FYPTemplateProjectCoordinator.objects.filter(user=user).values_list(
        "template_id", "level"
    )
    if not coord_rows:
        return FYPCorrectionRequest.objects.none()
    from django.db.models import Q

    q = Q()
    for template_id, level in coord_rows:
        q |= Q(template_id=template_id, level=level)
    return (
        FYPCorrectionRequest.objects.filter(q)
        .select_related("template", "proposal", "student", "requested_by")
        .prefetch_related("items")
        .order_by("-created_at", "-pk")
    )


def _normalize_item_dicts(items: list[dict]) -> list[dict]:
    normalized: list[dict] = []
    for raw in items:
        op_raw = (raw.get("operation") or "").strip()
        operation = _OP_ALIASES.get(op_raw)
        if not operation:
            raise ValueError("Invalid correction operation.")
        existing = raw.get("existing_student")
        sid = (raw.get("proposed_student_id") or raw.get("student_id") or "").strip()
        sname = (raw.get("proposed_student_name") or raw.get("student_name") or "").strip()
        note = (raw.get("note") or "").strip()
        if operation == FYPCorrectionRequestItemOperation.ADD:
            if not sid or not sname:
                raise ValueError("Student ID and name are required for an add request.")
            if existing is not None:
                raise ValueError("Add requests must not select an existing student.")
        elif operation == FYPCorrectionRequestItemOperation.REMOVE:
            if existing is None:
                raise ValueError("Select the student record to remove.")
        elif operation == FYPCorrectionRequestItemOperation.UPDATE:
            if existing is None:
                raise ValueError("Select the student record to update.")
            if not sid and not sname:
                raise ValueError("Provide an updated student ID or name.")
        normalized.append(
            {
                "operation": operation,
                "existing_student": existing,
                "proposed_student_id": sid,
                "proposed_student_name": sname,
                "note": note,
            }
        )
    if not normalized:
        raise ValueError("Add at least one requested change.")
    return normalized


def _validate_items_against_proposal(proposal: FYPProposal, items: list[dict]) -> None:
    current_by_pk = {s.pk: s for s in proposal.students.all()}
    current_ids = {(s.student_id or "").strip().lower(): s.pk for s in current_by_pk.values()}
    seen_proposed: set[str] = set()
    for item in items:
        existing = item.get("existing_student")
        if existing is not None:
            if existing.pk not in current_by_pk:
                raise ValueError("Selected student does not belong to this proposal.")
            if existing.proposal_id != proposal.pk:
                raise ValueError("Selected student does not belong to this proposal.")
        sid = (item.get("proposed_student_id") or "").strip()
        sid_key = sid.lower()
        if not sid_key:
            continue
        if sid_key in seen_proposed:
            raise ValueError("Duplicate student ID within this correction request.")
        seen_proposed.add(sid_key)
        if sid_key in current_ids:
            owner_pk = current_ids[sid_key]
            if item["operation"] == FYPCorrectionRequestItemOperation.ADD:
                raise ValueError("This student ID is already assigned on this proposal.")
            if item["operation"] == FYPCorrectionRequestItemOperation.UPDATE:
                if existing is None or existing.pk != owner_pk:
                    raise ValueError("This student ID is already assigned on this proposal.")


def _audit_base(request_obj: FYPCorrectionRequest, *, actor=None) -> dict:
    template = request_obj.template
    proposal = request_obj.proposal
    return {
        "correction_request_id": request_obj.pk,
        "proposal_id": proposal.pk if proposal else None,
        "template_id": template.pk if template else None,
        "cycle_id": template.unit_cycle_id if template else None,
        "specialization": template.specialization if template else "",
        "level": request_obj.level,
        "item_count": correction_item_count(request_obj),
        "operations": correction_operations_summary(request_obj),
        "actor_id": actor.pk if actor else None,
    }


@transaction.atomic
def create_student_correction_request_with_items(
    *,
    proposal: FYPProposal,
    user,
    reason: str,
    items: list[dict],
) -> FYPCorrectionRequest:
    if not perm.user_may_create_student_correction_request(user, proposal):
        raise ValueError("You cannot request a student correction for this proposal.")
    cleaned = _normalize_item_dicts(items)
    _validate_items_against_proposal(proposal, cleaned)
    template = proposal.assignment.template
    req = FYPCorrectionRequest.objects.create(
        template=template,
        proposal=proposal,
        student=None,
        requested_by=user,
        request_type=FYPCorrectionRequestType.STUDENT_CORRECTION,
        level=proposal.assignment.level,
        current_snapshot=build_proposal_student_snapshot(proposal),
        requested_change={},
        reason=(reason or "").strip(),
        status=FYPCorrectionRequestStatus.REQUESTED,
    )
    for idx, item in enumerate(cleaned):
        FYPCorrectionRequestItem.objects.create(
            correction_request=req,
            operation=item["operation"],
            existing_student=item["existing_student"],
            proposed_student_id=item["proposed_student_id"],
            proposed_student_name=item["proposed_student_name"],
            note=item["note"],
            sort_order=idx,
        )
    log_fyp(
        user,
        "FYP_CORRECTION_REQUESTED",
        "FYPCorrectionRequest",
        req.pk,
        after={
            **_audit_base(req, actor=user),
            "request_type": req.request_type,
        },
    )
    from . import tasks as fyp_tasks

    fyp_tasks.ensure_student_correction_lpc_review_tasks(req, actor=user)
    return req


def create_student_correction_request(
    *,
    proposal: FYPProposal,
    user,
    operation: str = "",
    reason: str,
    student: FYPProposalStudent | None = None,
    student_id: str = "",
    student_name: str = "",
    items: list[dict] | None = None,
) -> FYPCorrectionRequest:
    """Create a student correction. Prefer multi-item via `items`; single-op still accepted."""
    if items is not None:
        return create_student_correction_request_with_items(
            proposal=proposal, user=user, reason=reason, items=items
        )
    operation = (operation or "").strip()
    if operation not in {"add", "remove", "update"}:
        raise ValueError("Invalid correction operation.")
    item = {
        "operation": operation,
        "existing_student": student,
        "proposed_student_id": student_id,
        "proposed_student_name": student_name,
        "note": "",
    }
    return create_student_correction_request_with_items(
        proposal=proposal, user=user, reason=reason, items=[item]
    )


def resubmit_correction_request(*, request_obj: FYPCorrectionRequest, user, reason: str) -> FYPCorrectionRequest:
    if request_obj.requested_by_id != user.id:
        raise ValueError("You cannot update this correction request.")
    if request_obj.status != FYPCorrectionRequestStatus.RETURNED:
        raise ValueError("Only returned requests can be resubmitted.")
    request_obj.reason = (reason or "").strip()
    request_obj.status = FYPCorrectionRequestStatus.REQUESTED
    request_obj.level_reviewed_by = None
    request_obj.level_reviewed_at = None
    request_obj.level_recommendation_notes = ""
    request_obj.save(
        update_fields=[
            "reason",
            "status",
            "level_reviewed_by",
            "level_reviewed_at",
            "level_recommendation_notes",
            "updated_at",
        ]
    )
    log_fyp(
        user,
        "FYP_CORRECTION_REQUESTED",
        "FYPCorrectionRequest",
        request_obj.pk,
        after={**_audit_base(request_obj, actor=user), "resubmitted": True},
    )
    from . import tasks as fyp_tasks

    fyp_tasks.complete_student_correction_apply_tasks(request_obj)
    fyp_tasks.ensure_student_correction_lpc_review_tasks(request_obj, actor=user)
    return request_obj


def cancel_correction_request(*, request_obj: FYPCorrectionRequest, user) -> None:
    if request_obj.requested_by_id != user.id and not user.is_superuser:
        raise ValueError("You cannot cancel this correction request.")
    if request_obj.status not in SUPERVISOR_ACTIVE_STATUSES:
        raise ValueError("This correction request cannot be cancelled.")
    request_obj.status = FYPCorrectionRequestStatus.CANCELLED
    request_obj.save(update_fields=["status", "updated_at"])
    log_fyp(
        user,
        "FYP_CORRECTION_CANCELLED",
        "FYPCorrectionRequest",
        request_obj.pk,
        after=_audit_base(request_obj, actor=user),
    )
    from . import tasks as fyp_tasks

    fyp_tasks.complete_student_correction_lpc_review_tasks(request_obj)
    fyp_tasks.complete_student_correction_apply_tasks(request_obj)


def level_review_correction_request(
    *,
    request_obj: FYPCorrectionRequest,
    user,
    action: str,
    notes: str = "",
) -> FYPCorrectionRequest:
    if not perm.user_may_review_fyp_correction_at_level(user, request_obj):
        raise ValueError("You cannot review this correction request.")
    if request_obj.request_type == FYPCorrectionRequestType.STUDENT_CORRECTION:
        return _level_review_student_correction_request(
            request_obj=request_obj, user=user, action=action, notes=notes
        )
    action = (action or "").strip()
    now = timezone.now()
    notes = (notes or "").strip()
    from . import tasks as fyp_tasks

    if action == "recommend":
        request_obj.status = FYPCorrectionRequestStatus.LEVEL_RECOMMENDED
        audit_action = "FYP_CORRECTION_LEVEL_RECOMMENDED"
    elif action == "not_recommend":
        request_obj.status = FYPCorrectionRequestStatus.LEVEL_NOT_RECOMMENDED
        audit_action = "FYP_CORRECTION_LEVEL_NOT_RECOMMENDED"
    elif action == "return":
        request_obj.status = FYPCorrectionRequestStatus.RETURNED
        audit_action = "FYP_CORRECTION_RETURNED"
    else:
        raise ValueError("Invalid level review action.")
    request_obj.level_reviewed_by = user
    request_obj.level_reviewed_at = now
    request_obj.level_recommendation_notes = notes
    request_obj.save(
        update_fields=[
            "status",
            "level_reviewed_by",
            "level_reviewed_at",
            "level_recommendation_notes",
            "updated_at",
        ]
    )
    log_fyp(
        user,
        audit_action,
        "FYPCorrectionRequest",
        request_obj.pk,
        after={**_audit_base(request_obj, actor=user), "notes": notes},
    )
    fyp_tasks.complete_student_correction_lpc_review_tasks(request_obj)
    if action == "recommend":
        fyp_tasks.ensure_student_correction_apply_tasks(request_obj, reviewed_by=user)
    else:
        fyp_tasks.complete_student_correction_apply_tasks(request_obj)
    return request_obj


@transaction.atomic
def _level_review_student_correction_request(
    *,
    request_obj: FYPCorrectionRequest,
    user,
    action: str,
    notes: str = "",
) -> FYPCorrectionRequest:
    """H3D: LPC accepts and applies student group corrections in one step."""
    action = (action or "").strip()
    now = timezone.now()
    notes = (notes or "").strip()
    from . import tasks as fyp_tasks

    if action == "accept_and_apply":
        _apply_student_correction_payload(request_obj, user=user)
        request_obj.status = FYPCorrectionRequestStatus.LPC_APPROVED_APPLIED
        audit_action = "FYP_CORRECTION_LPC_APPROVED_APPLIED"
        request_obj.applied_by = user
        request_obj.applied_at = now
        request_obj.final_decision_by = user
        request_obj.final_decision_at = now
        request_obj.final_decision_notes = notes
    elif action == "reject":
        request_obj.status = FYPCorrectionRequestStatus.LPC_REJECTED
        audit_action = "FYP_CORRECTION_LPC_REJECTED"
        request_obj.final_decision_by = user
        request_obj.final_decision_at = now
        request_obj.final_decision_notes = notes
    elif action == "return":
        request_obj.status = FYPCorrectionRequestStatus.RETURNED
        audit_action = "FYP_CORRECTION_RETURNED"
    else:
        raise ValueError("Invalid level review action.")
    request_obj.level_reviewed_by = user
    request_obj.level_reviewed_at = now
    request_obj.level_recommendation_notes = notes
    update_fields = [
        "status",
        "level_reviewed_by",
        "level_reviewed_at",
        "level_recommendation_notes",
        "updated_at",
    ]
    if action == "accept_and_apply":
        update_fields.extend(
            ["applied_by", "applied_at", "final_decision_by", "final_decision_at", "final_decision_notes"]
        )
    elif action == "reject":
        update_fields.extend(["final_decision_by", "final_decision_at", "final_decision_notes"])
    request_obj.save(update_fields=update_fields)
    log_fyp(
        user,
        audit_action,
        "FYPCorrectionRequest",
        request_obj.pk,
        after={**_audit_base(request_obj, actor=user), "notes": notes},
    )
    fyp_tasks.complete_student_correction_lpc_review_tasks(request_obj)
    fyp_tasks.complete_student_correction_apply_tasks(request_obj)
    return request_obj


@transaction.atomic
def apply_correction_request(
    *,
    request_obj: FYPCorrectionRequest,
    user,
    notes: str = "",
) -> FYPCorrectionRequest:
    if not perm.user_may_apply_fyp_correction(user, request_obj):
        raise ValueError("You cannot apply this correction request.")
    if request_obj.status not in PENDING_APPLY_STATUSES:
        raise ValueError(
            "This correction request must be recommended by the Level Project Coordinator before apply."
        )
    if request_obj.request_type == FYPCorrectionRequestType.STUDENT_CORRECTION:
        _apply_student_correction_payload(request_obj, user=user)
    else:
        raise ValueError(
            "Automatic application is not enabled for this correction type. "
            "Approve manually on the relevant edit screen, then mark applied."
        )
    now = timezone.now()
    is_upc = perm.user_is_upc_for_template(user, request_obj.template) and not user.is_superuser
    if is_upc and not perm.user_is_program_coordinator_for_template(user, request_obj.template):
        request_obj.status = FYPCorrectionRequestStatus.UPC_APPROVED_APPLIED
        audit_action = "FYP_CORRECTION_UPC_APPROVED_APPLIED"
    else:
        request_obj.status = FYPCorrectionRequestStatus.PC_APPROVED_APPLIED
        audit_action = "FYP_CORRECTION_PC_APPROVED_APPLIED"
    request_obj.final_decision_by = user
    request_obj.final_decision_at = now
    request_obj.final_decision_notes = (notes or "").strip()
    request_obj.applied_by = user
    request_obj.applied_at = now
    request_obj.save(
        update_fields=[
            "status",
            "final_decision_by",
            "final_decision_at",
            "final_decision_notes",
            "applied_by",
            "applied_at",
            "updated_at",
        ]
    )
    log_fyp(
        user,
        audit_action,
        "FYPCorrectionRequest",
        request_obj.pk,
        after={**_audit_base(request_obj, actor=user), "request_type": request_obj.request_type},
    )
    from . import tasks as fyp_tasks

    fyp_tasks.complete_student_correction_apply_tasks(request_obj)
    fyp_tasks.complete_student_correction_lpc_review_tasks(request_obj)
    return request_obj


def reject_correction_request(*, request_obj: FYPCorrectionRequest, user, notes: str = "") -> FYPCorrectionRequest:
    if not perm.user_may_apply_fyp_correction(user, request_obj):
        raise ValueError("You cannot reject this correction request.")
    if request_obj.status not in PENDING_APPLY_STATUSES:
        raise ValueError(
            "This correction request must be recommended by the Level Project Coordinator before a decision."
        )
    now = timezone.now()
    request_obj.status = FYPCorrectionRequestStatus.PC_REJECTED
    request_obj.final_decision_by = user
    request_obj.final_decision_at = now
    request_obj.final_decision_notes = (notes or "").strip()
    request_obj.save(
        update_fields=[
            "status",
            "final_decision_by",
            "final_decision_at",
            "final_decision_notes",
            "updated_at",
        ]
    )
    log_fyp(
        user,
        "FYP_CORRECTION_PC_REJECTED",
        "FYPCorrectionRequest",
        request_obj.pk,
        after={**_audit_base(request_obj, actor=user), "notes": request_obj.final_decision_notes},
    )
    from . import tasks as fyp_tasks

    fyp_tasks.complete_student_correction_apply_tasks(request_obj)
    return request_obj


def _apply_student_correction_payload(request_obj: FYPCorrectionRequest, *, user) -> None:
    if not request_obj.proposal_id:
        raise ValueError("Student correction requires a proposal.")
    proposal = request_obj.proposal
    items = list(request_obj.items.select_related("existing_student").order_by("sort_order", "pk"))
    if items:
        # Re-validate against live students before mutating.
        live_items = []
        for item in items:
            live_items.append(
                {
                    "operation": item.operation,
                    "existing_student": item.existing_student,
                    "proposed_student_id": item.proposed_student_id,
                    "proposed_student_name": item.proposed_student_name,
                    "note": item.note,
                }
            )
        _validate_items_against_proposal(proposal, live_items)
        for item in items:
            op = item.operation
            if op == FYPCorrectionRequestItemOperation.ADD:
                fyp_services.apply_student_correction_change(
                    proposal=proposal,
                    operation="add",
                    student_id=item.proposed_student_id,
                    student_name=item.proposed_student_name,
                    actor=user,
                )
            elif op == FYPCorrectionRequestItemOperation.REMOVE:
                fyp_services.apply_student_correction_change(
                    proposal=proposal,
                    operation="remove",
                    student_pk=item.existing_student_id,
                    actor=user,
                )
            elif op == FYPCorrectionRequestItemOperation.UPDATE:
                fyp_services.apply_student_correction_change(
                    proposal=proposal,
                    operation="update",
                    student_pk=item.existing_student_id,
                    student_id=item.proposed_student_id,
                    student_name=item.proposed_student_name,
                    actor=user,
                )
            else:
                raise ValueError("Invalid correction item operation.")
        return

    change = request_obj.requested_change or {}
    operation = (change.get("operation") or "").strip()
    fyp_services.apply_student_correction_change(
        proposal=proposal,
        operation=operation,
        student_pk=change.get("student_pk"),
        student_id=change.get("student_id") or "",
        student_name=change.get("student_name") or "",
        actor=user,
    )
