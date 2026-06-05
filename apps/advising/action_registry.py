ACTION_TEMPLATES = {
    "MEETING": {
        "label": "Advising meeting",
        "default_title": "Advising Meeting Record",
        "required_fields": ["meeting_date", "meeting_mode", "summary"],
        "course_link_required": False,
        "requires_rule_snapshot": False,
        "document_template": "advising/exports/action_record.html",
        "show_acknowledgment": True,
    },
    "WITHDRAWAL": {
        "label": "Course withdrawal",
        "default_title": "Course Withdrawal Advisory Record",
        "required_fields": ["student_reason", "advisor_remarks"],
        "course_link_required": True,
        "requires_rule_snapshot": True,
        "document_template": "advising/exports/action_record.html",
        "show_acknowledgment": True,
    },
    "POSTPONEMENT": {
        "label": "Postponement",
        "default_title": "Postponement Advisory Record",
        "required_fields": ["student_reason", "recommended_decision"],
        "course_link_required": False,
        "requires_rule_snapshot": True,
        "document_template": "advising/exports/action_record.html",
        "show_acknowledgment": True,
    },
    "UNDERTAKING": {
        "label": "Undertaking",
        "default_title": "Undertaking Record",
        "required_fields": ["undertaking_reason"],
        "course_link_required": False,
        "requires_rule_snapshot": True,
        "document_template": "advising/exports/action_record.html",
        "show_acknowledgment": True,
    },
    "ESCALATION": {
        "label": "Registrar escalation",
        "default_title": "Registrar Escalation Record",
        "required_fields": ["escalation_reason", "urgency"],
        "course_link_required": False,
        "requires_rule_snapshot": True,
        "document_template": "advising/exports/action_record.html",
        "show_acknowledgment": False,
    },
    "GENERAL": {
        "label": "General advisory action",
        "default_title": "General Advisory Action",
        "required_fields": ["summary"],
        "course_link_required": False,
        "requires_rule_snapshot": False,
        "document_template": "advising/exports/action_record.html",
        "show_acknowledgment": False,
    },
}


def get_action_template(action_type: str) -> dict:
    return ACTION_TEMPLATES[action_type]
