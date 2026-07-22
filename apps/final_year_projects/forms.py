from django import forms
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.accounts.role_resolution import user_effective_role_in
from apps.accounts.staff_org import specializations_for_unit
from apps.accounts.utas_branches import UtasBranch

from . import permissions as perm
from .models import (
    FYP_MAX_REQUIRED_PROPOSAL_COUNT,
    FYP_MIN_REQUIRED_PROPOSAL_COUNT,
    CoordinatorProposalDecision,
    FYPTemplate,
    FYPProposal,
    FYPProposalStudent,
    PanelDecision,
)


class SupervisorRequiredProposalCountForm(forms.Form):
    required_proposal_count = forms.IntegerField(
        min_value=FYP_MIN_REQUIRED_PROPOSAL_COUNT,
        max_value=FYP_MAX_REQUIRED_PROPOSAL_COUNT,
        widget=forms.NumberInput(attrs={"class": "form__input", "min": FYP_MIN_REQUIRED_PROPOSAL_COUNT, "max": FYP_MAX_REQUIRED_PROPOSAL_COUNT}),
        label="Required proposals",
    )


def _distinct_staff_values(field_name: str) -> list[str]:
    return list(
        StaffProfile.objects.exclude(**{field_name: ""})
        .order_by(field_name)
        .values_list(field_name, flat=True)
        .distinct()
    )


def _academic_year_default() -> str:
    today = timezone.localdate()
    start = today.year if today.month >= 9 else today.year - 1
    return f"{start}-{str(start + 1)[-2:]}"


