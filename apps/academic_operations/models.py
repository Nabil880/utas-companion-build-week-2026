from __future__ import annotations

from datetime import date

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from apps.accounts.utas_branches import UtasBranch


def _local_today() -> date:
    return timezone.localdate()


class OperationsTask(models.Model):
    SCOPE_DEPARTMENT = "department"
    SCOPE_UNIT = "unit"
    SCOPE_TYPE_CHOICES = [
        (SCOPE_DEPARTMENT, "Department"),
        (SCOPE_UNIT, "Unit"),
    ]

    PRIORITY_LOW = "low"
    PRIORITY_MEDIUM = "medium"
    PRIORITY_HIGH = "high"
    PRIORITY_URGENT = "urgent"
    PRIORITY_CHOICES = [
        (PRIORITY_LOW, "Low"),
        (PRIORITY_MEDIUM, "Medium"),
        (PRIORITY_HIGH, "High"),
        (PRIORITY_URGENT, "Urgent"),
    ]

    STATUS_NEW = "new"
    STATUS_IN_PROGRESS = "in_progress"
    STATUS_DONE = "done"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = [
        (STATUS_NEW, "New"),
        (STATUS_IN_PROGRESS, "In progress"),
        (STATUS_DONE, "Done"),
        (STATUS_CANCELLED, "Cancelled"),
    ]

    STATUS_TERMINAL = frozenset({STATUS_DONE, STATUS_CANCELLED})

    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    scope_type = models.CharField(max_length=16, choices=SCOPE_TYPE_CHOICES)
    # Department board: all staff in this department (must match StaffProfile.department)
    target_department = models.CharField(
        max_length=255,
        blank=True,
        help_text="Required for department-scoped tasks; canonical department name.",
    )
    # Unit board: staff where StaffProfile.unit matches (no separate Unit model in this project)
    target_unit = models.CharField(
        max_length=255,
        blank=True,
        help_text="Required for unit-scoped tasks; canonical unit name.",
    )
    target_branch = models.CharField(
        max_length=32,
        choices=UtasBranch.choices,
        blank=True,
        default="",
        db_index=True,
        help_text="Operational isolation boundary; must match recipient StaffProfile.branch.",
    )
    priority = models.CharField(
        max_length=16, choices=PRIORITY_CHOICES, default=PRIORITY_MEDIUM
    )
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=STATUS_NEW
    )
    start_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    requires_acknowledgement = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_academic_operations_tasks",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_academic_operations_tasks",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Soft hide without deleting; excluded from default visibility when False.",
    )
    source_template = models.ForeignKey(
        "OperationsTaskTemplate",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="generated_tasks",
        help_text="If set, this task was created from a reusable template.",
    )
    generation_metadata_json = models.JSONField(
        null=True,
        blank=True,
        help_text="Batch generation context: mode, term, week, resolved base date (auditing).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["scope_type", "target_department"]),
            models.Index(fields=["scope_type", "target_unit"]),
            models.Index(fields=["is_active", "status", "due_date"]),
        ]

    def __str__(self) -> str:
        return self.title

    def clean(self) -> None:
        if self.scope_type == self.SCOPE_DEPARTMENT:
            if not (self.target_department or "").strip():
                raise ValidationError(
                    {"target_department": "Department is required for department-scoped tasks."}
                )
            if (self.target_unit or "").strip():
                raise ValidationError(
                    {"target_unit": "Must be empty for department-scoped tasks."}
                )
        elif self.scope_type == self.SCOPE_UNIT:
            if not (self.target_unit or "").strip():
                raise ValidationError(
                    {"target_unit": "Unit is required for unit-scoped tasks."}
                )
            if (self.target_department or "").strip():
                raise ValidationError(
                    {
                        "target_department": "Must be empty for unit-scoped tasks; scope is the unit only."
                    }
                )
        self._validate_target_branch_for_scope()

    def _validate_target_branch_for_scope(self) -> None:
        if self.scope_type not in (self.SCOPE_DEPARTMENT, self.SCOPE_UNIT):
            return
        if self.pk is not None and not (self.target_branch or "").strip():
            return
        if not (self.target_branch or "").strip():
            raise ValidationError(
                {"target_branch": "Branch is required for department- and unit-scoped tasks."}
            )

    def is_overdue(self, *, today: date | None = None) -> bool:
        """Overdue is derived, not a stored status."""
        return operations_task_is_overdue(
            self,
            today=today,
        )


