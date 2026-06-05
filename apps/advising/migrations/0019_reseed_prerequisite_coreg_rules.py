from django.db import migrations


PREREQUISITE_COREG_SEED_ROW = {
    "scope_label": "General",
    "same_semester_prerequisite_exception_allowed": True,
    "prerequisite_must_have_been_attempted_before": True,
    "prerequisite_must_be_failed_or_not_passed": True,
    "applies_to_all_courses": True,
    "applies_to_tagged_courses_only": False,
    "exception_note": "Guideline-based seed: same-semester prerequisite study is allowed only when the prerequisite was already studied before and the student did not pass it.",
    "theory_practical_pairing_required": True,
    "pairing_enforcement_mode": "soft_warning",
    "pairing_note": "Guideline-based seed: advisors should advise the practical together with the corresponding theory wherever pairing metadata exists.",
    "special_approval_required": True,
    "approval_scope": "both",
    "approval_route_label": "Advisor escalation / HoU-HoS operational approval path",
    "escalation_note": "Operational approval ownership may change, so the route remains editable in policy.",
    "block_invalid_prerequisite_selection": True,
    "warn_on_missing_theory_practical_pair": True,
    "allow_registrar_override": True,
    "note": "Guideline-based seed: same-semester prerequisite is allowed only if the prerequisite was already studied and not passed; practical should be advised with its corresponding theory wherever applicable; operational approval/escalation may still be required and remains editable.",
    "display_order": 1,
    "active": True,
    "needs_review": False,
}


def reseed_prerequisite_coreg_rules(apps, schema_editor):
    RuleGroup = apps.get_model("advising", "RuleGroup")
    RuleDefinition = apps.get_model("advising", "RuleDefinition")
    RuleValue = apps.get_model("advising", "RuleValue")
    PolicyPackVersion = apps.get_model("advising", "PolicyPackVersion")

    group, _ = RuleGroup.objects.get_or_create(
        code="prerequisite_coreg",
        defaults={
            "label": "Prerequisites & Co-registration",
            "description": "Controls same-semester prerequisite exceptions, theory/practical pairing expectations, and editable approval routes.",
            "sort_order": 6,
        },
    )
    if (
        group.label != "Prerequisites & Co-registration"
        or group.description != "Controls same-semester prerequisite exceptions, theory/practical pairing expectations, and editable approval routes."
    ):
        group.label = "Prerequisites & Co-registration"
        group.description = "Controls same-semester prerequisite exceptions, theory/practical pairing expectations, and editable approval routes."
        group.sort_order = group.sort_order or 6
        group.save(update_fields=["label", "description", "sort_order"])

    definition, _ = RuleDefinition.objects.get_or_create(
        code="PREREQUISITE_COREG_RULE",
        defaults={
            "group": group,
            "label": "Prerequisite / co-registration rule",
            "description": group.description,
            "value_type": "MIXED",
            "supports_multiple_rows": True,
            "sort_order": 6,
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
            "prerequisite_must_have_been_attempted_before" not in (row.json_value or {})
            or "pairing_enforcement_mode" not in (row.json_value or {})
            for row in existing_rows
        )
        if not should_seed and existing_rows:
            scope_labels = {(row.json_value or {}).get("scope_label") or row.scope_value for row in existing_rows}
            should_seed = PREREQUISITE_COREG_SEED_ROW["scope_label"] not in scope_labels

        if not should_seed:
            continue

        for row in existing_rows:
            row.delete()

        RuleValue.objects.update_or_create(
            policy_version=version,
            rule_definition=definition,
            display_order=PREREQUISITE_COREG_SEED_ROW["display_order"],
            defaults={
                "scope_key": "scope_label",
                "scope_value": PREREQUISITE_COREG_SEED_ROW["scope_label"],
                "boolean_value": PREREQUISITE_COREG_SEED_ROW["same_semester_prerequisite_exception_allowed"],
                "text_value": PREREQUISITE_COREG_SEED_ROW["exception_note"],
                "json_value": PREREQUISITE_COREG_SEED_ROW,
                "note": PREREQUISITE_COREG_SEED_ROW["note"],
                "active": PREREQUISITE_COREG_SEED_ROW["active"],
                "needs_review": PREREQUISITE_COREG_SEED_ROW["needs_review"],
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0018_courseadvisingmeta_pairing_role"),
    ]

    operations = [
        migrations.RunPython(reseed_prerequisite_coreg_rules, migrations.RunPython.noop),
    ]
