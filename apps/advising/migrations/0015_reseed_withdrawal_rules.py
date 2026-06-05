from django.db import migrations


WITHDRAWAL_SEED_ROWS = [
    {
        "level_or_scope": "Diploma",
        "maximum_withdrawals_allowed": 2,
        "limit_basis": "current_level",
        "special_scope_code": "",
        "withdrawal_deadline_week": 8,
        "applies_in_fall": True,
        "applies_in_spring": True,
        "applies_in_summer": False,
        "mixed_level_lower_course_withdrawal_blocked": False,
        "restriction_note": "Standard Diploma withdrawal ceiling applies within the current level. Mixed-level lower-course restrictions should be enforced only if separately triggered by policy evaluation.",
        "approval_mode": "ADVISOR_ONLY",
        "approval_note": "Advisor documents the withdrawal and escalates only when another policy rule requires manual review.",
        "note": "Guideline-based seed: Diploma students may withdraw up to 2 times at the current level, only through week 8 in Fall and Spring.",
        "display_order": 1,
        "active": True,
        "needs_review": False,
    },
    {
        "level_or_scope": "Advanced Diploma",
        "maximum_withdrawals_allowed": 1,
        "limit_basis": "current_level",
        "special_scope_code": "",
        "withdrawal_deadline_week": 8,
        "applies_in_fall": True,
        "applies_in_spring": True,
        "applies_in_summer": False,
        "mixed_level_lower_course_withdrawal_blocked": False,
        "restriction_note": "Standard Advanced Diploma withdrawal ceiling applies within the current level. Mixed-level lower-course restrictions should be enforced only if separately triggered by policy evaluation.",
        "approval_mode": "ADVISOR_ONLY",
        "approval_note": "Advisor documents the withdrawal and escalates only when another policy rule requires manual review.",
        "note": "Guideline-based seed: Advanced Diploma students may withdraw 1 time at the current level, only through week 8 in Fall and Spring.",
        "display_order": 2,
        "active": True,
        "needs_review": False,
    },
    {
        "level_or_scope": "Bachelor",
        "maximum_withdrawals_allowed": 1,
        "limit_basis": "current_level",
        "special_scope_code": "",
        "withdrawal_deadline_week": 8,
        "applies_in_fall": True,
        "applies_in_spring": True,
        "applies_in_summer": False,
        "mixed_level_lower_course_withdrawal_blocked": False,
        "restriction_note": "Standard Bachelor withdrawal ceiling applies within the current level unless a special scope such as Bachelor-entry only applies.",
        "approval_mode": "ADVISOR_ONLY",
        "approval_note": "Advisor documents the withdrawal and escalates only when another policy rule requires manual review.",
        "note": "Guideline-based seed: Bachelor students may withdraw 1 time at the current level, only through week 8 in Fall and Spring.",
        "display_order": 3,
        "active": True,
        "needs_review": False,
    },
    {
        "level_or_scope": "Bachelor-entry only",
        "maximum_withdrawals_allowed": 4,
        "limit_basis": "cumulative_university_total",
        "special_scope_code": "bachelor_entry_only",
        "withdrawal_deadline_week": 8,
        "applies_in_fall": True,
        "applies_in_spring": True,
        "applies_in_summer": False,
        "mixed_level_lower_course_withdrawal_blocked": True,
        "restriction_note": "If a newly joined mixed-level case is identified and the withdrawal request targets the lower-level mixed course, that lower-level course should be blocked from withdrawal.",
        "approval_mode": "ESCALATION_REQUIRED",
        "approval_note": "Bachelor-entry only withdrawal requests should be documented carefully because the cumulative university-total ceiling spans the student's period of study.",
        "note": "Guideline-based seed: Bachelor-entry only students may withdraw up to 4 times during their study at the university, only through week 8 in Fall and Spring.",
        "display_order": 4,
        "active": True,
        "needs_review": False,
    },
]


def reseed_withdrawal_rules(apps, schema_editor):
    RuleGroup = apps.get_model("advising", "RuleGroup")
    RuleDefinition = apps.get_model("advising", "RuleDefinition")
    RuleValue = apps.get_model("advising", "RuleValue")
    PolicyPackVersion = apps.get_model("advising", "PolicyPackVersion")

    group, _ = RuleGroup.objects.get_or_create(
        code="withdrawal",
        defaults={
            "label": "Withdrawals",
            "description": "Withdrawal ceilings, semester applicability, mixed-level restrictions, and advisory approval notes by level or scope.",
            "sort_order": 4,
        },
    )
    if (
        group.label != "Withdrawals"
        or group.description != "Withdrawal ceilings, semester applicability, mixed-level restrictions, and advisory approval notes by level or scope."
    ):
        group.label = "Withdrawals"
        group.description = "Withdrawal ceilings, semester applicability, mixed-level restrictions, and advisory approval notes by level or scope."
        group.sort_order = group.sort_order or 4
        group.save(update_fields=["label", "description", "sort_order"])

    definition, _ = RuleDefinition.objects.get_or_create(
        code="WITHDRAWAL_RULE",
        defaults={
            "group": group,
            "label": "Withdrawal rule",
            "description": group.description,
            "value_type": "MIXED",
            "supports_multiple_rows": True,
            "sort_order": 4,
        },
    )
    if definition.group_id != group.id:
        definition.group = group
        definition.save(update_fields=["group"])

    expected_scopes = {row["level_or_scope"] for row in WITHDRAWAL_SEED_ROWS}
    for version in PolicyPackVersion.objects.all():
        existing_rows = list(
            RuleValue.objects.filter(policy_version=version, rule_definition=definition).order_by("display_order", "id")
        )
        existing_scopes = {(row.json_value or {}).get("level_or_scope") or row.scope_value for row in existing_rows}
        legacy_rows = [
            row for row in existing_rows
            if ((row.json_value or {}).get("level_or_scope") or row.scope_value) == "General"
        ]

        should_seed = not existing_rows or legacy_rows or not expected_scopes.issubset(existing_scopes)
        if not should_seed:
            continue

        for row in legacy_rows:
            row.delete()

        for row in RuleValue.objects.filter(policy_version=version, rule_definition=definition):
            scope = (row.json_value or {}).get("level_or_scope") or row.scope_value
            if scope not in expected_scopes:
                row.delete()

        for seed_row in WITHDRAWAL_SEED_ROWS:
            rule_value, _ = RuleValue.objects.update_or_create(
                policy_version=version,
                rule_definition=definition,
                display_order=seed_row["display_order"],
                defaults={
                    "scope_key": "level_or_scope",
                    "scope_value": seed_row["level_or_scope"],
                    "numeric_value": seed_row["maximum_withdrawals_allowed"],
                    "text_value": seed_row["restriction_note"],
                    "boolean_value": seed_row["mixed_level_lower_course_withdrawal_blocked"],
                    "json_value": seed_row,
                    "note": seed_row["note"],
                    "active": seed_row["active"],
                    "needs_review": seed_row["needs_review"],
                },
            )
            RuleValue.objects.filter(
                policy_version=version,
                rule_definition=definition,
                scope_value=seed_row["level_or_scope"],
            ).exclude(pk=rule_value.pk).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0014_reseed_level_mixing_rules"),
    ]

    operations = [
        migrations.RunPython(reseed_withdrawal_rules, migrations.RunPython.noop),
    ]
