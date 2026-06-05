from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from apps.workflows.models import AuditLog

from .advisory_audit_access import advisory_audit_scope_for_user
from .advisory_audit_advisors import selectable_advisor_candidates
from .advisory_audit_checks import (
    build_checks_for_sample,
    current_audit_semester_for_user,
    projection_target_term_for_audit,
)
from .advisory_audit_comments import (
    build_system_auditor_comments_for_advisor_row,
    resolve_final_auditor_comments,
)
from .advisory_audit_sampling import sample_students_for_advisor
from .advisory_audit_signoff import registrar_may_edit_comments
from .models import AdvisoryAuditAdvisorRow, AdvisoryAuditRun, AdvisoryAuditSampleRow


def log_advisory_audit_exported_if_first(
    *,
    run: AdvisoryAuditRun,
    advisor_row: AdvisoryAuditAdvisorRow,
    actor,
    signed: bool = False,
) -> bool:
    """
    Log official DOCX output once per advisor row. Preview/unsigned exports are not logged.
    Signed exports use ``after.signed=true``.
    """
    if not signed:
        return False
    if AuditLog.objects.filter(
        action="ADVISORY_AUDIT_EXPORTED",
        entity_type="AdvisoryAuditRun",
        entity_id=str(run.pk),
        after__advisor_row_id=advisor_row.pk,
        after__signed=True,
    ).exists():
        return False
    AuditLog.objects.create(
        actor=actor,
        action="ADVISORY_AUDIT_EXPORTED",
        entity_type="AdvisoryAuditRun",
        entity_id=str(run.pk),
        before=None,
        after={
            "advisor_row_id": advisor_row.pk,
            "advisor_id": advisor_row.advisor_id,
            "scope_unit": run.scope_unit,
            "sample_count": advisor_row.sample_size,
            "signed": True,
        },
    )
    return True


def log_advisory_audit_comments_updated(
    *,
    run: AdvisoryAuditRun,
    advisor_row: AdvisoryAuditAdvisorRow,
    actor,
    before_registrar: str,
    after_registrar: str,
) -> None:
    AuditLog.objects.create(
        actor=actor,
        action="ADVISORY_AUDIT_COMMENTS_UPDATED",
        entity_type="AdvisoryAuditRun",
        entity_id=str(run.pk),
        before={
            "advisor_row_id": advisor_row.pk,
            "advisor_id": advisor_row.advisor_id,
            "registrar_auditor_comments": before_registrar,
        },
        after={
            "advisor_row_id": advisor_row.pk,
            "advisor_id": advisor_row.advisor_id,
            "registrar_auditor_comments": after_registrar,
            "final_auditor_comments": advisor_row.final_auditor_comments,
        },
    )


def populate_advisor_row_auditor_comments(row: AdvisoryAuditAdvisorRow) -> None:
    """Set system and final comments from checks; preserve non-blank registrar edits."""
    row.refresh_from_db()
    system_text = build_system_auditor_comments_for_advisor_row(row)
    row.system_auditor_comments = system_text
    row.final_auditor_comments = resolve_final_auditor_comments(
        system_text=system_text,
        registrar_text=row.registrar_auditor_comments,
    )
    row.save(
        update_fields=[
            "system_auditor_comments",
            "final_auditor_comments",
        ]
    )


@transaction.atomic
def update_registrar_auditor_comments(
    *,
    advisor_row: AdvisoryAuditAdvisorRow,
    actor,
    registrar_text: str,
) -> AdvisoryAuditAdvisorRow:
    """Update registrar comments without regenerating samples or system comments."""
    if not registrar_may_edit_comments(advisor_row):
        raise ValueError("Auditor comments cannot be edited after the audit was sent to the advisor.")
    before = advisor_row.registrar_auditor_comments or ""
    cleaned = (registrar_text or "").strip()
    advisor_row.registrar_auditor_comments = cleaned
    advisor_row.final_auditor_comments = resolve_final_auditor_comments(
        system_text=advisor_row.system_auditor_comments,
        registrar_text=cleaned,
    )
    advisor_row.comments_updated_at = timezone.now()
    advisor_row.comments_updated_by = actor
    advisor_row.save(
        update_fields=[
            "registrar_auditor_comments",
            "final_auditor_comments",
            "comments_updated_at",
            "comments_updated_by",
        ]
    )
    log_advisory_audit_comments_updated(
        run=advisor_row.run,
        advisor_row=advisor_row,
        actor=actor,
        before_registrar=before,
        after_registrar=cleaned,
    )
    return advisor_row


def log_advisory_audit_generated(*, run: AdvisoryAuditRun, actor) -> None:
    summary = run.summary_json or {}
    AuditLog.objects.create(
        actor=actor,
        action="ADVISORY_AUDIT_GENERATED",
        entity_type="AdvisoryAuditRun",
        entity_id=str(run.pk),
        before=None,
        after={
            "scope_unit": run.scope_unit,
            "advisor_count": summary.get("advisor_count", 0),
            "sample_count": summary.get("sample_count", 0),
            "target_term": run.target_term_code,
        },
    )


@transaction.atomic
def generate_advisory_audit_run(
    *,
    actor,
    selected_advisor_ids: list[int],
) -> AdvisoryAuditRun:
    scope = advisory_audit_scope_for_user(actor)
    scope_unit = scope.get("target_unit") or ""
    audit_semester = current_audit_semester_for_user(actor)
    projection_target_term = projection_target_term_for_audit(actor)

    candidates = {c.user_id: c for c in selectable_advisor_candidates(scope_unit=scope_unit)}
    advisor_ids = [aid for aid in selected_advisor_ids if aid in candidates]
    if not advisor_ids:
        raise ValueError("Select at least one eligible advisor in your unit scope.")

    run = AdvisoryAuditRun.objects.create(
        created_by=actor,
        scope_unit=scope_unit,
        scope_json=scope,
        target_term_code=audit_semester.get("semester_code") or "",
        target_term_label=audit_semester.get("semester_label") or "",
        status=AdvisoryAuditRun.STATUS_COMPLETED,
        selected_advisor_ids=advisor_ids,
        summary_json={},
    )

    total_samples = 0
    for advisor_id in advisor_ids:
        cand = candidates[advisor_id]
        row = AdvisoryAuditAdvisorRow.objects.create(
            run=run,
            advisor_id=advisor_id,
            selected=True,
            has_pt_advisees=cand.has_pt_advisees,
            advisee_count=cand.advisee_count,
            sample_size=0,
        )
        samples = sample_students_for_advisor(advisor_id, target_size=5)
        row.sample_size = len(samples)
        row.save(update_fields=["sample_size"])

        for profile in samples:
            payload = build_checks_for_sample(
                profile,
                advisor_has_pt_advisees=cand.has_pt_advisees,
                target_term=projection_target_term,
                scope_unit=scope_unit,
            )
            AdvisoryAuditSampleRow.objects.create(
                advisor_row=row,
                profile=profile,
                student_id=profile.student_id,
                student_name=profile.student_name or "",
                academic_level=payload.get("level") or "",
                specialization=payload.get("specialization") or "",
                checks_json=payload.get("checks") or {},
                stratification_tags=payload.get("stratification_tags") or [],
            )
            total_samples += 1

        populate_advisor_row_auditor_comments(row)

    run.summary_json = {
        "advisor_count": len(advisor_ids),
        "sample_count": total_samples,
        "generated_at": timezone.now().isoformat(),
    }
    run.save(update_fields=["summary_json", "updated_at"])
    log_advisory_audit_generated(run=run, actor=actor)
    return run
