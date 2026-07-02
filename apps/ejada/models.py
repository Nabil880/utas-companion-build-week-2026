from django.conf import settings
from django.db import models

from apps.accounts.utas_branches import UtasBranch


class EjadaCycle(models.Model):
    """One Ejada performance cycle for a unit, branch, academic year, and semester."""

    STATUS_DRAFT = "DRAFT"
    STATUS_OBJECTIVES_ISSUED = "OBJECTIVES_ISSUED"
    STATUS_STAFF_CONFIRMATION_IN_PROGRESS = "STAFF_CONFIRMATION_IN_PROGRESS"
    STATUS_EVIDENCE_REVIEW_IN_PROGRESS = "EVIDENCE_REVIEW_IN_PROGRESS"
    STATUS_HOU_REVIEW = "HOU_REVIEW"
    STATUS_APPROVED_LOCKED = "APPROVED_LOCKED"
    STATUS_ARCHIVED = "ARCHIVED"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_OBJECTIVES_ISSUED, "Objectives issued"),
        (STATUS_STAFF_CONFIRMATION_IN_PROGRESS, "Staff confirmation in progress"),
        (STATUS_EVIDENCE_REVIEW_IN_PROGRESS, "Evidence and review in progress"),
        (STATUS_HOU_REVIEW, "Head of Unit review"),
        (STATUS_APPROVED_LOCKED, "Approved and locked"),
        (STATUS_ARCHIVED, "Archived"),
    ]

    title = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=48, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    academic_year = models.CharField(max_length=64)
    semester = models.CharField(max_length=64)
    term_code = models.CharField(max_length=32, blank=True)
    unit = models.CharField(max_length=255)
    branch = models.CharField(max_length=32, choices=UtasBranch.choices)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_ejada_cycles",
    )
    locked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="locked_ejada_cycles",
    )
    locked_at = models.DateTimeField(null=True, blank=True)
    closure_remarks = models.TextField(blank=True)
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="archived_ejada_cycles",
    )
    archived_at = models.DateTimeField(null=True, blank=True)
    archive_remarks = models.TextField(blank=True)
    workflow = models.ForeignKey(
        "workflows.WorkflowInstance",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ejada_cycles",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        unique_together = ("unit", "branch", "academic_year", "semester")
        verbose_name = "Ejada cycle"
        verbose_name_plural = "Ejada cycles"

    def __str__(self):
        return f"{self.display_title} ({self.get_status_display()})"

    @property
    def display_title(self) -> str:
        if (self.title or "").strip():
            return self.title.strip()
        parts = [self.semester, self.academic_year, self.unit, self.get_branch_display()]
        return " · ".join(p for p in parts if p)

    @property
    def objectives_issued(self) -> bool:
        return self.status != self.STATUS_DRAFT


class EjadaRoleTemplate(models.Model):
    key = models.CharField(max_length=64, unique=True)
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "title", "key"]

    def __str__(self):
        return self.title


class EjadaObjectiveTemplate(models.Model):
    SELECTION_FIXED = "FIXED"
    SELECTION_OPTIONAL_POOL = "OPTIONAL_POOL"
    SELECTION_MODE_CHOICES = [
        (SELECTION_FIXED, "Fixed"),
        (SELECTION_OPTIONAL_POOL, "Optional pool"),
    ]

    role_template = models.ForeignKey(
        EjadaRoleTemplate,
        on_delete=models.CASCADE,
        related_name="objective_templates",
    )
    code = models.CharField(max_length=32)
    title = models.CharField(max_length=255)
    intended_weight = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    selection_mode = models.CharField(
        max_length=16,
        choices=SELECTION_MODE_CHOICES,
        default=SELECTION_FIXED,
    )
    required_selected_weight = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    sort_order = models.PositiveSmallIntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "code"]
        unique_together = ("role_template", "code")

    def __str__(self):
        return f"{self.role_template.key} · {self.code}"


