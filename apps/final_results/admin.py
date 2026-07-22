from django.contrib import admin

from .models import (
    FinalResultsCimsVerification,
    FinalResultsCimsVerificationPackage,
    FinalResultsImport,
    FinalResultsLabActivityMark,
    FinalResultsLabMark,
    FinalResultsOffering,
    FinalResultsRosterEntry,
    FinalResultsSectionContribution,
    FinalResultsTheoryMark,
)


class FinalResultsRosterEntryInline(admin.TabularInline):
    model = FinalResultsRosterEntry
    extra = 0


@admin.register(FinalResultsOffering)
class FinalResultsOfferingAdmin(admin.ModelAdmin):
    list_display = ("id", "course", "semester", "academic_year", "branch", "status", "created_by", "updated_at")
    list_filter = ("status", "semester", "academic_year", "branch")
    search_fields = ("course__code", "course__title", "semester", "academic_year")
    inlines = [FinalResultsRosterEntryInline]


@admin.register(FinalResultsSectionContribution)
class FinalResultsSectionContributionAdmin(admin.ModelAdmin):
    list_display = ("id", "offering", "section_label", "lecturer", "status", "submitted_at", "updated_at")
    list_filter = ("status",)


@admin.register(FinalResultsImport)
class FinalResultsImportAdmin(admin.ModelAdmin):
    list_display = ("id", "offering", "import_type", "status", "created_by", "created_at")
    list_filter = ("import_type", "status")


@admin.register(FinalResultsCimsVerificationPackage)
class FinalResultsCimsVerificationPackageAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "offering",
        "handler",
        "assigned_sections_display",
        "status",
        "updated_at",
        "submitted_to_ac_head_at",
    )
    list_filter = ("status",)
    search_fields = ("offering__course__code", "handler__username", "handler__email")
    raw_id_fields = ("offering", "handler", "submitted_to_ac_head_by")

    @admin.display(description="Assigned sections")
    def assigned_sections_display(self, obj):
        sections = obj.assigned_sections_json or []
        return ", ".join(str(section) for section in sections)


@admin.register(FinalResultsCimsVerification)
class FinalResultsCimsVerificationAdmin(admin.ModelAdmin):
    list_display = ("id", "offering", "package", "status", "parse_status", "parsed_section", "uploaded_by", "uploaded_at")
    list_filter = ("status", "parse_status")
    search_fields = ("offering__course__code",)
    raw_id_fields = ("offering", "package", "uploaded_artifact", "uploaded_by")


@admin.register(FinalResultsRosterEntry)
class FinalResultsRosterEntryAdmin(admin.ModelAdmin):
    list_display = ("id", "offering", "student_number", "student_name", "section_number", "absent_percentage")
    search_fields = ("student_number", "student_name")


@admin.register(FinalResultsTheoryMark)
class FinalResultsTheoryMarkAdmin(admin.ModelAdmin):
    list_display = ("id", "roster_entry", "exam_status", "test1_mark", "mid_mark", "test2_mark", "final_exam_mark", "updated_at")


@admin.register(FinalResultsLabMark)
class FinalResultsLabMarkAdmin(admin.ModelAdmin):
    list_display = ("id", "roster_entry", "lab_mid_assessment_mark", "lab_final_assessment_mark", "updated_at")


@admin.register(FinalResultsLabActivityMark)
class FinalResultsLabActivityMarkAdmin(admin.ModelAdmin):
    list_display = ("id", "lab_mark", "activity_no", "mark", "label", "updated_at")
