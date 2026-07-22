from __future__ import annotations

import io
import re
from copy import deepcopy
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.cdp_builder.docx_template_engine import get_template_path, replace_placeholders_in_document
from apps.workflows.models import Task

from .models import (
    FYP_MAX_REQUIRED_PROPOSAL_COUNT,
    FYP_MIN_REQUIRED_PROPOSAL_COUNT,
    FYPPanelReview,
    FYPTemplate,
    FYPTemplatePanelMember,
    FYPSupervisorAssignment,
    FYPProposal,
    FYPProposalStudent,
    PanelDecision,
)
from . import permissions as perm
from .audit import log_fyp
from .proposal_status import HOU_PACKAGE_SELECTABLE_STATUSES as _HOU_PACKAGE_SELECTABLE_STATUSES
from .tasks import (
    TASK_PANEL,
    cancel_open_panel_tasks_for_proposal,
    complete_panel_tasks_for_proposal_round,
    complete_supervisor_revision_tasks_for_proposal,
    complete_supervisor_tasks_when_assignment_done,
    complete_task_for_user,
    cancel_supervisor_tasks_for_assignment,
    ensure_panel_tasks_for_proposal,
    ensure_supervisor_revision_task,
    ensure_supervisor_task,
    ensure_workflow_for_template,
    ensure_hou_approval_tasks_for_template,
    complete_hou_approval_tasks_for_template,
)


CURRENT_STATE_EXPORT_STATUSES = (
    FYPProposal.STATUS_SUBMITTED,
    FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
    FYPProposal.STATUS_PENDING_PANEL,
    FYPProposal.STATUS_PANEL_REVIEW_PENDING,
    FYPProposal.STATUS_PANEL_APPROVED,
    FYPProposal.STATUS_PANEL_APPROVED_WITH_MODIFICATIONS,
    FYPProposal.STATUS_PANEL_REJECTED,
    FYPProposal.STATUS_REVISION_REQUESTED,
    FYPProposal.STATUS_REVISION_SUBMITTED,
    FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION,
    FYPProposal.STATUS_COORDINATOR_APPROVED,
    FYPProposal.STATUS_COORDINATOR_REJECTED,
    FYPProposal.STATUS_APPROVED,
    FYPProposal.STATUS_APPROVED_MODIFIED,
    FYPProposal.STATUS_REJECTED,
    FYPProposal.STATUS_REVISION_REQUIRED,
    FYPProposal.STATUS_HOU_QUEUED,
    FYPProposal.STATUS_HOU_APPROVED,
    FYPProposal.STATUS_HOU_DECLINED,
)

PANEL_STATUS_EXPORT_STATUSES = (
    FYPProposal.STATUS_PANEL_APPROVED,
    FYPProposal.STATUS_PANEL_APPROVED_WITH_MODIFICATIONS,
    FYPProposal.STATUS_PANEL_REJECTED,
    FYPProposal.STATUS_REVISION_REQUESTED,
    FYPProposal.STATUS_REVISION_SUBMITTED,
    FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION,
    FYPProposal.STATUS_COORDINATOR_APPROVED,
    FYPProposal.STATUS_COORDINATOR_REJECTED,
    FYPProposal.STATUS_APPROVED,
    FYPProposal.STATUS_APPROVED_MODIFIED,
    FYPProposal.STATUS_REJECTED,
    FYPProposal.STATUS_REVISION_REQUIRED,
)

HOU_STATUS_EXPORT_STATUSES = (
    FYPProposal.STATUS_HOU_QUEUED,
    FYPProposal.STATUS_HOU_APPROVED,
    FYPProposal.STATUS_HOU_DECLINED,
)

HOU_PACKAGE_SELECTABLE_STATUSES = _HOU_PACKAGE_SELECTABLE_STATUSES

def _hou_package_selection_is_correction(template: FYPTemplate) -> bool:
    return template.hou_package_state in (
        FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU,
        FYPTemplate.HOU_PACKAGE_APPROVED,
    ) or bool(template.hou_approved_at)


def resolve_fyp_docx_template_path() -> Path:
    raw = getattr(
        settings,
        "FYP_APPROVED_TITLES_DOCX_TEMPLATE_PATH",
        "media/fyp_templates/CE_FYP_Approved_Titles_DOCX_Template.docx",
    )
    return get_template_path(raw, settings.BASE_DIR)


def _display_name(user) -> str:
    if not user:
        return ""
    profile = getattr(user, "staff_profile", None)
    if profile and profile.name:
        return profile.name
    return user.get_full_name() or user.username or ""


def _template_department(template: FYPTemplate) -> str:
    profile = getattr(template.created_by, "staff_profile", None)
    if profile and profile.department:
        return profile.department
    return template.unit or ""


def _project_coordinator_name_for_level(template: FYPTemplate, level: str) -> str:
    for coordinator in template.project_coordinators.all():
        if coordinator.level == level:
            return _display_name(coordinator.user)
    return ""


def _panel_status_for_export(proposal: FYPProposal) -> str:
    if proposal.status in PANEL_STATUS_EXPORT_STATUSES:
        return proposal.get_status_display()
    return ""


def _hou_status_for_export(template: FYPTemplate, proposal: FYPProposal) -> str:
    if proposal.status in HOU_STATUS_EXPORT_STATUSES:
        return proposal.get_status_display()
    if template.hou_package_state == FYPTemplate.HOU_PACKAGE_APPROVED and proposal.selected_for_hou:
        return template.get_hou_package_state_display()
    if template.hou_package_state == FYPTemplate.HOU_PACKAGE_RETURNED and proposal.selected_for_hou:
        return template.get_hou_package_state_display()
    return ""