class EjadaKeyResultTemplate(models.Model):
    EVIDENCE_SYSTEM = "SYSTEM"
    EVIDENCE_REVIEWER = "REVIEWER"
    EVIDENCE_MANUAL = "MANUAL"
    EVIDENCE_MODE_CHOICES = [
        (EVIDENCE_SYSTEM, "System evidence"),
        (EVIDENCE_REVIEWER, "Reviewer evidence"),
        (EVIDENCE_MANUAL, "Manual evidence"),
    ]

    objective_template = models.ForeignKey(
        EjadaObjectiveTemplate,
        on_delete=models.CASCADE,
        related_name="key_result_templates",
    )
    code = models.CharField(max_length=32)
    title = models.CharField(max_length=255)
    weight = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    evidence_mode = models.CharField(max_length=16, choices=EVIDENCE_MODE_CHOICES)
    reviewer_role_key = models.CharField(max_length=64, blank=True)
    is_optional = models.BooleanField(default=False)
    contributes_to_optional_pool = models.BooleanField(default=False)
    sort_order = models.PositiveSmallIntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "code"]
        unique_together = ("objective_template", "code")

    def __str__(self):
        return f"{self.objective_template.code} · {self.code}"


class EjadaStaffPlan(models.Model):
    STATUS_NOT_ISSUED = "NOT_ISSUED"
    STATUS_AWAITING_STAFF_CONFIRMATION = "AWAITING_STAFF_CONFIRMATION"
    STATUS_CONFIRMED = "CONFIRMED"
    STATUS_EVIDENCE_NEEDED = "EVIDENCE_NEEDED"
    STATUS_UNDER_REVIEW = "UNDER_REVIEW"
    STATUS_AWAITING_HOU_APPROVAL = "AWAITING_HOU_APPROVAL"
    STATUS_APPROVED = "APPROVED"
    STATUS_RETURNED = "RETURNED"
    STATUS_CHOICES = [
        (STATUS_NOT_ISSUED, "Not issued"),
        (STATUS_AWAITING_STAFF_CONFIRMATION, "Awaiting staff confirmation"),
        (STATUS_CONFIRMED, "Confirmed"),
        (STATUS_EVIDENCE_NEEDED, "Evidence needed"),
        (STATUS_UNDER_REVIEW, "Under review"),
        (STATUS_AWAITING_HOU_APPROVAL, "Awaiting Head of Unit approval"),
        (STATUS_APPROVED, "Approved"),
        (STATUS_RETURNED, "Returned"),
    ]

    cycle = models.ForeignKey(
        EjadaCycle,
        on_delete=models.CASCADE,
        related_name="staff_plans",
    )
    staff_profile = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.PROTECT,
        related_name="ejada_staff_plans",
    )
    role_template = models.ForeignKey(
        EjadaRoleTemplate,
        on_delete=models.PROTECT,
        related_name="staff_plans",
    )
    status = models.CharField(
        max_length=32,
        choices=STATUS_CHOICES,
        default=STATUS_NOT_ISSUED,
    )
    issued_at = models.DateTimeField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    confirmation_task = models.ForeignKey(
        "workflows.Task",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ejada_staff_plans",
    )
    hou_approval_task = models.ForeignKey(
        "workflows.Task",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ejada_hou_staff_plans",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ejada_approved_staff_plans",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    hou_decision_remarks = models.TextField(blank=True)
    returned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ejada_returned_staff_plans",
    )
    returned_at = models.DateTimeField(null=True, blank=True)
    hou_return_remarks = models.TextField(blank=True)
    final_index_preview = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    final_index_snapshot_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["staff_profile__name", "pk"]
        unique_together = ("cycle", "staff_profile")

    def __str__(self):
        return f"{self.staff_profile.name} · {self.cycle.display_title}"


class EjadaObjective(models.Model):
    staff_plan = models.ForeignKey(
        EjadaStaffPlan,
        on_delete=models.CASCADE,
        related_name="objectives",
    )
    template = models.ForeignKey(
        EjadaObjectiveTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="runtime_objectives",
    )
    title = models.CharField(max_length=255)
    intended_weight = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    selection_mode = models.CharField(
        max_length=16,
        choices=EjadaObjectiveTemplate.SELECTION_MODE_CHOICES,
        default=EjadaObjectiveTemplate.SELECTION_FIXED,
    )
    required_selected_weight = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "pk"]

    def __str__(self):
        return self.title


