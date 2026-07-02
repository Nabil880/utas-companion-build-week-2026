from django.conf import settings
from django.db import models
from django.contrib.auth.models import User

from apps.accounts.utas_branches import UtasBranch


class CDPDocument(models.Model):
    STATUS_CHOICES = [
        ("DRAFT", "Draft"),
        ("PREPARER_SIGNED", "Preparer signed"),
        ("IN_SIGNOFF", "In Sign-off"),
        ("SUBMITTED", "Submitted"),
        ("APPROVED", "Approved"),
        ("REJECTED", "Rejected"),
    ]

    course_code = models.CharField(max_length=32)
    course_title = models.CharField(max_length=255)
    semester = models.CharField(max_length=32)  # Fall, Spring, Summer, or creation date
    academic_year = models.CharField(max_length=32)  # e.g. 2025-26
    branch = models.CharField(
        max_length=32,
        choices=UtasBranch.choices,
        blank=True,
        default="",
        help_text="Delivery branch snapshot at CDP creation (from owner StaffProfile.branch).",
    )
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="DRAFT")
    owner = models.ForeignKey(User, on_delete=models.PROTECT, related_name="cdp_documents")
    data = models.JSONField(default=dict, blank=True)  # full CDP content; clos in data["clos"]
    revision = models.PositiveIntegerField(default=1)
    workflow = models.ForeignKey(
        "workflows.WorkflowInstance",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cdp_documents",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"{self.course_code} ({self.status})"


class CDPSignOff(models.Model):
    SIGNOFF_KEYS = [
        "PREPARED_BY_1",
        "PREPARED_BY_2",
        "PROGRAM_COORDINATOR_APPROVAL",
    ]
    STATUS_CHOICES = [
        ("PENDING", "Pending"),
        ("SIGNED", "Signed"),
        ("STALE", "Stale"),
    ]

    cdp_document = models.ForeignKey(
        CDPDocument, on_delete=models.CASCADE, related_name="signoffs"
    )
    signoff_key = models.CharField(max_length=64)
    assigned_to = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="cdp_signoffs"
    )
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="PENDING")
    signed_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cdp_signoffs_completed",
    )
    signed_at = models.DateTimeField(null=True, blank=True)
    revision_at_sign = models.PositiveIntegerField(null=True, blank=True)
    signature_artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cdp_signoffs",
    )
    related_task = models.OneToOneField(
        "workflows.Task",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cdp_signoff",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["signoff_key"]
        unique_together = [("cdp_document", "signoff_key")]

    def __str__(self):
        return f"{self.cdp_document_id} {self.signoff_key} ({self.status})"


class CDPAIApprovalReview(models.Model):
    """
    Log of AI reviews run from the CDP approval task page.
    Used so approvers can refer back to prior AI guidance.
    """

    cdp_document = models.ForeignKey(
        CDPDocument, on_delete=models.CASCADE, related_name="ai_approval_reviews"
    )
    run_by = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="cdp_ai_approval_reviews"
    )
    quick_verdict = models.TextField()
    full_review = models.TextField()
    suggested_rejection_reasons = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"AI approval review for {self.cdp_document_id} by {self.run_by_id} at {self.created_at}"


class CDPAIReviewJob(models.Model):
    """
    Background CDP AI review job (Phase AI-2B). Synchronous HTTP endpoints may enqueue later.
    """

    class Purpose(models.TextChoices):
        OWNER_REVIEW = "OWNER_REVIEW", "Owner review"
        FOLLOW_UP_REVIEW = "FOLLOW_UP_REVIEW", "Follow up review"
        APPROVAL_REVIEW = "APPROVAL_REVIEW", "Approval review"

    class Status(models.TextChoices):
        QUEUED = "QUEUED", "Queued"
        RUNNING = "RUNNING", "Running"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"
        CANCELLED = "CANCELLED", "Cancelled"

    cdp_document = models.ForeignKey(
        CDPDocument,
        on_delete=models.CASCADE,
        related_name="ai_review_jobs",
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cdp_ai_review_jobs_requested",
    )
    purpose = models.CharField(max_length=32, choices=Purpose.choices)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    input_payload_json = models.JSONField(default=dict, blank=True)
    input_fingerprint = models.CharField(max_length=64, blank=True)
    full_review_text = models.TextField(blank=True)
    output_json = models.JSONField(default=dict, blank=True)
    quick_verdict = models.TextField(blank=True)
    suggested_rejection_reasons = models.JSONField(default=list, blank=True)
    model_used = models.CharField(max_length=255, blank=True)
    correlation_id = models.CharField(max_length=64, blank=True)
    error_code = models.CharField(max_length=64, blank=True)
    user_message = models.TextField(blank=True)
    admin_diagnostic_json = models.JSONField(default=dict, blank=True)
    celery_task_id = models.CharField(max_length=255, blank=True)
    workflow_task_id = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["cdp_document", "purpose", "status"]),
            models.Index(fields=["requested_by", "purpose", "status"]),
            models.Index(fields=["input_fingerprint"]),
        ]

    def __str__(self) -> str:
        return f"CDPAIReviewJob doc={self.cdp_document_id} {self.purpose} {self.status}"

    def staff_debug_status_line(self) -> str:
        """One-line summary for shell / admin inspection (no secrets)."""
        parts = [
            f"id={self.pk}",
            f"doc={self.cdp_document_id}",
            f"purpose={self.purpose}",
            f"status={self.status}",
        ]
        if self.celery_task_id:
            parts.append(f"celery_task_id={self.celery_task_id!r}")
        if self.status == self.Status.FAILED and self.correlation_id:
            parts.append(f"correlation_id={self.correlation_id!r}")
        return "CDPAIReviewJob " + " ".join(parts)


class CDPAIReviewBaseline(models.Model):
    """
    Immutable snapshot of the first successful owner AI Review for a CDP (Phase 4).
    One baseline per CDPDocument; not overwritten by later reviews or staff actions.
    """

    cdp_document = models.OneToOneField(
        CDPDocument,
        on_delete=models.CASCADE,
        related_name="ai_review_baseline",
    )
    source_job = models.OneToOneField(
        CDPAIReviewJob,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="created_baseline",
    )
    baseline_output_json = models.JSONField(default=dict, blank=True)
    baseline_full_review_text = models.TextField(blank=True)
    model_used = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cdp_ai_review_baselines_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"CDPAIReviewBaseline doc={self.cdp_document_id} at {self.created_at}"


class CDPTemplate(models.Model):
    """
    Canonical CDP template per course used to prefill new CDPs from the database.
    Stores the same JSON shape as CDPDocument.data (weekly plans, assessments, references, etc.).
    """

    course = models.OneToOneField(
        "catalog.Course",
        on_delete=models.CASCADE,
        related_name="cdp_template",
    )
    title = models.CharField(max_length=255, blank=True)
    revision_label = models.CharField(max_length=64, blank=True, help_text="Optional, e.g. Sem 68 / Revision 1")
    data = models.JSONField(default=dict, blank=True)
    source = models.CharField(max_length=32, default="DOCX", help_text="How this template was created (DOCX/manual)")
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["course__code"]

    def __str__(self):
        return f"CDPTemplate {self.course.code}"
