from __future__ import annotations

from django.contrib import admin

from .models import (
    ExamDuty,
    ExamInvigilationContactSetting,
    ExamSession,
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationStaffNameAlias,
    InvigilationStaffNameMatch,
    PdfExtractionIssue,
    PdfExtractionRun,
    StaffDutyChartRow,
)


@admin.register(InvigilationCycle)
class InvigilationCycleAdmin(admin.ModelAdmin):
    list_display = ("display_title", "exam_type", "status", "unit", "branch", "semester", "academic_year", "created_at")
    list_filter = ("status", "exam_type", "branch", "unit")
    search_fields = ("title", "semester", "academic_year", "unit")


@admin.register(PdfExtractionRun)
class PdfExtractionRunAdmin(admin.ModelAdmin):
    list_display = ("cycle", "run_number", "status", "row_count", "blocking_issue_count", "started_at")
    list_filter = ("status",)


@admin.register(PdfExtractionIssue)
class PdfExtractionIssueAdmin(admin.ModelAdmin):
    list_display = ("extraction_run", "severity", "issue_code", "row_index", "message")
    list_filter = ("severity", "issue_code")


@admin.register(ExamSession)
class ExamSessionAdmin(admin.ModelAdmin):
    list_display = ("cycle", "exam_date", "start_time", "exam_day")


@admin.register(ExamDuty)
class ExamDutyAdmin(admin.ModelAdmin):
    list_display = ("cycle", "course_code", "course_title", "room_number", "exam_index", "is_active")
    search_fields = ("course_code", "course_title", "room_number")


@admin.register(InvigilationAssignment)
class InvigilationAssignmentAdmin(admin.ModelAdmin):
    list_display = ("cycle", "staff_name_raw", "role", "status", "match_status")
    list_filter = ("status", "match_status", "role")


@admin.register(InvigilationStaffNameMatch)
class InvigilationStaffNameMatchAdmin(admin.ModelAdmin):
    list_display = ("cycle", "raw_name", "status", "auto_match_status", "staff_profile")
    list_filter = ("status", "auto_match_status", "source")


@admin.register(InvigilationStaffNameAlias)
class InvigilationStaffNameAliasAdmin(admin.ModelAdmin):
    list_display = ("raw_name", "normalized_name", "staff_profile", "unit", "branch", "status", "source")
    list_filter = ("status", "source", "branch")
    search_fields = ("raw_name", "normalized_name")


@admin.register(StaffDutyChartRow)
class StaffDutyChartRowAdmin(admin.ModelAdmin):
    list_display = ("extraction_run", "serial_number", "staff_name_raw", "match_status")


@admin.register(ExamInvigilationContactSetting)
class ExamInvigilationContactSettingAdmin(admin.ModelAdmin):
    list_display = (
        "branch",
        "unit",
        "department",
        "contact_type",
        "display_label",
        "phone_number",
        "is_active",
        "updated_at",
    )
    list_filter = ("branch", "unit", "department", "contact_type", "is_active")
    search_fields = ("display_label", "phone_number", "unit", "department")
