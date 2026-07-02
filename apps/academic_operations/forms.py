from __future__ import annotations

from django import forms
from django.core.exceptions import ValidationError

from apps.accounts.role_resolution import get_effective_role_key
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence

from . import models
from . import services

_FORM_FIELD_CLASS = "form__input"
_FORM_TEXTAREA_CLASS = "form__textarea"
_FORM_SELECT_CLASS = "form__select"


class OperationsTaskForm(forms.ModelForm):
    """Create/edit operations tasks; scope targets are forced for non-superuser coordinators."""

    class Meta:
        model = models.OperationsTask
        fields = [
            "title",
            "description",
            "scope_type",
            "target_branch",
            "target_department",
            "target_unit",
            "priority",
            "start_date",
            "due_date",
            "requires_acknowledgement",
            "is_active",
        ]
        widgets = {
            "title": forms.TextInput(
                attrs={"class": _FORM_FIELD_CLASS, "autocomplete": "off"}
            ),
            "description": forms.Textarea(
                attrs={"class": _FORM_TEXTAREA_CLASS, "rows": 4}
            ),
            "scope_type": forms.Select(attrs={"class": _FORM_SELECT_CLASS}),
            "target_branch": forms.Select(attrs={"class": _FORM_SELECT_CLASS}),
            "target_department": forms.TextInput(
                attrs={"class": _FORM_FIELD_CLASS, "autocomplete": "off"}
            ),
            "target_unit": forms.TextInput(
                attrs={"class": _FORM_FIELD_CLASS, "autocomplete": "off"}
            ),
            "priority": forms.Select(attrs={"class": _FORM_SELECT_CLASS}),
            "start_date": forms.DateInput(
                attrs={"class": _FORM_FIELD_CLASS, "type": "date"}
            ),
            "due_date": forms.DateInput(
                attrs={"class": _FORM_FIELD_CLASS, "type": "date"}
            ),
            "requires_acknowledgement": forms.CheckboxInput(
                attrs={"class": "form__checkbox"}
            ),
            "is_active": forms.CheckboxInput(attrs={"class": "form__checkbox"}),
        }

    def __init__(self, user, *args, **kwargs):
        self._user = user
        self._is_super = bool(getattr(user, "is_superuser", False))
        self.creator_branch_hint = ""
        super().__init__(*args, **kwargs)
        if self._is_super:
            self.fields["target_branch"] = forms.TypedChoiceField(
                choices=UtasBranch.choices,
                coerce=str,
                required=True,
                label="Branch",
                widget=forms.Select(attrs={"class": _FORM_SELECT_CLASS}),
                help_text="Select the campus branch this task belongs to.",
            )
        else:
            self.fields["target_branch"].widget = forms.HiddenInput()
            self.fields["target_branch"].required = False
            prof = services.get_staff_profile_for_user(user)
            if prof and (prof.branch or "").strip():
                self.creator_branch_hint = (prof.branch or "").strip()
        if not self._is_super:
            key = get_effective_role_key(user)
            if key == "OPERATIONS_COORDINATOR_DEPARTMENT":
                self.fields["scope_type"].widget = forms.HiddenInput()
                self.fields["target_department"].widget = forms.HiddenInput()
                self.fields["target_unit"].widget = forms.HiddenInput()
            elif key in ("OPERATIONS_COORDINATOR_UNIT", "HOU"):
                self.fields["scope_type"].widget = forms.HiddenInput()
                self.fields["target_department"].widget = forms.HiddenInput()
                self.fields["target_unit"].widget = forms.HiddenInput()
            if not self.is_bound:
                prof = services.get_staff_profile_for_user(user)
                if prof and key == "OPERATIONS_COORDINATOR_DEPARTMENT":
                    self.fields["scope_type"].initial = (
                        models.OperationsTask.SCOPE_DEPARTMENT
                    )
                    self.fields["target_department"].initial = (prof.department or "").strip()
                    self.fields["target_unit"].initial = ""
                elif prof and key in ("OPERATIONS_COORDINATOR_UNIT", "HOU"):
                    self.fields["scope_type"].initial = models.OperationsTask.SCOPE_UNIT
                    self.fields["target_department"].initial = ""
                    self.fields["target_unit"].initial = (prof.unit or "").strip()

    def clean(self):
        data = super().clean()
        if not self._is_super:
            prof = services.get_staff_profile_for_user(self._user)
            key = get_effective_role_key(self._user)
            if key == "OPERATIONS_COORDINATOR_DEPARTMENT" and prof:
                data["scope_type"] = models.OperationsTask.SCOPE_DEPARTMENT
                data["target_department"] = (prof.department or "").strip()
                data["target_unit"] = ""
            elif key in ("OPERATIONS_COORDINATOR_UNIT", "HOU") and prof:
                data["scope_type"] = models.OperationsTask.SCOPE_UNIT
                data["target_department"] = ""
                data["target_unit"] = (prof.unit or "").strip()
        try:
            if self._is_super:
                tb = (data.get("target_branch") or "").strip()
                if not tb:
                    self.add_error(
                        "target_branch",
                        "Select the branch this task belongs to.",
                    )
            else:
                data["target_branch"] = services.resolve_target_branch_for_creator(
                    self._user
                )
        except ValidationError as e:
            for m in e.messages:
                self.add_error(None, m)
        st = (data.get("scope_type") or "").strip()
        td = (data.get("target_department") or "").strip()
        tu = (data.get("target_unit") or "").strip()
        try:
            services.validate_task_scope_for_creator(
                self._user,
                scope_type=st,
                target_department=td,
                target_unit=tu,
            )
        except ValidationError as e:
            msg_dict = getattr(e, "message_dict", None) or {}
            if msg_dict:
                for field, err_list in msg_dict.items():
                    for err in err_list:
                        self.add_error(
                            field if field in self.fields and field != "__all__" else None,
                            err,
                        )
            else:
                for m in e.messages:
                    self.add_error(None, m)
        start = data.get("start_date")
        due = data.get("due_date")
        if start and due and due < start:
            self.add_error(
                "due_date", "Due date cannot be before the start date when both are set."
            )
        return data


