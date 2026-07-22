from django import forms

from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.access import (
    approved_cdps_for_course_grade_analysis,
    user_can_use_cdp_for_course_grade_analysis,
)
from apps.cdp_builder.models import CDPDocument
from apps.final_results.models import FinalResultsOffering
from apps.final_results.reporting import report_metadata_defaults


class _FinalResultsApprovedCdpChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        branch_label = f" · {obj.branch}" if obj.branch else ""
        return (
            f"{obj.course_code} — {obj.course_title}{branch_label} · {obj.semester} · "
            f"{obj.academic_year} · Rev {obj.revision} · Approved"
        )


class FinalResultsStartForm(forms.Form):
    """
    Staff: pick one approved CDP they may use for Course Grade Analysis (owner or scheduled teaching staff).
    Superusers: pick catalog course + semester + academic year (admin path).
    """

    def __init__(self, *args, user=None, **kwargs):
        self._user = user
        self._is_superuser = bool(user and user.is_superuser)
        super().__init__(*args, **kwargs)
        if self._is_superuser:
            self.fields["course"] = forms.ModelChoiceField(
                queryset=Course.objects.filter(active=True).order_by("code"),
                label="Course",
                required=True,
                empty_label="Select a course",
            )
            self.fields["semester"] = forms.CharField(
                max_length=32,
                label="Semester",
                help_text="e.g. Fall, Spring, or digit (admin only).",
            )
            self.fields["academic_year"] = forms.CharField(
                max_length=32,
                label="Academic year",
                help_text="e.g. 2025-26",
            )
            self.fields["branch"] = forms.ChoiceField(
                choices=UtasBranch.choices,
                label="Delivery branch",
                required=True,
                help_text="Campus branch for this offering (admin path only).",
            )
        else:
            self.fields["source_approved_cdp"] = _FinalResultsApprovedCdpChoiceField(
                queryset=CDPDocument.objects.none(),
                required=True,
                label="Select Approved Courses",
                empty_label=None,
            )
            if user and user.is_authenticated:
                qs = approved_cdps_for_course_grade_analysis(user)
            else:
                qs = CDPDocument.objects.none()
            self.fields["source_approved_cdp"].queryset = qs

        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "form__input")

    def clean(self):
        data = super().clean()
        if self._is_superuser:
            if not data.get("course"):
                raise forms.ValidationError("Please select a course.")
            if not (data.get("semester") or "").strip():
                raise forms.ValidationError("Semester is required.")
            if not (data.get("academic_year") or "").strip():
                raise forms.ValidationError("Academic year is required.")
            if not (data.get("branch") or "").strip():
                raise forms.ValidationError("Delivery branch is required.")
            return data
        cdp = data.get("source_approved_cdp")
        if not cdp:
            raise forms.ValidationError("Please select one approved CDP you may use for Course Grade Analysis.")
        if not user_can_use_cdp_for_course_grade_analysis(self._user, cdp):
            raise forms.ValidationError(
                "You may only use an approved CDP you are authorized to use for Course Grade Analysis."
            )
        if cdp.status != "APPROVED":
            raise forms.ValidationError("The selected CDP must be approved.")
        return data


class CanonicalAbsentPdfUploadForm(forms.Form):
    pdf_file = forms.FileField(label="Class Absent Percentage PDF")

    def clean_pdf_file(self):
        f = self.cleaned_data["pdf_file"]
        name = (getattr(f, "name", "") or "").lower()
        if not name.endswith(".pdf"):
            raise forms.ValidationError("Please upload a PDF file.")
        return f


class CimsMarksPdfUploadForm(forms.Form):
    pdf_file = forms.FileField(
        label="CIMS marks PDF",
        help_text=(
            "Upload a CIMS Mark List PDF for one of your assigned sections. "
            "Upload one PDF per section when CIMS exports separate section files."
        ),
    )

    def clean_pdf_file(self):
        f = self.cleaned_data["pdf_file"]
        name = (getattr(f, "name", "") or "").lower()
        if not name.endswith(".pdf"):
            raise forms.ValidationError("Please upload a PDF file.")
        return f