class OperationsTaskTemplate(models.Model):
    """
    Reusable definition for creating OperationsTask rows; no recurrence engine—batch only.
    """

    PLANNING_ANCHOR_CUSTOM = "custom_base_date"
    PLANNING_ANCHOR_TERM_START = "term_start"
    PLANNING_ANCHOR_ACADEMIC_WEEK = "academic_week"
    PLANNING_ANCHOR_CHOICES = [
        (PLANNING_ANCHOR_CUSTOM, "Custom / coordinator base date"),
        (PLANNING_ANCHOR_TERM_START, "Start of term"),
        (PLANNING_ANCHOR_ACADEMIC_WEEK, "Academic week (institutional week of term)"),
    ]

    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    scope_type = models.CharField(
        max_length=16, choices=OperationsTask.SCOPE_TYPE_CHOICES
    )
    target_department = models.CharField(
        max_length=255,
        blank=True,
        help_text="Department scope: canonical name; must be empty for unit-scoped template.",
    )
    target_unit = models.CharField(
        max_length=255,
        blank=True,
        help_text="Unit scope: canonical name; must be empty for department-scoped template.",
    )
    target_branch = models.CharField(
        max_length=32,
        choices=UtasBranch.choices,
        blank=True,
        default="",
        db_index=True,
        help_text="Operational isolation boundary; must match recipient StaffProfile.branch.",
    )
    priority = models.CharField(
        max_length=16,
        choices=OperationsTask.PRIORITY_CHOICES,
        default=OperationsTask.PRIORITY_MEDIUM,
    )
    default_requires_acknowledgement = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    # Optional planning hints (batch generation; not recurrence)
    default_start_offset_days = models.IntegerField(
        null=True,
        blank=True,
        help_text="Days from base date when batch-generating (optional).",
    )
    default_due_offset_days = models.IntegerField(
        null=True,
        blank=True,
        help_text="Days from base date when batch-generating (optional).",
    )
    recommended_week_label = models.CharField(
        max_length=64,
        blank=True,
        help_text='E.g. "Week 1", "Before registration" (display / planning only).',
    )
    planning_anchor_type = models.CharField(
        max_length=32,
        choices=PLANNING_ANCHOR_CHOICES,
        default=PLANNING_ANCHOR_CUSTOM,
        help_text="How this template’s offsets combine with a batch run (not recurrence).",
    )
    recommended_week_number = models.IntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="For academic week anchoring: 1 = first week of term (if term start is week 1 day 1).",
    )
    recommended_day_offset_within_week = models.IntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(-7), MaxValueValidator(7)],
        help_text="Days from the first day of the resolved academic week (e.g. 0 = that Monday, 1 = one day in).",
    )
    sort_order = models.IntegerField(
        default=0,
        help_text="Lower sorts first in lists and batch checkboxes.",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_academic_ops_templates",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_academic_ops_templates",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "title", "-id"]

    def __str__(self) -> str:
        return self.title

    def clean(self) -> None:
        if self.scope_type == OperationsTask.SCOPE_DEPARTMENT:
            if not (self.target_department or "").strip():
                raise ValidationError(
                    {"target_department": "Department is required for department-scoped templates."}
                )
            if (self.target_unit or "").strip():
                raise ValidationError(
                    {"target_unit": "Must be empty for department-scoped templates."}
                )
        elif self.scope_type == OperationsTask.SCOPE_UNIT:
            if not (self.target_unit or "").strip():
                raise ValidationError(
                    {"target_unit": "Unit is required for unit-scoped templates."}
                )
            if (self.target_department or "").strip():
                raise ValidationError(
                    {
                        "target_department": "Must be empty for unit-scoped templates; scope is the unit only."
                    }
                )
        s = self.default_start_offset_days
        d = self.default_due_offset_days
        if s is not None and d is not None and s > d:
            raise ValidationError(
                "Start offset (days) cannot be after due offset (days) when both are set."
            )
        wn = self.recommended_week_number
        if (
            self.planning_anchor_type == self.PLANNING_ANCHOR_ACADEMIC_WEEK
            and wn is not None
            and wn < 1
        ):
            raise ValidationError(
                {"recommended_week_number": "When set, week number must be at least 1."}
            )
        if self.scope_type in (
            OperationsTask.SCOPE_DEPARTMENT,
            OperationsTask.SCOPE_UNIT,
        ):
            if self.pk is not None and not (self.target_branch or "").strip():
                return
            if not (self.target_branch or "").strip():
                raise ValidationError(
                    {
                        "target_branch": "Branch is required for department- and unit-scoped templates."
                    }
                )


class OperationsTaskRead(models.Model):
    task = models.ForeignKey(
        OperationsTask,
        on_delete=models.CASCADE,
        related_name="reads",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="academic_operations_task_reads",
    )
    read_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("task", "user")]

    def __str__(self) -> str:
        return f"read task {self.task_id} by {self.user_id}"


class OperationsTaskAcknowledgement(models.Model):
    task = models.ForeignKey(
        OperationsTask,
        on_delete=models.CASCADE,
        related_name="acknowledgements",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="academic_operations_task_acknowledgements",
    )
    acknowledged_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("task", "user")]

    def __str__(self) -> str:
        return f"ack task {self.task_id} by {self.user_id}"


class OperationsTaskUpdate(models.Model):
    """
    Lightweight activity line on a task (not chat). Coordinators post; staff read.
    """

    task = models.ForeignKey(
        OperationsTask,
        on_delete=models.CASCADE,
        related_name="updates",
    )
    body = models.TextField()
    is_system_generated = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="academic_operations_task_updates",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self) -> str:
        return f"update on task {self.task_id}"

    def clean(self) -> None:
        if not (self.body or "").strip():
            raise ValidationError({"body": "Update text cannot be empty."})
        if not self.is_system_generated and self.created_by_id is None:
            raise ValidationError(
                {"created_by": "A user is required for non-system updates."}
            )
        if self.is_system_generated and self.created_by_id is not None:
            raise ValidationError(
                {"created_by": "System updates must not set a user."}
            )


def operations_task_is_overdue(
    task: OperationsTask,
    *,
    today: date | None = None,
) -> bool:
    if today is None:
        today = _local_today()
    if not task.due_date:
        return False
    if task.status in OperationsTask.STATUS_TERMINAL:
        return False
    return task.due_date < today
