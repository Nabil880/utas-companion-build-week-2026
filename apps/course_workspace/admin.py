from django.contrib import admin

from apps.course_workspace.models import (
    CourseAttendanceSelfAssessment,
    CourseDeliveryFollowup,
    CourseDeliveryFollowupEntry,
    CourseDeliveryFollowupSchedule,
    CourseDeliveryFollowupSection,
    CourseElearningVerification,
    CourseElearningVerificationResponse,
    CourseFileAudit,
    CourseFileAuditItem,
    CourseOffering,
    CourseReviewVerificationEntry,
    CourseStaffAssignment,
    CourseTermArchiveRequest,
    StaffSemesterTimetable,
    StaffTimetableCourseLine,
    StaffTimetableGridBlock,
)


@admin.register(CourseOffering)
class CourseOfferingAdmin(admin.ModelAdmin):
    list_display = (
        "course",
        "term",
        "branch",
        "unit",
        "specialization",
        "status",
        "created_by",
        "created_at",
    )
    list_filter = ("status", "branch", "term")
    search_fields = (
        "course__code",
        "course__title",
        "unit",
        "specialization",
        "department",
    )
    raw_id_fields = ("course", "term", "created_by", "archived_by")
    readonly_fields = ("created_at", "updated_at")


@admin.register(CourseStaffAssignment)
class CourseStaffAssignmentAdmin(admin.ModelAdmin):
    list_display = (
        "offering",
        "staff_profile",
        "role",
        "is_active",
        "assigned_by",
        "assigned_at",
    )
    list_filter = ("role", "is_active", "offering__branch")
    search_fields = (
        "staff_profile__name",
        "staff_profile__email",
        "offering__course__code",
    )
    raw_id_fields = ("offering", "staff_profile", "assigned_by")
    readonly_fields = ("assigned_at",)


@admin.register(CourseTermArchiveRequest)
class CourseTermArchiveRequestAdmin(admin.ModelAdmin):
    list_display = (
        "term",
        "branch",
        "unit",
        "status",
        "requested_by",
        "requested_at",
        "reviewed_by",
    )
    list_filter = ("status", "branch", "term")
    search_fields = ("unit", "request_note", "review_remarks")
    raw_id_fields = ("term", "requested_by", "reviewed_by")
    readonly_fields = ("requested_at", "created_at", "updated_at", "reviewed_at")


@admin.register(StaffSemesterTimetable)
class StaffSemesterTimetableAdmin(admin.ModelAdmin):
    list_display = (
        "staff_profile",
        "term",
        "branch",
        "unit",
        "status",
        "submitted_to",
        "created_at",
    )
    list_filter = ("status", "branch", "term", "unit")
    search_fields = (
        "staff_profile__name",
        "staff_profile__email",
        "unit",
        "specialization",
    )
    raw_id_fields = (
        "staff_profile",
        "term",
        "submitted_to",
        "reviewed_by",
        "created_by",
        "generated_by",
    )
    readonly_fields = (
        "created_at",
        "updated_at",
        "submitted_at",
        "reviewed_at",
        "archived_at",
        "generated_at",
        "generated_docx",
        "generated_docx_version",
        "staff_signed_at",
        "pc_signed_at",
    )


@admin.register(StaffTimetableCourseLine)
class StaffTimetableCourseLineAdmin(admin.ModelAdmin):
    list_display = (
        "timetable",
        "course_offering",
        "sections_raw",
        "catalog_contact_hours",
        "course_hours",
        "sort_order",
    )
    list_filter = ("timetable__branch", "timetable__term", "timetable__status")
    search_fields = (
        "course_offering__course__code",
        "timetable__staff_profile__name",
        "sections_raw",
    )
    raw_id_fields = ("timetable", "course_offering")
    readonly_fields = ("created_at", "updated_at")


@admin.register(StaffTimetableGridBlock)
class StaffTimetableGridBlockAdmin(admin.ModelAdmin):
    list_display = (
        "timetable",
        "block_type",
        "course_line",
        "day",
        "start_minutes",
        "end_minutes",
        "section_number",
        "label",
    )
    list_filter = ("block_type", "day", "timetable__branch", "timetable__term")
    search_fields = ("label", "custom_label", "timetable__staff_profile__name")
    raw_id_fields = ("timetable", "course_line")
    readonly_fields = ("created_at", "updated_at")


@admin.register(CourseFileAudit)
class CourseFileAuditAdmin(admin.ModelAdmin):
    list_display = (
        "course",
        "term",
        "branch",
        "unit",
        "status",
        "audited_staff_profile",
        "qa_auditor",
        "updated_at",
    )
    list_filter = ("status", "branch", "term", "unit")
    search_fields = (
        "course__code",
        "course__title",
        "audited_staff_profile__name",
        "qa_auditor__name",
        "unit",
        "specialization",
    )
    raw_id_fields = (
        "course_offering",
        "term",
        "course",
        "audited_staff_profile",
        "qa_auditor",
        "staff_acknowledged_by",
        "created_by",
    )
    readonly_fields = (
        "created_at",
        "updated_at",
        "completed_at",
        "archived_at",
        "staff_acknowledged_at",
    )


