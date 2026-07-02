from __future__ import annotations

from django import forms
from django.core.exceptions import ValidationError

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch

from . import services as dept_svc
from .models import DepartmentResourceDocument, DepartmentResourceSection

_FORM_FIELD_CLASS = "form__input"
_FORM_TEXTAREA_CLASS = "form__textarea"
_FORM_SELECT_CLASS = "form__select"


def _resolve_section_branch_for_creator(user) -> str:
    """Branch stamp for non-superuser department resource section creates."""
    if not user or not getattr(user, "is_authenticated", False):
        raise ValidationError("Authentication required.")
    if getattr(user, "is_superuser", False):
        return ""
    prof = StaffProfile.objects.filter(user=user).first()
    if prof is None:
        raise ValidationError(
            "A staff profile is required before creating resource sections."
        )
    branch = (prof.branch or "").strip()
    if not branch:
        raise ValidationError(
            "Your staff profile has no branch set. Contact an administrator "
            "before creating resource sections."
        )
    if branch not in dict(UtasBranch.choices):
        raise ValidationError(
            "Your staff profile branch is not recognized. Contact an administrator."
        )
    return branch


class DepartmentResourceSectionForm(forms.ModelForm):
    class Meta:
        model = DepartmentResourceSection
        fields = ["title", "description", "branch", "sort_order", "is_active"]
        widgets = {
            "title": forms.TextInput(
                attrs={"class": _FORM_FIELD_CLASS, "autocomplete": "off"}
            ),
            "description": forms.Textarea(
                attrs={"class": _FORM_TEXTAREA_CLASS, "rows": 3}
            ),
            "branch": forms.Select(attrs={"class": _FORM_SELECT_CLASS}),
            "sort_order": forms.NumberInput(attrs={"class": _FORM_FIELD_CLASS}),
            "is_active": forms.CheckboxInput(attrs={"class": "form__checkbox"}),
        }

    def __init__(self, user, *args, **kwargs):
        self._user = user
        self._is_super = bool(getattr(user, "is_superuser", False))
        self.creator_branch_hint = ""
        super().__init__(*args, **kwargs)
        if self._is_super:
            self.fields["branch"] = forms.TypedChoiceField(
                choices=UtasBranch.choices,
                coerce=str,
                required=True,
                label="Branch",
                widget=forms.Select(attrs={"class": _FORM_SELECT_CLASS}),
                help_text="Select the campus branch this section belongs to.",
            )
        else:
            self.fields["branch"].widget = forms.HiddenInput()
            self.fields["branch"].required = False
            prof = StaffProfile.objects.filter(user=user).first()
            if prof and (prof.branch or "").strip():
                self.creator_branch_hint = (prof.branch or "").strip()

    def clean(self):
        data = super().clean()
        try:
            if self._is_super:
                branch = (data.get("branch") or "").strip()
                if not branch:
                    self.add_error(
                        "branch",
                        "Select the branch this section belongs to.",
                    )
            elif self.instance.pk:
                data["branch"] = self.instance.branch
            else:
                data["branch"] = _resolve_section_branch_for_creator(self._user)
        except ValidationError as exc:
            for message in exc.messages:
                self.add_error(None, message)
        return data


class DepartmentResourceDocumentForm(forms.ModelForm):
    class Meta:
        model = DepartmentResourceDocument
        fields = ["section", "title", "description", "file", "sort_order", "is_active"]
        widgets = {
            "section": forms.Select(attrs={"class": "form__select"}),
            "title": forms.TextInput(
                attrs={"class": _FORM_FIELD_CLASS, "autocomplete": "off"}
            ),
            "description": forms.Textarea(
                attrs={"class": _FORM_TEXTAREA_CLASS, "rows": 3}
            ),
            "file": forms.ClearableFileInput(attrs={"class": _FORM_FIELD_CLASS}),
            "sort_order": forms.NumberInput(attrs={"class": _FORM_FIELD_CLASS}),
            "is_active": forms.CheckboxInput(attrs={"class": "form__checkbox"}),
        }

    def __init__(self, user, *args, **kwargs):
        self._user = user
        super().__init__(*args, **kwargs)
        current_section_id = self.instance.section_id if self.instance.pk else None
        self.fields["section"].queryset = dept_svc.manageable_section_queryset_for_user(
            user,
            for_upload=not self.instance.pk,
            current_section_id=current_section_id,
        )

    def clean_section(self):
        section = self.cleaned_data.get("section")
        if section is None:
            return section
        if not dept_svc.user_can_manage_section(self._user, section):
            raise ValidationError("You cannot assign documents to this section.")
        return section