def _choice_pairs(values: list[str], *, include_blank: bool = False) -> list[tuple[str, str]]:
    choices = [("", "---------")] if include_blank else []
    seen = set()
    for value in values:
        value = (value or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        choices.append((value, value))
    return choices


class FYPTemplateForm(forms.ModelForm):
    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        profile = getattr(user, "staff_profile", None) if user else None
        can_choose_scope = bool(
            user
            and getattr(user, "is_authenticated", False)
            and (user.is_superuser or (self.instance.pk and perm.user_is_upc_for_template(user, self.instance)))
        )
        if user and getattr(user, "is_authenticated", False) and user.is_superuser:
            can_choose_scope = True
        elif profile and user and user_effective_role_in(user, "UNIT_PROJECT_COORDINATOR"):
            can_choose_scope = True

        posted = self.data if self.is_bound else {}
        initial_unit = (posted.get("unit") or self.initial.get("unit") or getattr(self.instance, "unit", "") or getattr(profile, "unit", "") or "").strip()
        initial_spec = (posted.get("specialization") or self.initial.get("specialization") or getattr(self.instance, "specialization", "") or getattr(profile, "specialization", "") or "").strip()
        initial_branch = (self.initial.get("branch") or getattr(self.instance, "branch", "") or getattr(profile, "branch", "") or "").strip()
        initial_year = (posted.get("academic_year") or self.initial.get("academic_year") or getattr(self.instance, "academic_year", "") or _academic_year_default()).strip()
        initial_semester = (posted.get("semester") or self.initial.get("semester") or getattr(self.instance, "semester", "") or "").strip()
        self.initial.update(
            {
                "unit": initial_unit,
                "specialization": initial_spec,
                "branch": initial_branch,
                "academic_year": initial_year,
                "semester": initial_semester,
            }
        )

        unit_values = _distinct_staff_values("unit")
        spec_values = _distinct_staff_values("specialization")
        year_values = list(
            FYPTemplate.objects.exclude(academic_year="")
            .order_by("-academic_year")
            .values_list("academic_year", flat=True)
            .distinct()
        )
        semester_values = list(
            FYPTemplate.objects.exclude(semester="")
            .order_by("semester")
            .values_list("semester", flat=True)
            .distinct()
        )
        for values, current in (
            (unit_values, initial_unit),
            (spec_values, initial_spec),
            (year_values, initial_year),
            (semester_values, initial_semester),
        ):
            if current and current not in values:
                values.insert(0, current)
        for value in ("S1", "S2", "Summer"):
            if value not in semester_values:
                semester_values.append(value)

        self.fields["unit"] = forms.ChoiceField(
            choices=_choice_pairs(unit_values),
            widget=forms.Select(attrs={"class": "form__input"}),
            initial=initial_unit,
        )
        self.fields["specialization"] = forms.ChoiceField(
            choices=_choice_pairs(spec_values),
            widget=forms.Select(attrs={"class": "form__input"}),
            initial=initial_spec,
        )
        self.fields["academic_year"] = forms.ChoiceField(
            choices=_choice_pairs(year_values),
            widget=forms.Select(attrs={"class": "form__input"}),
            initial=initial_year,
        )
        self.fields["semester"] = forms.ChoiceField(
            choices=_choice_pairs(semester_values),
            widget=forms.Select(attrs={"class": "form__input"}),
            initial=initial_semester,
        )
        self.fields["branch"].widget = forms.HiddenInput()
        self.fields["branch"].required = False
        self.fields["branch"].initial = initial_branch
        self._locked_branch = initial_branch

        if not can_choose_scope:
            self.fields["unit"].disabled = True
            self.fields["specialization"].disabled = True
            self.fields["unit"].help_text = "Locked to your staff profile."
            self.fields["specialization"].help_text = "Locked to your staff profile."

    def clean_branch(self):
        value = (getattr(self, "_locked_branch", "") or "").strip()
        if value in UtasBranch.values:
            return value
        return ""

    class Meta:
        model = FYPTemplate
        fields = [
            "unit",
            "branch",
            "specialization",
            "academic_year",
            "semester",
            "proposal_deadline",
            "hou_review_deadline",
        ]
        widgets = {
            "unit": forms.TextInput(attrs={"class": "form__input"}),
            "specialization": forms.TextInput(attrs={"class": "form__input"}),
            "academic_year": forms.TextInput(attrs={"class": "form__input"}),
            "semester": forms.TextInput(attrs={"class": "form__input"}),
            "proposal_deadline": forms.DateInput(attrs={"class": "form__input", "type": "date"}),
            "hou_review_deadline": forms.DateInput(attrs={"class": "form__input", "type": "date"}),
            "branch": forms.Select(attrs={"class": "form__input"}),
        }


class FYPProposalForm(forms.ModelForm):
    class Meta:
        model = FYPProposal
        fields = [
            "title",
            "description",
            "objectives",
            "expected_outcomes",
            "nature_of_project",
            "software_used",
            "idea_source",
        ]
        labels = {
            "title": "Proposed title",
            "description": "Project description / abstract",
            "objectives": "Main objectives",
            "expected_outcomes": "Expected outcomes",
            "nature_of_project": "Nature of project",
            "software_used": "Software used",
            "idea_source": "Idea source",
        }
        widgets = {
            "title": forms.TextInput(attrs={"class": "form__input"}),
            "description": forms.Textarea(attrs={"class": "form__input", "rows": 4}),
            "objectives": forms.Textarea(attrs={"class": "form__input", "rows": 4}),
            "expected_outcomes": forms.Textarea(attrs={"class": "form__input", "rows": 4}),
            "nature_of_project": forms.TextInput(attrs={"class": "form__input"}),
            "software_used": forms.TextInput(attrs={"class": "form__input"}),
            "idea_source": forms.TextInput(attrs={"class": "form__input"}),
        }


class PanelReviewFormPhase3(forms.Form):
    """Panel decisions for Phase 3 (narrow flag); uses canonical PanelDecision values."""

    decision = forms.ChoiceField(
        choices=[
            (PanelDecision.APPROVED, "Approved"),
            (PanelDecision.APPROVED_WITH_MODIFICATIONS, "Approved with modifications"),
            (PanelDecision.REJECTED, "Rejected"),
        ],
        widget=forms.Select(attrs={"class": "form__input"}),
    )
    justification = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
    )

    def clean(self):
        data = super().clean()
        dec = data.get("decision")
        just = (data.get("justification") or "").strip()
        if dec in (PanelDecision.APPROVED_WITH_MODIFICATIONS, PanelDecision.REJECTED) and not just:
            self.add_error("justification", "Justification is required for this decision.")
        return data


class PanelReviewForm(forms.Form):
    decision = forms.ChoiceField(
        choices=[
            ("APPROVED", "Approved"),
            ("APPROVED_MODIFIED", "Approved with modifications"),
            ("REJECTED", "Rejected"),
        ],
        widget=forms.Select(attrs={"class": "form__input"}),
    )
    justification = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
    )

    def clean(self):
        data = super().clean()
        dec = data.get("decision")
        just = (data.get("justification") or "").strip()
        if dec and dec != "APPROVED" and not just:
            self.add_error("justification", "Justification is required for this decision.")
        return data


