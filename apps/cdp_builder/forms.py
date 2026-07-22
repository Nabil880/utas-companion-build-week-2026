from django import forms
from .models import CDPDocument
from .course_roster import load_courses


class CDPCreateForm(forms.Form):
    """Create draft by course selection and/or by uploading an existing CDP .docx."""
    course_code = forms.ChoiceField(
        label="Course",
        choices=[],  # Filled in __init__
        required=False,
        widget=forms.Select(attrs={"class": "form__select"}),
    )
    offering_id = forms.ChoiceField(
        label="Course",
        choices=[],
        required=False,
        widget=forms.Select(attrs={"class": "form__select"}),
    )
    cdp_doc = forms.FileField(
        label="Or upload your CDP document",
        required=False,
        help_text="Upload an existing CDP .docx to extract course code, description, objectives, outcomes, and weekly topics.",
    )

    def __init__(
        self,
        *args,
        allow_cdp_upload=True,
        restrict_to_workspace=False,
        offering_choices=None,
        **kwargs,
    ):
        self.allow_cdp_upload = allow_cdp_upload
        self.restrict_to_workspace = restrict_to_workspace
        super().__init__(*args, **kwargs)

        if restrict_to_workspace:
            empty_label = "— Select assigned course —"
            choices = [("", empty_label)] + list(offering_choices or [])
            self.fields["offering_id"].choices = choices
            self.fields["offering_id"].required = True
            del self.fields["course_code"]
            if "cdp_doc" in self.fields:
                del self.fields["cdp_doc"]
            return

        courses = load_courses()
        if allow_cdp_upload:
            empty_label = "— Select course (optional if uploading) —"
        else:
            empty_label = "— Select course —"
        choices = [("", empty_label)] + [
            (c["code"], f"{c['code']} — {c['title']}") for c in courses
        ]
        self.fields["course_code"].choices = choices
        del self.fields["offering_id"]
        if not allow_cdp_upload:
            self.fields["course_code"].required = True
            del self.fields["cdp_doc"]

    def clean_cdp_doc(self):
        f = self.cleaned_data.get("cdp_doc")
        if not f:
            return f
        if not f.name.lower().endswith(".docx"):
            raise forms.ValidationError("Please upload a .docx file.")
        if f.size > 10 * 1024 * 1024:  # 10 MB
            raise forms.ValidationError("File is too large (max 10 MB).")
        return f

    def clean(self):
        data = super().clean()
        if self.restrict_to_workspace:
            if not (data.get("offering_id") or "").strip():
                raise forms.ValidationError(
                    "Select an assigned course and click Create draft."
                )
            return data
        if not self.allow_cdp_upload:
            if not (data.get("course_code") or "").strip():
                raise forms.ValidationError("Select a course and click Create draft.")
            return data
        if not data.get("course_code") and not data.get("cdp_doc"):
            raise forms.ValidationError(
                "Select a course and click Create draft, or upload your CDP document."
            )
        return data


class CDPEditForm(forms.Form):
    """Edit meta and CLOs. data['clos'] is a list of {code, description}."""
    course_code = forms.CharField(max_length=32, label="Course code")
    course_title = forms.CharField(max_length=255, label="Course title")
    semester = forms.CharField(max_length=32, label="Semester")
    academic_year = forms.CharField(max_length=32, label="Academic year")
    # CLOs: we'll handle as JSON in view or a simple textarea for MVP
    clos_json = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 12, "placeholder": '[{"code": "CLO1", "description": "..."}]'}),
        label="CLOs (JSON array)",
    )


class RequestSignOffForm(forms.Form):
    """Select users for PREPARED_BY_1 and PREPARED_BY_2."""
    prepared_by_1 = forms.ModelChoiceField(
        queryset=None,
        required=True,
        label="Prepared by (1)",
        empty_label="Select user",
    )
    prepared_by_2 = forms.ModelChoiceField(
        queryset=None,
        required=False,
        label="Prepared by (2)",
        empty_label="(Optional)",
    )

    def __init__(self, *args, **kwargs):
        from django.contrib.auth import get_user_model
        User = get_user_model()
        super().__init__(*args, **kwargs)
        self.fields["prepared_by_1"].queryset = User.objects.filter(is_active=True).order_by("email")
        self.fields["prepared_by_2"].queryset = User.objects.filter(is_active=True).order_by("email")
