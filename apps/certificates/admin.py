from django.contrib import admin

from .models import CertificateActionLog, CertificateRecipient, CertificateRequest


class CertificateRecipientInline(admin.TabularInline):
    model = CertificateRecipient
    extra = 0


class CertificateActionLogInline(admin.TabularInline):
    model = CertificateActionLog
    extra = 0
    readonly_fields = ("timestamp",)
    ordering = ["-timestamp"]


@admin.register(CertificateRequest)
class CertificateRequestAdmin(admin.ModelAdmin):
    list_display = (
        "reference_number",
        "status",
        "certificate_type",
        "category",
        "branch_snapshot",
        "unit_snapshot",
        "department_snapshot",
        "created_by",
        "created_at",
        "updated_at",
    )
    list_filter = (
        "status",
        "certificate_type",
        "category",
        "branch_snapshot",
        "unit_snapshot",
        "department_snapshot",
        "created_at",
    )
    search_fields = ("reference_number", "event_name", "created_by__username", "created_by__email")
    raw_id_fields = ("created_by", "current_assignee", "hou_reviewer", "hod_reviewer")
    inlines = (CertificateRecipientInline, CertificateActionLogInline)
    readonly_fields = (
        "reference_number",
        "created_at",
        "updated_at",
        "preview_docx",
        "final_docx",
    )


@admin.register(CertificateRecipient)
class CertificateRecipientAdmin(admin.ModelAdmin):
    list_display = ("request", "full_name", "recipient_type", "display_order")


@admin.register(CertificateActionLog)
class CertificateActionLogAdmin(admin.ModelAdmin):
    list_display = ("request", "actor", "action", "from_status", "to_status", "timestamp")
    list_filter = ("action", "timestamp")
