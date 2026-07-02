from functools import lru_cache

from django import forms
from django.core.exceptions import ValidationError
from django.forms import inlineformset_factory

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch

from .certificate_catalog import get_category_entry
from .models import CertificateRecipient, CertificateRequest

# Every field that may appear on a scoped request form (subset shown per category).
ALL_CERTIFICATE_REQUEST_FORM_FIELDS: tuple[str, ...] = (
    "certificate_type",
    "category",
    "activity_type",
    "event_name",
    "event_date",
    "certificate_date",
    "academic_year",
    "semester",
    "academic_level",
    "specialization",
    "project_title",
    "lecture_or_topic_title",
    "external_organization",
    "supporting_evidence",
)

REQUEST_FIELD_WIDGETS = {
    "event_date": forms.DateInput(attrs={"type": "date"}),
    "certificate_date": forms.DateInput(attrs={"type": "date"}),
}

_FORM_SELECT_CLASS = "form__select"


def _resolve_branch_snapshot_for_creator(user) -> str:
    """Recognized UtasBranch value from the acting user's staff profile (create only)."""
    if not user or not getattr(user, "is_authenticated", False):
        raise ValidationError("Authentication required.")
    if getattr(user, "is_superuser", False):
        return ""
    prof = StaffProfile.objects.filter(user=user).first()
    if prof is None:
        raise ValidationError(
            "A staff profile is required before creating certificate requests."
        )
    branch = (prof.branch or "").strip()
    if not branch:
        raise ValidationError(
            "Your staff profile has no branch set. Contact an administrator "
            "before creating certificate requests."
        )
    if branch not in dict(UtasBranch.choices):
        raise ValidationError(
            "Your staff profile branch is not recognized. Contact an administrator."
        )
    return branch


class CertificateRequestScopedForm(forms.ModelForm):
    """Request fields filtered and validated by certificate category (see certificate_catalog)."""

    class Meta:
        model = CertificateRequest
        fields = ALL_CERTIFICATE_REQUEST_FORM_FIELDS
        widgets = REQUEST_FIELD_WIDGETS

    def __init__(self, *args, user=None, category_value: str | None = None, **kwargs):
        self._user = user
        self._is_super = bool(user and getattr(user, "is_superuser", False))
        self.creator_branch_hint = ""
        self.category_value = category_value or ""
        self.entry = get_category_entry(category_value)
        super().__init__(*args, **kwargs)
        allowed = {"certificate_type", "category"} | set(self.entry.all_request_fields())
        for fn in list(self.fields.keys()):
            if fn not in allowed:
                del self.fields[fn]

        self.fields["certificate_type"].widget = forms.HiddenInput()
        self.fields["category"].widget = forms.HiddenInput()

        for fname in self.entry.optional_request_fields:
            if fname in self.fields:
                self.fields[fname].required = False
        for fname in self.entry.required_request_fields:
            if fname in self.fields:
                self.fields[fname].required = True

        for fname, label in self.entry.request_field_labels.items():
            if fname in self.fields:
                self.fields[fname].label = label

        if self._is_super and not self.instance.pk:
            self.fields["branch_snapshot"] = forms.TypedChoiceField(
                choices=UtasBranch.choices,
                coerce=str,
                required=True,
                label="Branch",
                widget=forms.Select(attrs={"class": _FORM_SELECT_CLASS}),
                help_text="Select the campus branch this request belongs to.",
            )
        elif not self.instance.pk and self._user and not self._is_super:
            prof = StaffProfile.objects.filter(user=self._user).first()
            if prof and (prof.branch or "").strip():
                self.creator_branch_hint = (prof.branch or "").strip()

    def clean(self):
        cleaned = super().clean()
        ct = cleaned.get("certificate_type")
        cat = cleaned.get("category")
        if ct != self.entry.certificate_type or cat != self.entry.category:
            raise forms.ValidationError(
                "This form does not match the selected certificate type and category.",
                code="category_mismatch",
            )

        if self.instance.pk:
            cleaned["_branch_snapshot"] = self.instance.branch_snapshot
        elif self._is_super:
            branch = (cleaned.get("branch_snapshot") or "").strip()
            if not branch:
                self.add_error("branch_snapshot", "Select the branch for this request.")
            elif branch not in dict(UtasBranch.choices):
                self.add_error("branch_snapshot", "Select a valid branch.")
            else:
                cleaned["_branch_snapshot"] = branch
        else:
            try:
                cleaned["_branch_snapshot"] = _resolve_branch_snapshot_for_creator(self._user)
            except ValidationError as exc:
                for message in exc.messages:
                    self.add_error(None, message)

        return cleaned

    def resolved_branch_snapshot(self) -> str:
        """Branch to persist after successful validation."""
        if not hasattr(self, "cleaned_data"):
            return self.instance.branch_snapshot or ""
        return (self.cleaned_data.get("_branch_snapshot") or "").strip()


@lru_cache(maxsize=32)
def get_certificate_recipient_formset_factory(category_value: str):
    """Inline formset class for recipients — fields depend on category."""
    entry = get_category_entry(category_value)
    visible = tuple(entry.recipient_fields_visible)

    class RecipientForm(forms.ModelForm):
        class Meta:
            model = CertificateRecipient
            fields = visible

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            req = set(entry.required_recipient_fields)
            opt = set(visible) - req
            for fname in req:
                if fname in self.fields:
                    self.fields[fname].required = True
            for fname in opt:
                if fname in self.fields:
                    self.fields[fname].required = False
            for fname, label in entry.recipient_field_labels.items():
                if fname in self.fields:
                    self.fields[fname].label = label

    return inlineformset_factory(
        CertificateRequest,
        CertificateRecipient,
        form=RecipientForm,
        extra=1,
        min_num=0,
        validate_min=False,
        max_num=50,
        can_delete=False,
    )
