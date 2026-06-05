from django import forms

from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from .models import ExamModerationRequest, ExamModerationCLO
from .validators import validate_exam_paper_is_pdf


class _ApprovedCdpChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return (
            f"{obj.course_code} — {obj.course_title} · {obj.semester} · "
            f"{obj.academic_year} · Rev {obj.revision} · Approved"
        )


class ExamModerationCreateForm(forms.Form):
    """
    Superusers: catalog or CDP upload.
    Normal users: only their own approved CDPs (enforced in clean + view).
    """

    SOURCE_TYPE_CHOICES = [
        ("COURSE_DB", "Select from course catalog"),
        ("CDP_UPLOAD", "Upload CDP document"),
    ]
    number_of_students_enrolled = forms.IntegerField(
        required=True,
        min_value=1,
        label="Number of enrolled students",
        help_text="Used to determine whether one or two exam paper versions are required.",
    )

    def __init__(self, *args, user=None, **kwargs):
        self._user = user
        self._is_superuser = bool(user and user.is_superuser)
        super().__init__(*args, **kwargs)
        if self._is_superuser:
            self.fields["source_type"] = forms.ChoiceField(choices=self.SOURCE_TYPE_CHOICES)
            self.fields["source_course"] = forms.ModelChoiceField(
                queryset=Course.objects.filter(active=True).order_by("code"),
                required=False,
                label="Course (from database)",
            )
            self.fields["cdp_file"] = forms.FileField(
                required=False,
                label="CDP document (.docx)",
            )
        else:
            self.fields["source_approved_cdp"] = _ApprovedCdpChoiceField(
                queryset=CDPDocument.objects.none(),
                required=True,
                label="Approved CDP",
                empty_label=None,
            )
            qs = CDPDocument.objects.filter(owner=user, status="APPROVED").order_by(
                "-updated_at"
            )
            self.fields["source_approved_cdp"].queryset = qs

    def clean(self):
        data = super().clean()
        if self._is_superuser:
            st = data.get("source_type")
            course = data.get("source_course")
            cdp_file = data.get("cdp_file")
            if st == "COURSE_DB" and not course:
                raise forms.ValidationError("Please select a course from the catalog.")
            if st == "CDP_UPLOAD" and not cdp_file:
                raise forms.ValidationError("Please upload a CDP document.")
            return data
        cdp = data.get("source_approved_cdp")
        if not cdp:
            raise forms.ValidationError("Please select an approved CDP.")
        if cdp.owner_id != self._user.id:
            raise forms.ValidationError("You can only use your own approved CDPs.")
        if cdp.status != "APPROVED":
            raise forms.ValidationError("The selected CDP must be approved.")
        return data


NATURE_OF_COURSE_CHOICES = [
    ("Theory", "Theory"),
    ("Theory with Lab", "Theory with Lab"),
    ("Practical", "Practical"),
]


class ExamModerationEditorForm(forms.ModelForm):
    nature_of_course = forms.ChoiceField(
        choices=NATURE_OF_COURSE_CHOICES,
        initial="Theory with Lab",
        label="Nature of Course",
    )
    date_of_examination = forms.DateField(
        required=False,
        label="Date of Examination",
        widget=forms.DateInput(
            attrs={"type": "date", "class": "form__input", "id": "id_date_of_examination"}
        ),
    )
    section_numbers_text = forms.CharField(
        required=False,
        label="Section No(s)",
        max_length=512,
        widget=forms.TextInput(
            attrs={
                "class": "form__input",
                "id": "id_section_numbers_text",
            }
        ),
    )
    number_of_students_enrolled = forms.IntegerField(
        required=False,
        min_value=1,
        label="Number of enrolled students",
        help_text="Used to determine whether one or two exam paper versions are required.",
    )

    class Meta:
        model = ExamModerationRequest
        fields = [
            "semester",
            "academic_year",
            "unit",
            "course_code",
            "course_title",
            "nature_of_course",
            "level",
            "specialization",
            "template_used_for",
            "number_of_students_enrolled",
            "mid_sem_exam_marks",
            "final_exam_marks",
            "date_of_examination",
            "section_numbers_text",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            current = (self.instance.nature_of_course or "").strip()
            if current and current not in dict(NATURE_OF_COURSE_CHOICES):
                self.initial.setdefault("nature_of_course", "Theory with Lab")


class ExamPaperUploadForm(forms.Form):
    """Exam paper is optional on Save; required only when submitting to Program Coordinator."""

    file = forms.FileField(
        label="Exam paper — Version 1",
        required=False,
        help_text="Only PDF files are accepted.",
        widget=forms.ClearableFileInput(attrs={"accept": "application/pdf,.pdf"}),
    )

    def clean_file(self):
        f = self.cleaned_data.get("file")
        if not f:
            return f
        validate_exam_paper_is_pdf(f)
        return f


class SupportingDocumentsUploadForm(forms.Form):
    """
    Supporting documents uploaded by the lecturer (e.g. Answer Key / Marking Scheme).
    Kept as a single PDF for now to match current storage model.
    """

    supporting_file = forms.FileField(
        label="Upload / replace key answers / marking scheme (PDF only):",
        required=False,
        help_text="Only PDF files are accepted.",
        widget=forms.ClearableFileInput(attrs={"accept": "application/pdf,.pdf"}),
    )

    def clean_supporting_file(self):
        f = self.cleaned_data.get("supporting_file")
        if not f:
            return f
        validate_exam_paper_is_pdf(f)
        return f


class ExamPaperUnlockForm(forms.Form):
    access_key = forms.CharField(
        label="Access key",
        widget=forms.PasswordInput(
            attrs={
                "autocomplete": "off",
                "placeholder": "Paste the access key you received",
            }
        ),
        help_text="The access key is not stored in Companion. Enter the key shared with you through an approved channel.",
    )


class ExamPaperVersion2UploadForm(forms.Form):
    version_2_file = forms.FileField(
        label="Exam paper — Version 2",
        required=False,
        help_text="Only PDF files are accepted.",
        widget=forms.ClearableFileInput(attrs={"accept": "application/pdf,.pdf"}),
    )

    def clean_version_2_file(self):
        f = self.cleaned_data.get("version_2_file")
        if not f:
            return f
        validate_exam_paper_is_pdf(f)
        return f