def build_fyp_current_state_docx_context(template: FYPTemplate) -> dict:
    proposals = (
        FYPProposal.objects.filter(
            assignment__template=template,
            status__in=CURRENT_STATE_EXPORT_STATUSES,
        )
        .select_related("assignment__supervisor")
        .prefetch_related("students")
        .order_by("assignment__level", "assignment__supervisor_id", "slot")
    )
    rows = []
    for index, proposal in enumerate(proposals, start=1):
        students = list(proposal.students.order_by("student_name", "pk"))
        rows.append(
            {
                "sn": index,
                "level": proposal.assignment.get_level_display(),
                "project_coordinator_name": _project_coordinator_name_for_level(
                    template, proposal.assignment.level
                ),
                "supervisor_name": _display_name(proposal.assignment.supervisor),
                "proposed_title": proposal.title or "",
                "approved_title_if_modified": proposal.title or "",
                "project_description_abstract": proposal.description or "",
                "main_objectives": proposal.objectives or "",
                "expected_outcomes": proposal.expected_outcomes or "",
                "nature_of_project": proposal.nature_of_project or "",
                "software_used": proposal.software_used or "",
                "panel_project_status": _panel_status_for_export(proposal),
                "student_id_list": "\n".join(s.student_id for s in students),
                "student_name_list": "\n".join(s.student_name for s in students),
                "hos_project_status": _hou_status_for_export(template, proposal),
            }
        )
    return {
        "department": _template_department(template),
        "unit": template.unit or "",
        "branch": template.get_branch_display() if template.branch else "",
        "specialization": template.specialization or "",
        "academic_year": template.academic_year or "",
        "semester": template.semester or "",
        "proposal_deadline": str(template.proposal_deadline or ""),
        "project_rows": rows,
    }


def build_approved_titles_docx_bytes(template: FYPTemplate) -> bytes:
    """
    Fill the official approved-titles/current-state template.

    The source template uses docxtpl repeating rows, so this export renders the
    current submitted-or-later proposal state instead of filtering to final HoU
    selections only.
    """
    path = resolve_fyp_docx_template_path()
    if not path.exists():
        raise FileNotFoundError(f"Template not found: {path}")
    from docx import Document

    context = build_fyp_current_state_docx_context(template)
    doc = Document(str(path))
    replace_placeholders_in_document(
        doc,
        {k: v for k, v in context.items() if k != "project_rows"},
    )
    _render_mustache_table_rows(doc, context["project_rows"])
    buffer = io.BytesIO()
    doc.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()


def _set_paragraph_text_with_line_breaks(paragraph, text: str) -> None:
    from docx.enum.text import WD_BREAK

    p = paragraph._p
    ppr = p.pPr
    for child in list(p):
        if ppr is not None and child is ppr:
            continue
        p.remove(child)
    for i, line in enumerate((text or "").split("\n")):
        if i > 0:
            paragraph.add_run().add_break(WD_BREAK.LINE)
        paragraph.add_run(line)


def _replace_row_placeholders(row, values: dict) -> None:
    for cell in row.cells:
        for paragraph in cell.paragraphs:
            text = "".join(run.text for run in paragraph.runs)
            if "{{" not in text:
                continue
            text = re.sub(r"\{\{\s*#project_rows\s*\}\}", "", text)
            text = re.sub(r"\{\{\s*/project_rows\s*\}\}", "", text)
            for key, value in values.items():
                text = re.sub(
                    r"\{\{\s*" + re.escape(key) + r"\s*\}\}",
                    str(value or ""),
                    text,
                )
            _set_paragraph_text_with_line_breaks(paragraph, text.strip())


def _render_mustache_table_rows(doc, project_rows: list[dict]) -> None:
    from docx.table import _Row

    for table in doc.tables:
        for row in list(table.rows):
            row_text = "\n".join(cell.text for cell in row.cells)
            if "{{#project_rows}}" not in row_text:
                continue
            template_tr = row._tr
            table_el = template_tr.getparent()
            row_index = list(table_el).index(template_tr)
            table_el.remove(template_tr)
            if not project_rows:
                return
            for offset, values in enumerate(project_rows):
                new_tr = deepcopy(template_tr)
                table_el.insert(row_index + offset, new_tr)
                _replace_row_placeholders(_Row(new_tr, table), values)
            return


def open_template(*, template: FYPTemplate, user):
    if template.status != FYPTemplate.STATUS_DRAFT:
        return
    template.status = FYPTemplate.STATUS_OPEN
    template.save(update_fields=["status", "updated_at"])
    ensure_workflow_for_template(template, template.created_by)


def lock_template(*, template: FYPTemplate, user, reason: str = ""):
    if template.status == FYPTemplate.STATUS_LOCKED:
        return
    template.status = FYPTemplate.STATUS_LOCKED
    template.locked_at = timezone.now()
    template.lock_reason = (reason or "")[:255]
    template.save(update_fields=["status", "locked_at", "lock_reason", "updated_at"])
    if template.workflow_id:
        template.workflow.status = "COMPLETED"
        template.workflow.save(update_fields=["status", "updated_at"])


def proposal_has_typed_content(proposal: FYPProposal) -> bool:
    return any(
        str(getattr(proposal, field) or "").strip()
        for field in (
            "title",
            "description",
            "objectives",
            "expected_outcomes",
            "nature_of_project",
            "software_used",
            "idea_source",
        )
    )


def _proposal_has_typed_content(proposal: FYPProposal) -> bool:
    return proposal_has_typed_content(proposal)


def proposal_can_be_hard_deleted(proposal: FYPProposal) -> bool:
    from .models import FYPCorrectionRequest

    if proposal.status != FYPProposal.STATUS_DRAFT:
        return False
    if proposal_has_typed_content(proposal):
        return False
    if proposal.panel_reviews.exists():
        return False
    if proposal.students.exists():
        return False
    if proposal.selected_for_hou or proposal.flagged_for_hou:
        return False
    if FYPCorrectionRequest.objects.filter(proposal=proposal).exists():
        return False
    return True


def _proposal_is_empty_removable_draft(proposal: FYPProposal) -> bool:
    return proposal_can_be_hard_deleted(proposal)


def delete_empty_proposal_request(*, proposal: FYPProposal, actor) -> None:
    if not proposal_can_be_hard_deleted(proposal):
        raise ValueError("This proposal request cannot be removed.")
    assignment = proposal.assignment
    if proposal.slot != assignment.required_proposal_count:
        raise ValueError("Only the last proposal request slot can be removed.")
    if assignment.required_proposal_count <= FYP_MIN_REQUIRED_PROPOSAL_COUNT:
        raise ValueError(
            f"Cannot reduce below {FYP_MIN_REQUIRED_PROPOSAL_COUNT} required proposal request(s)."
        )
    new_count = assignment.required_proposal_count - 1
    update_supervisor_required_proposal_count(
        assignment=assignment, new_count=new_count, actor=actor
    )


def ensure_proposal_slots_for_assignment(assignment: FYPSupervisorAssignment) -> None:
    for slot in range(1, assignment.required_proposal_count + 1):
        FYPProposal.objects.get_or_create(assignment=assignment, slot=slot, defaults={})


