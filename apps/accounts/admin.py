import json

from django.contrib import admin
from django.utils.safestring import mark_safe

from .forms import StaffProfileAdminForm
from .models import Committee, CommitteeMembership, Role, UserRole, StaffProfile
from .staff_org import staff_org_json_payload

@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ("key", "name")
    search_fields = ("key", "name")

@admin.register(UserRole)
class UserRoleAdmin(admin.ModelAdmin):
    list_display = ("user", "role")
    search_fields = ("user__email", "role__key")

@admin.register(StaffProfile)
class StaffProfileAdmin(admin.ModelAdmin):
    form = StaffProfileAdminForm
    change_form_template = "admin/accounts/staffprofile/change_form.html"
    list_display = ("name", "email", "user", "branch", "designation", "department", "unit", "specialization", "role")
    list_filter = ("role", "branch", "department", "unit")
    search_fields = ("name", "email", "user__username")
    raw_id_fields = ("user",)
    list_editable = ("role",)
    fieldsets = (
        (
            None,
            {
                "fields": (
                    "user",
                    "name",
                    "email",
                    "branch",
                    "designation",
                    "role",
                    "department",
                    "unit",
                    "specialization",
                )
            },
        ),
        ("Office", {"fields": ("office", "extension")}),
        ("DOCX signatures", {"fields": ("signature_image",)}),
        ("First login", {"fields": ("initial_code",)}),
    )

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        payload = staff_org_json_payload()
        context.update(
            {
                "staff_org_json": mark_safe(json.dumps(payload)),
            }
        )
        return super().render_change_form(request, context, add=add, change=change, form_url=form_url, obj=obj)


@admin.register(Committee)
class CommitteeAdmin(admin.ModelAdmin):
    list_display = ("name", "scope_level", "branch", "unit", "department", "active")
    list_filter = ("scope_level", "active", "branch", "department", "unit")
    search_fields = ("name", "branch", "unit", "department")


@admin.register(CommitteeMembership)
class CommitteeMembershipAdmin(admin.ModelAdmin):
    list_display = ("committee", "staff_profile", "role")
    list_filter = ("committee", "role")
    search_fields = ("committee__name", "staff_profile__name", "staff_profile__email")
