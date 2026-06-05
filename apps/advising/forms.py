from __future__ import annotations

from decimal import Decimal

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError

from apps.catalog.models import Course
from apps.catalog.term_sequence import normalize_term_label, resolve_term_row

from .models import (
    AdvisingAction,
    AdvisingAdvisorNote,
    CourseAdvisingMeta,
    CurriculumPlan,
    CurriculumPlanCourse,
    ProjectionRun,
    RegistrarProjectionRequest,
    ProjectionSettings,
    UnitProjectionSettings,
)
from .policy_registry import RULE_GROUP_REGISTRY

User = get_user_model()


TRI_BOOLEAN_CHOICES = [
    ("", "— Not set —"),
    ("true", "Yes"),
    ("false", "No"),
]


def _coerce_tri_boolean(value):
    if value in ("true", True):
        return True
    if value in ("false", False):
        return False
    return None


class PolicyCloneForm(forms.Form):
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))


class PolicyPublishForm(forms.Form):
    effective_from = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))


class RegistrarProjectionRequestForm(forms.ModelForm):
    due_date = forms.DateField(required=True, widget=forms.DateInput(attrs={"type": "date"}))

    class Meta:
        model = RegistrarProjectionRequest
        fields = [
            "due_date",
            "note",
        ]
        widgets = {
            "note": forms.Textarea(attrs={"rows": 3}),
        }