class HoUDecisionForm(forms.Form):
    action = forms.ChoiceField(
        choices=[("approve", "Approve"), ("decline", "Decline")],
        widget=forms.Select(attrs={"class": "form__input"}),
    )
    justification = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
    )

    def clean(self):
        data = super().clean()
        if data.get("action") == "decline" and not (data.get("justification") or "").strip():
            self.add_error("justification", "Please provide a justification when declining.")
        return data


class FYPAddStudentForm(forms.Form):
    student_id = forms.CharField(
        max_length=64,
        widget=forms.TextInput(attrs={"class": "form__input", "autocomplete": "off"}),
    )
    student_name = forms.CharField(
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form__input", "autocomplete": "off"}),
    )


class FYPStudentDraftRowForm(forms.Form):
    student_pk = forms.IntegerField(required=False, widget=forms.HiddenInput)
    student_id = forms.CharField(
        required=False,
        max_length=64,
        label="Student ID",
        widget=forms.TextInput(attrs={"class": "form__input", "autocomplete": "off"}),
    )
    student_name = forms.CharField(
        required=False,
        max_length=255,
        label="Student name",
        widget=forms.TextInput(attrs={"class": "form__input", "autocomplete": "off"}),
    )

    def clean(self):
        data = super().clean()
        if data.get("DELETE"):
            return data
        pk = data.get("student_pk")
        sid = (data.get("student_id") or "").strip()
        sname = (data.get("student_name") or "").strip()
        if not pk and not sid and not sname:
            data["DELETE"] = True
            return data
        if pk and not sid and not sname:
            self.add_error(
                "student_id",
                "Provide student ID and name, or check Remove for this row.",
            )
            return data
        if not sid or not sname:
            self.add_error("student_id", "Student ID and name are required.")
        else:
            data["student_id"] = sid
            data["student_name"] = sname
        return data


def build_draft_student_group_formset(proposal, data=None, *, initial=None, extra=1):
    from django.forms import BaseFormSet, formset_factory

    class BaseDraftGroupFormSet(BaseFormSet):
        def clean(self):
            super().clean()
            if any(self.errors):
                return
            seen = {}
            for form in self.forms:
                cd = getattr(form, "cleaned_data", None)
                if not cd or cd.get("DELETE"):
                    continue
                sid = (cd.get("student_id") or "").strip().lower()
                if not sid:
                    continue
                if sid in seen:
                    raise forms.ValidationError(
                        f"Duplicate student ID in this group: {cd.get('student_id')}"
                    )
                seen[sid] = True

    FormSet = formset_factory(
        FYPStudentDraftRowForm,
        formset=BaseDraftGroupFormSet,
        extra=extra,
        can_delete=True,
    )
    prefix = "group"
    if data is None and initial is not None:
        return FormSet(initial=initial, prefix=prefix)
    return FormSet(data, prefix=prefix)


class HoUPackageReturnForm(forms.Form):
    remarks = forms.CharField(
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 4}),
        label="Remarks for coordinators",
    )


class FYPStudentCorrectionRequestForm(forms.Form):
    OPERATION_CHOICES = [
        ("add", "Add student"),
        ("remove", "Remove student"),
        ("update", "Update student details"),
    ]

    operation = forms.ChoiceField(
        choices=OPERATION_CHOICES,
        widget=forms.Select(attrs={"class": "form__input"}),
        label="Requested change",
    )
    student = forms.ModelChoiceField(
        queryset=FYPProposalStudent.objects.none(),
        required=False,
        widget=forms.Select(attrs={"class": "form__input"}),
        label="Existing student",
    )
    student_id = forms.CharField(
        required=False,
        max_length=64,
        widget=forms.TextInput(attrs={"class": "form__input", "autocomplete": "off"}),
    )
    student_name = forms.CharField(
        required=False,
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form__input", "autocomplete": "off"}),
    )
    reason = forms.CharField(
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 4}),
        label="Reason for correction",
    )

    def __init__(self, *args, proposal=None, **kwargs):
        super().__init__(*args, **kwargs)
        if proposal is not None:
            self.fields["student"].queryset = proposal.students.order_by("student_name", "pk")

    def clean(self):
        data = super().clean()
        operation = data.get("operation")
        if operation == "add":
            if not (data.get("student_id") or "").strip() or not (data.get("student_name") or "").strip():
                self.add_error("student_id", "Student ID and name are required for an add request.")
        elif operation in {"remove", "update"}:
            if not data.get("student"):
                self.add_error("student", "Select the student record to correct.")
            if operation == "update":
                if not (data.get("student_id") or "").strip() and not (data.get("student_name") or "").strip():
                    self.add_error(
                        "student_id",
                        "Provide an updated student ID or name.",
                    )
        if not (data.get("reason") or "").strip():
            self.add_error("reason", "Please explain why this correction is needed.")
        return data


