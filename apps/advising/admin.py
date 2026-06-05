from django import forms
from django.contrib import admin

from .data.prerequisite_storage import normalize_prerequisite_corequisite_storage_with_catalog_aliases

from .models import (
    AdvisingAIJob,
    AdvisingAIOutput,
    AdvisingAdvisorNote,
    AdvisingAction,
    AdvisingActionAttachment,
    AdvisingActionAuditLog,
    AdvisingActionCourse,
    AdvisingActionGeneratedDocument,
    AdvisingActionStatusLog,
    AdvisingImportBatch,
    AdvisingStudentProfile,
    CourseAdvisingMeta,
    CurriculumPlan,
    CurriculumPlanCourse,
    PolicyPack,
    PolicyPackVersion,
    ProjectionOverrideLog,
    ProjectionRun,
    ProjectionSettings,
    UnitProjectionSettings,
    RuleAuditLog,
    RuleDefinition,
    RuleGroup,
    RuleValue,
    StudentRuleEvaluationItem,
    StudentRuleEvaluation,
    StudentRuleEvaluationRun,
    StudentProjection,
    StudentProjectionExclusion,
    StudentProjectionItem,
    StudentCurrentRegistration,
)


@admin.register(AdvisingImportBatch)
class AdvisingImportBatchAdmin(admin.ModelAdmin):
    list_display = ("id", "status", "created_by", "created_at")
    search_fields = ("created_by__username", "created_by__email")


@admin.register(StudentCurrentRegistration)
class StudentCurrentRegistrationAdmin(admin.ModelAdmin):
    list_display = ("profile", "course_code", "section", "session_slots", "term_label", "created_at")
    search_fields = ("course_code", "course_title", "profile__student_id")
    list_filter = ("term_label",)


@admin.register(AdvisingStudentProfile)
class AdvisingStudentProfileAdmin(admin.ModelAdmin):
    list_display = (
        "student_id",
        "student_name",
        "level",
        "cumulative_gpa",
        "semester_gpa",
        "is_on_probation",
        "analysis_status",
        "updated_at",
    )
    search_fields = ("student_id", "student_name")
    list_filter = ("is_on_probation", "analysis_status", "level")


@admin.register(AdvisingAdvisorNote)
class AdvisingAdvisorNoteAdmin(admin.ModelAdmin):
    list_display = ("student", "author", "pinned", "updated_at")
    list_filter = ("pinned", "author")
    search_fields = ("student__student_id", "student__student_name", "body")


@admin.register(AdvisingAIJob)
class AdvisingAIJobAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "profile",
        "status",
        "purpose",
        "model_used",
        "correlation_id",
        "created_at",
        "started_at",
        "completed_at",
    )
    list_filter = ("status", "purpose")
    search_fields = ("profile__student_id", "correlation_id", "celery_task_id")
    readonly_fields = (
        "profile",
        "requested_by",
        "status",
        "purpose",
        "celery_task_id",
        "correlation_id",
        "model_used",
        "error_code",
        "user_message",
        "admin_diagnostic_json",
        "privacy_summary_json",
        "input_hash",
        "created_at",
        "started_at",
        "completed_at",
        "updated_at",
    )


@admin.register(AdvisingAIOutput)
class AdvisingAIOutputAdmin(admin.ModelAdmin):
    list_display = ("output_type", "student", "projection", "action", "status", "stale", "generated_at")
    list_filter = ("output_type", "status", "stale")
    search_fields = ("student__student_id", "student__student_name", "projection__student__student_id", "action__student__student_id")


@admin.register(AdvisingAction)
class AdvisingActionAdmin(admin.ModelAdmin):
    list_display = ("student", "action_type", "status", "owner", "urgency", "updated_at")
    list_filter = ("action_type", "status", "urgency")
    search_fields = ("student__student_id", "student__student_name", "title", "summary")


@admin.register(AdvisingActionCourse)
class AdvisingActionCourseAdmin(admin.ModelAdmin):
    list_display = ("action", "course", "created_at")
    search_fields = ("action__student__student_id", "course__code", "course__title")


@admin.register(AdvisingActionAttachment)
class AdvisingActionAttachmentAdmin(admin.ModelAdmin):
    list_display = ("action", "label", "uploaded_by", "uploaded_at")
    search_fields = ("action__student__student_id", "label", "artifact__original_name")


@admin.register(AdvisingActionGeneratedDocument)
class AdvisingActionGeneratedDocumentAdmin(admin.ModelAdmin):
    list_display = ("action", "kind", "template_key", "generated_by", "generated_at")
    search_fields = ("action__student__student_id", "template_key")


