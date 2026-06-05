"""Persisted Observatory metric snapshots and analysis-run scaffolding (Phase 2B+)."""

from __future__ import annotations

from django.conf import settings
from django.db import models


class ObservatoryMetricSnapshot(models.Model):
    """
    Immutable frozen copy of ``build_observatory_snapshot(...).to_jsonable()``.
    Do not mutate rows after creation (enforced by convention in Phase 2B).
    """

    snapshot_json = models.JSONField()
    snapshot_version = models.CharField(max_length=64)
    scope_type = models.CharField(max_length=64)
    scope_label = models.CharField(max_length=512)
    generated_at = models.DateTimeField()
    input_hash = models.CharField(max_length=64, db_index=True)
    course_count = models.PositiveIntegerField(default=0)
    metric_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"ObservatoryMetricSnapshot {self.pk} · {self.scope_label[:60]}"


class ObservatoryAnalysisRun(models.Model):
    """One Observatory scan run anchored to a frozen metric snapshot."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        SNAPSHOT_READY = "SNAPSHOT_READY", "Snapshot ready"
        PILLARS_QUEUED = "PILLARS_QUEUED", "Pillars queued"
        PILLARS_RUNNING = "PILLARS_RUNNING", "Pillars running"
        SYNTHESIS_QUEUED = "SYNTHESIS_QUEUED", "Synthesis queued"
        SYNTHESIS_RUNNING = "SYNTHESIS_RUNNING", "Synthesis running"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"
        PARTIAL = "PARTIAL", "Partial"

    snapshot = models.ForeignKey(
        ObservatoryMetricSnapshot,
        on_delete=models.PROTECT,
        related_name="analysis_runs",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="observatory_analysis_runs",
    )
    status = models.CharField(
        max_length=32,
        choices=Status.choices,
        default=Status.PENDING,
    )
    prompt_bundle_version = models.CharField(max_length=64, default="observatory_ai_v1")
    model_profile = models.JSONField(default=dict, blank=True)
    overall_error = models.TextField(blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    celery_group_id = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"ObservatoryAnalysisRun {self.pk} · {self.get_status_display()}"


class ObservatoryPillarAnalysis(models.Model):
    """One future AI result row per internal pillar for a run."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        RUNNING = "RUNNING", "Running"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"
        SKIPPED = "SKIPPED", "Skipped"

    run = models.ForeignKey(
        ObservatoryAnalysisRun,
        on_delete=models.CASCADE,
        related_name="pillar_analyses",
    )
    pillar_key = models.CharField(max_length=64, db_index=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
    )
    output_json = models.JSONField(default=dict, blank=True)
    model_used = models.CharField(max_length=128, blank=True)
    prompt_version = models.CharField(max_length=64, default="observatory_pillar_prompt_v1")
    input_hash = models.CharField(max_length=64, blank=True, db_index=True)
    error_message = models.TextField(blank=True)
    raw_response_meta = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["run_id", "pillar_key"]
        constraints = [
            models.UniqueConstraint(
                fields=("run", "pillar_key"),
                name="observatory_pillaranalysis_run_pillar_uniq",
            )
        ]

    def __str__(self) -> str:
        return f"Pillar {self.pillar_key} · {self.get_status_display()} (run {self.run_id})"


class ObservatorySynthesis(models.Model):
    """Future final synthesis AI result for a run."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        RUNNING = "RUNNING", "Running"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"
        SKIPPED = "SKIPPED", "Skipped"

    run = models.OneToOneField(
        ObservatoryAnalysisRun,
        on_delete=models.CASCADE,
        related_name="synthesis",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
    )
    output_json = models.JSONField(default=dict, blank=True)
    model_used = models.CharField(max_length=128, blank=True)
    prompt_version = models.CharField(max_length=64, default="observatory_synthesis_prompt_v1")
    input_hash = models.CharField(max_length=64, blank=True, db_index=True)
    error_message = models.TextField(blank=True)
    raw_response_meta = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "Observatory syntheses"

    def __str__(self) -> str:
        return f"Synthesis · {self.get_status_display()} (run {self.run_id})"