class RuleValueForm(forms.Form):
    active = forms.BooleanField(required=False, initial=True)
    needs_review = forms.BooleanField(required=False)
    display_order = forms.IntegerField(required=False, initial=0, min_value=0)
    note = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, group_code: str, **kwargs):
        self.group_code = group_code
        self.schema = RULE_GROUP_REGISTRY[group_code]
        super().__init__(*args, **kwargs)
        for field in self.schema["fields"]:
            name = field["name"]
            label = field["label"]
            field_type = field["type"]
            if field_type == "text":
                self.fields[name] = forms.CharField(required=False, label=label)
            elif field_type == "textarea":
                self.fields[name] = forms.CharField(
                    required=False,
                    label=label,
                    widget=forms.Textarea(attrs={"rows": 3}),
                )
            elif field_type == "integer":
                self.fields[name] = forms.IntegerField(required=False, label=label)
            elif field_type == "decimal":
                self.fields[name] = forms.DecimalField(required=False, label=label, decimal_places=2, max_digits=8)
            elif field_type == "choice":
                self.fields[name] = forms.ChoiceField(
                    required=False,
                    label=label,
                    choices=field["choices"],
                )
            elif field_type == "tri_boolean":
                self.fields[name] = forms.ChoiceField(
                    required=False,
                    label=label,
                    choices=TRI_BOOLEAN_CHOICES,
                )
            else:
                raise ValueError(f"Unsupported policy field type: {field_type}")

    def clean(self):
        cleaned_data = super().clean()
        json_payload = {}
        scope_key = ""
        scope_value = ""
        specialization = ""
        from_level = ""
        to_level = ""
        numeric_value = None
        decimal_value = None
        text_value = ""
        boolean_value = None

        for field in self.schema["fields"]:
            name = field["name"]
            value = cleaned_data.get(name)
            field_type = field["type"]
            if field_type == "tri_boolean":
                json_payload[name] = _coerce_tri_boolean(value)
            else:
                json_payload[name] = value

        if "scope_label" in json_payload and json_payload["scope_label"]:
            scope_key = "scope_label"
            scope_value = json_payload["scope_label"]
        if "level_or_scope" in json_payload and json_payload["level_or_scope"]:
            scope_key = "level_or_scope"
            scope_value = json_payload["level_or_scope"]
        if "level" in json_payload and json_payload["level"]:
            scope_key = "level"
            scope_value = json_payload["level"]
        if "from_level" in json_payload:
            from_level = json_payload.get("from_level") or ""
        if "to_level" in json_payload:
            to_level = json_payload.get("to_level") or ""
        if "current_level" in json_payload:
            from_level = json_payload.get("current_level") or from_level
        if "target_level" in json_payload:
            to_level = json_payload.get("target_level") or to_level

        for key in (
            "minimum_credits_for_progression",
            "minimum_earned_credit_hours",
            "max_mix_count_per_student",
            "maximum_study_years",
            "warning_threshold",
            "escalation_threshold",
            "maximum_withdrawals_allowed",
            "withdrawal_deadline_week",
            "maximum_postponements_allowed",
            "maximum_standard_postponements",
            "postponement_deadline_week",
        ):
            if json_payload.get(key) not in ("", None):
                numeric_value = json_payload[key]
                break

        for key in (
            "minimum_level_gpa",
            "minimum_cumulative_gpa",
            "minimum_gpa",
            "minimum_ielts_score",
            "minimum_fdl4_score",
        ):
            if json_payload.get(key) not in ("", None):
                decimal_value = Decimal(str(json_payload[key]))
                break

        for key in (
            "allowed",
            "same_semester_prerequisite_exception_allowed",
            "probation_undertaking_required",
            "applies_to_probation_students",
            "applies_to_at_risk_students",
            "applies_to_all_students",
            "english_required",
            "undertaking_required",
            "lower_level_course_withdrawal_allowed",
            "applies_in_fall",
            "applies_in_spring",
            "applies_in_summer",
            "mixed_level_lower_course_withdrawal_blocked",
            "monitoring_required",
            "escalation_required",
            "allows_consecutive_postponements",
            "allows_nonconsecutive_postponements",
            "exceptional_third_postponement_allowed",
            "exceptional_circumstances_required",
            "allowance_paid_during_postponement",
            "next_semester_status_update_required",
            "counts_toward_maximum_study_duration",
            "prerequisite_must_have_been_attempted_before",
            "prerequisite_must_be_failed_or_not_passed",
            "applies_to_all_courses",
            "applies_to_tagged_courses_only",
            "theory_practical_pairing_required",
            "block_invalid_prerequisite_selection",
            "warn_on_missing_theory_practical_pair",
            "allow_registrar_override",
            "special_follow_up_required",
            "repeated_passed_course_withdrawal_blocked",
        ):
            if key in json_payload and json_payload[key] is not None:
                boolean_value = json_payload[key]
                break

        for key in (
            "eligibility_note",
            "advisory_note",
            "conditions",
            "restriction_note",
            "approval_note",
            "undertaking_note",
            "follow_up_note",
            "escalation_note",
            "operational_note",
            "exception_note",
            "pairing_note",
            "approval_route_label",
            "title",
        ):
            if json_payload.get(key):
                text_value = json_payload[key]
                break

        cleaned_data["scope_key"] = scope_key
        cleaned_data["scope_value"] = scope_value
        cleaned_data["specialization"] = specialization
        cleaned_data["from_level"] = from_level
        cleaned_data["to_level"] = to_level
        cleaned_data["numeric_value"] = numeric_value
        cleaned_data["decimal_value"] = decimal_value
        cleaned_data["text_value"] = text_value
        cleaned_data["boolean_value"] = boolean_value
        cleaned_data["json_payload"] = json_payload
        return cleaned_data


class CurriculumPlanForm(forms.ModelForm):
    class Meta:
        model = CurriculumPlan
        fields = ["specialization", "curriculum_version", "title", "notes", "active"]
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, staff_unit=None, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.accounts.staff_org import specialization_dropdown_choices_for_unit

        choices = specialization_dropdown_choices_for_unit(staff_unit)
        self.staff_unit = (staff_unit or "").strip()
        self.allow_curriculum_plan_create = bool(choices)
        if choices:
            self.fields["specialization"] = forms.ChoiceField(
                label="Specialization",
                choices=[("", "---------")] + choices,
                required=True,
                widget=forms.Select(attrs={"class": "form__select"}),
            )


