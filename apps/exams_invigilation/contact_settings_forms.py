from __future__ import annotations

from django import forms

from apps.accounts.utas_branches import UtasBranch
from apps.exams_invigilation.contact_settings import ContactSettingScope
from apps.exams_invigilation.models import ExamInvigilationContactSetting

_INPUT = {"class": "form__input"}
_TEXTAREA = {"class": "form__input", "rows": 3}

CONTACT_TYPE_LABELS = {
    ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC: "Clinic contact number",
    ExamInvigilationContactSetting.CONTACT_TYPE_EMERGENCY: "Emergency contact number",
    ExamInvigilationContactSetting.CONTACT_TYPE_EXAM_OFFICE: "Exam office contact number",
    ExamInvigilationContactSetting.CONTACT_TYPE_OTHER: "Other contact number",
}


class ExamInvigilationContactSettingForm(forms.Form):
    branch = forms.ChoiceField(label="Branch", choices=UtasBranch.choices, widget=forms.Select(attrs=_INPUT))
    unit = forms.CharField(label="Unit", max_length=255, widget=forms.TextInput(attrs=_INPUT))
    department = forms.CharField(
        label="Department",
        max_length=255,
        required=False,
        widget=forms.TextInput(attrs=_INPUT),
    )
    contact_type = forms.ChoiceField(
        label="Contact type",
        choices=[
            (k, v)
            for k, v in CONTACT_TYPE_LABELS.items()
        ],
        widget=forms.Select(attrs=_INPUT),
    )
    display_label = forms.CharField(
        label="Display label",
        max_length=128,
        widget=forms.TextInput(attrs=_INPUT),
        help_text="Short label shown on exam forms.",
    )
    phone_number = forms.CharField(
        label="Phone number",
        max_length=64,
        widget=forms.TextInput(attrs=_INPUT),
    )
    alternate_phone_number = forms.CharField(
        label="Alternate phone number",
        max_length=64,
        required=False,
        widget=forms.TextInput(attrs=_INPUT),
    )
    notes = forms.CharField(
        label="Notes",
        required=False,
        widget=forms.Textarea(attrs=_TEXTAREA),
    )
    is_active = forms.BooleanField(label="Active", required=False, initial=True)

    def __init__(
        self,
        *args,
        locked_scope: ContactSettingScope | None = None,
        for_edit: bool = False,
        **kwargs,
    ):
        self.locked_scope = locked_scope
        super().__init__(*args, **kwargs)
        if locked_scope is not None:
            del self.fields["branch"]
            del self.fields["unit"]
        if not for_edit:
            del self.fields["is_active"]

    def resolved_branch_unit(self) -> tuple[str, str]:
        if self.locked_scope is not None:
            return self.locked_scope.branch, self.locked_scope.unit
        return self.cleaned_data["branch"], self.cleaned_data["unit"]
