from __future__ import annotations

from copy import deepcopy
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from .models import (
    CourseAdvisingMeta,
    CurriculumPlan,
    PolicyPack,
    PolicyPackVersion,
    RuleAuditLog,
    RuleDefinition,
    RuleGroup,
    RuleValue,
)
from .policy_registry import DEFAULT_POLICY_PACK_CODE, RULE_GROUP_REGISTRY


def _json_safe(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    return value


def serialize_rule_value(rule_value: RuleValue | None) -> dict:
    if not rule_value:
        return {}
    return {
        "id": rule_value.pk,
        "policy_version_id": rule_value.policy_version_id,
        "rule_definition_id": rule_value.rule_definition_id,
        "scope_key": rule_value.scope_key,
        "scope_value": rule_value.scope_value,
        "specialization": rule_value.specialization,
        "from_level": rule_value.from_level,
        "to_level": rule_value.to_level,
        "numeric_value": rule_value.numeric_value,
        "decimal_value": str(rule_value.decimal_value) if rule_value.decimal_value is not None else None,
        "text_value": rule_value.text_value,
        "boolean_value": rule_value.boolean_value,
        "json_value": _json_safe(deepcopy(rule_value.json_value or {})),
        "note": rule_value.note,
        "active": rule_value.active,
        "needs_review": rule_value.needs_review,
        "display_order": rule_value.display_order,
    }


def log_policy_audit(
    *,
    action: str,
    actor,
    policy_version: PolicyPackVersion | None = None,
    rule_value: RuleValue | None = None,
    entity_type: str = "",
    entity_id: str = "",
    old_value: dict | None = None,
    new_value: dict | None = None,
    notes: str = "",
) -> RuleAuditLog:
    return RuleAuditLog.objects.create(
        policy_version=policy_version,
        rule_value=rule_value,
        actor=actor,
        entity_type=entity_type or "",
        entity_id=entity_id or "",
        action=action,
        old_value=_json_safe(old_value or {}),
        new_value=_json_safe(new_value or {}),
        notes=notes,
    )


def get_policy_pack(code: str = DEFAULT_POLICY_PACK_CODE) -> PolicyPack:
    return PolicyPack.objects.get(code=code)


def get_active_policy_version(code: str = DEFAULT_POLICY_PACK_CODE) -> PolicyPackVersion | None:
    return (
        PolicyPackVersion.objects.select_related("policy_pack", "uploaded_by", "approved_by")
        .filter(policy_pack__code=code, status=PolicyPackVersion.STATUS_PUBLISHED, is_active=True)
        .first()
    )


def get_rule_group_bundle(policy_version: PolicyPackVersion, group_code: str) -> dict:
    group = RuleGroup.objects.get(code=group_code)
    definition = RuleDefinition.objects.get(group=group)
    values = list(
        RuleValue.objects.filter(policy_version=policy_version, rule_definition=definition).order_by(
            "display_order", "id"
        )
    )
    return {
        "group": group,
        "definition": definition,
        "schema": RULE_GROUP_REGISTRY[group_code],
        "values": values,
    }


def get_group_counts(policy_version: PolicyPackVersion) -> list[dict]:
    grouped = (
        RuleValue.objects.filter(policy_version=policy_version)
        .values("rule_definition__group__code", "rule_definition__group__label")
        .annotate(total=Count("id"), needs_review_count=Count("id", filter=Q(needs_review=True)))
        .order_by("rule_definition__group__sort_order")
    )
    return list(grouped)


@transaction.atomic
def clone_policy_version(*, source_version: PolicyPackVersion, actor, notes: str = "") -> PolicyPackVersion:
    max_version = (
        PolicyPackVersion.objects.filter(policy_pack=source_version.policy_pack)
        .order_by("-version_number")
        .values_list("version_number", flat=True)
        .first()
        or 0
    )
    cloned = PolicyPackVersion.objects.create(
        policy_pack=source_version.policy_pack,
        version_number=max_version + 1,
        status=PolicyPackVersion.STATUS_DRAFT,
        is_active=False,
        uploaded_by=actor,
        cloned_from=source_version,
        notes=notes or f"Cloned from version {source_version.version_number}.",
        changelog="Draft cloned for registrar updates.",
    )
    created_values: list[RuleValue] = []
    for value in source_version.rule_values.all().order_by("id"):
        created_values.append(
            RuleValue.objects.create(
                policy_version=cloned,
                rule_definition=value.rule_definition,
                scope_key=value.scope_key,
                scope_value=value.scope_value,
                specialization=value.specialization,
                from_level=value.from_level,
                to_level=value.to_level,
                numeric_value=value.numeric_value,
                decimal_value=value.decimal_value,
                text_value=value.text_value,
                boolean_value=value.boolean_value,
                json_value=deepcopy(value.json_value or {}),
                note=value.note,
                active=value.active,
                needs_review=value.needs_review,
                display_order=value.display_order,
            )
        )
    log_policy_audit(
        action=RuleAuditLog.ACTION_CLONED,
        actor=actor,
        policy_version=cloned,
        entity_type="policy_version",
        entity_id=str(cloned.pk),
        old_value={"source_version_id": source_version.pk},
        new_value={"cloned_version_id": cloned.pk, "rule_value_count": len(created_values)},
        notes=cloned.notes,
    )
    return cloned


@transaction.atomic
def publish_policy_version(*, version: PolicyPackVersion, actor, effective_from: date | None = None) -> PolicyPackVersion:
    if version.status == PolicyPackVersion.STATUS_ARCHIVED:
        raise ValueError("Archived policy versions cannot be published.")

    current_active = (
        PolicyPackVersion.objects.select_for_update()
        .filter(policy_pack=version.policy_pack, status=PolicyPackVersion.STATUS_PUBLISHED, is_active=True)
        .exclude(pk=version.pk)
        .first()
    )
    if current_active:
        old_snapshot = {
            "status": current_active.status,
            "is_active": current_active.is_active,
            "effective_to": str(current_active.effective_to) if current_active.effective_to else "",
        }
        current_active.status = PolicyPackVersion.STATUS_ARCHIVED
        current_active.is_active = False
        current_active.effective_to = effective_from or timezone.localdate()
        current_active.save(update_fields=["status", "is_active", "effective_to", "updated_at"])
        log_policy_audit(
            action=RuleAuditLog.ACTION_ARCHIVED,
            actor=actor,
            policy_version=current_active,
            entity_type="policy_version",
            entity_id=str(current_active.pk),
            old_value=old_snapshot,
            new_value={
                "status": current_active.status,
                "is_active": current_active.is_active,
                "effective_to": str(current_active.effective_to),
            },
            notes="Archived automatically when a newer policy version was published.",
        )

    old_version = {
        "status": version.status,
        "is_active": version.is_active,
        "effective_from": str(version.effective_from) if version.effective_from else "",
    }
    version.status = PolicyPackVersion.STATUS_PUBLISHED
    version.is_active = True
    version.effective_from = effective_from or version.effective_from or timezone.localdate()
    version.effective_to = None
    version.approved_by = actor
    version.save(update_fields=["status", "is_active", "effective_from", "effective_to", "approved_by", "updated_at"])
    log_policy_audit(
        action=RuleAuditLog.ACTION_PUBLISHED,
        actor=actor,
        policy_version=version,
        entity_type="policy_version",
        entity_id=str(version.pk),
        old_value=old_version,
        new_value={
            "status": version.status,
            "is_active": version.is_active,
            "effective_from": str(version.effective_from),
        },
        notes="Policy version published.",
    )
    return version


@transaction.atomic
def archive_policy_version(*, version: PolicyPackVersion, actor) -> PolicyPackVersion:
    old_version = {
        "status": version.status,
        "is_active": version.is_active,
        "effective_to": str(version.effective_to) if version.effective_to else "",
    }
    version.status = PolicyPackVersion.STATUS_ARCHIVED
    version.is_active = False
    version.effective_to = version.effective_to or timezone.localdate()
    version.save(update_fields=["status", "is_active", "effective_to", "updated_at"])
    log_policy_audit(
        action=RuleAuditLog.ACTION_ARCHIVED,
        actor=actor,
        policy_version=version,
        entity_type="policy_version",
        entity_id=str(version.pk),
        old_value=old_version,
        new_value={
            "status": version.status,
            "is_active": version.is_active,
            "effective_to": str(version.effective_to),
        },
        notes="Policy version archived by user action.",
    )
    return version


def upsert_rule_value_from_cleaned_data(
    *,
    policy_version: PolicyPackVersion,
    rule_definition: RuleDefinition,
    cleaned_data: dict,
    actor,
    instance: RuleValue | None = None,
) -> RuleValue:
    old_snapshot = serialize_rule_value(instance) if instance else {}
    payload = _json_safe(deepcopy(cleaned_data.get("json_payload", {})))
    if instance is None:
        instance = RuleValue(policy_version=policy_version, rule_definition=rule_definition)
        action = RuleAuditLog.ACTION_CREATED
    else:
        action = RuleAuditLog.ACTION_UPDATED

    instance.scope_key = cleaned_data.get("scope_key", "")
    instance.scope_value = cleaned_data.get("scope_value", "")
    instance.specialization = cleaned_data.get("specialization", "")
    instance.from_level = cleaned_data.get("from_level", "")
    instance.to_level = cleaned_data.get("to_level", "")
    instance.numeric_value = cleaned_data.get("numeric_value")
    instance.decimal_value = cleaned_data.get("decimal_value")
    instance.text_value = cleaned_data.get("text_value", "")
    instance.boolean_value = cleaned_data.get("boolean_value")
    instance.json_value = payload
    instance.note = cleaned_data.get("note", "")
    instance.active = bool(cleaned_data.get("active", True))
    instance.needs_review = bool(cleaned_data.get("needs_review", False))
    instance.display_order = cleaned_data.get("display_order") or 0
    instance.save()

    log_policy_audit(
        action=action,
        actor=actor,
        policy_version=policy_version,
        rule_value=instance,
        entity_type="rule_value",
        entity_id=str(instance.pk),
        old_value=old_snapshot,
        new_value=serialize_rule_value(instance),
        notes=instance.note,
    )
    return instance


def get_curriculum_plan(*, specialization: str, curriculum_version: str | None = None) -> CurriculumPlan | None:
    qs = CurriculumPlan.objects.prefetch_related("plan_courses__course").filter(specialization=specialization)
    if curriculum_version:
        return qs.filter(curriculum_version=curriculum_version).first()
    return qs.filter(active=True).order_by("-updated_at").first() or qs.order_by("-updated_at").first()


def get_specialization_curriculum_courses(*, specialization: str, curriculum_version: str | None = None):
    plan = get_curriculum_plan(specialization=specialization, curriculum_version=curriculum_version)
    if not plan:
        return None, []
    return plan, list(plan.plan_courses.select_related("course", "equivalent_course", "replacement_course"))


def get_active_rule_values(*, group_code: str, policy_version: PolicyPackVersion | None = None) -> list[RuleValue]:
    version = policy_version or get_active_policy_version()
    if not version:
        return []
    definition = RuleDefinition.objects.get(group__code=group_code)
    return list(
        RuleValue.objects.filter(policy_version=version, rule_definition=definition, active=True).order_by(
            "display_order", "id"
        )
    )


def get_human_rule_explanations(*, group_code: str, policy_version: PolicyPackVersion | None = None) -> list[str]:
    explanations: list[str] = []
    for rule_value in get_active_rule_values(group_code=group_code, policy_version=policy_version):
        payload = rule_value.json_value or {}
        pieces = [str(value) for value in payload.values() if value not in ("", None, False)]
        if rule_value.note:
            pieces.append(rule_value.note)
        explanations.append(" · ".join(pieces) or rule_value.rule_definition.label)
    return explanations


def ensure_course_advising_meta(course, *, actor=None) -> CourseAdvisingMeta:
    obj, created = CourseAdvisingMeta.objects.get_or_create(course=course)
    if created and actor:
        obj.updated_by = actor
        obj.save(update_fields=["updated_by", "updated_at"])
    return obj