class CurriculumPlanCourseForm(forms.ModelForm):
    class Meta:
        model = CurriculumPlanCourse
        fields = [
            "course",
            "planned_course_code",
            "planned_course_title",
            "level_bucket",
            "semester_in_level",
            "course_type_name",
            "active",
            "available_for_next_projection_cycle",
            "equivalent_course",
            "replacement_course",
            "display_order",
            "notes",
        ]
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 2}),
            "planned_course_title": forms.TextInput(attrs={"placeholder": "Title when not in catalog"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["course"].required = False
        self.fields["course"].queryset = Course.objects.filter(active=True).order_by("code")
        self.fields["equivalent_course"].queryset = Course.objects.filter(active=True).order_by("code")
        self.fields["replacement_course"].queryset = Course.objects.filter(active=True).order_by("code")
        # Rules-first strict dropdowns (workbook-aligned).
        self.fields["level_bucket"] = forms.ChoiceField(
            required=True,
            label="Level",
            choices=[("", "---------")] + list(CurriculumPlanCourse.LEVEL_BUCKET_CHOICES),
            widget=forms.Select(attrs={"class": "form__select"}),
        )
        self.fields["semester_in_level"] = forms.ChoiceField(
            required=True,
            label="Semester in level",
            choices=[("", "---------")] + list(CurriculumPlanCourse.SEMESTER_IN_LEVEL_CHOICES),
            widget=forms.Select(attrs={"class": "form__select"}),
        )
        self.fields["course_type_name"] = forms.ChoiceField(
            required=True,
            label="Course Type Name",
            choices=[("", "---------")] + list(CurriculumPlanCourse.COURSE_TYPE_NAME_CHOICES),
            widget=forms.Select(attrs={"class": "form__select"}),
        )
        # Preserve existing values when editing a legacy row that isn't yet coerced.
        if self.instance and self.instance.pk:
            if (self.instance.level_bucket or "").strip() and self.instance.level_bucket not in dict(CurriculumPlanCourse.LEVEL_BUCKET_CHOICES):
                self.fields["level_bucket"].choices = [("", "---------"), (self.instance.level_bucket, self.instance.level_bucket)] + list(
                    CurriculumPlanCourse.LEVEL_BUCKET_CHOICES
                )
            if (self.instance.course_type_name or "").strip() and self.instance.course_type_name not in dict(CurriculumPlanCourse.COURSE_TYPE_NAME_CHOICES):
                self.fields["course_type_name"].choices = [("", "---------"), (self.instance.course_type_name, self.instance.course_type_name)] + list(
                    CurriculumPlanCourse.COURSE_TYPE_NAME_CHOICES
                )

    def clean(self):
        cleaned = super().clean()
        course = cleaned.get("course")
        code = (cleaned.get("planned_course_code") or "").strip()
        if not course and not code:
            raise ValidationError("Link a catalog course or enter a planned course code.")
        if course:
            cleaned["planned_course_code"] = ""
            cleaned["planned_course_title"] = ""
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        # Transitional compatibility fields (not registrar-facing truth).
        entry_code = (instance.course.code if instance.course_id else instance.planned_course_code) or ""
        instance.requirement_type = CurriculumPlanCourse.derive_requirement_type(
            course_type_name=instance.course_type_name,
            course_code=entry_code,
        )
        instance.course_type_category = CurriculumPlanCourse.derive_course_type_category(
            course_type_name=instance.course_type_name,
            course_code=entry_code,
        )
        # Keep recommended_semester consistent for old stage parsing.
        if instance.semester_in_level == CurriculumPlanCourse.SEMESTER_IN_LEVEL_1:
            instance.recommended_semester = "Semester 1"
        elif instance.semester_in_level == CurriculumPlanCourse.SEMESTER_IN_LEVEL_2:
            instance.recommended_semester = "Semester 2"
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class CourseAdvisingMetaForm(forms.ModelForm):
    advisory_tags_text = forms.CharField(
        required=False,
        label="Manual added tags",
        help_text="Comma-separated override tags to add on top of the derived profile",
    )
    manual_removed_tags_text = forms.CharField(
        required=False,
        label="Manual removed tags",
        help_text="Comma-separated derived tags to suppress from the advisor view",
    )
    manual_notes = forms.CharField(
        required=False,
        label="Manual notes",
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Internal advising note layered on top of the derived profile",
    )
    future_flags_text = forms.CharField(
        required=False,
        label="Future flags",
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="JSON object for future advising flags",
    )

    class Meta:
        model = CourseAdvisingMeta
        fields = [
            "offered_in_fall",
            "offered_in_spring",
            "offered_in_summer",
            "theory_practical_pairing_group",
            "pairing_role",
            "progression_category",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields["advisory_tags_text"].initial = ", ".join(self.instance.advisory_tags or [])
            self.fields["manual_removed_tags_text"].initial = ", ".join(self.instance.manual_removed_tags or [])
            self.fields["manual_notes"].initial = self.instance.manual_notes or ""
            if self.instance.future_flags:
                import json

                self.fields["future_flags_text"].initial = json.dumps(self.instance.future_flags, indent=2, sort_keys=True)

    def clean_advisory_tags_text(self):
        raw = self.cleaned_data.get("advisory_tags_text", "")
        return [item.strip() for item in raw.split(",") if item.strip()]

    def clean_manual_removed_tags_text(self):
        raw = self.cleaned_data.get("manual_removed_tags_text", "")
        return [item.strip() for item in raw.split(",") if item.strip()]

    def clean_future_flags_text(self):
        import json

        raw = (self.cleaned_data.get("future_flags_text") or "").strip()
        if not raw:
            return {}
        return json.loads(raw)


class AdvisingAdvisorNoteForm(forms.ModelForm):
    class Meta:
        model = AdvisingAdvisorNote
        fields = ["body", "pinned"]
        widgets = {
            "body": forms.Textarea(attrs={"rows": 4, "placeholder": "Add an advising note..."}),
        }


class AdvisingSimulationForm(forms.Form):
    simulate_failed_courses = forms.ChoiceField(
        required=False,
        choices=[
            ("", "No change"),
            ("1", "Simulate one failed course"),
            ("2", "Simulate two failed courses"),
        ],
    )
    simulate_english_met = forms.BooleanField(
        required=False,
        label="Simulate English requirement satisfied (advisory check)",
    )
    simulate_repeat_course_passed = forms.CharField(required=False, label="Repeat course passed")
    target_course_codes = forms.CharField(required=False, label="Target course codes")


class ProjectionReviewForm(forms.Form):
    status = forms.ChoiceField(
        choices=[
            ("DRAFT", "Draft"),
            ("REVIEWED", "Reviewed"),
            ("FINALIZED", "Finalized"),
        ]
    )


class ProjectionOverrideForm(forms.Form):
    course = forms.ModelChoiceField(queryset=Course.objects.none())
    action = forms.ChoiceField(
        choices=[
            ("add", "Add course"),
            ("remove", "Remove course"),
        ]
    )
    override_reason = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["course"].queryset = Course.objects.filter(active=True).order_by("code")


class ProjectionSettingsForm(forms.ModelForm):
    class Meta:
        model = ProjectionSettings
        fields = [
            "minimum_target_credits",
            "normal_target_credits",
            "upper_caution_credits",
            "max_recommended_courses_per_student",
            "include_failed_repeats_first",
            "include_mixed_level_if_allowed",
        ]

    def clean(self):
        cleaned = super().clean()
        minimum = cleaned.get("minimum_target_credits")
        normal = cleaned.get("normal_target_credits")
        upper = cleaned.get("upper_caution_credits")
        if minimum is not None and normal is not None and minimum > normal:
            self.add_error("normal_target_credits", "Normal target credits must be greater than or equal to the minimum target.")
        if normal is not None and upper is not None and normal > upper:
            self.add_error("upper_caution_credits", "Upper caution credits must be greater than or equal to the normal target.")
        return cleaned


class UnitProjectionSettingsForm(forms.ModelForm):
    """Unit is chosen via registrar page (URL), not this form."""

    class Meta:
        model = UnitProjectionSettings
        fields = [
            "minimum_target_credits",
            "normal_target_credits",
            "upper_caution_credits",
            "max_recommended_courses_per_student",
            "include_failed_repeats_first",
            "include_mixed_level_if_allowed",
        ]

    def clean(self):
        cleaned = super().clean()
        minimum = cleaned.get("minimum_target_credits")
        normal = cleaned.get("normal_target_credits")
        upper = cleaned.get("upper_caution_credits")
        if minimum is not None and normal is not None and minimum > normal:
            self.add_error("normal_target_credits", "Normal target credits must be greater than or equal to the minimum target.")
        if normal is not None and upper is not None and normal > upper:
            self.add_error("upper_caution_credits", "Upper caution credits must be greater than or equal to the normal target.")
        return cleaned


class AdvisingActionForm(forms.ModelForm):
    courses = forms.ModelMultipleChoiceField(
        queryset=Course.objects.none(),
        required=False,
    )
    include_rule_snapshot = forms.BooleanField(required=False, initial=True)

    class Meta:
        model = AdvisingAction
        fields = [
            "action_type",
            "title",
            "summary",
            "student_reason",
            "advisor_remarks",
            "concerns_discussed",
            "agreed_actions",
            "undertaking_reason",
            "undertaking_trigger",
            "escalation_reason",
            "recommended_decision",
            "notes",
            "next_step",
            "meeting_date",
            "meeting_mode",
            "follow_up_date",
            "due_date",
            "assigned_to",
            "escalated_to",
            "urgency",
            "typed_student_name",
            "typed_advisor_name",
            "acknowledgment_checked",
            "courses",
            "include_rule_snapshot",
        ]
        widgets = {
            "summary": forms.Textarea(attrs={"rows": 3}),
            "student_reason": forms.Textarea(attrs={"rows": 3}),
            "advisor_remarks": forms.Textarea(attrs={"rows": 3}),
            "concerns_discussed": forms.Textarea(attrs={"rows": 3}),
            "agreed_actions": forms.Textarea(attrs={"rows": 3}),
            "undertaking_reason": forms.Textarea(attrs={"rows": 3}),
            "escalation_reason": forms.Textarea(attrs={"rows": 3}),
            "recommended_decision": forms.Textarea(attrs={"rows": 3}),
            "notes": forms.Textarea(attrs={"rows": 3}),
            "meeting_date": forms.DateInput(attrs={"type": "date"}),
            "follow_up_date": forms.DateInput(attrs={"type": "date"}),
            "due_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, student=None, user=None, **kwargs):
        self.student = student
        self.user = user
        super().__init__(*args, **kwargs)
        self.fields["courses"].queryset = Course.objects.filter(active=True).order_by("code")
        self.fields["assigned_to"].queryset = User.objects.filter(
            staff_profile__isnull=False
        ).distinct().order_by("first_name", "last_name", "username")
        if self.instance.pk:
            self.fields["courses"].initial = self.instance.linked_courses.values_list("course_id", flat=True)


class AdvisingActionStatusForm(forms.Form):
    status = forms.ChoiceField(choices=AdvisingAction.STATUS_CHOICES)
    status_note = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))


class AdvisingActionAttachmentForm(forms.Form):
    label = forms.CharField(required=False)
    file = forms.FileField()


class AdvisingImportFreshnessForm(forms.Form):
    """Superuser-only: transcript ZIP anchor term + semester gap (see AdvisingImportSettings)."""

    transcript_anchor_term_label = forms.CharField(
        required=False,
        max_length=64,
        label="Fixed pivot term",
        widget=forms.TextInput(attrs={"class": "form__input", "placeholder": "e.g. 2025 Spring", "autocomplete": "off"}),
    )
    max_semester_gap = forms.CharField(
        required=False,
        max_length=4,
        label="Max semester gap",
        help_text="Latest grades term must be within this many regular semesters of the anchor. Leave empty to use the environment default.",
        widget=forms.TextInput(
            attrs={"class": "form__input", "inputmode": "numeric", "pattern": "[0-9]*", "placeholder": "", "autocomplete": "off"}
        ),
    )

    def clean_transcript_anchor_term_label(self):
        raw = (self.cleaned_data.get("transcript_anchor_term_label") or "").strip()
        if not raw:
            return ""
        normalized = normalize_term_label(raw)
        if not normalized:
            raise ValidationError("Use a year plus Fall, Spring, or Summer (e.g. 2025 Spring).")
        if not resolve_term_row(raw):
            raise ValidationError(f"«{normalized}» is not in the academic term catalog.")
        return normalized

    def clean_max_semester_gap(self):
        raw = (self.cleaned_data.get("max_semester_gap") or "").strip()
        if not raw:
            return None
        try:
            v = int(raw)
        except ValueError as exc:
            raise ValidationError("Enter a whole number.") from exc
        if v < 0 or v > 64:
            raise ValidationError("Must be between 0 and 64.")
        return v


class ProjectionManualCoursePickForm(forms.Form):
    """Add a catalog course to the advisor-adjusted next-semester list (run review)."""

    course = forms.ModelChoiceField(
        queryset=Course.objects.none(),
        label="Course",
        widget=forms.Select(attrs={"class": "form__select"}),
        error_messages={
            "invalid_choice": (
                "This course is not currently addable. It may already be passed, registered, projected, "
                "blocked by elective slots/stage rules, or outside the allowed projection scope."
            )
        },
    )
    override_reason = forms.CharField(
        required=False,
        label="Advisor note (optional)",
        widget=forms.Textarea(attrs={"rows": 2, "class": "form__input"}),
    )

    def __init__(
        self,
        *args,
        projection=None,
        student=None,
        curriculum_plan: CurriculumPlan | None = None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        from apps.advising.course_equivalencies import canonicalize_advising_course_code
        from apps.advising.evaluation_resolvers import AdvisingContextBuilder, _normalize_level
        from apps.advising.projection_course_labels import projection_state_dict_is_elective_row

        qs = Course.objects.none()
        if student and curriculum_plan:
            active_codes = set()
            if projection is not None:
                active_codes = {
                    canonicalize_advising_course_code(code)
                    for code in projection.items.filter(included=True, manually_removed=False).values_list("course__code", flat=True)
                }
            summary = (getattr(projection, "candidate_summary_json", None) or {}) if projection is not None else {}
            states = summary.get("current_level_course_states") or []
            elective_remaining = (summary.get("current_level_completion") or {}).get("remaining_elective_slots")
            ids: list[int] = []
            plan_rows = list(curriculum_plan.plan_courses.filter(active=True).select_related("course"))
            if states:
                eligible_codes = set()
                for state in states:
                    code = canonicalize_advising_course_code(state.get("course_code") or state.get("display_code") or "")
                    if not code or code in active_codes or not state.get("projected_eligible"):
                        continue
                    if projection_state_dict_is_elective_row(state) and elective_remaining == 0:
                        continue
                    eligible_codes.add(code)
                for pc in plan_rows:
                    if pc.course_id and canonicalize_advising_course_code(pc.entry_code) in eligible_codes:
                        ids.append(pc.course_id)
            else:
                ctx = AdvisingContextBuilder().build(student=student)
                clk = (ctx.current_level_key or "").strip()
                for pc in plan_rows:
                    if not pc.course_id:
                        continue
                    if _normalize_level(pc.level_bucket or "") != clk:
                        continue
                    ids.append(pc.course_id)
            if ids:
                qs = Course.objects.filter(pk__in=set(ids), active=True).order_by("code")
        active_next_ids: set[int] = set()
        if projection is not None:
            active_next_ids = set(
                projection.items.filter(included=True, manually_removed=False).values_list("course_id", flat=True)
            )
        if active_next_ids:
            qs = qs.exclude(pk__in=active_next_ids)
        self.fields["course"].queryset = qs
        self.fields["course"].label_from_instance = self._course_option_label

    @staticmethod
    def _course_option_label(course: Course) -> str:
        credits = course.credit_hours if course.credit_hours is not None else "—"
        return f"{course.code} — {course.title} ({credits} cr)"


# Backward-compatible name
AdvisingImportAnchorForm = AdvisingImportFreshnessForm