@admin.register(CourseFileAuditItem)
class CourseFileAuditItemAdmin(admin.ModelAdmin):
    list_display = (
        "audit",
        "item_key",
        "official_number",
        "label",
        "system_status",
        "reviewer_result",
        "source_module",
    )
    list_filter = ("system_status", "reviewer_result", "item_key")
    search_fields = ("label", "item_key", "audit__course__code", "remarks")
    raw_id_fields = ("audit",)
    readonly_fields = ("created_at", "updated_at")


@admin.register(CourseDeliveryFollowupSchedule)
class CourseDeliveryFollowupScheduleAdmin(admin.ModelAdmin):
    list_display = ("course_offering", "week1_start_date", "set_by", "set_at")
    search_fields = ("course_offering__course__code",)
    raw_id_fields = ("course_offering", "set_by")
    readonly_fields = ("created_at", "updated_at")


@admin.register(CourseDeliveryFollowup)
class CourseDeliveryFollowupAdmin(admin.ModelAdmin):
    list_display = (
        "course",
        "term",
        "staff_profile",
        "branch",
        "unit",
        "status",
        "submitted_at",
        "updated_at",
    )
    list_filter = ("status", "branch", "term", "unit")
    search_fields = (
        "course__code",
        "course__title",
        "staff_profile__name",
        "unit",
        "specialization",
    )
    raw_id_fields = (
        "course_offering",
        "staff_profile",
        "term",
        "course",
        "created_by",
    )
    readonly_fields = ("created_at", "updated_at", "submitted_at", "completed_at")


@admin.register(CourseDeliveryFollowupSection)
class CourseDeliveryFollowupSectionAdmin(admin.ModelAdmin):
    list_display = ("followup", "section_number", "created_at")
    search_fields = ("followup__course__code",)
    raw_id_fields = ("followup",)
    readonly_fields = ("created_at",)


@admin.register(CourseDeliveryFollowupEntry)
class CourseDeliveryFollowupEntryAdmin(admin.ModelAdmin):
    list_display = (
        "followup",
        "section_number",
        "period_no",
        "week_no",
        "status",
        "updated_at",
    )
    list_filter = ("status", "week_no")
    search_fields = ("followup__course__code", "planned_topics", "actual_topics_delivered")
    raw_id_fields = ("followup", "section")
    readonly_fields = ("created_at", "updated_at")


@admin.register(CourseElearningVerification)
class CourseElearningVerificationAdmin(admin.ModelAdmin):
    list_display = (
        "course",
        "term",
        "staff_profile",
        "branch",
        "unit",
        "status",
        "opened_at",
        "updated_at",
    )
    list_filter = ("status", "branch", "term", "unit")
    search_fields = (
        "course__code",
        "course__title",
        "staff_profile__name",
        "unit",
        "specialization",
        "token",
    )
    raw_id_fields = (
        "course_offering",
        "staff_profile",
        "term",
        "course",
        "created_by",
    )
    readonly_fields = ("token", "created_at", "updated_at", "opened_at", "closed_at")


@admin.register(CourseElearningVerificationResponse)
class CourseElearningVerificationResponseAdmin(admin.ModelAdmin):
    list_display = (
        "verification",
        "student_id",
        "section_number",
        "q1_uses_platform",
        "q2_materials_available",
        "q3_marks_shared",
        "submitted_at",
    )
    list_filter = ("section_number", "q1_uses_platform", "q2_materials_available", "q3_marks_shared")
    search_fields = ("student_id", "verification__course__code")
    raw_id_fields = ("verification",)
    readonly_fields = ("submitted_at", "updated_at")


@admin.register(CourseAttendanceSelfAssessment)
class CourseAttendanceSelfAssessmentAdmin(admin.ModelAdmin):
    list_display = (
        "course",
        "term",
        "staff_profile",
        "branch",
        "unit",
        "cf04_attendance_record",
        "cf05_classroom_attendance",
        "cf06_cims_uploaded_regularly",
        "cf07_cims_sample_available",
        "cf08_warning_letters",
        "updated_at",
    )
    list_filter = (
        "branch",
        "term",
        "unit",
        "cf04_attendance_record",
        "cf08_warning_letters",
    )
    search_fields = (
        "course__code",
        "course__title",
        "staff_profile__name",
        "unit",
        "specialization",
    )
    raw_id_fields = (
        "course_offering",
        "staff_profile",
        "term",
        "course",
        "created_by",
    )
    readonly_fields = ("created_at", "updated_at", "submitted_at")


@admin.register(CourseReviewVerificationEntry)
class CourseReviewVerificationEntryAdmin(admin.ModelAdmin):
    list_display = (
        "course_display_code_snapshot",
        "staff_profile",
        "role_snapshot",
        "status",
        "branch_snapshot",
        "unit_snapshot",
        "queued_at",
    )
    list_filter = ("status", "branch_snapshot", "role_snapshot")
    search_fields = (
        "course_display_code_snapshot",
        "staff_profile__name",
        "unit_snapshot",
        "specialization_snapshot",
    )
    raw_id_fields = (
        "course_offering",
        "staff_profile",
        "queued_by",
        "removed_by",
    )
    readonly_fields = ("created_at", "updated_at", "queued_at", "removed_at")