class EjadaKeyResult(models.Model):
    STATUS_NOT_STARTED = "NOT_STARTED"
    STATUS_SYSTEM_EVIDENCE_FOUND = "SYSTEM_EVIDENCE_FOUND"
    STATUS_EVIDENCE_REQUIRED = "EVIDENCE_REQUIRED"
    STATUS_SUBMITTED = "SUBMITTED"
    STATUS_RETURNED = "RETURNED"
    STATUS_REVIEWED = "REVIEWED"
    STATUS_AWAITING_REVIEWER_REVISION = "AWAITING_REVIEWER_REVISION"
    STATUS_HOU_APPROVED = "HOU_APPROVED"
    STATUS_NOT_APPLICABLE = "NOT_APPLICABLE"
    STATUS_CHOICES = [
        (STATUS_NOT_STARTED, "Not started"),
        (STATUS_SYSTEM_EVIDENCE_FOUND, "System evidence found"),
        (STATUS_EVIDENCE_REQUIRED, "Evidence required"),
        (STATUS_SUBMITTED, "Submitted"),
        (STATUS_RETURNED, "Returned"),
        (STATUS_REVIEWED, "Reviewed"),
        (STATUS_AWAITING_REVIEWER_REVISION, "Awaiting reviewer revision"),
        (STATUS_HOU_APPROVED, "Head of Unit approved"),
        (STATUS_NOT_APPLICABLE, "Not applicable"),
    ]

    objective = models.ForeignKey(
        EjadaObjective,
        on_delete=models.CASCADE,
        related_name="key_results",
    )
    template = models.ForeignKey(
        EjadaKeyResultTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="runtime_key_results",
    )
    code = models.CharField(max_length=32, blank=True)
    title = models.CharField(max_length=255)
    weight = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    evidence_mode = models.CharField(max_length=16, choices=EjadaKeyResultTemplate.EVIDENCE_MODE_CHOICES)
    reviewer_role_key = models.CharField(max_length=64, blank=True)
    is_optional = models.BooleanField(default=False)
    contributes_to_optional_pool = models.BooleanField(default=False)
    selected_by_staff = models.BooleanField(default=False)
    selected_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=32,
        choices=STATUS_CHOICES,
        default=STATUS_NOT_STARTED,
    )
    performance_level = models.PositiveSmallIntegerField(null=True, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    reviewer_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ejada_reviewer_key_results",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ejada_reviewed_key_results",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewer_remarks = models.TextField(blank=True)
    returned_at = models.DateTimeField(null=True, blank=True)
    return_remarks = models.TextField(blank=True)
    hou_returned_to_reviewer_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ejada_hou_returned_krs_to_reviewer",
    )
    hou_returned_to_reviewer_at = models.DateTimeField(null=True, blank=True)
    hou_returned_to_reviewer_remarks = models.TextField(blank=True)
    review_task = models.ForeignKey(
        "workflows.Task",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ejada_key_result_reviews",
    )
    ASSIGNMENT_UNASSIGNED = "UNASSIGNED"
    ASSIGNMENT_ASSIGNED = "ASSIGNED"
    ASSIGNMENT_REVIEWED = "REVIEWED"
    ASSIGNMENT_RETURNED = "RETURNED"
    REVIEWER_ASSIGNMENT_CHOICES = [
        (ASSIGNMENT_UNASSIGNED, "Unassigned"),
        (ASSIGNMENT_ASSIGNED, "Assigned"),
        (ASSIGNMENT_REVIEWED, "Reviewed"),
        (ASSIGNMENT_RETURNED, "Returned"),
    ]
    reviewer_assignment_status = models.CharField(
        max_length=16,
        choices=REVIEWER_ASSIGNMENT_CHOICES,
        default=ASSIGNMENT_UNASSIGNED,
    )

    PERFORMANCE_BELOW = 0
    PERFORMANCE_MEET = 1
    PERFORMANCE_ABOVE = 2

    class Meta:
        ordering = ["sort_order", "pk"]

    def __str__(self):
        return self.title or self.code


class EjadaEvidence(models.Model):
    TYPE_UPLOAD = "UPLOAD"
    TYPE_EXTERNAL_LINK = "EXTERNAL_LINK"
    TYPE_CHOICES = [
        (TYPE_UPLOAD, "File upload"),
        (TYPE_EXTERNAL_LINK, "External link"),
    ]

    key_result = models.ForeignKey(
        EjadaKeyResult,
        on_delete=models.CASCADE,
        related_name="evidence_items",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="ejada_evidence_uploads",
    )
    artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ejada_evidence_rows",
    )
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    evidence_type = models.CharField(max_length=16, choices=TYPE_CHOICES)
    external_url = models.URLField(max_length=500, blank=True)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.title
