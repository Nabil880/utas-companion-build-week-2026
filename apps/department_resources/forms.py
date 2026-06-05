from __future__ import annotations

from django import forms

from .models import DepartmentResourceDocument, DepartmentResourceSection

_FORM_FIELD_CLASS = "form__input"
_FORM_TEXTAREA_CLASS = "form__textarea"


class DepartmentResourceSectionForm(forms.ModelForm):
    class Meta:
        model = DepartmentResourceSection
        fields = ["title", "description", "sort_order", "is_active"]
        widgets = {
            "title": forms.TextInput(
                attrs={"class": _FORM_FIELD_CLASS, "autocomplete": "off"}
            ),
            "description": forms.Textarea(
                attrs={"class": _FORM_TEXTAREA_CLASS, "rows": 3}
            ),
            "sort_order": forms.NumberInput(attrs={"class": _FORM_FIELD_CLASS}),
            "is_active": forms.CheckboxInput(attrs={"class": "form__checkbox"}),
        }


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

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        qs = DepartmentResourceSection.objects.filter(
            is_active=True
        )
        if self.instance.pk and self.instance.section_id:
            qs = qs | DepartmentResourceSection.objects.filter(pk=self.instance.section_id)
        self.fields["section"].queryset = qs.order_by("sort_order", "title", "id").distinct()

