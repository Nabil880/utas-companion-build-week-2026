from django import forms
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch

from .models import EjadaCycle, EjadaKeyResult, EjadaStaffPlan


def _academic_year_default() -> str:
    today = timezone.localdate()
    start = today.year if today.month >= 9 else today.year - 1
    return f"{start}-{str(start + 1)[-2:]}"


def _distinct_staff_values(field_name: str) -> list[str]:
    return list(
        StaffProfile.objects.exclude(**{field_name: ""})
        .order_by(field_name)
        .values_list(field_name, flat=True)
        .distinct()
    )


class EjadaCycleForm(forms.ModelForm):
    class Meta:
        model = EjadaCycle
        fields = ["title", "academic_year", "semester", "term_code", "unit", "branch"]
        widgets = {
            "title": forms.TextInput(attrs={"class": "form__input", "placeholder": "Optional cycle title"}),
            "academic_year": forms.TextInput(attrs={"class": "form__input"}),
            "semester": forms.TextInput(attrs={"class": "form__input", "placeholder": "e.g. Fall 2025-26"}),
            "term_code": forms.TextInput(attrs={"class": "form__input", "placeholder": "Optional term code"}),
            "unit": forms.TextInput(attrs={"class": "form__input"}),
            "branch": forms.Select(attrs={"class": "form__input"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        profile = getattr(user, "staff_profile", None) if user else None
        can_choose_scope = bool(user and getattr(user, "is_authenticated", False) and user.is_superuser)

        initial_unit = (
            (self.data.get("unit") if self.is_bound else None)
            or self.initial.get("unit")
            or getattr(self.instance, "unit", "")
            or getattr(profile, "unit", "")
            or ""
        ).strip()
        initial_branch = (
            (self.data.get("branch") if self.is_bound else None)
            or self.initial.get("branch")
            or getattr(self.instance, "branch", "")
            or getattr(profile, "branch", "")
            or UtasBranch.MUSCAT
        ).strip()
        initial_year = (
            (self.data.get("academic_year") if self.is_bound else None)
            or self.initial.get("academic_year")
            or getattr(self.instance, "academic_year", "")
            or _academic_year_default()
        ).strip()

        self.initial.update(
            {
                "unit": initial_unit,
                "branch": initial_branch,
                "academic_year": initial_year,
            }
        )

        if not can_choose_scope:
            self.fields["unit"].widget = forms.HiddenInput()
            self.fields["branch"].widget = forms.HiddenInput()

        year_values = _distinct_staff_values("unit")
        _ = year_values  # reserved for future select widgets
        self.fields["academic_year"].help_text = "Academic year label, e.g. 2025-26."
        self.fields["semester"].help_text = "Semester label for this cycle."
        self.fields["term_code"].help_text = "Optional catalog term code when known."

    def clean(self):
        cleaned = super().clean()
        user = getattr(self, "user", None)
        if user and getattr(user, "is_authenticated", False) and not user.is_superuser:
            profile = getattr(user, "staff_profile", None)
            if profile:
                cleaned["unit"] = (profile.unit or "").strip()
                cleaned["branch"] = (profile.branch or "").strip() or UtasBranch.MUSCAT
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        user = getattr(self, "user", None)
        if user and getattr(user, "is_authenticated", False) and not user.is_superuser:
            profile = getattr(user, "staff_profile", None)
            if profile:
                instance.unit = (profile.unit or "").strip()
                instance.branch = (profile.branch or "").strip() or UtasBranch.MUSCAT
        if commit:
            instance.save()
        return instance


class EjadaEvidenceUploadForm(forms.Form):
    title = forms.CharField(max_length=255, widget=forms.TextInput(attrs={"class": "form__input"}))
    description = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 2}),
    )
    file = forms.FileField(widget=forms.ClearableFileInput(attrs={"class": "form__input"}))


class EjadaEvidenceLinkForm(forms.Form):
    title = forms.CharField(max_length=255, widget=forms.TextInput(attrs={"class": "form__input"}))
    external_url = forms.URLField(max_length=500, widget=forms.URLInput(attrs={"class": "form__input"}))
    description = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 2}),
    )


class EjadaAssignReviewerForm(forms.Form):
    reviewer_user_id = forms.IntegerField(widget=forms.HiddenInput())


class EjadaReviewerAssessmentForm(forms.Form):
    performance_level = forms.ChoiceField(
        choices=[
            (EjadaKeyResult.PERFORMANCE_BELOW, "Below Expectation"),
            (EjadaKeyResult.PERFORMANCE_MEET, "Meet Expectation"),
            (EjadaKeyResult.PERFORMANCE_ABOVE, "Above Expectation"),
        ],
        widget=forms.RadioSelect,
        required=False,
    )
    reviewer_remarks = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
    )
    return_remarks = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
    )


class EjadaHouStaffPlanDecisionForm(forms.Form):
    decision_remarks = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
    )
    return_remarks = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
    )


class EjadaCycleLockForm(forms.Form):
    closure_remarks = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
        label="Closure remarks",
    )


class EjadaCycleArchiveForm(forms.Form):
    archive_remarks = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
        label="Archive remarks",
    )