class FYPStudentCorrectionItemForm(forms.Form):
    OPERATION_CHOICES = [
        ("add", "Add student"),
        ("remove", "Remove student"),
        ("update", "Update student"),
    ]

    operation = forms.ChoiceField(
        choices=OPERATION_CHOICES,
        required=False,
        widget=forms.Select(attrs={"class": "form__input"}),
        label="Operation",
    )
    student = forms.ModelChoiceField(
        queryset=FYPProposalStudent.objects.none(),
        required=False,
        widget=forms.Select(attrs={"class": "form__input"}),
        label="Existing student",
    )
    student_id = forms.CharField(
        required=False,
        max_length=64,
        label="Student ID",
        widget=forms.TextInput(attrs={"class": "form__input", "autocomplete": "off"}),
    )
    student_name = forms.CharField(
        required=False,
        max_length=255,
        label="Student name",
        widget=forms.TextInput(attrs={"class": "form__input", "autocomplete": "off"}),
    )
    note = forms.CharField(
        required=False,
        label="Item note",
        widget=forms.TextInput(attrs={"class": "form__input", "autocomplete": "off"}),
    )

    def __init__(self, *args, proposal=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.proposal = proposal
        if proposal is not None:
            self.fields["student"].queryset = proposal.students.order_by("student_name", "pk")

    def clean(self):
        data = super().clean()
        if self.cleaned_data.get("DELETE"):
            return data
        operation = data.get("operation")
        student = data.get("student")
        sid = (data.get("student_id") or "").strip()
        sname = (data.get("student_name") or "").strip()
        note = (data.get("note") or "").strip()
        # Completely empty extra rows are ignored.
        if not operation and not student and not sid and not sname and not note:
            self.cleaned_data["DELETE"] = True
            return self.cleaned_data
        if operation == "add":
            if not sid or not sname:
                self.add_error("student_id", "Student ID and name are required for add.")
        elif operation == "remove":
            if not student:
                self.add_error("student", "Select the student to remove.")
        elif operation == "update":
            if not student:
                self.add_error("student", "Select the student to update.")
            if not sid and not sname:
                self.add_error("student_id", "Provide an updated student ID or name.")
        elif not operation:
            self.add_error("operation", "Select an operation.")
        return data


class FYPStudentCorrectionReasonForm(forms.Form):
    reason = forms.CharField(
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 4}),
        label="Reason / summary",
    )

    def clean_reason(self):
        value = (self.cleaned_data.get("reason") or "").strip()
        if not value:
            raise forms.ValidationError("Please explain why this correction is needed.")
        return value


def build_student_correction_item_formset(proposal, data=None, *, extra=1, prefix="form"):
    from django.forms import BaseFormSet, formset_factory

    class BaseItemFormSet(BaseFormSet):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            for form in self.forms:
                form.fields["student"].queryset = proposal.students.order_by(
                    "student_name", "pk"
                )
                form.proposal = proposal

        def clean(self):
            super().clean()
            if any(self.errors):
                return
            count = 0
            for form in self.forms:
                if not hasattr(form, "cleaned_data") or not form.cleaned_data:
                    continue
                if form.cleaned_data.get("DELETE"):
                    continue
                if form.cleaned_data.get("operation"):
                    count += 1
            if count < 1:
                raise forms.ValidationError("Add at least one requested change.")

    FormSet = formset_factory(
        FYPStudentCorrectionItemForm,
        formset=BaseItemFormSet,
        extra=extra,
        can_delete=True,
    )
    if data is None:
        return FormSet(prefix=prefix)
    return FormSet(data, prefix=prefix)


