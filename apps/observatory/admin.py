"""Read-oriented admin for Observatory persistence (Phase 2B)."""

from django.contrib import admin

from apps.observatory.models import (
    ObservatoryAnalysisRun,
    ObservatoryMetricSnapshot,
    ObservatoryPillarAnalysis,
    ObservatorySynthesis,
)


class _ReadOnlyModelAdmin(admin.ModelAdmin):
    """Phase 2B: list/search only; rows are created via persistence services."""

    def has_add_permission(self, request):
        return False


@admin.register(ObservatoryMetricSnapshot)
class ObservatoryMetricSnapshotAdmin(_ReadOnlyModelAdmin):
    list_display = (
        "id",
        "snapshot_version",
        "scope_type",
        "scope_label",
        "course_count",
        "metric_count",
        "input_hash",
        "created_at",
    )
    list_filter = ("scope_type", "snapshot_version")
    search_fields = ("scope_label", "input_hash", "snapshot_version")
    readonly_fields = (
        "snapshot_json",
        "snapshot_version",
        "scope_type",
        "scope_label",
        "generated_at",
        "input_hash",
        "course_count",
        "metric_count",
        "created_at",
    )


@admin.register(ObservatoryAnalysisRun)
class ObservatoryAnalysisRunAdmin(_ReadOnlyModelAdmin):
    list_display = (
        "id",
        "status",
        "snapshot_id",
        "created_by",
        "prompt_bundle_version",
        "started_at",
        "completed_at",
        "created_at",
    )
    list_filter = ("status", "prompt_bundle_version")
    search_fields = ("celery_group_id", "overall_error")
    raw_id_fields = ("snapshot", "created_by")
    readonly_fields = (
        "snapshot",
        "created_by",
        "status",
        "prompt_bundle_version",
        "model_profile",
        "overall_error",
        "started_at",
        "completed_at",
        "celery_group_id",
        "created_at",
        "updated_at",
    )


@admin.register(ObservatoryPillarAnalysis)
class ObservatoryPillarAnalysisAdmin(_ReadOnlyModelAdmin):
    list_display = ("id", "run", "pillar_key", "status", "model_used", "created_at")
    list_filter = ("status", "pillar_key")
    search_fields = ("pillar_key", "input_hash", "model_used", "error_message")
    raw_id_fields = ("run",)
    readonly_fields = (
        "run",
        "pillar_key",
        "status",
        "output_json",
        "model_used",
        "prompt_version",
        "input_hash",
        "error_message",
        "raw_response_meta",
        "started_at",
        "completed_at",
        "created_at",
        "updated_at",
    )


@admin.register(ObservatorySynthesis)
class ObservatorySynthesisAdmin(_ReadOnlyModelAdmin):
    list_display = ("id", "run", "status", "model_used", "created_at")
    list_filter = ("status",)
    search_fields = ("input_hash", "model_used", "error_message")
    raw_id_fields = ("run",)
    readonly_fields = (
        "run",
        "status",
        "output_json",
        "model_used",
        "prompt_version",
        "input_hash",
        "error_message",
        "raw_response_meta",
        "started_at",
        "completed_at",
        "created_at",
        "updated_at",
    )
