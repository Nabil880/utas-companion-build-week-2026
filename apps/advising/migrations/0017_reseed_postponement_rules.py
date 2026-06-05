from django.db import migrations


POSTPONEMENT_SEED_ROW = {
    "level_or_scope": "General",
    "maximum_standard_postponements": 2,
    "allows_consecutive_postponements": True,
    "allows_nonconsecutive_postponements": True,
    "limit_basis": "university_period_total",
    "postponement_deadline_week": 10,
    "applies_in_fall": True,
    "applies_in_spring": True,
    "applies_in_summer": False,
    "exceptional_third_postponement_allowed": True,
    "exceptional_circumstances_required": True,
    "exceptional_approval_body": "branch_council",
    "allowance_paid_during_postponement": False,
    "next_semester_status_update_required": True,
    "counts_toward_maximum_study_duration": True,
    "operational_note": "Guideline-based seed: postponement is allowed during the first 10 weeks. Two postponements may be connected or separate. No allowance is paid during postponement, the student must update status in the next semester, and the postponement period counts toward maximum study duration.",
    "approval_note": "Guideline-based seed: a third postponement may be requested only in exceptional circumstances and is considered by the Branch Council.",
    "restriction_note": "Summer is not assumed to follow the same default postponement rule unless the registrar updates this policy row.",
    "note": "Guideline-based seed: students may postpone during the first 10 weeks; two postponements are allowed across the university study period whether connected or separate; a third postponement requires exceptional circumstances and Branch Council consideration; no allowance is paid; next-semester status must be updated; postponement counts toward maximum study duration.",
    "display_order": 1,
    "active": True,
    "needs_review": False,
}


def reseed_postponement_rules(apps, schema_editor):
    RuleGroup = apps.get_model("advising", "RuleGroup")
    RuleDefinition = apps.get_model("advising", "RuleDefinition")
    RuleValue = apps.get_model("advising", "RuleValue")
    PolicyPackVersion = apps.get_model("advising", "PolicyPackVersion")

    group, _ = RuleGroup.objects.get_or_create(
        code="postponement",
        defaults={
            "label": "Postponements",
            "description": "Editable postponement limits, deadlines, exceptional routes, and operational conditions.",
            "sort_order": 9,
        },
    )
    if (
        group.label != "Postponements"
        or group.description != "Editable postponement limits, deadlines, exceptional routes, and operational conditions."
    ):
        group.label = "Postponements"
        group.description = "Editable postponement limits, deadlines, exceptional routes, and operational conditions."
        group.sort_order = group.sort_order or 9
        group.save(update_fields=["label", "description", "sort_order"])

    definition, _ = RuleDefinition.objects.get_or_create(
        code="POSTPONEMENT_RULE",
        defaults={
            "group": group,
            "label": "Postponement rule",
            "description": group.description,
            "value_type": "MIXED",
            "supports_multiple_rows": True,
            "sort_order": 9,
        },
    )
    if definition.group_id != group.id:
        definition.group = group
        definition.save(update_fields=["group"])

    for version in PolicyPackVersion.objects.all():
        existing_rows = list(
            RuleValue.objects.filter(policy_version=version, rule_definition=definition).order_by("display_order", "id")
        )
        should_seed = not existing_rows or any(
            "maximum_standard_postponements" not in (row.json_value or {})
            or "postponement_deadline_week" not in (row.json_value or {})
            for row in existing_rows
        )
        if not should_seed and existing_rows:
            scope_labels = {(row.json_value or {}).get("level_or_scope") or row.scope_value for row in existing_rows}
            should_seed = POSTPONEMENT_SEED_ROW["level_or_scope"] not in scope_labels

        if not should_seed:
            continue

        for row in existing_rows:
            row.delete()

        RuleValue.objects.update_or_create(
            policy_version=version,
            rule_definition=definition,
            display_order=POSTPONEMENT_SEED_ROW["display_order"],
            defaults={
                "scope_key": "level_or_scope",
                "scope_value": POSTPONEMENT_SEED_ROW["level_or_scope"],
                "numeric_value": POSTPONEMENT_SEED_ROW["maximum_standard_postponements"],
                "boolean_value": POSTPONEMENT_SEED_ROW["allows_consecutive_postponements"],
                "text_value": POSTPONEMENT_SEED_ROW["operational_note"],
                "json_value": POSTPONEMENT_SEED_ROW,
                "note": POSTPONEMENT_SEED_ROW["note"],
                "active": POSTPONEMENT_SEED_ROW["active"],
                "needs_review": POSTPONEMENT_SEED_ROW["needs_review"],
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0016_reseed_probation_undertaking_rules"),
    ]

    operations = [
        migrations.RunPython(reseed_postponement_rules, migrations.RunPython.noop),
    ]
