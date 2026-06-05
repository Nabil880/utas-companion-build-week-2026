from functools import lru_cache

from django import forms
from django.forms import inlineformset_factory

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


class CertificateRequestScopedForm(forms.ModelForm):
    """Request fields filtered and validated by certificate category (see certificate_catalog)."""

    class Meta:
        model = CertificateRequest
        fields = ALL_CERTIFICATE_REQUEST_FORM_FIELDS
        widgets = REQUEST_FIELD_WIDGETS

    def __init__(self, *args, category_value: str | None = None, **kwargs):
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

    def clean(self):
        cleaned = super().clean()
        ct = cleaned.get("certificate_type")
        cat = cleaned.get("category")
        if ct != self.entry.certificate_type or cat != self.entry.category:
            raise forms.ValidationError(
                "This form does not match the selected certificate type and category.",
                code="category_mismatch",
            )
        return cleaned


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
