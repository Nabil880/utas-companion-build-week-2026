from django.contrib import admin

from .models import (
    OperationsTask,
    OperationsTaskAcknowledgement,
    OperationsTaskRead,
    OperationsTaskTemplate,
    OperationsTaskUpdate,
)


@admin.register(OperationsTask)
class OperationsTaskAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "target_branch",
        "scope_type",
        "target_department",
        "target_unit",
        "priority",
        "status",
        "due_date",
        "is_active",
        "source_template",
        "created_by",
        "created_at",
    )
    list_filter = ("target_branch", "scope_type", "priority", "status", "is_active")
    search_fields = ("title", "description", "target_branch", "target_department", "target_unit")
    raw_id_fields = ("created_by", "updated_by", "source_template")
    readonly_fields = ("created_at", "updated_at", "generation_metadata_json")


@admin.register(OperationsTaskTemplate)
class OperationsTaskTemplateAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "target_branch",
        "scope_type",
        "planning_anchor_type",
        "target_department",
        "target_unit",
        "priority",
        "is_active",
        "sort_order",
        "created_by",
    )
    list_filter = ("target_branch", "scope_type", "priority", "is_active", "planning_anchor_type")
    search_fields = (
        "title",
        "description",
        "target_branch",
        "target_department",
        "target_unit",
        "recommended_week_label",
    )
    raw_id_fields = ("created_by", "updated_by")
    readonly_fields = ("created_at", "updated_at")


@admin.register(OperationsTaskRead)
class OperationsTaskReadAdmin(admin.ModelAdmin):
    list_display = ("task", "user", "read_at")
    list_filter = ("read_at",)
    raw_id_fields = ("task", "user")
    readonly_fields = ("read_at",)


@admin.register(OperationsTaskUpdate)
class OperationsTaskUpdateAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "task",
        "is_system_generated",
        "created_by",
        "created_at",
        "body_preview",
    )
    list_filter = ("is_system_generated", "created_at")
    raw_id_fields = ("task", "created_by")
    readonly_fields = ("created_at", "updated_at")

    @admin.display(description="Body")
    def body_preview(self, obj: OperationsTaskUpdate) -> str:
        t = (obj.body or "").strip().replace("\n", " ")
        return (t[:80] + "…") if len(t) > 80 else t


@admin.register(OperationsTaskAcknowledgement)
class OperationsTaskAcknowledgementAdmin(admin.ModelAdmin):
    list_display = ("task", "user", "acknowledged_at")
    list_filter = ("acknowledged_at",)
    raw_id_fields = ("task", "user")
    readonly_fields = ("acknowledged_at",)
