from django.db import migrations


PROBATION_SEED_ROW = {
    "scope_label": "General probation / at-risk monitoring",
    "applies_to_probation_students": True,
    "applies_to_at_risk_students": True,
    "applies_to_all_students": False,
    "probation_scope_code": "general_probation_monitoring",
    "undertaking_required": True,
    "undertaking_timing": "before_registration_finalization",
    "undertaking_note": "Guideline-based seed: undertaking is mandatory for probation students.",
    "special_follow_up_required": True,
    "monitoring_required": True,
    "monitoring_body": "student_progression_committee",
    "follow_up_note": "Guideline-based seed: students at risk / probation students are closely monitored by the Student Progression Committee.",
    "advisory_severity": "high",
    "escalation_required": False,
    "escalation_note": "Escalation is not automatically required by the seed rule, but manual escalation can still happen through normal advising actions when needed.",
    "note": "Guideline-based seed: undertaking is mandatory for probation students, and students at risk / probation students are closely monitored by the Student Progression Committee.",
    "display_order": 1,
    "active": True,
    "needs_review": False,
}


def reseed_probation_undertaking_rules(apps, schema_editor):
    RuleGroup = apps.get_model("advising", "RuleGroup")
    RuleDefinition = apps.get_model("advising", "RuleDefinition")
    RuleValue = apps.get_model("advising", "RuleValue")
    PolicyPackVersion = apps.get_model("advising", "PolicyPackVersion")

    group, _ = RuleGroup.objects.get_or_create(
        code="probation_undertaking",
        defaults={
            "label": "Probation & Undertakings",
            "description": "Defines undertaking, follow-up, monitoring, and escalation expectations for probation and at-risk students.",
            "sort_order": 7,
        },
    )
    if (
        group.label != "Probation & Undertakings"
        or group.description != "Defines undertaking, follow-up, monitoring, and escalation expectations for probation and at-risk students."
    ):
        group.label = "Probation & Undertakings"
        group.description = "Defines undertaking, follow-up, monitoring, and escalation expectations for probation and at-risk students."
        group.sort_order = group.sort_order or 7
        group.save(update_fields=["label", "description", "sort_order"])

    definition, _ = RuleDefinition.objects.get_or_create(
        code="PROBATION_UNDERTAKING_RULE",
        defaults={
            "group": group,
            "label": "Probation / undertaking rule",
            "description": group.description,
            "value_type": "MIXED",
            "supports_multiple_rows": True,
            "sort_order": 7,
        },
    )
    if definition.group_id != group.id:
        definition.group = group
        definition.save(update_fields=["group"])

    for version in PolicyPackVersion.objects.all():
        existing_rows = list(
            RuleValue.objects.filter(policy_version=version, rule_definition=definition).order_by("display_order", "id")
        )
        legacy_rows = [
            row for row in existing_rows
            if ((row.json_value or {}).get("scope_label") or row.scope_value) in {"General", "General probation / at-risk monitoring"}
        ]
        should_seed = not existing_rows or any(
            not (row.json_value or {}).get("monitoring_body")
            for row in existing_rows
        )
        if not should_seed and existing_rows:
            scope_labels = {(row.json_value or {}).get("scope_label") or row.scope_value for row in existing_rows}
            should_seed = PROBATION_SEED_ROW["scope_label"] not in scope_labels

        if not should_seed:
            continue

        for row in existing_rows:
            row.delete()

        RuleValue.objects.update_or_create(
            policy_version=version,
            rule_definition=definition,
            display_order=PROBATION_SEED_ROW["display_order"],
            defaults={
                "scope_key": "scope_label",
                "scope_value": PROBATION_SEED_ROW["scope_label"],
                "text_value": PROBATION_SEED_ROW["undertaking_note"],
                "boolean_value": PROBATION_SEED_ROW["undertaking_required"],
                "json_value": PROBATION_SEED_ROW,
                "note": PROBATION_SEED_ROW["note"],
                "active": PROBATION_SEED_ROW["active"],
                "needs_review": PROBATION_SEED_ROW["needs_review"],
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0015_reseed_withdrawal_rules"),
    ]

    operations = [
        migrations.RunPython(reseed_probation_undertaking_rules, migrations.RunPython.noop),
    ]