@admin.register(AdvisingActionStatusLog)
class AdvisingActionStatusLogAdmin(admin.ModelAdmin):
    list_display = ("action", "status", "changed_by", "created_at")
    list_filter = ("status",)
    search_fields = ("action__student__student_id", "status_note")


@admin.register(AdvisingActionAuditLog)
class AdvisingActionAuditLogAdmin(admin.ModelAdmin):
    list_display = ("action", "event_type", "actor", "created_at")
    list_filter = ("event_type",)
    search_fields = ("action__student__student_id", "note")


@admin.register(PolicyPack)
class PolicyPackAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "updated_at")
    search_fields = ("code", "name")


@admin.register(PolicyPackVersion)
class PolicyPackVersionAdmin(admin.ModelAdmin):
    list_display = ("policy_pack", "version_number", "status", "is_active", "effective_from", "effective_to")
    list_filter = ("status", "is_active", "policy_pack")
    search_fields = ("policy_pack__name", "policy_pack__code")


@admin.register(RuleGroup)
class RuleGroupAdmin(admin.ModelAdmin):
    list_display = ("code", "label", "sort_order")
    ordering = ("sort_order", "label")


@admin.register(RuleDefinition)
class RuleDefinitionAdmin(admin.ModelAdmin):
    list_display = ("code", "label", "group", "value_type", "sort_order")
    list_filter = ("group", "value_type")
    search_fields = ("code", "label")


@admin.register(RuleValue)
class RuleValueAdmin(admin.ModelAdmin):
    list_display = ("rule_definition", "policy_version", "scope_value", "active", "needs_review", "display_order")
    list_filter = ("policy_version", "rule_definition__group", "active", "needs_review")
    search_fields = ("rule_definition__code", "scope_value", "note")


@admin.register(RuleAuditLog)
class RuleAuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "action", "entity_type", "entity_id", "actor", "policy_version")
    list_filter = ("action", "entity_type")
    search_fields = ("entity_type", "entity_id", "notes")


@admin.register(CurriculumPlan)
class CurriculumPlanAdmin(admin.ModelAdmin):
    list_display = ("specialization", "curriculum_version", "active", "updated_at")
    list_filter = ("active", "specialization")
    search_fields = ("specialization", "curriculum_version", "title")


class CurriculumPlanCourseAdminForm(forms.ModelForm):
    """Normalizes plan-row prerequisite/co-requisite snapshots on save (NONE / blank / spacing)."""

    class Meta:
        model = CurriculumPlanCourse
        fields = "__all__"

    def clean_prerequisite_code(self):
        return normalize_prerequisite_corequisite_storage_with_catalog_aliases(
            self.cleaned_data.get("prerequisite_code") or ""
        )

    def clean_corequisite_code(self):
        return normalize_prerequisite_corequisite_storage_with_catalog_aliases(
            self.cleaned_data.get("corequisite_code") or ""
        )


@admin.register(CurriculumPlanCourse)
class CurriculumPlanCourseAdmin(admin.ModelAdmin):
    form = CurriculumPlanCourseAdminForm
    list_display = (
        "plan",
        "course",
        "planned_course_code",
        "level_bucket",
        "semester_in_level",
        "course_type_name",
        "credit_hours",
        "prerequisite_code",
        "corequisite_code",
        "recommended_semester",
        "available_for_next_projection_cycle",
        "active",
    )
    list_filter = (
        "semester_in_level",
        "available_for_next_projection_cycle",
        "active",
        "plan__specialization",
    )
    search_fields = ("plan__specialization", "course__code", "course__title", "planned_course_code", "planned_course_title")
    readonly_fields = (
        "course_type_category",
        "requirement_type",
        "recommended_semester",
        "credit_hours",
        "created_at",
        "updated_at",
    )
    fieldsets = (
        (
            "Plan & course identity",
            {
                "fields": (
                    "plan",
                    "course",
                    "planned_course_code",
                    "planned_course_title",
                    "workbook_course_title",
                    "active",
                    "available_for_next_projection_cycle",
                    "display_order",
                ),
            },
        ),
        (
            "Official advising (workbook / projection)",
            {
                "fields": (
                    "course_type_name",
                    "credit_hours",
                    "level_bucket",
                    "semester_in_level",
                    "recommended_semester",
                ),
                "description": "Use <strong>Course type name</strong> as the official registrar/workbook label. "
                "Projection Engine v2 uses this field — not the legacy requirement type in the section below.",
            },
        ),
        (
            "Curriculum row requirements (plan snapshot)",
            {
                "fields": (
                    "prerequisite_code",
                    "corequisite_code",
                    "equivalent_course",
                    "replacement_course",
                ),
                "description": "Stored on this curriculum row only (not copied from the catalog Course record). "
                "Use NONE or leave blank for no prerequisite/co-requisite.",
            },
        ),
        (
            "Legacy / internal",
            {
                "fields": (
                    "requirement_type",
                    "course_type_category",
                ),
                "description": "<strong>Requirement type</strong> is a legacy bucket from older imports; it does not "
                "replace or override <strong>Course type name</strong> for advising or Projection Engine v2. "
                "<strong>Course type category</strong> is a derived internal bucket.",
            },
        ),
        (
            "Metadata",
            {
                "fields": ("notes", "created_at", "updated_at"),
            },
        ),
    )


