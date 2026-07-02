"""
Django forms for official UTAS advising forms (W3A).
"""

from __future__ import annotations

from datetime import date, datetime, time

from django import forms

from apps.advising.advisory_form_registry import (
    ADVISING_SESSION_FIELDS,
    CHECKBOX_KEYS,
    LEVEL_MIXING_FIELDS,
    SHARED_TEXT_FIELDS,
    get_form_definition,
)


def _text_field(name: str, *, required: bool = False, widget=None):
    return forms.CharField(required=required, widget=widget or forms.TextInput(attrs={"class": "form__input"}))


class AdvisoryOfficialForm(forms.Form):
    """All official-form fields; required validation is per form_key in clean()."""

    department = _text_field("department")
    academic_year = _text_field("academic_year")
    semester = _text_field("semester")
    advisor_name = _text_field("advisor_name")
    student_name = _text_field("student_name")
    student_id = _text_field("student_id")
    academic_level = _text_field("academic_level")
    specialization = _text_field("specialization")
    form_date = forms.DateField(required=False, widget=forms.DateInput(attrs={"class": "form__input", "type": "date"}))
    previous_semester_sgpa = _text_field("previous_semester_sgpa")
    level_cgpa = _text_field("level_cgpa")
    current_level_courses_count = _text_field("current_level_courses_count")
    courses_passed_count = _text_field("courses_passed_count")
    allowable_study_period = _text_field("allowable_study_period")
    years_completed = _text_field("years_completed")
    advising_date = forms.DateField(required=False, widget=forms.DateInput(attrs={"class": "form__input", "type": "date"}))
    start_time = forms.TimeField(required=False, widget=forms.TimeInput(attrs={"class": "form__input", "type": "time"}))
    end_time = forms.TimeField(required=False, widget=forms.TimeInput(attrs={"class": "form__input", "type": "time"}))
    advising_notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"class": "form__input", "rows": 4}))
    next_advising_session_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"class": "form__input", "type": "date"}),
    )
    current_level = _text_field("current_level")
    target_level = _text_field("target_level")
    mixed_courses = forms.CharField(required=False, widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}))
    undertaking_acknowledgment = forms.BooleanField(required=False)

    def __init__(self, *args, form_key: str = "", readonly: bool = False, **kwargs):
        self.form_key = form_key
        self.readonly = readonly
        super().__init__(*args, **kwargs)
        checkbox_widget = forms.CheckboxInput(attrs={"disabled": True}) if readonly else forms.CheckboxInput()
        for key in CHECKBOX_KEYS:
            self.fields[key] = forms.BooleanField(required=False, widget=checkbox_widget)
        if readonly:
            for field in self.fields.values():
                field.disabled = True

    def clean(self):
        cleaned = super().clean()
        if self.readonly or not self.form_key:
            return cleaned
        definition = get_form_definition(self.form_key)
        missing = []
        for field_name in definition.get("required_fields", ()):
            value = cleaned.get(field_name)
            if value in (None, "", False):
                missing.append(field_name.replace("_", " "))
        if missing and self.data.get("submit_action") == "sign":
            raise forms.ValidationError(f"Complete required fields before signing: {', '.join(missing)}")
        return cleaned


def initial_from_payload(payload: dict) -> dict:
    initial = {}
    date_fields = {"form_date", "advising_date", "next_advising_session_date"}
    time_fields = {"start_time", "end_time"}
    for key, value in (payload or {}).items():
        if key == "schema_version":
            continue
        if key in date_fields and isinstance(value, str) and value:
            try:
                initial[key] = date.fromisoformat(value[:10])
                continue
            except ValueError:
                pass
        if key in time_fields and isinstance(value, str) and value:
            try:
                initial[key] = time.fromisoformat(value[:8])
                continue
            except ValueError:
                pass
        if key in CHECKBOX_KEYS or key == "undertaking_acknowledgment":
            initial[key] = bool(value)
        else:
            initial[key] = value
    return initial


def visible_field_groups(form_key: str) -> dict[str, tuple[str, ...]]:
    definition = get_form_definition(form_key)
    action_type = definition["action_type"]
    shared = SHARED_TEXT_FIELDS
    if action_type.endswith("LEVEL_MIXING_UNDERTAKING"):
        extra = LEVEL_MIXING_FIELDS
    else:
        extra = ADVISING_SESSION_FIELDS
    return {
        "shared": shared,
        "extra": extra,
        "checkboxes": definition.get("checkbox_keys", CHECKBOX_KEYS),
    }
