"""
Official UTAS advising form registry (W3A+).
"""

from __future__ import annotations

from apps.advising.models import AdvisingAction

FORM_KEY_ADVISING_SESSION = "advising-session"
FORM_KEY_PROBATION_UNDERTAKING = "probation-undertaking"
FORM_KEY_LEVEL_MIXING_UNDERTAKING = "level-mixing-undertaking"

CHECKBOX_KEYS: tuple[str, ...] = (
    "cae",
    "eece",
    "mce",
    "fall",
    "spring",
    "no_prob",
    "prob",
    "prob1",
    "prob2",
    "s1",
    "s2",
    "s3",
    "s4",
    "online",
    "inperson",
)

SHARED_TEXT_FIELDS: tuple[str, ...] = (
    "department",
    "academic_year",
    "semester",
    "advisor_name",
    "student_name",
    "student_id",
    "academic_level",
    "specialization",
    "form_date",
    "previous_semester_sgpa",
    "level_cgpa",
)

ADVISING_SESSION_FIELDS: tuple[str, ...] = (
    "current_level_courses_count",
    "courses_passed_count",
    "allowable_study_period",
    "years_completed",
    "advising_date",
    "start_time",
    "end_time",
    "advising_notes",
    "next_advising_session_date",
)

LEVEL_MIXING_FIELDS: tuple[str, ...] = (
    "current_level",
    "target_level",
    "mixed_courses",
    "undertaking_acknowledgment",
)

FORM_DEFINITIONS: dict[str, dict] = {
    FORM_KEY_ADVISING_SESSION: {
        "action_type": AdvisingAction.TYPE_FORM_ADVISING_SESSION,
        "form_template_key": "utas_academic_advising_session_template",
        "docx_filename": "utas_academic_advising_session_template.docx",
        "label": "Academic Advising Session",
        "default_title": "Academic Advising Session",
        "url_slug": FORM_KEY_ADVISING_SESSION,
        "text_fields": SHARED_TEXT_FIELDS + ADVISING_SESSION_FIELDS,
        "checkbox_keys": CHECKBOX_KEYS,
        "required_fields": (
            "form_date",
            "advisor_name",
            "student_name",
            "student_id",
            "academic_level",
            "specialization",
            "advising_date",
        ),
        "prefill_fields": SHARED_TEXT_FIELDS
        + (
            "current_level_courses_count",
            "courses_passed_count",
            "allowable_study_period",
            "years_completed",
        ),
    },
    FORM_KEY_PROBATION_UNDERTAKING: {
        "action_type": AdvisingAction.TYPE_FORM_PROBATION_UNDERTAKING,
        "form_template_key": "utas_academic_probation_student_undertaking_template",
        "docx_filename": "utas_academic_probation_student_undertaking_template.docx",
        "label": "Academic Probation Student Undertaking",
        "default_title": "Academic Probation Student Undertaking",
        "url_slug": FORM_KEY_PROBATION_UNDERTAKING,
        "text_fields": SHARED_TEXT_FIELDS + ADVISING_SESSION_FIELDS,
        "checkbox_keys": CHECKBOX_KEYS,
        "required_fields": (
            "form_date",
            "advisor_name",
            "student_name",
            "student_id",
            "academic_level",
            "specialization",
        ),
        "prefill_fields": SHARED_TEXT_FIELDS
        + (
            "current_level_courses_count",
            "courses_passed_count",
            "allowable_study_period",
            "years_completed",
        ),
    },
    FORM_KEY_LEVEL_MIXING_UNDERTAKING: {
        "action_type": AdvisingAction.TYPE_FORM_LEVEL_MIXING_UNDERTAKING,
        "form_template_key": "utas_mixing_higher_level_courses_undertaking_template",
        "docx_filename": "utas_mixing_higher_level_courses_undertaking_template.docx",
        "label": "Mixing Higher Level Courses Undertaking",
        "default_title": "Mixing Higher Level Courses Undertaking",
        "url_slug": FORM_KEY_LEVEL_MIXING_UNDERTAKING,
        "text_fields": SHARED_TEXT_FIELDS + LEVEL_MIXING_FIELDS,
        "checkbox_keys": CHECKBOX_KEYS,
        "required_fields": (
            "form_date",
            "advisor_name",
            "student_name",
            "student_id",
            "academic_level",
            "specialization",
            "current_level",
            "target_level",
        ),
        "prefill_fields": SHARED_TEXT_FIELDS + ("current_level", "target_level"),
    },
}

ACTION_TYPE_TO_FORM_KEY = {item["action_type"]: key for key, item in FORM_DEFINITIONS.items()}


def get_form_definition(form_key: str) -> dict:
    definition = FORM_DEFINITIONS.get(form_key)
    if not definition:
        raise KeyError(f"Unknown advisory form key: {form_key}")
    return definition


def form_key_for_action(action: AdvisingAction) -> str | None:
    return ACTION_TYPE_TO_FORM_KEY.get(action.action_type)


def is_official_form_action(action: AdvisingAction) -> bool:
    return action.action_type in AdvisingAction.OFFICIAL_FORM_TYPES


def official_form_start_links() -> list[dict[str, str]]:
    return [
        {
            "form_key": key,
            "label": item["label"],
            "url_slug": item["url_slug"],
        }
        for key, item in FORM_DEFINITIONS.items()
    ]