class FYPCorrectionReviewNotesForm(forms.Form):
    notes = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
        label="Notes",
    )


FYP_CYCLE_PURGE_CONFIRMATION_PHRASE = "DELETE FYP CYCLE"


class FYPUnitCyclePurgeForm(forms.Form):
    confirmation = forms.CharField(
        label="Type confirmation phrase",
        widget=forms.TextInput(
            attrs={
                "class": "form__input",
                "autocomplete": "off",
                "placeholder": FYP_CYCLE_PURGE_CONFIRMATION_PHRASE,
            }
        ),
        help_text=f'Type exactly: {FYP_CYCLE_PURGE_CONFIRMATION_PHRASE}',
    )

    def clean_confirmation(self):
        value = (self.cleaned_data.get("confirmation") or "").strip()
        if value != FYP_CYCLE_PURGE_CONFIRMATION_PHRASE:
            raise forms.ValidationError(
                f'You must type exactly: {FYP_CYCLE_PURGE_CONFIRMATION_PHRASE}'
            )
        return value


class FYPUnitCycleForm(forms.Form):
    unit = forms.CharField(
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form__input", "readonly": "readonly"}),
        label="Unit",
    )
    branch = forms.ChoiceField(
        choices=UtasBranch.choices,
        widget=forms.Select(attrs={"class": "form__input"}),
        label="Branch",
    )
    academic_year = forms.CharField(
        max_length=64,
        widget=forms.TextInput(attrs={"class": "form__input"}),
        label="Academic year",
    )
    semester = forms.ChoiceField(
        choices=[
            ("S1", "S1 (Fall)"),
            ("S2", "S2 (Spring)"),
            ("Summer", "Summer"),
        ],
        widget=forms.Select(attrs={"class": "form__input"}),
        label="Semester",
    )
    proposal_deadline = forms.DateField(
        widget=forms.DateInput(attrs={"class": "form__input", "type": "date"}),
        label="Proposal deadline",
    )
    hou_review_deadline = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"class": "form__input", "type": "date"}),
        label="Head of Unit review deadline (optional)",
    )
    specializations = forms.MultipleChoiceField(
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label="Specializations",
        help_text="Required when the unit has no fixed specialization list.",
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        profile = getattr(user, "staff_profile", None) if user else None
        unit = (profile.unit if profile else "") or ""
        branch = (profile.branch if profile else "") or UtasBranch.MUSCAT
        if not self.is_bound:
            self.fields["unit"].initial = unit
            self.fields["branch"].initial = branch
            self.fields["academic_year"].initial = _academic_year_default()
        mapped = specializations_for_unit(unit)
        if mapped is not None and mapped:
            self.fields["specializations"].choices = [(s, s) for s in mapped]
            self.fields["specializations"].initial = mapped
            self.fields["specializations"].required = False
            self.fields["specializations"].help_text = (
                "All listed specializations will receive a specialization record in this cycle."
            )
        else:
            spec_values = _distinct_staff_values("specialization")
            self.fields["specializations"].choices = [(s, s) for s in spec_values if s]
            self.fields["specializations"].required = True
        if user and getattr(user, "is_superuser", False):
            self.fields["unit"].widget = forms.TextInput(attrs={"class": "form__input"})
            unit_values = _distinct_staff_values("unit")
            if unit_values:
                self.fields["unit"] = forms.ChoiceField(
                    choices=_choice_pairs(unit_values),
                    widget=forms.Select(attrs={"class": "form__input"}),
                    initial=unit,
                )

    def clean(self):
        data = super().clean()
        unit = (data.get("unit") or "").strip()
        mapped = specializations_for_unit(unit)
        selected = data.get("specializations") or []
        if mapped is not None and mapped:
            data["specializations"] = list(mapped)
        elif not selected:
            self.add_error("specializations", "Select at least one specialization.")
        return data


class FYPUnitCycleProposalDeadlineForm(forms.Form):
    deadline = forms.DateField(
        widget=forms.DateInput(attrs={"class": "form__input", "type": "date"}),
        label="Proposal deadline",
    )


class FYPUnitCycleHouDeadlineForm(forms.Form):
    deadline = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"class": "form__input", "type": "date"}),
        label="Head of Unit review deadline",
    )


