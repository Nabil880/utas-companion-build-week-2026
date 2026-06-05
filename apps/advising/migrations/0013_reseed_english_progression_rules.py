from django.db import migrations


ENGLISH_PROGRESS_SEED_ROWS = [
    {
        "scope_label": "Diploma to Advanced Diploma",
        "current_level": "DIPLOMA",
        "target_level": "ADVANCED_DIPLOMA",
        "rule_kind": "progression",
        "minimum_earned_credit_hours": 60,
        "gpa_basis": "level_cgpa",
        "minimum_gpa": 2.5,
        "english_required": True,
        "english_requirement_type": "either",
        "english_operator": "IELTS_OR_FDL4",
        "minimum_ielts_score": None,
        "minimum_fdl4_score": None,
        "eligibility_note": "Guideline-based seed: Diploma to Advanced Diploma requires 60 earned credit hours and level CGPA >= 2.5. English evidence is required, but exact IELTS/FDL4 threshold still needs registrar confirmation.",
        "display_order": 1,
        "active": True,
        "needs_review": True,
    },
    {
        "scope_label": "Advanced Diploma to Bachelor",
        "current_level": "ADVANCED_DIPLOMA",
        "target_level": "BACHELOR",
        "rule_kind": "progression",
        "minimum_earned_credit_hours": 90,
        "gpa_basis": "level_cgpa",
        "minimum_gpa": 2.75,
        "english_required": True,
        "english_requirement_type": "either",
        "english_operator": "IELTS_OR_FDL4",
        "minimum_ielts_score": None,
        "minimum_fdl4_score": None,
        "eligibility_note": "Guideline-based seed: Advanced Diploma to Bachelor requires 90 earned credit hours and level CGPA >= 2.75. English evidence is required, but exact IELTS/FDL4 threshold still needs registrar confirmation.",
        "display_order": 2,
        "active": True,
        "needs_review": True,
    },
    {
        "scope_label": "Bachelor completion",
        "current_level": "BACHELOR",
        "target_level": "",
        "rule_kind": "completion",
        "minimum_earned_credit_hours": 120,
        "gpa_basis": "overall_cgpa",
        "minimum_gpa": 2.0,
        "english_required": False,
        "english_requirement_type": "none",
        "english_operator": "NONE",
        "minimum_ielts_score": None,
        "minimum_fdl4_score": None,
        "eligibility_note": "Guideline-based seed: Bachelor level requires 120 earned credit hours and overall cumulative GPA >= 2.00.",
        "display_order": 3,
        "active": True,
        "needs_review": False,
    },
]


def reseed_english_progression(apps, schema_editor):
    RuleGroup = apps.get_model("advising", "RuleGroup")
    RuleDefinition = apps.get_model("advising", "RuleDefinition")
    RuleValue = apps.get_model("advising", "RuleValue")
    PolicyPackVersion = apps.get_model("advising", "PolicyPackVersion")

    group, _ = RuleGroup.objects.get_or_create(
        code="english_progression",
        defaults={
            "label": "English & Progression",
            "description": "Level-aware progression and completion requirements tied to earned credits, GPA basis, and English evidence.",
            "sort_order": 1,
        },
    )
    if group.label != "English & Progression" or group.description != "Level-aware progression and completion requirements tied to earned credits, GPA basis, and English evidence.":
        group.label = "English & Progression"
        group.description = "Level-aware progression and completion requirements tied to earned credits, GPA basis, and English evidence."
        group.sort_order = group.sort_order or 1
        group.save(update_fields=["label", "description", "sort_order"])

    definition, _ = RuleDefinition.objects.get_or_create(
        code="ENGLISH_PROGRESSION_RULE",
        defaults={
            "group": group,
            "label": "English and progression rule",
            "description": group.description,
            "value_type": "MIXED",
            "supports_multiple_rows": True,
            "sort_order": 1,
        },
    )
    if definition.group_id != group.id:
        definition.group = group
        definition.save(update_fields=["group"])

    for version in PolicyPackVersion.objects.all():
        existing_rows = list(
            RuleValue.objects.filter(policy_version=version, rule_definition=definition).order_by("display_order", "id")
        )
        generic_rows = [
            row for row in existing_rows
            if (row.json_value or {}).get("scope_label") == "General progression" or row.scope_value == "General progression"
        ]
        seeded_scope_labels = {row["scope_label"] for row in ENGLISH_PROGRESS_SEED_ROWS}
        existing_scope_labels = {(row.json_value or {}).get("scope_label") for row in existing_rows}

        should_seed = not existing_rows or generic_rows or not seeded_scope_labels.issubset(existing_scope_labels)
        if not should_seed:
            continue

        for row in generic_rows:
            row.delete()

        for seed_row in ENGLISH_PROGRESS_SEED_ROWS:
            rule_value, _ = RuleValue.objects.update_or_create(
                policy_version=version,
                rule_definition=definition,
                display_order=seed_row["display_order"],
                defaults={
                    "scope_key": "scope_label",
                    "scope_value": seed_row["scope_label"],
                    "from_level": seed_row["current_level"],
                    "to_level": seed_row["target_level"],
                    "numeric_value": seed_row["minimum_earned_credit_hours"],
                    "decimal_value": seed_row["minimum_gpa"],
                    "text_value": seed_row["eligibility_note"],
                    "boolean_value": seed_row["english_required"],
                    "json_value": seed_row,
                    "note": seed_row["eligibility_note"],
                    "active": seed_row["active"],
                    "needs_review": seed_row["needs_review"],
                },
            )
            # Remove stale duplicates with same scope label but different ids/display order.
            RuleValue.objects.filter(
                policy_version=version,
                rule_definition=definition,
                scope_value=seed_row["scope_label"],
            ).exclude(pk=rule_value.pk).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0012_advisingstudentprofile_intake_fields"),
    ]

    operations = [
        migrations.RunPython(reseed_english_progression, migrations.RunPython.noop),
    ]
