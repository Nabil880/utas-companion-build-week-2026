from django import forms

from apps.catalog.models import Course
from apps.cdp_builder.access import (
    approved_cdps_for_exam_moderation,
    user_can_use_cdp_for_exam_moderation,
)
from apps.cdp_builder.models import CDPDocument
from .models import ExamModerationRequest, ExamModerationCLO
from .validators import validate_exam_paper_is_pdf


class _ApprovedCdpChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        branch_prefix = f"{obj.branch} · " if obj.branch else ""
        return (
            f"{branch_prefix}{obj.course_code} — {obj.course_title} · {obj.semester} · "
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
            if user and user.is_authenticated:
                qs = approved_cdps_for_exam_moderation(user)
            else:
                qs = CDPDocument.objects.none()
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
        if not user_can_use_cdp_for_exam_moderation(self._user, cdp):
            raise forms.ValidationError("You can only use your own approved CDPs.")
        if cdp.status != "APPROVED":
            raise forms.ValidationError("The selected CDP must be approved.")
        if not (cdp.branch or "").strip():
            raise forms.ValidationError(
                "This approved CDP does not have a branch. Please ask an administrator "
                "to update the CDP before starting Exam Moderation."
            )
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
        help_text="Enter the shared package access key the lecturer gave you through an approved channel.",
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


class ExamFormsClassAbsentPdfUploadForm(forms.Form):
    pdf_file = forms.FileField(label="Class Absent List PDF")

    def clean_pdf_file(self):
        f = self.cleaned_data["pdf_file"]
        name = (getattr(f, "name", "") or "").lower()
        if not name.endswith(".pdf"):
            raise forms.ValidationError("Please upload a PDF file.")
        return f


class ExamFormsManualFieldsForm(forms.Form):
    exam_hall = forms.CharField(label="Exam hall / room", max_length=128)
    exam_date = forms.DateField(label="Exam date", widget=forms.DateInput(attrs={"type": "date"}))
    exam_time = forms.CharField(label="Exam start time", max_length=64)
    exam_duration = forms.CharField(label="Exam duration", max_length=64)
    department = forms.CharField(label="Department", max_length=255, required=False)
    unit = forms.CharField(label="Unit", max_length=255, required=False)
    exam_type = forms.CharField(label="Exam type", max_length=64, required=False)
    semester = forms.CharField(label="Semester", max_length=32, required=False)
    academic_year = forms.CharField(label="Academic year", max_length=32, required=False)
    level_specialization = forms.CharField(label="Level / specialization", max_length=255, required=False)
    course_code = forms.CharField(label="Course code", max_length=32, required=False)
    course_name = forms.CharField(label="Course name", max_length=255, required=False)
    section_number = forms.CharField(label="Section number", max_length=32, required=False)
    lecturer_name = forms.CharField(label="Lecturer name", max_length=255, required=False)
    lecturer_mobile = forms.CharField(label="Lecturer mobile", max_length=64, required=False)
    invigilator_1_staff_id = forms.CharField(required=False, widget=forms.HiddenInput)
    invigilator_2_staff_id = forms.CharField(required=False, widget=forms.HiddenInput)
    exam_coordinator_1_name = forms.CharField(label="Exam coordinator 1 name", max_length=255, required=False)
    exam_coordinator_1_phone = forms.CharField(label="Exam coordinator 1 phone", max_length=64, required=False)
    exam_coordinator_2_name = forms.CharField(label="Exam coordinator 2 name", max_length=255, required=False)
    exam_coordinator_2_phone = forms.CharField(label="Exam coordinator 2 phone", max_length=64, required=False)
    college_emergency_phone = forms.CharField(label="College emergency phone", max_length=64, required=False)
    clinic_phone = forms.CharField(label="Clinic phone", max_length=64, required=False)

    invigilator_field_labels = {
        "invigilator_1_staff_id": "First invigilator",
        "invigilator_2_staff_id": "Second invigilator",
    }

    def __init__(
        self,
        *args,
        initial=None,
        invigilator_staff_choices: list[dict] | None = None,
        **kwargs,
    ):
        self._invigilator_staff_by_user_id = {
            str(choice["id"]): choice for choice in (invigilator_staff_choices or [])
        }
        initial = dict(initial or {})
        self._legacy_invigilator_names = {
            "invigilator_1_name": (initial.get("invigilator_1_name") or "").strip(),
            "invigilator_2_name": (initial.get("invigilator_2_name") or "").strip(),
        }
        super().__init__(*args, initial=initial, **kwargs)
        for name, field in self.fields.items():
            if name in self.invigilator_field_labels:
                continue
            css = field.widget.attrs.get("class", "")
            field.widget.attrs["class"] = f"{css} form__input".strip()

    def _resolve_invigilator_name(self, staff_id_field: str, name_key: str) -> str:
        raw_id = (self.cleaned_data.get(staff_id_field) or "").strip()
        if not raw_id:
            return self._legacy_invigilator_names.get(name_key, "")
        choice = self._invigilator_staff_by_user_id.get(raw_id)
        if not choice:
            raise forms.ValidationError("Select an invigilator from the list.")
        return (choice.get("name") or "").strip()

    def clean(self):
        cleaned = super().clean()
        if cleaned is None:
            return cleaned
        for staff_id_field, name_key, _label in (
            ("invigilator_1_staff_id", "invigilator_1_name", "First invigilator"),
            ("invigilator_2_staff_id", "invigilator_2_name", "Second invigilator"),
        ):
            try:
                cleaned[name_key] = self._resolve_invigilator_name(staff_id_field, name_key)
            except forms.ValidationError as exc:
                self.add_error(staff_id_field, exc)
        return cleaned

    def cleaned_manual_dict(self) -> dict[str, str]:
        data = self.cleaned_data
        out = {}
        skip_keys = {"invigilator_1_staff_id", "invigilator_2_staff_id"}
        for key in data:
            if key in skip_keys:
                continue
            val = data.get(key)
            if hasattr(val, "isoformat"):
                out[key] = val.isoformat()
            else:
                out[key] = (val or "").strip() if val is not None else ""
        out["invigilator_1_name"] = (data.get("invigilator_1_name") or "").strip()
        out["invigilator_2_name"] = (data.get("invigilator_2_name") or "").strip()
        return out

