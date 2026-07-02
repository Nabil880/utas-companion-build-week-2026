"""Academic Operations target_branch backfill helpers (BS-3D)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Literal

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import branch_from_config_value
from apps.academic_operations.models import OperationsTask, OperationsTaskTemplate

ModelFilter = Literal["all", "task", "template"]

REASON_ALREADY_POPULATED = "already_populated"
REASON_INVALID_EXISTING_BRANCH = "invalid_existing_branch"
REASON_CANDIDATE = "candidate"
REASON_UNRESOLVED = "unresolved"
REASON_CONFLICT = "conflict"


@dataclass
class AcademicOpsBranchBackfillCandidate:
    model_label: str
    pk: int
    title: str
    target_branch: str
    created_by_id: int | None


@dataclass
class AcademicOpsBranchBackfillReport:
    tasks_scanned: int = 0
    templates_scanned: int = 0
    already_populated: int = 0
    invalid_existing_branch: int = 0
    candidates: list[AcademicOpsBranchBackfillCandidate] = field(default_factory=list)
    unresolved: list[tuple[str, int, str]] = field(default_factory=list)
    conflicts: list[tuple[str, int, str]] = field(default_factory=list)
    applied: int = 0
    by_model: dict[str, dict[str, int]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(int))
    )

    @property
    def total_scanned(self) -> int:
        return self.tasks_scanned + self.templates_scanned

    def note(self, model_label: str, bucket: str) -> None:
        self.by_model[model_label][bucket] += 1


def _recognized_branch(raw: str) -> str:
    """Return canonical UtasBranch value or empty if missing/unrecognized."""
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


def _classify_blank_branch_row(
    *,
    model_label: str,
    pk: int,
    title: str,
    created_by_id: int | None,
    source_template_branch: str = "",
) -> tuple[str, AcademicOpsBranchBackfillCandidate | None, str]:
    """
    Classify a row with blank target_branch.

    Returns (reason, candidate_or_none, detail_message).
    """
    creator_branch = _creator_branch_for_user_id(created_by_id)
    if not creator_branch:
        if created_by_id and StaffProfile.objects.filter(user_id=created_by_id).exists():
            return REASON_UNRESOLVED, None, "creator_profile_branch_blank"
        return REASON_UNRESOLVED, None, "missing_creator_profile"

    tmpl_branch = _recognized_branch(source_template_branch)
    if tmpl_branch and not branches_equivalent_for_backfill(tmpl_branch, creator_branch):
        return (
            REASON_CONFLICT,
            None,
            f"source_template_branch={tmpl_branch}_creator_branch={creator_branch}",
        )

    return (
        REASON_CANDIDATE,
        AcademicOpsBranchBackfillCandidate(
            model_label=model_label,
            pk=pk,
            title=(title or "")[:120],
            target_branch=creator_branch,
            created_by_id=created_by_id,
        ),
        "",
    )


def branches_equivalent_for_backfill(a: str, b: str) -> bool:
    """Case-insensitive match for recognized branch strings."""
    left = _recognized_branch(a) or (a or "").strip()
    right = _recognized_branch(b) or (b or "").strip()
    if not left or not right:
        return False
    return left.casefold() == right.casefold()


def classify_task_branch_backfill(task: OperationsTask) -> tuple[str, AcademicOpsBranchBackfillCandidate | None, str]:
    existing = _recognized_branch(task.target_branch)
    if existing:
        return REASON_ALREADY_POPULATED, None, ""
    if (task.target_branch or "").strip():
        return REASON_INVALID_EXISTING_BRANCH, None, "unrecognized_existing_branch"

    template_branch = ""
    if task.source_template_id:
        template_branch = (
            OperationsTaskTemplate.objects.filter(pk=task.source_template_id)
            .values_list("target_branch", flat=True)
            .first()
            or ""
        )

    return _classify_blank_branch_row(
        model_label="OperationsTask",
        pk=task.pk,
        title=task.title,
        created_by_id=task.created_by_id,
        source_template_branch=template_branch,
    )


def classify_template_branch_backfill(
    template: OperationsTaskTemplate,
) -> tuple[str, AcademicOpsBranchBackfillCandidate | None, str]:
    existing = _recognized_branch(template.target_branch)
    if existing:
        return REASON_ALREADY_POPULATED, None, ""
    if (template.target_branch or "").strip():
        return REASON_INVALID_EXISTING_BRANCH, None, "unrecognized_existing_branch"

    return _classify_blank_branch_row(
        model_label="OperationsTaskTemplate",
        pk=template.pk,
        title=template.title,
        created_by_id=template.created_by_id,
    )


def build_academic_operations_branch_backfill_report(
    *,
    model: ModelFilter = "all",
    limit: int | None = None,
) -> AcademicOpsBranchBackfillReport:
    report = AcademicOpsBranchBackfillReport()

    if model in ("all", "task"):
        task_qs = OperationsTask.objects.all().order_by("id")
        if limit is not None:
            task_qs = task_qs[:limit]
        for task in task_qs.iterator():
            report.tasks_scanned += 1
            reason, candidate, detail = classify_task_branch_backfill(task)
            _record_classification(report, "OperationsTask", reason, candidate, task.pk, detail)

    if model in ("all", "template"):
        tmpl_qs = OperationsTaskTemplate.objects.all().order_by("id")
        if limit is not None:
            tmpl_qs = tmpl_qs[:limit]
        for template in tmpl_qs.iterator():
            report.templates_scanned += 1
            reason, candidate, detail = classify_template_branch_backfill(template)
            _record_classification(
                report, "OperationsTaskTemplate", reason, candidate, template.pk, detail
            )

    return report


def _record_classification(
    report: AcademicOpsBranchBackfillReport,
    model_label: str,
    reason: str,
    candidate: AcademicOpsBranchBackfillCandidate | None,
    pk: int,
    detail: str,
) -> None:
    if reason == REASON_ALREADY_POPULATED:
        report.already_populated += 1
        report.note(model_label, REASON_ALREADY_POPULATED)
    elif reason == REASON_INVALID_EXISTING_BRANCH:
        report.invalid_existing_branch += 1
        report.note(model_label, REASON_INVALID_EXISTING_BRANCH)
        report.unresolved.append((model_label, pk, detail or REASON_INVALID_EXISTING_BRANCH))
    elif reason == REASON_UNRESOLVED:
        report.note(model_label, REASON_UNRESOLVED)
        report.unresolved.append((model_label, pk, detail or REASON_UNRESOLVED))
    elif reason == REASON_CONFLICT:
        report.note(model_label, REASON_CONFLICT)
        report.conflicts.append((model_label, pk, detail or REASON_CONFLICT))
    elif reason == REASON_CANDIDATE and candidate is not None:
        report.candidates.append(candidate)
        report.note(model_label, REASON_CANDIDATE)


def apply_academic_operations_branch_backfill(
    report: AcademicOpsBranchBackfillReport,
) -> int:
    """Persist target_branch for each candidate; only updates blank target_branch rows."""
    applied = 0
    for candidate in report.candidates:
        branch = candidate.target_branch
        if not branch:
            continue
        if candidate.model_label == "OperationsTask":
            updated = OperationsTask.objects.filter(
                pk=candidate.pk, target_branch=""
            ).update(target_branch=branch)
        elif candidate.model_label == "OperationsTaskTemplate":
            updated = OperationsTaskTemplate.objects.filter(
                pk=candidate.pk, target_branch=""
            ).update(target_branch=branch)
        else:
            continue
        applied += updated
    report.applied = applied
    return applied
