from django.contrib import admin

from .models import DepartmentResourceDocument, DepartmentResourceSection


@admin.register(DepartmentResourceSection)
class DepartmentResourceSectionAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "branch",
        "sort_order",
        "is_active",
        "created_by",
        "created_at",
        "updated_at",
    )
    list_filter = ("branch", "is_active", "created_at", "updated_at")
    search_fields = ("title", "description")
    raw_id_fields = ("created_by",)


@admin.register(DepartmentResourceDocument)
class DepartmentResourceDocumentAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "section",
        "original_filename",
        "sort_order",
        "is_active",
        "uploaded_by",
        "created_at",
        "updated_at",
    )
    list_filter = ("is_active", "created_at", "updated_at", "section")
    search_fields = ("title", "description", "original_filename", "section__title")
    raw_id_fields = ("uploaded_by",)