class FYPUnitCycleArchiveForm(forms.Form):
    remarks = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
        label="Archive remarks (optional)",
    )


class CoordinatorProposalDecisionForm(forms.Form):
    decision = forms.ChoiceField(
        choices=[
            ("", "Select decision…"),
            (CoordinatorProposalDecision.APPROVED, "Approve"),
            (
                CoordinatorProposalDecision.RETURNED_FOR_REVISION,
                "Approve with modifications",
            ),
            (CoordinatorProposalDecision.REJECTED, "Reject"),
        ],
        widget=forms.Select(attrs={"class": "form__input"}),
        label="Decision",
    )
    remarks = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
        label="Decision remarks",
    )
    approved_title = forms.CharField(
        required=False,
        max_length=512,
        widget=forms.TextInput(attrs={"class": "form__input"}),
        label="Updated title, if modifications are requested",
    )

    def clean(self):
        data = super().clean()
        decision = data.get("decision")
        remarks = (data.get("remarks") or "").strip()
        approved_title = (data.get("approved_title") or "").strip()
        data["remarks"] = remarks
        data["approved_title"] = approved_title
        if not decision:
            self.add_error("decision", "Select a decision before recording.")
        elif decision in (
            CoordinatorProposalDecision.RETURNED_FOR_REVISION,
            CoordinatorProposalDecision.REJECTED,
        ):
            if not remarks:
                self.add_error("remarks", "Decision remarks are required for this decision.")
        return data


class CoordinatorDecisionCorrectionForm(forms.Form):
    new_decision = forms.ChoiceField(
        choices=[],
        widget=forms.Select(attrs={"class": "form__input"}),
        label="Corrected decision",
    )
    correction_reason = forms.CharField(
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
        label="Correction reason",
        help_text="Required. Explain why the recorded decision was entered in error.",
    )
    remarks = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
        label="Decision remarks",
    )
    approved_title = forms.CharField(
        required=False,
        max_length=512,
        widget=forms.TextInput(attrs={"class": "form__input"}),
        label="Updated title, if modifications are requested",
    )

    def __init__(self, *args, proposal=None, **kwargs):
        super().__init__(*args, **kwargs)
        from .proposal_review_display import available_coordinator_correction_decisions

        choices = []
        if proposal is not None:
            choices = available_coordinator_correction_decisions(proposal)
        self.fields["new_decision"].choices = choices
        if not choices:
            self.fields["new_decision"].required = False

    def clean(self):
        data = super().clean()
        correction_reason = (data.get("correction_reason") or "").strip()
        remarks = (data.get("remarks") or "").strip()
        approved_title = (data.get("approved_title") or "").strip()
        data["correction_reason"] = correction_reason
        data["remarks"] = remarks
        data["approved_title"] = approved_title
        if not correction_reason:
            self.add_error("correction_reason", "A correction reason is required.")
        new_decision = data.get("new_decision")
        if new_decision in (
            CoordinatorProposalDecision.RETURNED_FOR_REVISION,
            CoordinatorProposalDecision.REJECTED,
        ):
            if not remarks:
                self.add_error("remarks", "Decision remarks are required for this decision.")
        return data


class FYPAssessmentPlanItemForm(forms.Form):
    task_type = forms.ChoiceField(
        choices=[],
        widget=forms.Select(attrs={"class": "form__input"}),
        label="Assessment category",
    )
    title = forms.CharField(
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form__input"}),
        label="Title",
    )
    description = forms.CharField(
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 2}),
        label="Description",
    )
    weight = forms.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=0,
        max_value=100,
        widget=forms.NumberInput(attrs={"class": "form__input", "step": "0.01"}),
        label="Weight (%)",
    )
    due_date = forms.DateField(
        widget=forms.DateInput(attrs={"class": "form__input", "type": "date"}),
        label="Due date",
    )

    def __init__(self, *args, **kwargs):
        from .models import FYPAssessmentTaskType

        super().__init__(*args, **kwargs)
        self.fields["task_type"].choices = FYPAssessmentTaskType.choices