def supervisor_actionable_proposals_for_assignment(
    assignment: FYPSupervisorAssignment,
) -> list[FYPProposal] | None:
    """Proposal slots the assigned supervisor may edit now (draft replacements, etc.)."""
    ensure_proposal_slots_for_assignment(assignment)
    required = assignment.required_proposal_count
    props_by_slot = {
        p.slot: p
        for p in FYPProposal.objects.filter(assignment=assignment, slot__lte=required).order_by("slot")
    }
    actionable: list[FYPProposal] = []
    for slot in range(1, required + 1):
        proposal = props_by_slot.get(slot)
        if proposal is None:
            return None
        if proposal.status == FYPProposal.STATUS_DRAFT:
            actionable.append(proposal)
    return actionable


def assignment_needs_replacement_submission(assignment: FYPSupervisorAssignment) -> bool:
    """True when at least one slot was reopened after coordinator rejection."""
    from .models import FYP_ARCHIVED_PROPOSAL_SLOT_BASE

    return FYPProposal.objects.filter(
        assignment=assignment,
        slot__gte=FYP_ARCHIVED_PROPOSAL_SLOT_BASE,
        status=FYPProposal.STATUS_COORDINATOR_REJECTED,
    ).exists()


def archive_proposal_and_create_replacement_draft(
    *,
    proposal: FYPProposal,
    actor,
) -> tuple[FYPProposal, FYPProposal]:
    """
    Move a proposal to an archive slot and create a fresh DRAFT at the original slot.
    HoU decision history remains on the archived proposal row.
    """
    from .models import FYP_ARCHIVED_PROPOSAL_SLOT_BASE

    if proposal.slot >= FYP_ARCHIVED_PROPOSAL_SLOT_BASE:
        raise ValueError("Proposal is already archived.")
    assignment = proposal.assignment
    template = assignment.template
    original_slot = proposal.slot
    proposal.slot = FYP_ARCHIVED_PROPOSAL_SLOT_BASE + proposal.pk
    proposal.save(update_fields=["slot", "updated_at"])
    replacement = FYPProposal.objects.create(
        assignment=assignment,
        slot=original_slot,
        status=FYPProposal.STATUS_DRAFT,
    )
    from .tasks import ensure_supervisor_replacement_proposal_task

    ensure_supervisor_replacement_proposal_task(
        template=template,
        assignment=assignment,
        replacement=replacement,
        rejected_proposal=proposal,
        actor=actor,
    )
    return proposal, replacement


def reopen_proposal_slot_after_coordinator_rejection(*, proposal: FYPProposal, actor) -> FYPProposal:
    """
    Move a coordinator-rejected proposal to an archive slot and create a fresh DRAFT
    at the original slot so the supervisor can submit a replacement.
    """
    from .audit import log_fyp

    if proposal.status != FYPProposal.STATUS_COORDINATOR_REJECTED:
        raise ValueError("Proposal must be coordinator-rejected before slot reopening.")
    original_slot = proposal.slot
    previous_status = proposal.status
    archived, replacement = archive_proposal_and_create_replacement_draft(
        proposal=proposal,
        actor=actor,
    )
    template = proposal.assignment.template
    log_fyp(
        actor,
        "FYP_PROPOSAL_SLOT_REOPENED",
        "FYPProposal",
        replacement.pk,
        before={"proposal_id": proposal.pk, "status": previous_status, "slot": original_slot},
        after={
            "proposal_id": proposal.pk,
            "replacement_proposal_id": replacement.pk,
            "assignment_id": proposal.assignment_id,
            "level": proposal.assignment.level,
            "slot_number": original_slot,
            "cycle_id": template.unit_cycle_id,
            "specialization": template.specialization,
            "actor_id": actor.pk,
            "previous_status": previous_status,
            "new_status": replacement.status,
        },
    )
    return replacement


def _validate_decrease_required_count(*, assignment: FYPSupervisorAssignment, new_count: int) -> None:
    blocking: list[int] = []
    for proposal in FYPProposal.objects.filter(assignment=assignment, slot__gt=new_count):
        if _proposal_is_empty_removable_draft(proposal):
            continue
        blocking.append(proposal.slot)
    if blocking:
        slots = ", ".join(str(s) for s in sorted(blocking))
        raise ValueError(
            f"Cannot reduce required proposals: slot(s) {slots} are submitted or contain content."
        )


def trim_empty_proposal_slots_above(*, assignment: FYPSupervisorAssignment, new_count: int) -> None:
    for proposal in FYPProposal.objects.filter(assignment=assignment, slot__gt=new_count):
        if _proposal_is_empty_removable_draft(proposal):
            proposal.delete()


def update_supervisor_required_proposal_count(
    *, assignment: FYPSupervisorAssignment, new_count: int, actor
) -> None:
    if new_count < FYP_MIN_REQUIRED_PROPOSAL_COUNT or new_count > FYP_MAX_REQUIRED_PROPOSAL_COUNT:
        raise ValueError(
            f"Required proposals must be between {FYP_MIN_REQUIRED_PROPOSAL_COUNT} "
            f"and {FYP_MAX_REQUIRED_PROPOSAL_COUNT}."
        )
    old_count = assignment.required_proposal_count
    if old_count == new_count:
        return
    if new_count < old_count:
        _validate_decrease_required_count(assignment=assignment, new_count=new_count)
        trim_empty_proposal_slots_above(assignment=assignment, new_count=new_count)
    assignment.required_proposal_count = new_count
    assignment.save(update_fields=["required_proposal_count"])
    if new_count > old_count:
        ensure_proposal_slots_for_assignment(assignment)
    template = assignment.template
    if new_count > old_count:
        ensure_supervisor_task(template, assignment.supervisor, assignment, actor=actor)
    else:
        complete_supervisor_tasks_when_assignment_done(
            template=template, supervisor_id=assignment.supervisor_id
        )
    log_fyp(
        actor,
        "FYP_SUPERVISOR_PROPOSAL_REQUIREMENT_UPDATED",
        "FYPSupervisorAssignment",
        assignment.pk,
        before={"required_proposal_count": old_count},
        after={
            "template_id": template.pk,
            "assignment_id": assignment.pk,
            "supervisor_id": assignment.supervisor_id,
            "old_required_count": old_count,
            "new_required_count": new_count,
            "level": assignment.level,
        },
    )