class FinalResultsReportMetadataForm(forms.ModelForm):
    class Meta:
        model = FinalResultsOffering
        fields = [
            "mid_exam_date",
            "final_exam_date",
        ]
        widgets = {
            "mid_exam_date": forms.DateInput(attrs={"type": "date", "class": "form__input"}),
            "final_exam_date": forms.DateInput(attrs={"type": "date", "class": "form__input"}),
        }

    def __init__(self, *args, offering=None, **kwargs):
        instance = kwargs.get("instance") or offering
        initial = kwargs.setdefault("initial", {})
        if instance is not None:
            for key, value in report_metadata_defaults(instance).items():
                initial.setdefault(key, value)
        super().__init__(*args, **kwargs)


class FinalResultsMergedReportNotesForm(forms.ModelForm):
    class Meta:
        model = FinalResultsOffering
        fields = [
            "merged_report_observations",
            "merged_report_recommendations",
        ]
        widgets = {
            "merged_report_observations": forms.Textarea(
                attrs={"class": "form__textarea", "rows": 4}
            ),
            "merged_report_recommendations": forms.Textarea(
                attrs={"class": "form__textarea", "rows": 4}
            ),
        }
        labels = {
            "merged_report_observations": "Observations",
            "merged_report_recommendations": "Recommendations",
        }


class FinalResultsMergedReportTotalsForm(forms.ModelForm):
    class Meta:
        model = FinalResultsOffering
        fields = [
            "merged_report_total_registered",
            "merged_report_debar_count",
            "merged_report_mfe_count",
            "merged_report_cheating_cases_count",
            "merged_report_withdrawn_count",
            "merged_report_total_took_final",
        ]
        widgets = {
            "merged_report_observations": forms.Textarea(
                attrs={"class": "form__textarea", "rows": 4}
            ),
            "merged_report_recommendations": forms.Textarea(
                attrs={"class": "form__textarea", "rows": 4}
            ),
            "merged_report_total_registered": forms.NumberInput(
                attrs={"class": "form__input", "min": 0}
            ),
            "merged_report_debar_count": forms.NumberInput(
                attrs={"class": "form__input", "min": 0}
            ),
            "merged_report_mfe_count": forms.NumberInput(
                attrs={"class": "form__input", "min": 0}
            ),
            "merged_report_cheating_cases_count": forms.NumberInput(
                attrs={"class": "form__input", "min": 0}
            ),
            "merged_report_withdrawn_count": forms.NumberInput(
                attrs={"class": "form__input", "min": 0}
            ),
            "merged_report_total_took_final": forms.NumberInput(
                attrs={"class": "form__input", "min": 0}
            ),
        }
        labels = {
            "merged_report_total_registered": "Total registered",
            "merged_report_debar_count": "Debar = FW",
            "merged_report_mfe_count": "Absent for final exam",
            "merged_report_cheating_cases_count": "Cheating case",
            "merged_report_withdrawn_count": "Withdrawn",
            "merged_report_total_took_final": "Took final exam",
        }

    def __init__(self, *args, offering=None, **kwargs):
        instance = kwargs.get("instance") or offering
        initial = kwargs.setdefault("initial", {})
        if instance is not None:
            roster_count = instance.roster_entries.count() if instance.pk else 0
            initial.setdefault("merged_report_total_registered", roster_count)
            initial.setdefault("merged_report_debar_count", 0)
            initial.setdefault("merged_report_mfe_count", 0)
            initial.setdefault("merged_report_cheating_cases_count", 0)
            initial.setdefault("merged_report_withdrawn_count", 0)
            initial.setdefault("merged_report_total_took_final", roster_count)
        super().__init__(*args, **kwargs)


class FinalResultsGradeJustificationForm(forms.ModelForm):
    class Meta:
        model = FinalResultsOffering
        fields = ["high_a_justification", "fail_justification"]
        widgets = {
            "high_a_justification": forms.Textarea(attrs={"class": "form__textarea", "rows": 4}),
            "fail_justification": forms.Textarea(attrs={"class": "form__textarea", "rows": 4}),
        }
        labels = {
            "high_a_justification": "A-grade justification",
            "fail_justification": "Fail-rate justification",
        }
