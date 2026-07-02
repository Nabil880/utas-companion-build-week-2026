from django.contrib import admin

from .models import (
    EjadaCycle,
    EjadaEvidence,
    EjadaKeyResultTemplate,
    EjadaObjective,
    EjadaObjectiveTemplate,
    EjadaRoleTemplate,
    EjadaStaffPlan,
)


class EjadaObjectiveTemplateInline(admin.TabularInline):
    model = EjadaObjectiveTemplate
    extra = 0


class EjadaKeyResultTemplateInline(admin.TabularInline):
    model = EjadaKeyResultTemplate
    extra = 0


@admin.register(EjadaRoleTemplate)
class EjadaRoleTemplateAdmin(admin.ModelAdmin):
    list_display = ("title", "key", "active", "sort_order")
    list_filter = ("active",)
    search_fields = ("key", "title")
    inlines = [EjadaObjectiveTemplateInline]


@admin.register(EjadaObjectiveTemplate)
class EjadaObjectiveTemplateAdmin(admin.ModelAdmin):
    list_display = (
        "role_template",
        "code",
        "title",
        "intended_weight",
        "selection_mode",
        "required_selected_weight",
        "active",
        "sort_order",
    )
    list_filter = ("role_template", "selection_mode", "active")
    search_fields = ("code", "title")
    inlines = [EjadaKeyResultTemplateInline]


@admin.register(EjadaKeyResultTemplate)
class EjadaKeyResultTemplateAdmin(admin.ModelAdmin):
    list_display = (
        "objective_template",
        "code",
        "title",
        "weight",
        "evidence_mode",
        "reviewer_role_key",
        "is_optional",
        "contributes_to_optional_pool",
        "active",
    )
    list_filter = ("evidence_mode", "active", "is_optional", "objective_template__role_template")


class EjadaObjectiveInline(admin.TabularInline):
    model = EjadaObjective
    extra = 0
    readonly_fields = (
        "title",
        "intended_weight",
        "selection_mode",
        "required_selected_weight",
        "sort_order",
    )


@admin.register(EjadaStaffPlan)
class EjadaStaffPlanAdmin(admin.ModelAdmin):
    list_display = ("staff_profile", "cycle", "role_template", "status", "issued_at", "confirmed_at")
    list_filter = ("status", "cycle", "role_template")
    search_fields = ("staff_profile__name", "staff_profile__email", "cycle__title")
    inlines = [EjadaObjectiveInline]


@admin.register(EjadaEvidence)
class EjadaEvidenceAdmin(admin.ModelAdmin):
    list_display = ("title", "key_result", "evidence_type", "uploaded_by", "active", "created_at")
    list_filter = ("evidence_type", "active")
    search_fields = ("title", "key_result__title", "uploaded_by__email")


@admin.register(EjadaCycle)
class EjadaCycleAdmin(admin.ModelAdmin):
    list_display = ("display_title", "unit", "branch", "academic_year", "semester", "status", "created_by", "created_at")
    list_filter = ("status", "branch", "academic_year")
    search_fields = ("title", "unit", "semester", "academic_year", "created_by__email")
    readonly_fields = ("created_at", "updated_at")