def assign_supervisor(*, template: FYPTemplate, level: str, supervisor, assigned_by):
    from . import permissions as perm

    perm.require_staff_user_matches_template_branch(supervisor, template)
    a, created = FYPSupervisorAssignment.objects.get_or_create(
        template=template,
        supervisor=supervisor,
        defaults={
            "level": level,
            "assigned_by": assigned_by,
            "required_proposal_count": FYP_MIN_REQUIRED_PROPOSAL_COUNT,
        },
    )
    if not created:
        updates = []
        if a.level != level:
            a.level = level
            updates.append("level")
        a.assigned_by = assigned_by
        updates.append("assigned_by")
        if updates:
            a.save(update_fields=updates)
    ensure_proposal_slots_for_assignment(a)
    ensure_supervisor_task(template, supervisor, a, actor=assigned_by)


def remove_supervisor_assignment(*, template: FYPTemplate, supervisor_id: int) -> bool:
    """Remove assignment and cancel open supervisor tasks (payload match). Returns True if a row was removed."""
    a = FYPSupervisorAssignment.objects.filter(template=template, supervisor_id=supervisor_id).first()
    if not a:
        return False
    aid = a.pk
    cancel_supervisor_tasks_for_assignment(template=template, assignment_id=aid)
    a.delete()
    return True


def submit_proposal(*, proposal: FYPProposal, user, cleaned: dict):
    template = proposal.assignment.template
    proposal.title = cleaned.get("title", "")[:512]
    proposal.description = cleaned.get("description", "")
    proposal.objectives = cleaned.get("objectives", "")
    proposal.expected_outcomes = cleaned.get("expected_outcomes", "")
    proposal.nature_of_project = cleaned.get("nature_of_project", "")[:255]
    proposal.software_used = cleaned.get("software_used", "")[:255]
    proposal.idea_source = cleaned.get("idea_source", "")[:255]
    proposal.status = FYPProposal.STATUS_SUBMITTED
    proposal.submitted_at = timezone.now()
    proposal.save()
    FYPPanelReview.objects.filter(proposal=proposal).delete()
    wf_id = template.workflow_id
    if wf_id:
        Task.objects.filter(
            workflow_id=wf_id,
            task_type=TASK_PANEL,
            payload__fyp_proposal_id=proposal.pk,
            status__in=("TODO", "DOING"),
        ).delete()
    ensure_panel_tasks_for_proposal(proposal, user)
    proposal.status = FYPProposal.STATUS_PENDING_PANEL
    proposal.save(update_fields=["status"])
    wf = template.workflow
    if wf:
        complete_supervisor_tasks_when_assignment_done(template=template, supervisor_id=user.id)


_REQUIRED_JOINT_SLOT_KEYS = (
    "title",
    "description",
    "objectives",
    "expected_outcomes",
    "nature_of_project",
    "software_used",
    "idea_source",
)


def _apply_joint_slot(proposal: FYPProposal, data: dict) -> None:
    proposal.title = (data.get("title") or "").strip()[:512]
    proposal.description = (data.get("description") or "").strip()
    proposal.objectives = (data.get("objectives") or "").strip()
    proposal.expected_outcomes = (data.get("expected_outcomes") or "").strip()
    proposal.nature_of_project = (data.get("nature_of_project") or "").strip()[:255]
    proposal.software_used = (data.get("software_used") or "").strip()[:255]
    proposal.idea_source = (data.get("idea_source") or "").strip()[:255]


def submit_supervisor_proposals_joint(
    *,
    assignment: FYPSupervisorAssignment,
    user,
    slots: list[dict],
    submit_final: bool,
    bypass_deadline: bool,
) -> None:
    """
    Phase 2: persist all required proposal slots together. Final submit sets SUBMITTED_BY_SUPERVISOR
    on each required slot and completes the supervisor task when no further action is owed.
    """
    template = assignment.template
    required = assignment.required_proposal_count
    if not slots:
        raise ValueError("No proposal data was submitted.")
    ensure_proposal_slots_for_assignment(assignment)
    props_by_slot = {
        p.slot: p for p in FYPProposal.objects.filter(assignment=assignment).order_by("slot")
    }
    actionable = supervisor_actionable_proposals_for_assignment(assignment)
    if not actionable:
        raise ValueError("These proposals have already been submitted.")
    if len(slots) != len(actionable):
        raise ValueError(
            f"Expected {len(actionable)} editable proposal slot(s) for this assignment."
        )
    active: list[tuple[FYPProposal, dict]] = []
    for proposal, data in zip(actionable, slots):
        active.append((proposal, data))

    if submit_final:
        if not bypass_deadline and timezone.now().date() > template.proposal_deadline:
            raise ValueError("The proposal deadline has passed.")
        for block in slots:
            for k in _REQUIRED_JOINT_SLOT_KEYS:
                if not str(block.get(k) or "").strip():
                    raise ValueError(f"Missing required field: {k}")

    now = timezone.now()
    for proposal, data in active:
        _apply_joint_slot(proposal, data)
        if submit_final:
            proposal.status = FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR
            proposal.submitted_at = now
        proposal.save()

    if submit_final:
        complete_supervisor_tasks_when_assignment_done(
            template=template, supervisor_id=assignment.supervisor_id
        )


def _panel_expected_count(template: FYPTemplate, level: str) -> int:
    return FYPTemplatePanelMember.objects.filter(template=template, level=level).count()


def _panel_user_ids_for_level(template: FYPTemplate, level: str) -> list[int]:
    return list(
        FYPTemplatePanelMember.objects.filter(template=template, level=level).values_list(
            "user_id", flat=True
        )
    )


def maybe_finalize_proposal_from_panel(*, proposal: FYPProposal):
    template = proposal.assignment.template
    level = proposal.assignment.level
    n = _panel_expected_count(template, level)
    if n == 0:
        return
    reviews = list(FYPPanelReview.objects.filter(proposal=proposal, review_round=1))
    if len(reviews) < n:
        return
    if any(r.decision == PanelDecision.REJECTED for r in reviews):
        proposal.status = FYPProposal.STATUS_REJECTED
    elif any(
        r.decision in (PanelDecision.APPROVED_MODIFIED, PanelDecision.APPROVED_WITH_MODIFICATIONS) for r in reviews
    ):
        proposal.status = FYPProposal.STATUS_APPROVED_MODIFIED
    else:
        proposal.status = FYPProposal.STATUS_APPROVED
    proposal.save(update_fields=["status", "updated_at"])
    wf = template.workflow
    if wf:
        panel_ids = [r.panelist_id for r in reviews]
        complete_panel_tasks_for_proposal_round(
            workflow=wf,
            proposal_id=proposal.pk,
            panel_user_ids=panel_ids,
            review_round=1,
        )
    if proposal.status in (FYPProposal.STATUS_REJECTED, FYPProposal.STATUS_APPROVED_MODIFIED):
        ensure_supervisor_task(template, proposal.assignment.supervisor, proposal.assignment, actor=template.created_by)


