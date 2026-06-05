from django.db import migrations


PROBATION_ROW_A = {
    "scope_label": "Probation undertaking",
    "applies_to_probation_students": True,
    "applies_to_at_risk_students": False,
    "applies_to_all_students": False,
    "probation_scope_code": "probation_undertaking",
    "undertaking_required": True,
    "undertaking_timing": "before_registration_finalization",
    "undertaking_note": "For students on probation, signing an undertaking is mandatory before registration is finalized.",
    "special_follow_up_required": True,
    "monitoring_required": True,
    "monitoring_body": "student_progression_committee",
    "follow_up_note": "Probation cases are monitored by the Student Progression Committee.",
    "advisory_severity": "high",
    "escalation_required": False,
    "escalation_note": "Escalation is not automatically required by this seed rule; operational escalation may still follow normal advising routes.",
    "note": "Probation: undertaking is required. Monitoring and follow-up are handled by the Student Progression Committee. At-risk students who are not on probation are covered by a separate policy row.",
    "display_order": 1,
    "active": True,
    "needs_review": False,
}

PROBATION_ROW_B = {
    "scope_label": "At-risk monitoring",
    "applies_to_probation_students": False,
    "applies_to_at_risk_students": True,
    "applies_to_all_students": False,
    "probation_scope_code": "at_risk_monitoring",
    "undertaking_required": False,
    "undertaking_timing": "",
    "undertaking_note": "At-risk monitoring does not automatically require a probation undertaking unless the student is also on probation (see the probation undertaking row).",
    "special_follow_up_required": True,
    "monitoring_required": True,
    "monitoring_body": "student_progression_committee",
    "follow_up_note": "At-risk students are monitored by the Student Progression Committee; this is separate from mandatory probation undertakings.",
    "advisory_severity": "medium",
    "escalation_required": False,
    "escalation_note": "",
    "note": "At-risk (not on probation): monitored by the Student Progression Committee with special follow-up. An undertaking is not required solely because a student is at risk.",
    "display_order": 2,
    "active": True,
    "needs_review": False,
}


REPEAT_TO_IMPROVE_DEFAULTS = {
    "repeat_passed_course_allowed": True,
    "undertaking_required": True,
    "approval_required": False,
    "repeated_passed_course_withdrawal_blocked": True,
    "note": "Students may repeat a course already passed once to improve CGPA. An undertaking is required. A repeated passed course taken for improvement cannot be dropped or withdrawn; withdrawing would appear as W on the transcript.",
}


def tighten_probation_and_repeat_policy(apps, schema_editor):
    RuleDefinition = apps.get_model("advising", "RuleDefinition")
    RuleValue = apps.get_model("advising", "RuleValue")
    PolicyPackVersion = apps.get_model("advising", "PolicyPackVersion")

    prob_def = RuleDefinition.objects.filter(code="PROBATION_UNDERTAKING_RULE").first()
    if prob_def:
        for version in PolicyPackVersion.objects.all():
            RuleValue.objects.filter(policy_version=version, rule_definition=prob_def).delete()
            for payload in (PROBATION_ROW_A, PROBATION_ROW_B):
                RuleValue.objects.create(
                    policy_version=version,
                    rule_definition=prob_def,
                    scope_key="scope_label",
                    scope_value=payload["scope_label"],
                    text_value=payload.get("undertaking_note") or "",
                    boolean_value=payload.get("undertaking_required", False),
                    json_value=payload,
                    note=payload.get("note", ""),
                    active=payload.get("active", True),
                    needs_review=payload.get("needs_review", False),
                    display_order=payload["display_order"],
                )

    repeat_def = RuleDefinition.objects.filter(code="REPEAT_TO_IMPROVE_RULE").first()
    if repeat_def:
        for version in PolicyPackVersion.objects.all():
            for rv in RuleValue.objects.filter(policy_version=version, rule_definition=repeat_def):
                merged = {**(rv.json_value or {}), **REPEAT_TO_IMPROVE_DEFAULTS}
                if not merged.get("scope_label"):
                    merged["scope_label"] = "General"
                rv.json_value = merged
                rv.scope_value = merged.get("scope_label") or rv.scope_value or "General"
                rv.needs_review = False
                rv.save(update_fields=["json_value", "scope_value", "needs_review", "updated_at"])


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0020_projection_engine_v1_fields"),
    ]

    operations = [
        migrations.RunPython(tighten_probation_and_repeat_policy, noop),
    ]
