from django.db import models
from django.contrib.auth.models import User

class WorkflowInstance(models.Model):
    WORKFLOW_TYPES = [
        ("CDP_APPROVAL", "CDP Approval"),
        ("EXAM_MODERATION", "Exam Moderation"),
        ("COURSE_AUDIT", "Course Auditing"),
        ("FINAL_RESULTS", "Course Grade Analysis"),
        ("FYP_TEMPLATE", "Final Year Projects"),
        ("ADVISORY_AUDIT", "Advisory Audit"),
        ("EJADA", "Ejada"),
    ]
    STATUSES = [
        ("DRAFT", "Draft"),
        ("IN_PROGRESS", "In Progress"),
        ("BLOCKED", "Blocked"),
        ("COMPLETED", "Completed"),
        ("CANCELLED", "Cancelled"),
    ]

    workflow_type = models.CharField(max_length=32, choices=WORKFLOW_TYPES)
    status = models.CharField(max_length=16, choices=STATUSES, default="DRAFT")
    context = models.JSONField(default=dict, blank=True)  # course_code, semester, etc.
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="created_workflows")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def display_status(self):
        """For CDP_APPROVAL, show COMPLETED if the linked CDP is approved (handles pre-fix data)."""
        if self.workflow_type == "CDP_APPROVAL":
            if hasattr(self, "_prefetched_objects_cache") and "cdp_documents" in self._prefetched_objects_cache:
                if any(d.status == "APPROVED" for d in self.cdp_documents.all()):
                    return "COMPLETED"
            elif self.cdp_documents.filter(status="APPROVED").exists():
                return "COMPLETED"
        return self.status

    def __str__(self):
        return f"{self.workflow_type} #{self.id}"

class Task(models.Model):
    STATUSES = [
        ("TODO", "To Do"),
        ("DOING", "Doing"),
        ("DONE", "Done"),
        ("REJECTED", "Rejected"),
    ]

    workflow = models.ForeignKey(WorkflowInstance, on_delete=models.CASCADE, related_name="tasks")
    task_type = models.CharField(max_length=64)
    title = models.CharField(max_length=200)
    status = models.CharField(max_length=16, choices=STATUSES, default="TODO")
    assigned_to = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name="tasks")
    payload = models.JSONField(default=dict, blank=True)
    due_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.title} ({self.status})"

class AuditLog(models.Model):
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name="audit_logs")
    action = models.CharField(max_length=64)
    entity_type = models.CharField(max_length=64)
    entity_id = models.CharField(max_length=64)
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    scope_branch = models.CharField(max_length=32, blank=True, default="", db_index=True)
    scope_unit = models.CharField(max_length=255, blank=True, default="")
    scope_department = models.CharField(max_length=255, blank=True, default="")
    scope_course_code = models.CharField(max_length=64, blank=True, default="", db_index=True)
    scope_specialization = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