class FYPAssessmentPlanItemEditForm(forms.Form):
    title = forms.CharField(
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form__input"}),
        label="Title",
    )
    description = forms.CharField(
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 2}),
        label="Description",
    )
    weight = forms.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=0,
        max_value=100,
        widget=forms.NumberInput(attrs={"class": "form__input", "step": "0.01"}),
        label="Weight (%)",
    )
    due_date = forms.DateField(
        widget=forms.DateInput(attrs={"class": "form__input", "type": "date"}),
        label="Due date",
    )


class FYPAssessmentPlanReturnForm(forms.Form):
    remarks = forms.CharField(
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
        label="Return remarks",
    )

    def clean_remarks(self):
        remarks = (self.cleaned_data.get("remarks") or "").strip()
        if not remarks:
            raise forms.ValidationError("Return remarks are required.")
        return remarks


class FYPProjectLogbookEntryForm(forms.Form):
    entry_date = forms.DateField(
        widget=forms.DateInput(attrs={"class": "form__input", "type": "date"}),
        label="Entry date",
    )
    week_no = forms.IntegerField(
        required=False,
        min_value=1,
        widget=forms.NumberInput(attrs={"class": "form__input", "min": 1}),
        label="Week number",
    )
    meeting_type = forms.ChoiceField(
        choices=[],
        widget=forms.Select(attrs={"class": "form__input"}),
        label="Meeting type",
    )
    work_completed = forms.CharField(
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 4}),
        label="Work completed",
    )
    issues_or_challenges = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
        label="Issues or challenges",
    )
    next_actions = forms.CharField(
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
        label="Next actions",
    )
    supervisor_feedback = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
        label="Supervisor feedback",
    )

    def __init__(self, *args, **kwargs):
        from .models import FYPProjectLogbookMeetingType

        super().__init__(*args, **kwargs)
        self.fields["meeting_type"].choices = FYPProjectLogbookMeetingType.choices

    def clean_week_no(self):
        value = self.cleaned_data.get("week_no")
        return value or None

    def clean_work_completed(self):
        value = (self.cleaned_data.get("work_completed") or "").strip()
        if not value:
            raise forms.ValidationError("Work completed is required.")
        return value

    def clean_next_actions(self):
        value = (self.cleaned_data.get("next_actions") or "").strip()
        if not value:
            raise forms.ValidationError("Next actions are required.")
        return value


class FYPProjectLogbookAssessmentForm(forms.Form):
    score = forms.DecimalField(
        required=False,
        min_value=0,
        max_value=5,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"class": "form__input", "step": "0.01", "min": 0, "max": 5}),
        label="Logbook score / 5",
    )
    comments = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
        label="Comments",
    )


class FYPFinalAssessmentRecordLockForm(forms.Form):
    confirmation_phrase = forms.CharField(
        max_length=64,
        widget=forms.TextInput(attrs={"class": "form__input"}),
        label='Type "LOCK FINAL ASSESSMENT" to confirm',
    )
    notes = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form__input", "rows": 3}),
        label="Notes (optional)",
    )

    def clean_confirmation_phrase(self):
        from .final_assessment_record_services import LOCK_CONFIRMATION_PHRASE

        value = (self.cleaned_data.get("confirmation_phrase") or "").strip()
        if value != LOCK_CONFIRMATION_PHRASE:
            raise forms.ValidationError(
                f'Confirmation phrase must be exactly "{LOCK_CONFIRMATION_PHRASE}".'
            )
        return value


class FYPInterimPanelForm(forms.Form):
    name = forms.CharField(
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form__input"}),
        label="Panel name",
    )
    level = forms.ChoiceField(
        choices=[],
        widget=forms.Select(attrs={"class": "form__input"}),
        label="Level",
    )

    def __init__(self, *args, level_choices=None, **kwargs):
        super().__init__(*args, **kwargs)
        if level_choices is not None:
            self.fields["level"].choices = level_choices


class FYPInterimPanelMemberForm(forms.Form):
    user_id = forms.IntegerField(widget=forms.HiddenInput())
    role = forms.ChoiceField(
        choices=[],
        widget=forms.Select(attrs={"class": "form__input"}),
        label="Role",
    )
    display_order = forms.IntegerField(
        min_value=1,
        initial=1,
        widget=forms.NumberInput(attrs={"class": "form__input", "min": 1}),
        label="Display order",
    )

    def __init__(self, *args, **kwargs):
        from .models import FYPInterimPresentationPanelMemberRole

        super().__init__(*args, **kwargs)
        self.fields["role"].choices = FYPInterimPresentationPanelMemberRole.choices