def record_panel_review(*, proposal: FYPProposal, panelist, decision: str, justification: str):
    if decision != PanelDecision.APPROVED and not (justification or "").strip():
        raise ValueError("Justification required for this decision.")
    FYPPanelReview.objects.update_or_create(
        proposal=proposal,
        panelist=panelist,
        review_round=1,
        defaults={"decision": decision, "justification": justification.strip()},
    )
    maybe_finalize_proposal_from_panel(proposal=proposal)


def send_proposal_to_panel_phase3(*, proposal: FYPProposal, actor):
    template = proposal.assignment.template
    if proposal.status not in (
        FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
        FYPProposal.STATUS_REVISION_SUBMITTED,
    ):
        raise ValueError("This proposal cannot be sent to the panel in its current state.")
    level = proposal.assignment.level
    n = _panel_expected_count(template, level)
    if n == 0:
        label = proposal.assignment.get_level_display()
        raise ValueError(
            f"Add at least one panel member for {label} before sending proposals to the panel."
        )
    if proposal.status == FYPProposal.STATUS_REVISION_SUBMITTED:
        proposal.panel_review_round += 1
    proposal.status = FYPProposal.STATUS_PANEL_REVIEW_PENDING
    proposal.save(update_fields=["status", "panel_review_round", "updated_at"])
    cancel_open_panel_tasks_for_proposal(template=template, proposal_id=proposal.pk, review_round=None)
    ensure_panel_tasks_for_proposal(proposal, actor)
    log_fyp(
        actor,
        "FYP_PROPOSALS_SENT_TO_PANEL",
        "FYPProposal",
        proposal.pk,
        after={"template_id": template.pk, "round": proposal.panel_review_round},
    )


def record_panel_review_phase3(*, proposal: FYPProposal, panelist, decision: str, justification: str):
    rr = proposal.panel_review_round
    if decision in (PanelDecision.APPROVED_WITH_MODIFICATIONS, PanelDecision.APPROVED_MODIFIED):
        if not (justification or "").strip():
            raise ValueError("Justification is required for this decision.")
    elif decision == PanelDecision.REJECTED:
        if not (justification or "").strip():
            raise ValueError("Justification is required for this decision.")
    rev, _ = FYPPanelReview.objects.update_or_create(
        proposal=proposal,
        panelist=panelist,
        review_round=rr,
        defaults={"decision": decision, "justification": (justification or "").strip()},
    )
    log_fyp(
        panelist,
        "FYP_PANEL_REVIEW_SUBMITTED",
        "FYPPanelReview",
        rev.pk,
        after={"proposal_id": proposal.pk, "decision": decision, "round": rr},
    )
    _aggregate_panel_outcome_phase3(proposal=proposal)


def _aggregate_panel_outcome_phase3(*, proposal: FYPProposal):
    template = proposal.assignment.template
    level = proposal.assignment.level
    n = _panel_expected_count(template, level)
    if n == 0:
        return
    rr = proposal.panel_review_round
    reviews = list(FYPPanelReview.objects.filter(proposal=proposal, review_round=rr))
    if len(reviews) < n:
        return
    wf = template.workflow
    panel_ids = _panel_user_ids_for_level(template, level)
    if any(r.decision == PanelDecision.REJECTED for r in reviews):
        proposal.status = FYPProposal.STATUS_PANEL_REJECTED
        proposal.panel_feedback = ""
        proposal.save(update_fields=["status", "panel_feedback", "updated_at"])
        if wf:
            complete_panel_tasks_for_proposal_round(
                workflow=wf, proposal_id=proposal.pk, panel_user_ids=panel_ids, review_round=rr
            )
        log_fyp(
            template.created_by,
            "FYP_PANEL_REJECTED",
            "FYPProposal",
            proposal.pk,
            after={"round": rr},
        )
        return
    if any(
        r.decision in (PanelDecision.APPROVED_MODIFIED, PanelDecision.APPROVED_WITH_MODIFICATIONS) for r in reviews
    ):
        parts = []
        for r in reviews:
            if r.justification:
                name = r.panelist.get_full_name() or r.panelist.username
                parts.append(f"{name}: {r.justification}")
        proposal.panel_feedback = "\n---\n".join(parts)[:8000] if parts else ""
        proposal.status = FYPProposal.STATUS_REVISION_REQUESTED
        proposal.save(update_fields=["status", "panel_feedback", "updated_at"])
        if wf:
            complete_panel_tasks_for_proposal_round(
                workflow=wf, proposal_id=proposal.pk, panel_user_ids=panel_ids, review_round=rr
            )
        ensure_supervisor_revision_task(template, proposal)
        log_fyp(
            template.created_by,
            "FYP_PANEL_MODIFICATIONS_REQUESTED",
            "FYPProposal",
            proposal.pk,
            after={"round": rr},
        )
        return
    if len(reviews) == n and all(r.decision == PanelDecision.APPROVED for r in reviews):
        proposal.status = FYPProposal.STATUS_PANEL_APPROVED
        proposal.save(update_fields=["status", "updated_at"])
        if wf:
            complete_panel_tasks_for_proposal_round(
                workflow=wf, proposal_id=proposal.pk, panel_user_ids=panel_ids, review_round=rr
            )
        log_fyp(
            template.created_by,
            "FYP_PANEL_APPROVED",
            "FYPProposal",
            proposal.pk,
            after={"round": rr},
        )


