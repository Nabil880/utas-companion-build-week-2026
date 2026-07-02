"""Ejada manual evidence upload and KR submission (Phase 1E-A)."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction

from apps.artifacts.models import Artifact
from apps.ejada.audit import log_ejada
from apps.ejada.models import EjadaEvidence, EjadaKeyResult, EjadaKeyResultTemplate, EjadaStaffPlan
from apps.ejada.permissions import cycle_is_mutable

ARTIFACT_TYPE_EJADA_KR_EVIDENCE = "EJADA_KR_EVIDENCE"

EVIDENCE_PLAN_STATUSES = (
    EjadaStaffPlan.STATUS_CONFIRMED,
    EjadaStaffPlan.STATUS_EVIDENCE_NEEDED,
    EjadaStaffPlan.STATUS_UNDER_REVIEW,
    EjadaStaffPlan.STATUS_RETURNED,
)

SUBMITTABLE_KR_STATUSES = (
    EjadaKeyResult.STATUS_NOT_STARTED,
    EjadaKeyResult.STATUS_EVIDENCE_REQUIRED,
    EjadaKeyResult.STATUS_RETURNED,
)


class EvidenceError(Exception):
    def __init__(self, message: str):
        self.message = message
        Exception.__init__(self, message)


def plan_allows_evidence_work(plan: EjadaStaffPlan) -> bool:
    return plan.status in EVIDENCE_PLAN_STATUSES


def kr_is_included_for_staff(kr: EjadaKeyResult) -> bool:
    if kr.status == EjadaKeyResult.STATUS_NOT_APPLICABLE:
        return False
    if kr.contributes_to_optional_pool:
        return kr.selected_by_staff
    return True


def kr_allows_staff_evidence(kr: EjadaKeyResult) -> bool:
    return kr.evidence_mode in (
        EjadaKeyResultTemplate.EVIDENCE_MANUAL,
        EjadaKeyResultTemplate.EVIDENCE_REVIEWER,
    )


def kr_can_be_submitted(kr: EjadaKeyResult) -> bool:
    return kr.status in SUBMITTABLE_KR_STATUSES


def active_evidence_count(kr: EjadaKeyResult) -> int:
    return kr.evidence_items.filter(active=True).count()


def _get_plan_for_kr(kr: EjadaKeyResult) -> EjadaStaffPlan:
    return kr.objective.staff_plan


def _validate_evidence_target(kr: EjadaKeyResult) -> EjadaStaffPlan:
    plan = _get_plan_for_kr(kr)
    if not cycle_is_mutable(plan.cycle):
        raise EvidenceError("This cycle is locked. Changes are no longer allowed.")
    if not plan_allows_evidence_work(plan):
        raise EvidenceError("This plan is not open for evidence work.")
    if not kr_is_included_for_staff(kr):
        raise EvidenceError("Evidence cannot be added to this key result.")
    if not kr_allows_staff_evidence(kr):
        raise EvidenceError("This key result does not accept manual evidence.")
    if kr.status in (
        EjadaKeyResult.STATUS_SUBMITTED,
        EjadaKeyResult.STATUS_REVIEWED,
        EjadaKeyResult.STATUS_HOU_APPROVED,
    ):
        raise EvidenceError("This key result is already submitted or closed.")
    return plan


@transaction.atomic
def add_upload_evidence(
    *,
    kr: EjadaKeyResult,
    actor: AbstractBaseUser,
    uploaded_file,
    title: str,
    description: str = "",
) -> EjadaEvidence:
    plan = _validate_evidence_target(kr)
    plan = EjadaStaffPlan.objects.select_for_update().select_related("cycle").get(pk=plan.pk)
    kr = EjadaKeyResult.objects.select_for_update().get(pk=kr.pk)

    workflow = plan.cycle.workflow
    artifact = Artifact.objects.create(
        artifact_type=ARTIFACT_TYPE_EJADA_KR_EVIDENCE,
        workflow=workflow,
        uploaded_by=actor,
        file=uploaded_file,
        original_name=getattr(uploaded_file, "name", "") or title,
        metadata={
            "ejada_cycle_id": plan.cycle_id,
            "ejada_staff_plan_id": plan.pk,
            "ejada_key_result_id": kr.pk,
        },
    )
    evidence = EjadaEvidence.objects.create(
        key_result=kr,
        uploaded_by=actor,
        artifact=artifact,
        title=title.strip(),
        description=(description or "").strip(),
        evidence_type=EjadaEvidence.TYPE_UPLOAD,
    )
    if kr.status == EjadaKeyResult.STATUS_NOT_STARTED:
        kr.status = EjadaKeyResult.STATUS_EVIDENCE_REQUIRED
        kr.save(update_fields=["status"])

    log_ejada(
        actor,
        "EJADA_EVIDENCE_UPLOADED",
        "EjadaEvidence",
        evidence.pk,
        after={
            "ejada_key_result_id": kr.pk,
            "ejada_staff_plan_id": plan.pk,
            "ejada_cycle_id": plan.cycle_id,
            "evidence_type": evidence.evidence_type,
            "title": evidence.title,
        },
    )
    return evidence


@transaction.atomic
def add_external_link_evidence(
    *,
    kr: EjadaKeyResult,
    actor: AbstractBaseUser,
    title: str,
    external_url: str,
    description: str = "",
) -> EjadaEvidence:
    plan = _validate_evidence_target(kr)
    plan = EjadaStaffPlan.objects.select_for_update().get(pk=plan.pk)
    kr = EjadaKeyResult.objects.select_for_update().get(pk=kr.pk)

    evidence = EjadaEvidence.objects.create(
        key_result=kr,
        uploaded_by=actor,
        title=title.strip(),
        description=(description or "").strip(),
        evidence_type=EjadaEvidence.TYPE_EXTERNAL_LINK,
        external_url=external_url.strip(),
    )
    if kr.status == EjadaKeyResult.STATUS_NOT_STARTED:
        kr.status = EjadaKeyResult.STATUS_EVIDENCE_REQUIRED
        kr.save(update_fields=["status"])

    log_ejada(
        actor,
        "EJADA_EVIDENCE_UPLOADED",
        "EjadaEvidence",
        evidence.pk,
        after={
            "ejada_key_result_id": kr.pk,
            "ejada_staff_plan_id": plan.pk,
            "ejada_cycle_id": plan.cycle_id,
            "evidence_type": evidence.evidence_type,
            "title": evidence.title,
            "external_url": evidence.external_url,
        },
    )
    return evidence


def refresh_plan_evidence_status(plan: EjadaStaffPlan) -> None:
    selected_krs = EjadaKeyResult.objects.filter(
        objective__staff_plan=plan,
        selected_by_staff=True,
    ).exclude(status=EjadaKeyResult.STATUS_NOT_APPLICABLE)
    submitted_statuses = (
        EjadaKeyResult.STATUS_SUBMITTED,
        EjadaKeyResult.STATUS_RETURNED,
        EjadaKeyResult.STATUS_REVIEWED,
        EjadaKeyResult.STATUS_AWAITING_REVIEWER_REVISION,
        EjadaKeyResult.STATUS_HOU_APPROVED,
        EjadaKeyResult.STATUS_SYSTEM_EVIDENCE_FOUND,
    )
    submitted_count = selected_krs.filter(status__in=submitted_statuses).count()
    pending_count = selected_krs.filter(status__in=SUBMITTABLE_KR_STATUSES).count()

    if submitted_count == 0:
        return
    if pending_count > 0:
        plan.status = EjadaStaffPlan.STATUS_EVIDENCE_NEEDED
    else:
        plan.status = EjadaStaffPlan.STATUS_UNDER_REVIEW
    plan.save(update_fields=["status", "updated_at"])


@transaction.atomic
def submit_key_result_for_review(*, kr: EjadaKeyResult, actor: AbstractBaseUser) -> EjadaKeyResult:
    plan = _get_plan_for_kr(kr)
    if not cycle_is_mutable(plan.cycle):
        raise EvidenceError("This cycle is locked. Changes are no longer allowed.")
    if not plan_allows_evidence_work(plan):
        raise EvidenceError("This plan is not open for evidence submission.")
    if not kr_is_included_for_staff(kr):
        raise EvidenceError("This key result is not part of your confirmed plan.")
    if not kr_can_be_submitted(kr):
        raise EvidenceError("This key result cannot be submitted right now.")

    plan = (
        EjadaStaffPlan.objects.select_for_update()
        .select_related("cycle")
        .get(pk=plan.pk)
    )
    kr = EjadaKeyResult.objects.select_for_update().get(pk=kr.pk)

    if kr.evidence_mode == EjadaKeyResultTemplate.EVIDENCE_MANUAL:
        if active_evidence_count(kr) < 1:
            raise EvidenceError("Add at least one evidence item before submitting this key result.")

    before_status = kr.status
    kr.status = EjadaKeyResult.STATUS_SUBMITTED
    kr.save(update_fields=["status"])

    refresh_plan_evidence_status(plan)

    log_ejada(
        actor,
        "EJADA_KR_SUBMITTED",
        "EjadaKeyResult",
        kr.pk,
        before={"status": before_status},
        after={
            "status": kr.status,
            "ejada_staff_plan_id": plan.pk,
            "ejada_cycle_id": plan.cycle_id,
            "plan_status": plan.status,
        },
    )

    from apps.ejada.services.review_services import ensure_reviewer_routing_for_kr

    ensure_reviewer_routing_for_kr(kr=kr, actor=actor)
    kr.refresh_from_db()

    from apps.ejada.services.scoring_services import refresh_plan_hou_readiness

    refresh_plan_hou_readiness(plan, actor=actor)
    return kr


def build_kr_workspace_row(
    kr: EjadaKeyResult,
    *,
    can_manage_evidence: bool,
    viewer_is_manager: bool,
    show_performance_scores: bool = False,
) -> dict:
    evidence_items = list(
        kr.evidence_items.filter(active=True)
        .select_related("artifact", "uploaded_by")
        .order_by("-created_at", "-id")
    )
    included = kr_is_included_for_staff(kr)
    can_add = (
        can_manage_evidence
        and not viewer_is_manager
        and included
        and kr_allows_staff_evidence(kr)
        and kr_can_be_submitted(kr)
    )
    can_submit = can_add and (
        kr.evidence_mode != EjadaKeyResultTemplate.EVIDENCE_MANUAL
        or active_evidence_count(kr) > 0
    )
    performance_label = None
    if show_performance_scores and kr.performance_level is not None:
        performance_label = {
            EjadaKeyResult.PERFORMANCE_BELOW: "Below Expectation",
            EjadaKeyResult.PERFORMANCE_MEET: "Meet Expectation",
            EjadaKeyResult.PERFORMANCE_ABOVE: "Above Expectation",
        }.get(kr.performance_level)
    return {
        "kr": kr,
        "evidence_items": evidence_items,
        "included": included,
        "can_add_evidence": can_add,
        "can_submit": can_submit,
        "is_not_applicable": not included,
        "performance_label": performance_label,
        "requires_staff_action": kr.status == EjadaKeyResult.STATUS_RETURNED,
    }