class FYPInterimAssignmentForm(forms.Form):
    panel_id = forms.ChoiceField(
        choices=[],
        widget=forms.Select(attrs={"class": "form__input"}),
        label="Panel",
    )
    scheduled_date = forms.DateField(widget=forms.DateInput(attrs={"class": "form__input", "type": "date"}))
    start_time = forms.TimeField(widget=forms.TimeInput(attrs={"class": "form__input", "type": "time"}))
    end_time = forms.TimeField(
        required=False,
        widget=forms.TimeInput(attrs={"class": "form__input", "type": "time"}),
    )
    venue = forms.CharField(
        required=False,
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form__input"}),
    )

    def __init__(self, *args, panel_choices=None, **kwargs):
        super().__init__(*args, **kwargs)
        if panel_choices is not None:
            self.fields["panel_id"].widget.choices = panel_choices


class FYPInterimScheduleForm(forms.Form):
    scheduled_date = forms.DateField(widget=forms.DateInput(attrs={"class": "form__input", "type": "date"}))
    start_time = forms.TimeField(widget=forms.TimeInput(attrs={"class": "form__input", "type": "time"}))
    end_time = forms.TimeField(
        required=False,
        widget=forms.TimeInput(attrs={"class": "form__input", "type": "time"}),
    )
    venue = forms.CharField(
        required=False,
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form__input"}),
    )


class FYPFinalPanelForm(forms.Form):
    name = forms.CharField(
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form__input"}),
        label="Panel name",
    )
    level = forms.ChoiceField(
        choices=[],
        widget=forms.Select(attrs={"class": "form__input"}),
        label="Level",
    )

    def __init__(self, *args, level_choices=None, **kwargs):
        super().__init__(*args, **kwargs)
        if level_choices is not None:
            self.fields["level"].choices = level_choices


class FYPFinalAssignmentForm(forms.Form):
    panel_id = forms.ChoiceField(
        choices=[],
        widget=forms.Select(attrs={"class": "form__input"}),
        label="Panel",
    )
    scheduled_date = forms.DateField(widget=forms.DateInput(attrs={"class": "form__input", "type": "date"}))
    start_time = forms.TimeField(widget=forms.TimeInput(attrs={"class": "form__input", "type": "time"}))
    end_time = forms.TimeField(
        required=False,
        widget=forms.TimeInput(attrs={"class": "form__input", "type": "time"}),
    )
    venue = forms.CharField(
        required=False,
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form__input"}),
    )

    def __init__(self, *args, panel_choices=None, **kwargs):
        super().__init__(*args, **kwargs)
        if panel_choices is not None:
            self.fields["panel_id"].widget.choices = panel_choices


class FYPFinalScheduleForm(forms.Form):
    scheduled_date = forms.DateField(widget=forms.DateInput(attrs={"class": "form__input", "type": "date"}))
    start_time = forms.TimeField(widget=forms.TimeInput(attrs={"class": "form__input", "type": "time"}))
    end_time = forms.TimeField(
        required=False,
        widget=forms.TimeInput(attrs={"class": "form__input", "type": "time"}),
    )
    venue = forms.CharField(
        required=False,
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form__input"}),
    )


class FYPFinalExternalMemberForm(forms.Form):
    name = forms.CharField(
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form__input"}),
        label="External panel member name",
    )
    affiliation = forms.CharField(
        required=False,
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form__input"}),
        label="Affiliation (optional)",
    )
    email = forms.EmailField(
        required=False,
        widget=forms.EmailInput(attrs={"class": "form__input"}),
        label="Email (optional)",
    )
    display_order = forms.IntegerField(
        min_value=1,
        initial=1,
        widget=forms.NumberInput(attrs={"class": "form__input", "min": 1}),
        label="Display order",
    )


class FYPReportReviewUploadForm(forms.Form):
    report_file = forms.FileField(
        widget=forms.ClearableFileInput(attrs={"class": "form__input"}),
        label="Final report file (DOCX or PDF)",
    )


class FYPReportReviewSignatureForm(forms.Form):
    signature_name = forms.CharField(
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form__input"}),
        label="Typed signature / attestation name",
    )
    signature_confirm = forms.BooleanField(
        required=True,
        label="I confirm this review is accurate and complete.",
    )
