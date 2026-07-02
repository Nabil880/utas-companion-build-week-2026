from django.contrib import admin
from .models import (
    ExamModerationModeratorRemark,
    ExamModerationRequest,
    ExamModerationCLO,
    ExamModerationPackageSecret,
    SecureExamPaper,
    SecureExamPaperAccessGrant,
    SecureExamPaperKeyHandoff,
)


@admin.register(ExamModerationRequest)
class ExamModerationRequestAdmin(admin.ModelAdmin):
    list_display = (
        "course_code",
        "course_title",
        "branch",
        "template_used_for",
        "status",
        "owner",
        "program_coordinator",
        "moderator",
        "updated_at",
    )
    list_filter = ("status", "template_used_for", "semester", "academic_year", "branch")
    search_fields = ("course_code", "course_title", "owner__username", "owner__email")
    raw_id_fields = (
        "created_by",
        "owner",
        "program_coordinator",
        "moderator",
        "source_course",
        "source_document",
        "source_cdp",
        "exam_paper_artifact",
        "tos_prepared_by_signature",
        "tos_moderated_by_signature",
        "tos_approved_by_pc_signature",
        "moderation_form_moderator_signature",
        "moderation_form_pc_signature",
        "workflow",
    )

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        # On changelist only: by default show submitted requests (exclude drafts); filter by status to see Drafts
        changelist_name = f"{self.opts.app_label}_{self.opts.model_name}_changelist"
        if request.resolver_match.url_name == changelist_name:
            if "status__exact" not in request.GET and "status__isnull" not in request.GET:
                return qs.exclude(status="DRAFT")
        return qs


@admin.register(ExamModerationCLO)
class ExamModerationCLOAdmin(admin.ModelAdmin):
    list_display = ("request", "clo_no", "contact_hours", "included_for")
    list_filter = ("included_for",)
    search_fields = ("request__course_code", "clo_no", "clo_text")
    raw_id_fields = ("request",)


@admin.register(ExamModerationModeratorRemark)
class ExamModerationModeratorRemarkAdmin(admin.ModelAdmin):
    list_display = ("exam_moderation_request", "created_by", "created_at")
    raw_id_fields = ("exam_moderation_request", "created_by")


@admin.register(ExamModerationPackageSecret)
class ExamModerationPackageSecretAdmin(admin.ModelAdmin):
    list_display = (
        "moderation_request",
        "generation",
        "access_model",
        "created_by",
        "created_at",
        "rotated_at",
    )
    list_filter = ("access_model",)
    raw_id_fields = ("moderation_request", "created_by")
    readonly_fields = ("key_fingerprint", "salt")


@admin.register(SecureExamPaper)
class SecureExamPaperAdmin(admin.ModelAdmin):
    list_display = (
        "moderation_request",
        "version",
        "original_filename",
        "is_active",
        "uploaded_by",
        "uploaded_at",
    )
    list_filter = ("version", "is_active")
    raw_id_fields = ("moderation_request", "uploaded_by")


@admin.register(SecureExamPaperAccessGrant)
class SecureExamPaperAccessGrantAdmin(admin.ModelAdmin):
    """Legacy per-grant model (EM-SEC-4D: read-only historical records)."""

    list_display = ("secure_paper", "role", "status", "recipient", "created_at")
    list_filter = ("role", "status")
    raw_id_fields = ("secure_paper", "recipient", "created_by", "revoked_by")
    readonly_fields = ("key_fingerprint",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SecureExamPaperKeyHandoff)
class SecureExamPaperKeyHandoffAdmin(admin.ModelAdmin):
    """Legacy in-app handoff (EM-SEC-4D: read-only historical records)."""

    list_display = ("moderation_request", "role", "status", "recipient", "created_at", "picked_up_at")
    list_filter = ("role", "status")
    raw_id_fields = ("moderation_request", "secure_exam_paper", "access_grant", "recipient", "created_by")
    readonly_fields = ("sealed_nonce", "sealed_key_blob")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