def submit_proposal_revision_phase3(*, proposal: FYPProposal, user, cleaned: dict):
    if proposal.status != FYPProposal.STATUS_REVISION_REQUESTED:
        raise ValueError("This proposal is not open for revision.")
    template = proposal.assignment.template
    proposal.title = cleaned.get("title", "")[:512]
    proposal.description = (cleaned.get("description") or "").strip()
    proposal.objectives = (cleaned.get("objectives") or "").strip()
    proposal.expected_outcomes = (cleaned.get("expected_outcomes") or "").strip()
    proposal.nature_of_project = (cleaned.get("nature_of_project") or "").strip()[:255]
    proposal.software_used = (cleaned.get("software_used") or "").strip()[:255]
    proposal.idea_source = (cleaned.get("idea_source") or "").strip()[:255]
    proposal.status = FYPProposal.STATUS_REVISION_SUBMITTED
    proposal.save()
    from . import ai_review_services as ai_review_svc

    ai_review_svc.mark_ai_review_stale_if_content_changed(proposal=proposal, actor=user)
    complete_supervisor_revision_tasks_for_proposal(template=template, proposal_id=proposal.pk)
    log_fyp(user, "FYP_PROPOSAL_REVISION_SUBMITTED", "FYPProposal", proposal.pk, after={})


def queue_proposal_for_hou(*, proposal: FYPProposal, user):
    proposal.flagged_for_hou = True
    proposal.status = FYPProposal.STATUS_HOU_QUEUED
    proposal.save(update_fields=["flagged_for_hou", "status", "updated_at"])


def hou_decide(*, proposal: FYPProposal, user, approve: bool, justification: str = ""):
    proposal.hou_decided_by = user
    proposal.hou_decision_at = timezone.now()
    proposal.hou_justification = (justification or "").strip()[:2000]
    if approve:
        proposal.status = FYPProposal.STATUS_HOU_APPROVED
    else:
        proposal.status = FYPProposal.STATUS_HOU_DECLINED
    proposal.save(
        update_fields=[
            "hou_decided_by",
            "hou_decision_at",
            "hou_justification",
            "status",
            "updated_at",
        ]
    )


def _student_id_taken_on_template(
    *, template: FYPTemplate, student_id: str, exclude_student_pk: int | None = None
) -> bool:
    sid = (student_id or "").strip()
    if not sid:
        return True
    qs = FYPProposalStudent.objects.filter(
        proposal__assignment__template=template,
        student_id__iexact=sid,
    )
    if exclude_student_pk is not None:
        qs = qs.exclude(pk=exclude_student_pk)
    return qs.exists()


def add_student_to_proposal_phase4(
    *, proposal: FYPProposal, user, student_id: str, student_name: str
) -> FYPProposalStudent:
    if not perm.user_may_manage_students_on_proposal_phase4(user, proposal):
        raise ValueError("You cannot assign students to this proposal.")
    template = proposal.assignment.template
    from . import hou_package_services as hou_pkg

    if not hou_pkg.proposal_hou_approved(proposal):
        raise ValueError("Student assignment opens after Head of Unit approval for this proposal.")
    if not proposal.selected_for_hou:
        raise ValueError("This proposal is not included in the Head of Unit package.")
    if proposal.status not in HOU_PACKAGE_SELECTABLE_STATUSES:
        raise ValueError("Students can only be assigned to approved proposals.")
    sid = (student_id or "").strip()
    sname = (student_name or "").strip()
    if not sid or not sname:
        raise ValueError("Student ID and name are required.")
    template = proposal.assignment.template
    if _student_id_taken_on_template(template=template, student_id=sid):
        raise ValueError("This student ID is already assigned on this template.")
    row = FYPProposalStudent.objects.create(
        proposal=proposal,
        student_id=sid,
        student_name=sname,
    )
    payload = {
        "template_id": template.pk,
        "proposal_id": proposal.pk,
        "student_id": sid,
        "student_name": sname,
    }
    # Direct manage only while no workspace exists (H2); correction apply uses its own path.
    log_fyp(user, "FYP_STUDENT_ASSIGNED", "FYPProposalStudent", row.pk, after=payload)
    return row


def apply_student_correction_change(
    *,
    proposal: FYPProposal,
    operation: str,
    student_pk: int | None = None,
    student_id: str = "",
    student_name: str = "",
    actor=None,
) -> None:
    """Apply an approved student correction payload. Caller must authorize."""
    operation = (operation or "").strip()
    template = proposal.assignment.template
    if operation == "add":
        sid = (student_id or "").strip()
        sname = (student_name or "").strip()
        if not sid or not sname:
            raise ValueError("Student ID and name are required.")
        if _student_id_taken_on_template(template=template, student_id=sid):
            raise ValueError("This student ID is already assigned on this template.")
        row = FYPProposalStudent.objects.create(
            proposal=proposal,
            student_id=sid,
            student_name=sname,
        )
        payload = {
            "template_id": template.pk,
            "proposal_id": proposal.pk,
            "student_id": sid,
            "student_name": sname,
            "operation": "add",
        }
        log_fyp(
            actor,
            "FYP_STUDENT_ASSIGNMENT_CORRECTED",
            "FYPProposalStudent",
            row.pk,
            after=payload,
        )
        from . import workspace_services

        workspace_services.ensure_project_workspace_for_proposal(proposal, created_by=actor)
        return
    if operation == "remove":
        row = FYPProposalStudent.objects.filter(proposal=proposal, pk=student_pk).first()
        if not row:
            raise ValueError("Student record not found.")
        pk = row.pk
        sid = row.student_id
        sname = row.student_name
        row.delete()
        log_fyp(
            actor,
            "FYP_STUDENT_ASSIGNMENT_CORRECTED",
            "FYPProposalStudent",
            pk,
            after={
                "template_id": template.pk,
                "proposal_id": proposal.pk,
                "student_id": sid,
                "student_name": sname,
                "operation": "remove",
            },
        )
        from . import workspace_services

        workspace_services.ensure_project_workspace_for_proposal(proposal, created_by=actor)
        return
    if operation == "update":
        row = FYPProposalStudent.objects.filter(proposal=proposal, pk=student_pk).first()
        if not row:
            raise ValueError("Student record not found.")
        before = {"student_id": row.student_id, "student_name": row.student_name}
        new_sid = (student_id or "").strip() or row.student_id
        new_sname = (student_name or "").strip() or row.student_name
        if new_sid != row.student_id and _student_id_taken_on_template(
            template=template, student_id=new_sid, exclude_student_pk=row.pk
        ):
            raise ValueError("This student ID is already assigned on this template.")
        row.student_id = new_sid
        row.student_name = new_sname
        row.save(update_fields=["student_id", "student_name"])
        log_fyp(
            actor,
            "FYP_STUDENT_ASSIGNMENT_CORRECTED",
            "FYPProposalStudent",
            row.pk,
            before=before,
            after={
                "template_id": template.pk,
                "proposal_id": proposal.pk,
                "student_id": new_sid,
                "student_name": new_sname,
                "operation": "update",
            },
        )
        from . import workspace_services

        workspace_services.ensure_project_workspace_for_proposal(proposal, created_by=actor)
        return
    raise ValueError("Invalid correction operation.")