class OperationsTaskTemplateForm(forms.ModelForm):
    """Reusable task template; scope targets forced for non-superusers (same as tasks)."""

    class Meta:
        model = models.OperationsTaskTemplate
        fields = [
            "title",
            "description",
            "scope_type",
            "target_branch",
            "target_department",
            "target_unit",
            "priority",
            "default_requires_acknowledgement",
            "is_active",
            "default_start_offset_days",
            "default_due_offset_days",
            "recommended_week_label",
            "planning_anchor_type",
            "recommended_week_number",
            "recommended_day_offset_within_week",
            "sort_order",
        ]
        widgets = {
            "title": forms.TextInput(
                attrs={"class": _FORM_FIELD_CLASS, "autocomplete": "off"}
            ),
            "description": forms.Textarea(
                attrs={"class": _FORM_TEXTAREA_CLASS, "rows": 4}
            ),
            "scope_type": forms.Select(attrs={"class": _FORM_SELECT_CLASS}),
            "target_branch": forms.Select(attrs={"class": _FORM_SELECT_CLASS}),
            "target_department": forms.TextInput(
                attrs={"class": _FORM_FIELD_CLASS, "autocomplete": "off"}
            ),
            "target_unit": forms.TextInput(
                attrs={"class": _FORM_FIELD_CLASS, "autocomplete": "off"}
            ),
            "priority": forms.Select(attrs={"class": _FORM_SELECT_CLASS}),
            "default_requires_acknowledgement": forms.CheckboxInput(
                attrs={"class": "form__checkbox"}
            ),
            "is_active": forms.CheckboxInput(attrs={"class": "form__checkbox"}),
            "default_start_offset_days": forms.NumberInput(
                attrs={"class": _FORM_FIELD_CLASS}
            ),
            "default_due_offset_days": forms.NumberInput(
                attrs={"class": _FORM_FIELD_CLASS}
            ),
            "recommended_week_label": forms.TextInput(
                attrs={"class": _FORM_FIELD_CLASS, "autocomplete": "off"}
            ),
            "planning_anchor_type": forms.Select(attrs={"class": _FORM_SELECT_CLASS}),
            "recommended_week_number": forms.NumberInput(
                attrs={"class": _FORM_FIELD_CLASS, "min": 1}
            ),
            "recommended_day_offset_within_week": forms.NumberInput(
                attrs={"class": _FORM_FIELD_CLASS, "min": -7, "max": 7}
            ),
            "sort_order": forms.NumberInput(
                attrs={"class": _FORM_FIELD_CLASS}
            ),
        }

    def __init__(self, user, *args, **kwargs):
        self._user = user
        self._is_super = bool(getattr(user, "is_superuser", False))
        self.creator_branch_hint = ""
        super().__init__(*args, **kwargs)
        if self._is_super:
            self.fields["target_branch"] = forms.TypedChoiceField(
                choices=UtasBranch.choices,
                coerce=str,
                required=True,
                label="Branch",
                widget=forms.Select(attrs={"class": _FORM_SELECT_CLASS}),
                help_text="Select the campus branch this template belongs to.",
            )
        else:
            self.fields["target_branch"].widget = forms.HiddenInput()
            self.fields["target_branch"].required = False
            prof = services.get_staff_profile_for_user(user)
            if prof and (prof.branch or "").strip():
                self.creator_branch_hint = (prof.branch or "").strip()
        if not self._is_super:
            key = get_effective_role_key(user)
            if key == "OPERATIONS_COORDINATOR_DEPARTMENT":
                self.fields["scope_type"].widget = forms.HiddenInput()
                self.fields["target_department"].widget = forms.HiddenInput()
                self.fields["target_unit"].widget = forms.HiddenInput()
            elif key in ("OPERATIONS_COORDINATOR_UNIT", "HOU"):
                self.fields["scope_type"].widget = forms.HiddenInput()
                self.fields["target_department"].widget = forms.HiddenInput()
                self.fields["target_unit"].widget = forms.HiddenInput()
            if not self.is_bound:
                prof = services.get_staff_profile_for_user(user)
                if prof and key == "OPERATIONS_COORDINATOR_DEPARTMENT":
                    self.fields["scope_type"].initial = models.OperationsTask.SCOPE_DEPARTMENT
                    self.fields["target_department"].initial = (prof.department or "").strip()
                    self.fields["target_unit"].initial = ""
                elif prof and key in ("OPERATIONS_COORDINATOR_UNIT", "HOU"):
                    self.fields["scope_type"].initial = models.OperationsTask.SCOPE_UNIT
                    self.fields["target_department"].initial = ""
                    self.fields["target_unit"].initial = (prof.unit or "").strip()

    def clean(self):
        data = super().clean()
        if not self._is_super:
            prof = services.get_staff_profile_for_user(self._user)
            key = get_effective_role_key(self._user)
            if key == "OPERATIONS_COORDINATOR_DEPARTMENT" and prof:
                data["scope_type"] = models.OperationsTask.SCOPE_DEPARTMENT
                data["target_department"] = (prof.department or "").strip()
                data["target_unit"] = ""
            elif key in ("OPERATIONS_COORDINATOR_UNIT", "HOU") and prof:
                data["scope_type"] = models.OperationsTask.SCOPE_UNIT
                data["target_department"] = ""
                data["target_unit"] = (prof.unit or "").strip()
        try:
            if self._is_super:
                tb = (data.get("target_branch") or "").strip()
                if not tb:
                    self.add_error(
                        "target_branch",
                        "Select the branch this template belongs to.",
                    )
            else:
                data["target_branch"] = services.resolve_target_branch_for_creator(
                    self._user
                )
        except ValidationError as e:
            for m in e.messages:
                self.add_error(None, m)
        st = (data.get("scope_type") or "").strip()
        td = (data.get("target_department") or "").strip()
        tu = (data.get("target_unit") or "").strip()
        try:
            services.validate_task_scope_for_creator(
                self._user,
                scope_type=st,
                target_department=td,
                target_unit=tu,
            )
        except ValidationError as e:
            msg_dict = getattr(e, "message_dict", None) or {}
            if msg_dict:
                for field, err_list in msg_dict.items():
                    for err in err_list:
                        self.add_error(
                            field if field in self.fields and field != "__all__" else None,
                            err,
                        )
            else:
                for m in e.messages:
                    self.add_error(None, m)
        s_off = data.get("default_start_offset_days")
        d_off = data.get("default_due_offset_days")
        if s_off is not None and d_off is not None and s_off > d_off:
            self.add_error(
                None,
                "Start offset (days) cannot be after due offset (days) when both are set.",
            )
        pa = data.get("planning_anchor_type")
        wn = data.get("recommended_week_number")
        if (
            pa == models.OperationsTaskTemplate.PLANNING_ANCHOR_ACADEMIC_WEEK
            and wn is not None
            and wn < 1
        ):
            self.add_error("recommended_week_number", "If set, week number must be at least 1.")
        return data


