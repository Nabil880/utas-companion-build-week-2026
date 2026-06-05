# Generated manually for seeded advising policy data.

from django.db import migrations
from django.utils import timezone


PACK_CODE = "UTAS_ADVISING_POLICY"


RULE_GROUPS = [
    (
        "english_progression",
        "English & Progression",
        "Editable progression requirements tied to GPA, credit, and English evidence.",
        "ENGLISH_PROGRESSION_RULE",
        "English and progression rule",
        [
            {
                "scope_label": "General progression",
                "eligibility_note": "Seeded from current UTAS advising guidance topics. Registrar confirmation is required for the exact credit, GPA, and English thresholds.",
                "needs_review": True,
            }
        ],
    ),
    (
        "level_mixing",
        "Level Mixing",
        "Controls when advisees may mix courses between progression levels.",
        "LEVEL_MIXING_RULE",
        "Level mixing rule",
        [
            {
                "from_level": "DIPLOMA",
                "to_level": "ADVANCED_DIPLOMA",
                "note": "Transition seeded from the advising guidance prompt. Registrar confirmation required for permission and thresholds.",
                "needs_review": True,
            },
            {
                "from_level": "DSY",
                "to_level": "ADVANCED_DIPLOMA",
                "note": "Transition seeded from the advising guidance prompt. Registrar confirmation required for permission and thresholds.",
                "needs_review": True,
            },
            {
                "from_level": "ADVANCED_DIPLOMA",
                "to_level": "BACHELOR",
                "note": "Transition seeded from the advising guidance prompt. Registrar confirmation required for permission and thresholds.",
                "needs_review": True,
            },
        ],
    ),
    (
        "study_duration",
        "Study Duration",
        "Maximum study duration and escalation markers by level.",
        "STUDY_DURATION_RULE",
        "Study duration rule",
        [
            {"level": "DIPLOMA", "note": "Threshold requires registrar confirmation from the current UTAS advising guidelines.", "needs_review": True},
            {"level": "ADVANCED_DIPLOMA", "note": "Threshold requires registrar confirmation from the current UTAS advising guidelines.", "needs_review": True},
            {"level": "BACHELOR", "note": "Threshold requires registrar confirmation from the current UTAS advising guidelines.", "needs_review": True},
        ],
    ),
    (
        "withdrawal",
        "Withdrawals",
        "Withdrawal ceilings and escalation expectations by level or scope.",
        "WITHDRAWAL_RULE",
        "Withdrawal rule",
        [
            {
                "level_or_scope": "General",
                "note": "Seeded from advising guideline topics. Registrar review is still required for the permitted withdrawal count and escalation path.",
                "needs_review": True,
            }
        ],
    ),
    (
        "postponement",
        "Postponements",
        "Postponement constraints by level or scope.",
        "POSTPONEMENT_RULE",
        "Postponement rule",
        [
            {
                "level_or_scope": "General",
                "note": "Seeded from advising guideline topics. Registrar review is required to confirm the allowed postponements and conditions.",
                "needs_review": True,
            }
        ],
    ),
    (
        "prerequisite_coreg",
        "Prerequisites & Co-registration",
        "Controls same-semester exceptions, theory/practical expectations, and approval needs.",
        "PREREQUISITE_COREG_RULE",
        "Prerequisite / co-registration rule",
        [
            {
                "scope_label": "General",
                "note": "Seeded from advising guideline topics. Registrar review is required to confirm exceptions, pairing rules, and approvals.",
                "needs_review": True,
            }
        ],
    ),
    (
        "probation_undertaking",
        "Probation & Undertakings",
        "Flags whether probation undertakings and follow-up are required.",
        "PROBATION_UNDERTAKING_RULE",
        "Probation / undertaking rule",
        [
            {
                "scope_label": "General",
                "note": "Seeded from advising guideline topics. Registrar review is required to confirm the undertaking and follow-up expectations.",
                "needs_review": True,
            }
        ],
    ),
    (
        "repeat_to_improve",
        "Repeat to Improve",
        "Captures whether passed courses may be repeated and what approvals are needed.",
        "REPEAT_TO_IMPROVE_RULE",
        "Repeat-to-improve rule",
        [
            {
                "scope_label": "General",
                "note": "Seeded from advising guideline topics. Registrar review is required to confirm if repeat-to-improve is permitted and how approval works.",
                "needs_review": True,
            }
        ],
    ),
    (
        "uncategorized_notes",
        "Needs Review",
        "Guidance items that need registrar review because they do not yet fit a structured rule group.",
        "UNCATEGORIZED_ADVISORY_NOTE",
        "Uncategorized advisory note",
        [
            {
                "title": "Guideline follow-up required",
                "note": "Seeded policy items were created from the current advising guidance topics and implementation brief. Registrar review is required for any numeric threshold not explicitly confirmed in the available source material.",
                "needs_review": True,
            }
        ],
    ),
]