@transaction.atomic
def save_draft_student_group(*, proposal: FYPProposal, actor, rows: list[dict]) -> None:
    """
    Replace/sync the draft student group before workspace creation (H3B).
    """
    from .models import FYPProjectWorkspace
    from . import hou_package_services as hou_pkg

    if not perm.user_may_manage_students_on_proposal_phase4(actor, proposal):
        raise ValueError("You cannot assign students to this proposal.")
    if FYPProjectWorkspace.objects.filter(proposal_id=proposal.pk).exists():
        raise ValueError(
            "Student group is locked after workspace creation. Use a correction request."
        )
    if not hou_pkg.proposal_hou_approved(proposal):
        raise ValueError("Student assignment opens after Head of Unit approval for this proposal.")
    if not proposal.selected_for_hou:
        raise ValueError("This proposal is not included in the Head of Unit package.")
    if proposal.status not in HOU_PACKAGE_SELECTABLE_STATUSES:
        raise ValueError("Students can only be assigned to approved proposals.")

    template = proposal.assignment.template
    current_by_pk = {s.pk: s for s in proposal.students.all()}

    to_delete_pks: list[int] = []
    to_keep: list[tuple[int | None, str, str]] = []

    for row in rows:
        delete = bool(row.get("delete"))
        pk = row.get("student_pk")
        sid = (row.get("student_id") or "").strip()
        sname = (row.get("student_name") or "").strip()

        if delete:
            if pk:
                if pk not in current_by_pk:
                    raise ValueError("Unknown student record.")
                to_delete_pks.append(pk)
            continue

        if not pk and not sid and not sname:
            continue
        if not sid or not sname:
            raise ValueError("Student ID and name are required for each row.")
        if pk:
            if pk not in current_by_pk:
                raise ValueError("Unknown student record.")
            to_keep.append((pk, sid, sname))
        else:
            to_keep.append((None, sid, sname))

    seen: set[str] = set()
    for _pk, sid, _sname in to_keep:
        key = sid.lower()
        if key in seen:
            raise ValueError("Duplicate student ID in this group.")
        seen.add(key)
        if _student_id_taken_on_template(
            template=template, student_id=sid, exclude_student_pk=_pk
        ):
            raise ValueError("This student ID is already assigned on this template.")

    keep_pks = {pk for pk, _, _ in to_keep if pk is not None}
    for pk in current_by_pk:
        if pk not in keep_pks and pk not in to_delete_pks:
            to_delete_pks.append(pk)

    for pk in to_delete_pks:
        remove_student_from_proposal_phase4(student=current_by_pk[pk], user=actor)

    current_by_pk = {s.pk: s for s in proposal.students.all()}

    for pk, sid, sname in to_keep:
        if pk is None:
            add_student_to_proposal_phase4(
                proposal=proposal,
                user=actor,
                student_id=sid,
                student_name=sname,
            )
            continue
        student = current_by_pk.get(pk)
        if student is None:
            raise ValueError("Unknown student record.")
        old_id = student.student_id
        old_name = student.student_name
        if old_id == sid and old_name == sname:
            continue
        student.student_id = sid
        student.student_name = sname
        student.save(update_fields=["student_id", "student_name"])
        before = {
            "template_id": template.pk,
            "proposal_id": proposal.pk,
            "student_id": old_id,
            "student_name": old_name,
        }
        after = {
            "template_id": template.pk,
            "proposal_id": proposal.pk,
            "student_id": sid,
            "student_name": sname,
            "operation": "update",
        }
        log_fyp(
            actor,
            "FYP_STUDENT_ASSIGNED",
            "FYPProposalStudent",
            student.pk,
            before=before,
            after=after,
        )


def remove_student_from_proposal_phase4(*, student: FYPProposalStudent, user) -> None:
    proposal = student.proposal
    if not perm.user_may_manage_students_on_proposal_phase4(user, proposal):
        raise ValueError("You cannot remove this student.")
    pk = student.pk
    template_id = proposal.assignment.template_id
    proposal_id = proposal.pk
    sid = student.student_id
    sname = student.student_name
    student.delete()
    payload = {
        "template_id": template_id,
        "proposal_id": proposal_id,
        "student_id": sid,
        "student_name": sname,
    }
    # Direct manage only while no workspace exists (H2); correction apply uses its own path.
    log_fyp(user, "FYP_STUDENT_REMOVED", "FYPProposalStudent", pk, after=payload)


def finalize_student_group_and_create_workspace(*, proposal: FYPProposal, actor):
    """
    Explicitly finalize the student group and create the project workspace (H2).
    """
    from . import hou_package_services as hou_pkg
    from . import workspace_services
    from .models import FYPProjectWorkspace

    if not perm.user_may_finalize_student_group_workspace(actor, proposal):
        if not proposal.students.exists():
            raise ValueError("Add at least one student before creating the workspace.")
        if FYPProjectWorkspace.objects.filter(proposal_id=proposal.pk).exists():
            raise ValueError("A workspace already exists for this proposal.")
        raise ValueError("You cannot finalize the student group for this proposal.")
    if not hou_pkg.proposal_hou_approved(proposal):
        raise ValueError("Workspace creation opens after Head of Unit approval for this proposal.")
    if not proposal.selected_for_hou:
        raise ValueError("This proposal is not included in the Head of Unit package.")
    if proposal.status not in HOU_PACKAGE_SELECTABLE_STATUSES:
        raise ValueError("Workspace can only be created for approved proposals.")
    if not proposal.students.exists():
        raise ValueError("Add at least one student before creating the workspace.")
    if FYPProjectWorkspace.objects.filter(proposal_id=proposal.pk).exists():
        raise ValueError("A workspace already exists for this proposal.")

    workspace = workspace_services.ensure_project_workspace_for_proposal(
        proposal, created_by=actor
    )
    if workspace is None:
        raise ValueError("Workspace could not be created for this proposal.")
    return workspace


