from django.contrib import admin
from django.utils.html import format_html
from .models import Artifact


@admin.register(Artifact)
class ArtifactAdmin(admin.ModelAdmin):
    list_display = ("id", "artifact_type", "original_name", "workflow", "uploaded_by", "size_bytes", "created_at")
    list_filter = ("artifact_type", "created_at")
    search_fields = ("original_name", "sha256", "artifact_type")
    readonly_fields = ("download_file_link", "sha256", "size_bytes", "mime_type", "created_at", "file")
    fieldsets = (
        ("Basic Information", {
            "fields": ("artifact_type", "workflow", "uploaded_by", "original_name")
        }),
        ("File Information", {
            "fields": ("download_file_link", "file", "sha256", "size_bytes", "mime_type")
        }),
        ("Metadata", {
            "fields": ("metadata", "created_at")
        }),
    )

    @admin.display(description="Download")
    def download_file_link(self, obj):
        if not obj.file:
            return "—"
        url = obj.file.url
        filename = obj.original_name or obj.file.name.split("/")[-1] or "download"
        return format_html(
            '<a href="{}" target="_blank" rel="noopener noreferrer" download="{}">Download file</a>',
            url,
            filename,
        )