def seed_policy_pack(apps, schema_editor):
    PolicyPack = apps.get_model("advising", "PolicyPack")
    PolicyPackVersion = apps.get_model("advising", "PolicyPackVersion")
    RuleGroup = apps.get_model("advising", "RuleGroup")
    RuleDefinition = apps.get_model("advising", "RuleDefinition")
    RuleValue = apps.get_model("advising", "RuleValue")
    RuleAuditLog = apps.get_model("advising", "RuleAuditLog")

    policy_pack, _ = PolicyPack.objects.get_or_create(
        code=PACK_CODE,
        defaults={
            "name": "UTAS Academic Advising Policy",
            "description": "Versioned advising policy and curriculum support for registrar-managed rules.",
        },
    )

    version, created = PolicyPackVersion.objects.get_or_create(
        policy_pack=policy_pack,
        version_number=1,
        defaults={
            "status": "PUBLISHED",
            "is_active": True,
            "effective_from": timezone.localdate(),
            "notes": "Seeded from the current UTAS advising guideline topics. Values that were not safely inferable were created with needs_review = true.",
            "changelog": "Initial policy seed created by migration.",
        },
    )
    if not created:
        version.status = "PUBLISHED"
        version.is_active = True
        version.effective_from = version.effective_from or timezone.localdate()
        version.save(update_fields=["status", "is_active", "effective_from", "updated_at"])

    review_needed = 0
    for sort_order, entry in enumerate(RULE_GROUPS, start=1):
        group_code, label, description, definition_code, definition_label, rows = entry
        group, _ = RuleGroup.objects.get_or_create(
            code=group_code,
            defaults={
                "label": label,
                "description": description,
                "sort_order": sort_order,
            },
        )
        definition, _ = RuleDefinition.objects.get_or_create(
            code=definition_code,
            defaults={
                "group": group,
                "label": definition_label,
                "description": description,
                "value_type": "MIXED",
                "supports_multiple_rows": True,
                "sort_order": sort_order,
            },
        )
        if definition.group_id != group.id:
            definition.group = group
            definition.save(update_fields=["group"])

        for display_order, row in enumerate(rows, start=1):
            note = row.get("note") or row.get("eligibility_note") or ""
            obj, created_row = RuleValue.objects.get_or_create(
                policy_version=version,
                rule_definition=definition,
                display_order=display_order,
                defaults={
                    "scope_key": "seed",
                    "scope_value": row.get("scope_label") or row.get("level_or_scope") or row.get("level") or "",
                    "from_level": row.get("from_level", ""),
                    "to_level": row.get("to_level", ""),
                    "text_value": row.get("title", "") or row.get("eligibility_note", ""),
                    "json_value": row,
                    "note": note,
                    "active": True,
                    "needs_review": bool(row.get("needs_review")),
                },
            )
            if created_row and obj.needs_review:
                review_needed += 1

    RuleAuditLog.objects.get_or_create(
        action="CREATED",
        entity_type="policy_seed",
        entity_id=str(version.pk),
        defaults={
            "policy_version": version,
            "old_value": {},
            "new_value": {
                "policy_pack_code": PACK_CODE,
                "version_number": version.version_number,
                "review_needed_count": review_needed,
            },
            "notes": "Seeded initial advising policy version and rule groups. Review-needed values require registrar confirmation.",
        },
    )


def unseed_policy_pack(apps, schema_editor):
    PolicyPack = apps.get_model("advising", "PolicyPack")
    PolicyPack.objects.filter(code=PACK_CODE).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0004_policypack_rulegroup_courseadvisingmeta_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_policy_pack, unseed_policy_pack),
    ]
