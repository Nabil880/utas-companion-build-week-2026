"""Forms for Staff Semester Timetable UI (H2B-C / H2B-D / H2B-D-B / H2B-F)."""

from __future__ import annotations

from django import forms

from apps.course_workspace.timetable_constants import (
    BLOCK_TYPE_CHOICES,
    BLOCK_TYPE_COURSE_SECTION,
    BLOCK_TYPE_CUSTOM,
    CUSTOM_ACTIVITY_LABEL_MAX,
    TIME_IN_OUT_CHOICES,
)

_DAY_TIME_FIELDS = (
    "sunday_time_in_out",
    "monday_time_in_out",
    "tuesday_time_in_out",
    "wednesday_time_in_out",
    "thursday_time_in_out",
)


def _time_in_out_choices_for_value(current: str | None) -> list[tuple[str, str]]:
    choices: list[tuple[str, str]] = [("", "— Select —")]
    current = (current or "").strip()
    official = dict(TIME_IN_OUT_CHOICES)
    if current and current not in official:
        choices.append((current, current))
    choices.extend(TIME_IN_OUT_CHOICES)
    return choices


class StaffTimetableMetaForm(forms.Form):
    """Day time in/out only — project/committee hours are hidden from staff UI (H2B-F)."""

    sunday_time_in_out = forms.ChoiceField(
        required=False,
        label="Sunday time in/out",
        choices=_time_in_out_choices_for_value(None),
        widget=forms.Select(attrs={"class": "form__input"}),
    )
    monday_time_in_out = forms.ChoiceField(
        required=False,
        label="Monday time in/out",
        choices=_time_in_out_choices_for_value(None),
        widget=forms.Select(attrs={"class": "form__input"}),
    )
    tuesday_time_in_out = forms.ChoiceField(
        required=False,
        label="Tuesday time in/out",
        choices=_time_in_out_choices_for_value(None),
        widget=forms.Select(attrs={"class": "form__input"}),
    )
    wednesday_time_in_out = forms.ChoiceField(
        required=False,
        label="Wednesday time in/out",
        choices=_time_in_out_choices_for_value(None),
        widget=forms.Select(attrs={"class": "form__input"}),
    )
    thursday_time_in_out = forms.ChoiceField(
        required=False,
        label="Thursday time in/out",
        choices=_time_in_out_choices_for_value(None),
        widget=forms.Select(attrs={"class": "form__input"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in _DAY_TIME_FIELDS:
            current = None
            if self.is_bound:
                current = self.data.get(name)
            else:
                current = self.initial.get(name)
            self.fields[name].choices = _time_in_out_choices_for_value(
                str(current) if current is not None else ""
            )


class StaffTimetableReviewForm(forms.Form):
    review_remarks = forms.CharField(
        required=False,
        label="Review remarks",
        widget=forms.Textarea(attrs={"rows": 3, "class": "form__textarea"}),
    )


class StaffTimetableGridBlockForm(forms.Form):
    """Add a course-section or custom activity block to the weekly grid (H2B-D-B / H2B-F)."""

    block_type = forms.ChoiceField(
        label="Block type",
        choices=BLOCK_TYPE_CHOICES,
        initial=BLOCK_TYPE_COURSE_SECTION,
        widget=forms.Select(attrs={"class": "form__input"}),
    )
    section_choice = forms.ChoiceField(
        label="Course section",
        required=False,
        widget=forms.Select(attrs={"class": "form__input"}),
    )
    custom_label = forms.CharField(
        label="Activity title",
        required=False,
        max_length=CUSTOM_ACTIVITY_LABEL_MAX,
        widget=forms.TextInput(
            attrs={
                "class": "form__input",
                "placeholder": "e.g. Committee Meeting",
                "maxlength": str(CUSTOM_ACTIVITY_LABEL_MAX),
            }
        ),
    )
    day = forms.ChoiceField(
        label="Day",
        widget=forms.Select(attrs={"class": "form__input"}),
    )
    start_minutes = forms.TypedChoiceField(
        label="Start time",
        coerce=int,
        widget=forms.Select(attrs={"class": "form__input"}),
    )
    end_minutes = forms.TypedChoiceField(
        label="End time",
        coerce=int,
        widget=forms.Select(attrs={"class": "form__input"}),
    )
    location = forms.CharField(
        label="Room/Location",
        required=False,
        max_length=100,
        widget=forms.TextInput(
            attrs={
                "class": "form__input",
                "placeholder": "e.g. N429",
                "maxlength": "100",
            }
        ),
        help_text="Required for course sections; optional for custom activities.",
    )

    def __init__(self, *args, section_choices=None, day_choices=None, time_choices=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["section_choice"].choices = [("", "— Select —")] + list(
            section_choices or []
        )
        self.fields["day"].choices = day_choices or []
        times = time_choices or []
        self.fields["start_minutes"].choices = times
        self.fields["end_minutes"].choices = times

    def clean(self):
        cleaned = super().clean()
        block_type = (cleaned.get("block_type") or BLOCK_TYPE_COURSE_SECTION).strip()
        start = cleaned.get("start_minutes")
        end = cleaned.get("end_minutes")
        if start is not None and end is not None and end <= start:
            raise forms.ValidationError("End time must be after start time.")

        location = (cleaned.get("location") or "").strip()
        cleaned["location"] = location

        if block_type == BLOCK_TYPE_COURSE_SECTION:
            if not (cleaned.get("section_choice") or "").strip():
                self.add_error("section_choice", "Select a course section.")
            if not location:
                self.add_error(
                    "location", "Room/Location is required for course sections."
                )
        elif block_type == BLOCK_TYPE_CUSTOM:
            title = (cleaned.get("custom_label") or "").strip()
            if not title:
                self.add_error("custom_label", "Enter an activity title.")
            elif len(title) > CUSTOM_ACTIVITY_LABEL_MAX:
                self.add_error(
                    "custom_label",
                    f"Activity title must be at most {CUSTOM_ACTIVITY_LABEL_MAX} characters.",
                )
            else:
                cleaned["custom_label"] = title
        else:
            raise forms.ValidationError("Invalid block type.")
        cleaned["block_type"] = block_type
        return cleaned