def _hou_package_audit_base(*, template: FYPTemplate, user, proposal: FYPProposal | None = None) -> dict:
    from .hou_package_display import hou_package_editable
    from . import hou_package_services as hou_pkg

    counts = hou_pkg._hou_proposal_decision_counts(template)
    payload = {
        "template_id": template.pk,
        "cycle_id": template.unit_cycle_id,
        "specialization": template.specialization,
        "actor_id": user.pk if user else None,
        "package_state": template.hou_package_state or "",
        "package_round": hou_pkg.current_hou_package_round(template),
        "editable": hou_package_editable(template),
        **counts,
    }
    if proposal is not None:
        payload["proposal_id"] = proposal.pk
        payload["level"] = proposal.assignment.level
    return payload


def set_proposal_selected_for_hou_phase4(*, proposal: FYPProposal, user, selected: bool) -> None:
    from .hou_package_display import hou_package_editable, proposal_eligible_for_hou_package_inclusion

    if not perm.user_may_toggle_select_for_hou_phase4(user, proposal, selecting=selected):
        raise ValueError("You cannot change Head of Unit selection for this proposal.")
    template = FYPTemplate.objects.get(pk=proposal.assignment.template_id)
    if not hou_package_editable(template):
        raise ValueError("The Head of Unit package is not editable in its current state.")
    if selected and not proposal_eligible_for_hou_package_inclusion(proposal):
        from .proposal_review_display import ai_coordinator_review_path_enabled

        if ai_coordinator_review_path_enabled():
            raise ValueError(
                "Only coordinator-approved proposals can be included in the Head of Unit package."
            )
        raise ValueError("Only approved proposals can be included in the Head of Unit package.")
    from .hou_return_routing_services import proposal_hou_return_blocks_inclusion

    if selected and proposal_hou_return_blocks_inclusion(proposal):
        raise ValueError(
            "Returned proposals must be routed and corrected before inclusion in the Head of Unit package."
        )
    before_selected = proposal.selected_for_hou
    now = timezone.now()
    proposal.selected_for_hou = selected
    proposal.selected_for_hou_at = now if selected else None
    proposal.selected_for_hou_by = user if selected else None
    proposal.save(
        update_fields=["selected_for_hou", "selected_for_hou_at", "selected_for_hou_by", "updated_at"]
    )
    payload = {
        **_hou_package_audit_base(template=template, user=user, proposal=proposal),
        "selected": selected,
        "previous_selected": before_selected,
    }
    if _hou_package_selection_is_correction(template):
        log_fyp(
            user,
            "FYP_HOU_PACKAGE_SELECTION_CORRECTED",
            "FYPProposal",
            proposal.pk,
            before={"selected_for_hou": before_selected},
            after=payload,
        )
    else:
        log_fyp(
            user,
            "FYP_PROPOSAL_SELECTED_FOR_HOU" if selected else "FYP_PROPOSAL_UNSELECTED_FOR_HOU",
            "FYPProposal",
            proposal.pk,
            after=payload,
        )


def submit_template_hou_package_phase4(*, template: FYPTemplate, user) -> None:
    from .hou_package_display import proposal_eligible_for_hou_package_inclusion
    from . import hou_package_services as hou_pkg

    if not perm.user_may_submit_hou_package_phase4(user, template):
        raise ValueError("You cannot submit the Head of Unit package for this template.")
    selected = list(
        FYPProposal.objects.filter(assignment__template=template, selected_for_hou=True).select_related(
            "assignment"
        )
    )
    if not selected:
        raise ValueError("Select at least one proposal for the Head of Unit package.")
    for p in selected:
        if not proposal_eligible_for_hou_package_inclusion(p):
            raise ValueError(
                "Every included proposal must be coordinator-approved. "
                "Draft, pending, modification-requested, rejected, and archived proposals cannot be submitted."
            )
    previous_state = template.hou_package_state
    update_fields = [
        "hou_package_state",
        "hou_submitted_at",
        "hou_submitted_by",
        "hou_return_remarks",
        "updated_at",
    ]
    if previous_state in (
        FYPTemplate.HOU_PACKAGE_RETURNED,
        FYPTemplate.HOU_PACKAGE_APPROVED,
    ):
        template.hou_package_round = hou_pkg.current_hou_package_round(template) + 1
        template.hou_approved_at = None
        template.hou_reviewed_by = None
        update_fields.extend(["hou_package_round", "hou_approved_at", "hou_reviewed_by"])
    template.hou_package_state = FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU
    template.hou_submitted_at = timezone.now()
    template.hou_submitted_by = user
    template.hou_return_remarks = ""
    template.save(update_fields=update_fields)
    ensure_hou_approval_tasks_for_template(template, actor=user)
    log_fyp(
        user,
        "FYP_TEMPLATE_SUBMITTED_TO_HOU",
        "FYPTemplate",
        template.pk,
        after=_hou_package_audit_base(template=template, user=user),
    )


def hou_return_package_phase4(*, template: FYPTemplate, user, remarks: str) -> None:
    if not perm.user_may_review_hou_package_phase4(user, template):
        raise ValueError("You cannot return this package.")
    template.hou_package_state = FYPTemplate.HOU_PACKAGE_RETURNED
    template.hou_return_remarks = (remarks or "").strip()[:8000]
    template.hou_reviewed_by = user
    template.save(update_fields=["hou_package_state", "hou_return_remarks", "hou_reviewed_by", "updated_at"])
    complete_hou_approval_tasks_for_template(template)
    log_fyp(
        user,
        "FYP_TEMPLATE_RETURNED_BY_HOU",
        "FYPTemplate",
        template.pk,
        after=_hou_package_audit_base(template=template, user=user),
    )


def hou_approve_package_phase4(*, template: FYPTemplate, user) -> None:
    from . import hou_package_services as hou_pkg

    if not perm.user_may_review_hou_package_phase4(user, template):
        raise ValueError("You cannot approve this package.")
    hou_pkg.ensure_hou_approved_decisions_for_selected_proposals(template=template, actor=user)
    now = timezone.now()
    template.hou_package_state = FYPTemplate.HOU_PACKAGE_APPROVED
    template.hou_approved_at = now
    template.hou_reviewed_by = user
    template.save(
        update_fields=["hou_package_state", "hou_approved_at", "hou_reviewed_by", "updated_at"]
    )
    complete_hou_approval_tasks_for_template(template)
    log_fyp(
        user,
        "FYP_TEMPLATE_APPROVED_BY_HOU",
        "FYPTemplate",
        template.pk,
        after=_hou_package_audit_base(template=template, user=user),
    )
