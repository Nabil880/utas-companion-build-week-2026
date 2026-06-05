from django.db import migrations


LEVEL_MIXING_SEED_ROWS = [
    {
        "scope_label": "DSY + Advanced Diploma mixing",
        "intake_scope": "both",
        "from_level": "DSY",
        "to_level": "ADVANCED_DIPLOMA",
        "allowed": True,
        "max_mix_count_per_student": 1,
        "minimum_gpa": 2.5,
        "gpa_basis": "level_cgpa",
        "english_required": True,
        "english_requirement_type": "either",
        "english_operator": "IELTS_OR_FDL4",
        "minimum_ielts_score": None,
        "minimum_fdl4_score": None,
        "undertaking_required": True,
        "lower_level_course_withdrawal_allowed": False,
        "lower_level_definition": "from_level",
        "advisory_note": "Guideline-based seed: old and new students may mix DSY + Advanced Diploma one time only. Required CGPA and English evidence are mandatory. Undertaking is required. Lower-level mixed course cannot be withdrawn.",
        "note": "Seeded from UTAS advising guideline. English threshold values still need registrar confirmation.",
        "display_order": 1,
        "active": True,
        "needs_review": True,
    },
    {
        "scope_label": "Advanced Diploma + Bachelor mixing",
        "intake_scope": "both",
        "from_level": "ADVANCED_DIPLOMA",
        "to_level": "BACHELOR",
        "allowed": True,
        "max_mix_count_per_student": 1,
        "minimum_gpa": 2.75,
        "gpa_basis": "level_cgpa",
        "english_required": True,
        "english_requirement_type": "either",
        "english_operator": "IELTS_OR_FDL4",
        "minimum_ielts_score": None,
        "minimum_fdl4_score": None,
        "undertaking_required": True,
        "lower_level_course_withdrawal_allowed": False,
        "lower_level_definition": "from_level",
        "advisory_note": "Guideline-based seed: old and new students may mix Advanced Diploma + Bachelor one time only. Required CGPA and English evidence are mandatory. Undertaking is required. Lower-level mixed course cannot be withdrawn.",
        "note": "Seeded from UTAS advising guideline. English threshold values still need registrar confirmation.",
        "display_order": 2,
        "active": True,
        "needs_review": True,
    },
]


def reseed_level_mixing(apps, schema_editor):
    RuleGroup = apps.get_model("advising", "RuleGroup")
    RuleDefinition = apps.get_model("advising", "RuleDefinition")
    RuleValue = apps.get_model("advising", "RuleValue")
    PolicyPackVersion = apps.get_model("advising", "PolicyPackVersion")

    group, _ = RuleGroup.objects.get_or_create(
        code="level_mixing",
        defaults={
            "label": "Level Mixing",
            "description": "Level-aware mixing permissions, thresholds, and restrictions for specific progression pairs.",
            "sort_order": 2,
        },
    )
    if (
        group.label != "Level Mixing"
        or group.description != "Level-aware mixing permissions, thresholds, and restrictions for specific progression pairs."
    ):
        group.label = "Level Mixing"
        group.description = "Level-aware mixing permissions, thresholds, and restrictions for specific progression pairs."
        group.sort_order = group.sort_order or 2
        group.save(update_fields=["label", "description", "sort_order"])

    definition, _ = RuleDefinition.objects.get_or_create(
        code="LEVEL_MIXING_RULE",
        defaults={
            "group": group,
            "label": "Level mixing rule",
            "description": group.description,
            "value_type": "MIXED",
            "supports_multiple_rows": True,
            "sort_order": 2,
        },
    )
    if definition.group_id != group.id:
        definition.group = group
        definition.save(update_fields=["group"])

    expected_pairs = {(row["from_level"], row["to_level"]) for row in LEVEL_MIXING_SEED_ROWS}
    expected_scope_labels = {row["scope_label"] for row in LEVEL_MIXING_SEED_ROWS}

    for version in PolicyPackVersion.objects.all():
        existing_rows = list(
            RuleValue.objects.filter(policy_version=version, rule_definition=definition).order_by("display_order", "id")
        )
        existing_pairs = {(row.from_level, row.to_level) for row in existing_rows}
        existing_scope_labels = {(row.json_value or {}).get("scope_label") for row in existing_rows}
        legacy_placeholder_rows = [
            row
            for row in existing_rows
            if (
                (row.from_level, row.to_level) == ("DIPLOMA", "ADVANCED_DIPLOMA")
                or (row.json_value or {}).get("scope_label") in {"Diploma -> Advanced Diploma", "Diploma to Advanced Diploma"}
            )
        ]

        should_seed = (
            not existing_rows
            or legacy_placeholder_rows
            or expected_pairs != existing_pairs
            or not expected_scope_labels.issubset(existing_scope_labels)
        )
        if not should_seed:
            continue

        for row in legacy_placeholder_rows:
            row.delete()

        for row in RuleValue.objects.filter(policy_version=version, rule_definition=definition):
            pair = (row.from_level, row.to_level)
            scope_label = (row.json_value or {}).get("scope_label")
            if pair not in expected_pairs and scope_label not in expected_scope_labels:
                row.delete()

        for seed_row in LEVEL_MIXING_SEED_ROWS:
            rule_value, _ = RuleValue.objects.update_or_create(
                policy_version=version,
                rule_definition=definition,
                display_order=seed_row["display_order"],
                defaults={
                    "scope_key": "scope_label",
                    "scope_value": seed_row["scope_label"],
                    "from_level": seed_row["from_level"],
                    "to_level": seed_row["to_level"],
                    "numeric_value": seed_row["max_mix_count_per_student"],
                    "decimal_value": seed_row["minimum_gpa"],
                    "text_value": seed_row["advisory_note"],
                    "boolean_value": seed_row["allowed"],
                    "json_value": seed_row,
                    "note": seed_row["note"],
                    "active": seed_row["active"],
                    "needs_review": seed_row["needs_review"],
                },
            )
            RuleValue.objects.filter(
                policy_version=version,
                rule_definition=definition,
                scope_value=seed_row["scope_label"],
            ).exclude(pk=rule_value.pk).delete()
            RuleValue.objects.filter(
                policy_version=version,
                rule_definition=definition,
                from_level=seed_row["from_level"],
                to_level=seed_row["to_level"],
            ).exclude(pk=rule_value.pk).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0013_reseed_english_progression_rules"),
    ]

    operations = [
        migrations.RunPython(reseed_level_mixing, migrations.RunPython.noop),
    ]