@admin.register(CourseAdvisingMeta)
class CourseAdvisingMetaAdmin(admin.ModelAdmin):
    list_display = (
        "course",
        "offered_in_fall",
        "offered_in_spring",
        "offered_in_summer",
        "theory_practical_pairing_group",
        "pairing_role",
        "progression_category",
        "updated_at",
    )
    search_fields = (
        "course__code",
        "course__title",
        "theory_practical_pairing_group",
        "pairing_role",
        "progression_category",
        "manual_notes",
    )


@admin.register(ProjectionSettings)
class ProjectionSettingsAdmin(admin.ModelAdmin):
    list_display = ("code", "minimum_target_credits", "normal_target_credits", "upper_caution_credits", "updated_at")


@admin.register(UnitProjectionSettings)
class UnitProjectionSettingsAdmin(admin.ModelAdmin):
    list_display = ("unit", "minimum_target_credits", "normal_target_credits", "upper_caution_credits", "updated_at")
    search_fields = ("unit",)


@admin.register(ProjectionRun)
class ProjectionRunAdmin(admin.ModelAdmin):
    list_display = ("id", "advisor", "target_term", "status", "stale", "ready_for_export", "generated_at")
    list_filter = ("target_term", "status", "stale", "ready_for_export")
    search_fields = ("advisor__username", "advisor__email")


@admin.register(StudentProjection)
class StudentProjectionAdmin(admin.ModelAdmin):
    list_display = ("student", "run", "status", "confidence_type", "advisor_review_required", "stale")
    list_filter = ("status", "confidence_type", "advisor_review_required", "stale")
    search_fields = ("student__student_id", "student__student_name")


@admin.register(StudentProjectionItem)
class StudentProjectionItemAdmin(admin.ModelAdmin):
    list_display = ("projection", "course", "source_bucket", "reason_code", "included", "manually_added", "manually_removed")
    list_filter = ("source_bucket", "included", "manually_added", "manually_removed")
    search_fields = ("projection__student__student_id", "course__code", "reason_code")


@admin.register(StudentProjectionExclusion)
class StudentProjectionExclusionAdmin(admin.ModelAdmin):
    list_display = ("projection", "course_code", "reason_code", "source_bucket")
    list_filter = ("reason_code", "source_bucket")
    search_fields = ("projection__student__student_id", "course_code", "course_title")


@admin.register(ProjectionOverrideLog)
class ProjectionOverrideLogAdmin(admin.ModelAdmin):
    list_display = ("projection", "action", "actor", "course", "created_at")
    list_filter = ("action",)
    search_fields = ("projection__student__student_id", "actor__username", "course__code")


@admin.register(StudentRuleEvaluation)
class StudentRuleEvaluationAdmin(admin.ModelAdmin):
    list_display = ("student", "rule_code", "policy_version", "severity", "evaluated_at")
    list_filter = ("severity", "policy_version")
    search_fields = ("student__student_id", "rule_code", "reason")


@admin.register(StudentRuleEvaluationRun)
class StudentRuleEvaluationRunAdmin(admin.ModelAdmin):
    list_display = ("student", "policy_version", "overall_status", "simulation_mode", "evaluated_at")
    list_filter = ("overall_status", "simulation_mode", "policy_version")
    search_fields = ("student__student_id", "snapshot_fingerprint")


@admin.register(StudentRuleEvaluationItem)
class StudentRuleEvaluationItemAdmin(admin.ModelAdmin):
    list_display = ("run", "rule_code", "status", "severity", "order_index")
    list_filter = ("status", "severity")
    search_fields = ("rule_code", "rule_label", "short_reason")
