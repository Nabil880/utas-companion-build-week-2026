from django.contrib import admin

from .models import CourseAuditRequest, CourseAuditUpload


@admin.register(CourseAuditRequest)
class CourseAuditRequestAdmin(admin.ModelAdmin):
    list_display = ("id", "course", "branch", "status", "created_by", "updated_at")
    list_filter = ("status", "branch")
    raw_id_fields = ("workflow", "course", "created_by", "cdp_document")


@admin.register(CourseAuditUpload)
class CourseAuditUploadAdmin(admin.ModelAdmin):
    list_display = ("id", "request", "bucket", "uploaded_by", "created_at")
