from django.contrib import admin
from .models import CDPDocument, CDPSignOff, CDPAIApprovalReview, CDPAIReviewJob, CDPAIReviewBaseline, CDPTemplate


@admin.register(CDPDocument)
class CDPDocumentAdmin(admin.ModelAdmin):
    list_display = ("course_code", "course_title", "branch", "semester", "academic_year", "status", "owner", "revision", "updated_at")
    list_filter = ("status", "branch", "semester")
    search_fields = ("course_code", "course_title")
    raw_id_fields = ("owner", "workflow")


@admin.register(CDPSignOff)
class CDPSignOffAdmin(admin.ModelAdmin):
    list_display = ("cdp_document", "signoff_key", "assigned_to", "status", "signed_by", "signed_at")
    list_filter = ("status", "signoff_key")
    raw_id_fields = ("cdp_document", "assigned_to", "signed_by", "signature_artifact", "related_task")


@admin.register(CDPAIApprovalReview)
class CDPAIApprovalReviewAdmin(admin.ModelAdmin):
    list_display = ("cdp_document", "run_by", "created_at")
    list_filter = ("run_by", "created_at")
    search_fields = ("cdp_document__course_code", "cdp_document__course_title", "run_by__username", "run_by__first_name", "run_by__last_name")
    raw_id_fields = ("cdp_document", "run_by")


@admin.register(CDPAIReviewJob)
class CDPAIReviewJobAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "cdp_document",
        "purpose",
        "status",
        "requested_by",
        "model_used",
        "created_at",
        "completed_at",
    )
    list_filter = ("purpose", "status", "model_used", "created_at")
    search_fields = (
        "id",
        "cdp_document__course_code",
        "cdp_document__course_title",
        "requested_by__username",
        "requested_by__first_name",
        "requested_by__last_name",
    )
    raw_id_fields = ("cdp_document", "requested_by")
    readonly_fields = (
        "cdp_document",
        "requested_by",
        "purpose",
        "status",
        "input_payload_json",
        "input_fingerprint",
        "full_review_text",
        "quick_verdict",
        "suggested_rejection_reasons",
        "model_used",
        "correlation_id",
        "error_code",
        "user_message",
        "admin_diagnostic_json",
        "celery_task_id",
        "workflow_task_id",
        "created_at",
        "started_at",
        "completed_at",
        "updated_at",
    )

    def has_add_permission(self, request):
        return False


@admin.register(CDPAIReviewBaseline)
class CDPAIReviewBaselineAdmin(admin.ModelAdmin):
    list_display = ("cdp_document", "source_job", "model_used", "created_by", "created_at")
    list_filter = ("model_used", "created_at")
    search_fields = ("cdp_document__course_code", "cdp_document__course_title", "created_by__username")
    raw_id_fields = ("cdp_document", "source_job", "created_by")
    readonly_fields = (
        "cdp_document",
        "source_job",
        "baseline_output_json",
        "baseline_full_review_text",
        "model_used",
        "created_by",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(CDPTemplate)
class CDPTemplateAdmin(admin.ModelAdmin):
    list_display = ("course", "active", "source", "updated_at")
    list_filter = ("active", "source")
    search_fields = ("course__code", "course__title", "title")
    raw_id_fields = ("course",)
