from django import forms
from django.core.exceptions import ValidationError

from .models import StaffProfile
from .staff_org import (
    DEPARTMENT_CHOICES,
    specializations_for_unit,
    units_for_department,
)


class StaffProfileAdminForm(forms.ModelForm):
    """Department / unit / specialization as validated cascading dropdowns."""

    class Meta:
        model = StaffProfile
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        inst = self.instance
        dept = (inst.department or "").strip() if inst.pk else ""
        unit = (inst.unit or "").strip() if inst.pk else ""

        dept_choices = [("", "---------")] + list(DEPARTMENT_CHOICES)
        self.fields["department"].widget = forms.Select(choices=dept_choices)
        self.fields["department"].required = False

        u_list = units_for_department(dept)
        u_choices = [("", "---------")] + [(u, u) for u in u_list]
        if unit and unit not in u_list:
            u_choices.append((unit, unit))
        self.fields["unit"].widget = forms.Select(choices=u_choices)
        self.fields["unit"].required = False

        specs = specializations_for_unit(unit)
        cur_spec = (inst.specialization or "").strip() if inst.pk else ""
        if specs is not None:
            s_choices = [("", "---------")] + [(s, s) for s in specs]
            if cur_spec and cur_spec not in specs and specs:
                s_choices.append((cur_spec, cur_spec))
            self.fields["specialization"].widget = forms.Select(choices=s_choices)
        else:
            spec_choices = [("", "---------")]
            if cur_spec:
                spec_choices.append((cur_spec, cur_spec))
            self.fields["specialization"].widget = forms.Select(choices=spec_choices)
        self.fields["specialization"].required = False

    def clean(self):
        cleaned = super().clean()
        dept = (cleaned.get("department") or "").strip()
        unit = (cleaned.get("unit") or "").strip()
        spec = (cleaned.get("specialization") or "").strip()

        if dept and unit:
            allowed_u = units_for_department(dept)
            if allowed_u and unit not in allowed_u:
                raise ValidationError(
                    {"unit": f"Unit must belong to the selected department ({dept})."}
                )

        allowed_specs = specializations_for_unit(unit)
        if allowed_specs is not None and spec and spec not in allowed_specs:
            raise ValidationError(
                {"specialization": "Choose a specialization for this unit, or leave blank."}
            )

        return cleaned
