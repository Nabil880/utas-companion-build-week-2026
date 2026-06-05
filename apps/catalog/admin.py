from django.contrib import admin
from .models import AcademicTermSequence, Course


@admin.register(AcademicTermSequence)
class AcademicTermSequenceAdmin(admin.ModelAdmin):
    list_display = ("semester_number", "term_label", "year", "term_code", "sort_order", "is_active", "updated_at")
    list_filter = ("term_code", "is_active", "year")
    search_fields = ("term_label",)
    list_editable = ("is_active",)
    ordering = ("sort_order", "semester_number")
    readonly_fields = ("created_at", "updated_at")


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = (
        "code",
        "title",
        "course_level",
        "credit_hours",
        "hours_theory",
        "hours_practical",
        "pass_mark",
        "pass_grade",
        "semester_number",
        "course_type",
        "course_type_text",
        "department",
        "unit",
        "specialization",
        "branch",
        "course_delivery_mode",
        "active",
        "updated_at",
    )
    list_filter = ("active", "course_level", "department", "specialization", "branch", "course_delivery_mode")
    search_fields = ("code", "title", "unit", "specialization")
    filter_horizontal = ("prerequisites",)
    list_editable = ("active",)
    readonly_fields = ("created_at", "updated_at")
    fieldsets = (
        (
            "Identity",
            {"fields": ("code", "title", "active")},
        ),
        (
            "Structure",
            {
                "fields": (
                    "credit_hours",
                    "hours_theory",
                    "hours_practical",
                    "course_level",
                )
            },
        ),
        (
            "Grading & type",
            {"fields": ("pass_mark", "pass_grade", "semester_number", "course_type", "course_type_text")},
        ),
        (
            "Prerequisites",
            {"fields": ("prerequisites",)},
        ),
        (
            "Organization",
            {"fields": ("department", "unit", "specialization", "branch", "course_delivery_mode")},
        ),
        (
            "Timestamps",
            {"fields": ("created_at", "updated_at")},
        ),
    )
