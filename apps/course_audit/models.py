from django.conf import settings
from django.db import models

from apps.accounts.utas_branches import UtasBranch


class CourseAuditRequestQuerySet(models.QuerySet):
    def active(self):
        return self.filter(is_deleted=False)


class CourseAuditRequest(models.Model):
    STATUS_CHOICES = [
        ("DRAFT", "Draft"),
        ("IN_PROGRESS", "In Progress"),
        ("AI_AUDITED", "AI Audited"),
        ("OWNER_SIGNED", "Owner Signed"),
        ("SENT_TO_PC", "Sent to PC"),
        ("PC_SIGNED", "PC Signed"),
        ("SENT_TO_CC", "Sent to CC"),
        ("COMPLETED", "Completed"),
        ("CANCELLED", "Cancelled"),
    ]

    audit_truth_snapshot_json = models.JSONField(blank=True, default=dict)
    audit_input_snapshot_json = models.JSONField(blank=True, default=dict)
    audit_result_json = models.JSONField(blank=True, null=True)
    pc_review_override_json = models.JSONField(blank=True, default=dict)
    cc_review_override_json = models.JSONField(blank=True, default=dict)
    pc_return_note = models.TextField(blank=True, default="")
    ai_provider = models.CharField(default="openrouter", max_length=32)
    ai_model = models.CharField(blank=True, max_length=128)
    ai_ran_at = models.DateTimeField(blank=True, null=True)
    ai_error = models.TextField(blank=True)
    pc_signed_at = models.DateTimeField(blank=True, null=True)
    cc_signed_at = models.DateTimeField(blank=True, null=True)
    lecturer_signed_at = models.DateTimeField(blank=True, null=True)
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default="DRAFT")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    ai_ran_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="course_audit_ai_runs",
    )
    cc_assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="course_audit_cc_assigned",
        help_text="Curriculum Committee member assigned for review (Phase 2+).",
    )
    cc_signature_artifact = models.ForeignKey(
        "artifacts.Artifact",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="course_audit_cc_signatures",
    )
    cc_signed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="course_audit_cc_signed",
    )
    cdp_approved_json_artifact = models.ForeignKey(
        "artifacts.Artifact",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="course_audit_truth_for",
        help_text="Expected artifact_type=CDP_APPROVED_JSON",
    )
    cdp_document = models.ForeignKey(
        "cdp_builder.CDPDocument",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="course_audit_requests",
    )
    branch = models.CharField(
        max_length=32,
        choices=UtasBranch.choices,
        blank=True,
        default="",
        help_text="Delivery branch snapshot from the approved source CDP when applicable.",
    )
    course = models.ForeignKey(
        "catalog.Course",
        on_delete=models.PROTECT,
        related_name="course_audit_requests",
    )
    course_audit_form_docx_artifact = models.ForeignKey(
        "artifacts.Artifact",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="course_audit_form_docx_for",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="course_audit_requests_created",
    )
    pc_signature_artifact = models.ForeignKey(
        "artifacts.Artifact",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="course_audit_pc_signatures",
    )
    pc_signed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="course_audit_pc_signed",
    )
    pc_assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="course_audit_pc_assigned",
        help_text="Program Coordinator assigned for review and sign-off.",
    )
    workflow = models.OneToOneField(
        "workflows.WorkflowInstance",
        on_delete=models.CASCADE,
        related_name="course_audit_request",
    )
    lecturer_assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="course_audit_lecturer_assigned",
        help_text="Course lecturer assigned to acknowledge the audit after CC sign-off.",
    )
    lecturer_signature_artifact = models.ForeignKey(
        "artifacts.Artifact",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="course_audit_lecturer_signatures",
    )
    lecturer_signed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="course_audit_lecturer_signed",
    )
    intended_lecturer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="course_audit_intended_lecturer_for",
        help_text="Chosen at request creation; pre-fills lecturer on the form and enables one-click send after CC.",
    )
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="course_audit_requests_deleted",
    )
    deletion_reason = models.TextField(blank=True, default="")

    objects = CourseAuditRequestQuerySet.as_manager()

    def branch_display(self) -> str:
        """Human-readable delivery branch when persisted on the request."""
        b = (self.branch or "").strip()
        if not b:
            return ""
        return self.get_branch_display()

    def delivery_branch_display(self) -> str:
        """Operational display label; legacy rows may fall back to linked CDP branch."""
        stored = self.branch_display()
        if stored:
            return stored
        doc = self.cdp_document
        if doc and (doc.branch or "").strip():
            return doc.get_branch_display()
        return ""

    def audit_delivery_branch_for_scoping(self) -> str:
        """Delivery branch for Curriculum Committee reviewer scoping (not Course.branch)."""
        b = (self.branch or "").strip()
        if b:
            return b
        doc = self.cdp_document
        if doc is not None:
            cdp_branch = (getattr(doc, "branch", None) or "").strip()
            if cdp_branch:
                return cdp_branch
        creator = getattr(self, "created_by", None)
        profile = getattr(creator, "staff_profile", None) if creator is not None else None
        if profile is not None:
            return (getattr(profile, "branch", None) or "").strip()
        return ""

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"CourseAuditRequest #{self.pk} ({self.course_id}) — {self.status}"


class CourseAuditUpload(models.Model):
    BUCKET_CHOICES = [
        ("THEORY_CURRENT", "Theory current handouts"),
        ("THEORY_PREVIOUS", "Theory previous handouts"),
        ("LAB_CURRENT", "Labs current handouts"),
        ("LAB_PREVIOUS", "Labs previous handouts"),
    ]

    request = models.ForeignKey(
        CourseAuditRequest,
        on_delete=models.CASCADE,
        related_name="uploads",
    )
    bucket = models.CharField(max_length=32, choices=BUCKET_CHOICES)
    artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.CASCADE,
        related_name="course_audit_uploads",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="course_audit_uploads",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        unique_together = [("request", "artifact", "bucket")]

    def __str__(self):
        return f"Upload {self.bucket} for request {self.request_id}"


class CourseAuditAIJob(models.Model):
    """Background Course Audit AI handout review job (Phase CA-AI-1)."""

    class Status(models.TextChoices):
        QUEUED = "QUEUED", "Queued"
        RUNNING = "RUNNING", "Running"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"
        CANCELLED = "CANCELLED", "Cancelled"

    request = models.ForeignKey(
        CourseAuditRequest,
        on_delete=models.CASCADE,
        related_name="ai_jobs",
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="course_audit_ai_jobs_requested",
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    purpose = models.CharField(max_length=64, default="COURSE_AUDIT_REVIEW")
    celery_task_id = models.CharField(max_length=255, blank=True, default="")
    model_used = models.CharField(max_length=255, blank=True, default="")
    correlation_id = models.CharField(max_length=64, blank=True, default="")
    error_code = models.CharField(max_length=64, blank=True, default="")
    user_message = models.TextField(blank=True, default="")
    admin_diagnostic_json = models.JSONField(default=dict, blank=True)
    pipeline_outputs_json = models.JSONField(default=dict, blank=True)
    result_json = models.JSONField(default=dict, blank=True)
    input_snapshot_json = models.JSONField(default=dict, blank=True)
    truth_snapshot_json = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["request", "status"]),
            models.Index(fields=["requested_by", "-created_at"]),
            models.Index(fields=["status", "-created_at"]),
        ]

    def __str__(self):
        return f"CourseAuditAIJob #{self.pk} ({self.request_id}) — {self.status}"