class TemplateBatchForm(forms.Form):
    generation_mode = forms.ChoiceField(
        label="How to anchor this batch",
        choices=services.GENERATION_MODE_CHOICES,
        initial=services.GENERATION_MODE_CUSTOM_BASE_DATE,
        widget=forms.RadioSelect,
    )
    base_date = forms.DateField(
        label="Base date for offsets",
        required=False,
        widget=forms.DateInput(attrs={"class": _FORM_FIELD_CLASS, "type": "date"}),
        help_text="For “Custom” mode: date that starts + offset days. Leave blank in term/week modes if not used.",
    )
    academic_term = forms.ModelChoiceField(
        label="Academic term (catalog)",
        queryset=AcademicTermSequence.objects.none(),
        required=False,
        help_text="Institutional term for identity/audit. Does not supply a start date.",
    )
    term_start_date = forms.DateField(
        label="Operational term start date",
        required=False,
        widget=forms.DateInput(attrs={"class": _FORM_FIELD_CLASS, "type": "date"}),
        help_text="Start of week 1 for this planning run. Enter the date your team uses in practice.",
    )
    academic_week_number = forms.IntegerField(
        label="Target week number (this run)",
        min_value=1,
        required=False,
        help_text="Required in Academic week mode. In Term start mode, optional override for “academic week” templates. Week 1 begins on the term start date you enter.",
        widget=forms.NumberInput(
            attrs={"class": _FORM_FIELD_CLASS, "min": 1, "step": 1}
        ),
    )
    template_ids = forms.ModelMultipleChoiceField(
        label="Templates",
        queryset=models.OperationsTaskTemplate.objects.none(),
        widget=forms.CheckboxSelectMultiple,
        required=True,
        help_text="Only your active, manageable templates are listed.",
    )

    def __init__(self, user, *args, **kwargs):
        self._user = user
        super().__init__(*args, **kwargs)
        self.fields["template_ids"].queryset = (
            services.list_manageable_templates_for_user(
                user, include_inactive=False
            )
        )
        self.fields["academic_term"].queryset = (
            AcademicTermSequence.objects.filter(is_active=True)
            .order_by("sort_order", "-year", "term_code")
        )

    def clean(self) -> dict:
        data = super().clean()
        gmode = data.get("generation_mode")
        if gmode not in {
            services.GENERATION_MODE_CUSTOM_BASE_DATE,
            services.GENERATION_MODE_TERM_START,
            services.GENERATION_MODE_ACADEMIC_WEEK,
        }:
            self.add_error("generation_mode", "Invalid mode.")
            return data
        bd = data.get("base_date")
        term = data.get("academic_term")
        tsd = data.get("term_start_date")
        wk = data.get("academic_week_number")
        tids = data.get("template_ids")
        if gmode == services.GENERATION_MODE_CUSTOM_BASE_DATE and not bd:
            self.add_error("base_date", "This field is required for custom base date mode.")
        if gmode in (
            services.GENERATION_MODE_TERM_START,
            services.GENERATION_MODE_ACADEMIC_WEEK,
        ):
            if not term:
                self.add_error("academic_term", "Select a term for term- or week-anchored generation.")
            if not tsd:
                self.add_error(
                    "term_start_date",
                    "Enter the term start date for this planning run.",
                )
        if gmode == services.GENERATION_MODE_ACADEMIC_WEEK and wk is None and tids:
            wset = {
                t.recommended_week_number
                for t in tids
                if t.recommended_week_number is not None
            }
            if len(wset) == 1:
                wk = wset.pop()
                data["academic_week_number"] = wk
            else:
                self.add_error(
                    "academic_week_number",
                    "Enter the week number (1 = first week from term start), or select "
                    "only templates that share one recommended week.",
                )
        elif gmode == services.GENERATION_MODE_ACADEMIC_WEEK and wk is None:
            self.add_error(
                "academic_week_number",
                "Enter the week number (1 = first week from term start).",
            )
        if not tids:
            return data
        for tmpl in tids:
            try:
                services.resolve_generation_base_date(
                    tmpl,
                    generation_mode=gmode,
                    form_base_date=bd,
                    term_start_date=tsd,
                    batch_academic_week_number=wk,
                )
            except ValidationError as e:
                for m in e.messages:
                    self.add_error(None, m)
                return data
        return data
