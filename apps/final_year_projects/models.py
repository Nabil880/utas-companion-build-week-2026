from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.accounts.utas_branches import UtasBranch

FYP_MIN_REQUIRED_PROPOSAL_COUNT = 1
FYP_MAX_REQUIRED_PROPOSAL_COUNT = 10
# Archived rejected proposals move to this slot range (frees live slot 1..N).
FYP_ARCHIVED_PROPOSAL_SLOT_BASE = 9000


class FYPUnitCycle(models.Model):
    """Unit-level FYP cycle spanning all specializations for a term (branch-scoped)."""

    STATUS_DRAFT = "DRAFT"
    STATUS_OPEN = "OPEN"
    STATUS_ARCHIVED = "ARCHIVED"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_OPEN, "Open"),
        (STATUS_ARCHIVED, "Archived"),
    ]

    unit = models.CharField(max_length=255)
    branch = models.CharField(max_length=32, choices=UtasBranch.choices)
    academic_year = models.CharField(max_length=64)
    semester = models.CharField(max_length=64)
    display_name = models.CharField(max_length=255)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_fyp_unit_cycles",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="archived_fyp_unit_cycles",
    )
    archive_remarks = models.TextField(blank=True)
    proposal_deadline = models.DateField(null=True, blank=True)
    hou_review_deadline = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["unit", "branch", "academic_year", "semester"],
                name="uniq_fyp_unit_cycle_scope_term",
            )
        ]

    def __str__(self):
        return self.display_name or f"FYP {self.semester} {self.academic_year} · {self.branch}"


class FYPTemplate(models.Model):
    """
    One FYP title cycle for a unit + branch + specialization + term.
    Branch is required so the same unit on different campuses can run parallel templates.
    """

    STATUS_DRAFT = "DRAFT"
    STATUS_OPEN = "OPEN"
    STATUS_LOCKED = "LOCKED"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_OPEN, "Open"),
        (STATUS_LOCKED, "Locked"),
    ]

    unit = models.CharField(max_length=255)
    branch = models.CharField(max_length=32, choices=UtasBranch.choices)
    specialization = models.CharField(max_length=255)
    academic_year = models.CharField(max_length=64)
    semester = models.CharField(max_length=64)
    proposal_deadline = models.DateField()
    hou_review_deadline = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    locked_at = models.DateTimeField(null=True, blank=True)
    lock_reason = models.CharField(max_length=255, blank=True)
    # Phase 4: HoU package lifecycle (narrow flag; independent of legacy advanced per-proposal HoU)
    HOU_PACKAGE_NOT_SUBMITTED = ""
    HOU_PACKAGE_SUBMITTED_TO_HOU = "SUBMITTED_TO_HOU"
    HOU_PACKAGE_RETURNED = "HOU_RETURNED"
    HOU_PACKAGE_APPROVED = "HOU_APPROVED"
    HOU_PACKAGE_STATE_CHOICES = [
        (HOU_PACKAGE_NOT_SUBMITTED, "Not submitted to Head of Unit"),
        (HOU_PACKAGE_SUBMITTED_TO_HOU, "Submitted to Head of Unit"),
        (HOU_PACKAGE_RETURNED, "Returned by Head of Unit"),
        (HOU_PACKAGE_APPROVED, "Approved by Head of Unit"),
    ]
    hou_package_state = models.CharField(
        max_length=32,
        choices=HOU_PACKAGE_STATE_CHOICES,
        blank=True,
        default="",
        db_index=True,
    )
    hou_submitted_at = models.DateTimeField(null=True, blank=True)
    hou_submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_templates_submitted_to_hou",
    )
    hou_return_remarks = models.TextField(blank=True)
    hou_approved_at = models.DateTimeField(null=True, blank=True)
    hou_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_templates_hou_reviewed",
    )
    hou_package_round = models.PositiveSmallIntegerField(default=1)
    unit_cycle = models.ForeignKey(
        FYPUnitCycle,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="specialization_records",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_fyp_templates",
    )
    workflow = models.ForeignKey(
        "workflows.WorkflowInstance",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_templates",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["unit", "branch", "specialization", "academic_year", "semester"],
                name="uniq_fyp_template_scope_term",
            )
        ]

    def __str__(self):
        return f"FYP {self.specialization} · {self.semester} {self.academic_year} · {self.branch}"


class ProjectCoordinatorLevel(models.TextChoices):
    BTECH_B = "BTECH_B", "B.Tech.B"
    BTECH_A = "BTECH_A", "B.Tech.A"
    ADVANCED_DIPLOMA = "ADVANCED_DIPLOMA", "Advanced Diploma"
    DIPLOMA = "DIPLOMA", "Diploma"


class FYPTemplateProjectCoordinator(models.Model):
    template = models.ForeignKey(
        FYPTemplate,
        on_delete=models.CASCADE,
        related_name="project_coordinators",
    )
    level = models.CharField(max_length=32, choices=ProjectCoordinatorLevel.choices)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="fyp_project_coordinator_assignments",
    )

    class Meta:
        unique_together = ("template", "level")


class FYPTemplatePanelMember(models.Model):
    template = models.ForeignKey(
        FYPTemplate,
        on_delete=models.CASCADE,
        related_name="panel_memberships",
    )
    level = models.CharField(max_length=32, choices=ProjectCoordinatorLevel.choices)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="fyp_panel_memberships",
    )

    class Meta:
        unique_together = ("template", "level", "user")


class FYPSupervisorAssignment(models.Model):
    template = models.ForeignKey(
        FYPTemplate,
        on_delete=models.CASCADE,
        related_name="supervisor_assignments",
    )
    level = models.CharField(max_length=32, choices=ProjectCoordinatorLevel.choices)
    supervisor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="fyp_supervisor_assignments",
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="fyp_supervisors_assigned",
    )
    required_proposal_count = models.PositiveSmallIntegerField(
        default=FYP_MIN_REQUIRED_PROPOSAL_COUNT,
        validators=[
            MinValueValidator(FYP_MIN_REQUIRED_PROPOSAL_COUNT),
            MaxValueValidator(FYP_MAX_REQUIRED_PROPOSAL_COUNT),
        ],
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("template", "supervisor")


class FYPProposal(models.Model):
    """One supervisor proposal slot per assignment. ``SUBMITTED_BY_SUPERVISOR`` = Phase 2 joint submit (pre-panel)."""

    STATUS_DRAFT = "DRAFT"
    STATUS_SUBMITTED = "SUBMITTED"
    STATUS_SUBMITTED_BY_SUPERVISOR = "SUBMITTED_BY_SUPERVISOR"
    STATUS_PENDING_PANEL = "PENDING_PANEL"
    # Phase 3 panel workflow (narrow flag)
    STATUS_PANEL_REVIEW_PENDING = "PANEL_REVIEW_PENDING"
    STATUS_PANEL_APPROVED = "PANEL_APPROVED"
    STATUS_PANEL_APPROVED_WITH_MODIFICATIONS = "PANEL_APPROVED_WITH_MODIFICATIONS"
    STATUS_PANEL_REJECTED = "PANEL_REJECTED"
    STATUS_REVISION_REQUESTED = "REVISION_REQUESTED"
    STATUS_REVISION_SUBMITTED = "REVISION_SUBMITTED"
    # Phase C5B: AI-assisted review + Level Project Coordinator decision
    STATUS_AWAITING_COORDINATOR_DECISION = "AWAITING_COORDINATOR_DECISION"
    STATUS_COORDINATOR_APPROVED = "COORDINATOR_APPROVED"
    STATUS_COORDINATOR_REJECTED = "COORDINATOR_REJECTED"
    # Legacy / advanced workflow
    STATUS_APPROVED = "APPROVED"
    STATUS_APPROVED_MODIFIED = "APPROVED_MODIFIED"
    STATUS_REJECTED = "REJECTED"
    STATUS_REVISION_REQUIRED = "REVISION_REQUIRED"
    STATUS_HOU_QUEUED = "HOU_QUEUED"
    STATUS_HOU_APPROVED = "HOU_APPROVED"
    STATUS_HOU_DECLINED = "HOU_DECLINED"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_SUBMITTED, "Submitted"),
        (STATUS_SUBMITTED_BY_SUPERVISOR, "Submitted by supervisor"),
        (STATUS_PENDING_PANEL, "Pending panel"),
        (STATUS_PANEL_REVIEW_PENDING, "Panel review pending"),
        (STATUS_PANEL_APPROVED, "Panel approved"),
        (STATUS_PANEL_APPROVED_WITH_MODIFICATIONS, "Panel approved with modifications"),
        (STATUS_PANEL_REJECTED, "Panel rejected"),
        (STATUS_REVISION_REQUESTED, "Revision requested"),
        (STATUS_REVISION_SUBMITTED, "Revision submitted"),
        (STATUS_AWAITING_COORDINATOR_DECISION, "Awaiting coordinator decision"),
        (STATUS_COORDINATOR_APPROVED, "Coordinator approved"),
        (STATUS_COORDINATOR_REJECTED, "Coordinator rejected"),
        (STATUS_APPROVED, "Approved"),
        (STATUS_APPROVED_MODIFIED, "Approved with modifications"),
        (STATUS_REJECTED, "Rejected"),
        (STATUS_REVISION_REQUIRED, "Revision required"),
        (STATUS_HOU_QUEUED, "Submitted to Head of Unit"),
        (STATUS_HOU_APPROVED, "Approved by Head of Unit"),
        (STATUS_HOU_DECLINED, "Declined by Head of Unit"),
    ]

    assignment = models.ForeignKey(
        FYPSupervisorAssignment,
        on_delete=models.CASCADE,
        related_name="proposals",
    )
    slot = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=512, blank=True)
    description = models.TextField(blank=True)
    objectives = models.TextField(blank=True)
    expected_outcomes = models.TextField(blank=True)
    nature_of_project = models.CharField(max_length=255, blank=True)
    software_used = models.CharField(max_length=255, blank=True)
    idea_source = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=40, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    panel_review_round = models.PositiveSmallIntegerField(default=1)
    panel_feedback = models.TextField(blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    flagged_for_hou = models.BooleanField(default=False)
    hou_decision_at = models.DateTimeField(null=True, blank=True)
    hou_decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_hou_decisions",
    )
    hou_justification = models.TextField(blank=True)
    selected_for_hou = models.BooleanField(default=False)
    selected_for_hou_at = models.DateTimeField(null=True, blank=True)
    selected_for_hou_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_proposals_marked_selected_for_hou",
    )
    HOU_RETURN_ROUTE_LPC = "LPC"
    HOU_RETURN_ROUTE_SUPERVISOR_REPLACEMENT = "SUPERVISOR_REPLACEMENT"
    HOU_RETURN_ROUTE_CHOICES = [
        (HOU_RETURN_ROUTE_LPC, "Return to Level Project Coordinator"),
        (HOU_RETURN_ROUTE_SUPERVISOR_REPLACEMENT, "Request replacement proposal"),
    ]
    hou_return_routed_at = models.DateTimeField(null=True, blank=True)
    hou_return_route = models.CharField(
        max_length=32,
        blank=True,
        choices=HOU_RETURN_ROUTE_CHOICES,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("assignment", "slot")


class PanelDecision(models.TextChoices):
    APPROVED = "APPROVED", "Approved"
    APPROVED_MODIFIED = "APPROVED_MODIFIED", "Approved with modifications (legacy)"
    APPROVED_WITH_MODIFICATIONS = "APPROVED_WITH_MODIFICATIONS", "Approved with modifications"
    REJECTED = "REJECTED", "Rejected"


class FYPPanelReview(models.Model):
    proposal = models.ForeignKey(
        FYPProposal,
        on_delete=models.CASCADE,
        related_name="panel_reviews",
    )
    panelist = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="fyp_panel_reviews_given",
    )
    review_round = models.PositiveSmallIntegerField(default=1)
    decision = models.CharField(max_length=40, choices=PanelDecision.choices)
    justification = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["proposal", "panelist", "review_round"],
                name="uniq_fyp_panel_review_proposal_panelist_round",
            )
        ]


class FYPProposalAIReviewRisk(models.TextChoices):
    LOW = "LOW", "Low"
    MEDIUM = "MEDIUM", "Medium"
    HIGH = "HIGH", "High"
    UNKNOWN = "UNKNOWN", "Unknown"


class FYPProposalAIReviewRecommendation(models.TextChoices):
    PROCEED = "PROCEED", "Proceed"
    REVISE = "REVISE", "Revise"
    COORDINATOR_ATTENTION = "COORDINATOR_ATTENTION", "Coordinator attention"
    UNKNOWN = "UNKNOWN", "Unknown"


class FYPProposalAIReviewStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    PROCESSING = "PROCESSING", "Processing"
    COMPLETED = "COMPLETED", "Completed"
    FAILED = "FAILED", "Failed"
    STALE = "STALE", "Stale"


class FYPProposalAIReview(models.Model):
    """AI-assisted proposal review guidance (advisory only; no chain-of-thought storage)."""

    proposal = models.ForeignKey(
        FYPProposal,
        on_delete=models.CASCADE,
        related_name="ai_reviews",
    )
    status = models.CharField(
        max_length=16,
        choices=FYPProposalAIReviewStatus.choices,
        default=FYPProposalAIReviewStatus.PENDING,
    )
    input_hash = models.CharField(max_length=64, blank=True)
    model_used = models.CharField(max_length=255, blank=True)
    correlation_id = models.CharField(max_length=64, blank=True)
    summary = models.TextField(blank=True)
    similarity_summary = models.TextField(blank=True)
    originality_risk = models.CharField(
        max_length=16,
        choices=FYPProposalAIReviewRisk.choices,
        default=FYPProposalAIReviewRisk.UNKNOWN,
    )
    feasibility_risk = models.CharField(
        max_length=16,
        choices=FYPProposalAIReviewRisk.choices,
        default=FYPProposalAIReviewRisk.UNKNOWN,
    )
    scope_risk = models.CharField(
        max_length=16,
        choices=FYPProposalAIReviewRisk.choices,
        default=FYPProposalAIReviewRisk.UNKNOWN,
    )
    clarity_risk = models.CharField(
        max_length=16,
        choices=FYPProposalAIReviewRisk.choices,
        default=FYPProposalAIReviewRisk.UNKNOWN,
    )
    suggested_improvements = models.JSONField(default=list, blank=True)
    suggested_title_revision = models.TextField(blank=True)
    recommendation = models.CharField(
        max_length=32,
        choices=FYPProposalAIReviewRecommendation.choices,
        default=FYPProposalAIReviewRecommendation.UNKNOWN,
    )
    ethics_or_safety_notes = models.TextField(blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_proposal_ai_reviews_requested",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    error_code = models.CharField(max_length=64, blank=True)
    user_message = models.TextField(blank=True)
    celery_task_id = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["proposal", "status", "created_at"]),
            models.Index(fields=["input_hash"]),
        ]

    def __str__(self) -> str:
        return f"FYPProposalAIReview proposal={self.proposal_id} {self.status}"


class CoordinatorProposalDecision(models.TextChoices):
    APPROVED = "APPROVED", "Approved"
    APPROVED_WITH_TITLE_MODIFICATION = (
        "APPROVED_WITH_TITLE_MODIFICATION",
        "Approved with title modification",
    )
    RETURNED_FOR_REVISION = "RETURNED_FOR_REVISION", "Returned for revision"
    REJECTED = "REJECTED", "Rejected"


class FYPProposalCoordinatorReview(models.Model):
    """Official Level Project Coordinator decision on a supervisor proposal."""

    proposal = models.ForeignKey(
        FYPProposal,
        on_delete=models.CASCADE,
        related_name="coordinator_reviews",
    )
    review_round = models.PositiveSmallIntegerField(default=1)
    decision = models.CharField(max_length=40, choices=CoordinatorProposalDecision.choices)
    remarks = models.TextField(blank=True)
    approved_title = models.TextField(blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="fyp_coordinator_proposal_decisions",
    )
    decided_at = models.DateTimeField()
    ai_review = models.ForeignKey(
        FYPProposalAIReview,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="coordinator_decisions",
    )

    class Meta:
        ordering = ["-decided_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["proposal", "review_round"],
                name="uniq_fyp_coordinator_review_proposal_round",
            )
        ]

    def __str__(self) -> str:
        return f"FYPProposalCoordinatorReview proposal={self.proposal_id} round={self.review_round}"


class FYPHoUProposalDecision(models.Model):
    """Per-proposal Head of Unit decision within a submitted package round (Phase 4)."""

    DECISION_APPROVED = "APPROVED"
    DECISION_RETURNED = "RETURNED"
    DECISION_CHOICES = [
        (DECISION_APPROVED, "Approved by Head of Unit"),
        (DECISION_RETURNED, "Returned by Head of Unit"),
    ]

    proposal = models.ForeignKey(
        FYPProposal,
        on_delete=models.CASCADE,
        related_name="hou_proposal_decisions",
    )
    template = models.ForeignKey(
        FYPTemplate,
        on_delete=models.CASCADE,
        related_name="hou_proposal_decisions",
    )
    package_round = models.PositiveSmallIntegerField()
    decision = models.CharField(max_length=16, choices=DECISION_CHOICES)
    remarks = models.TextField(blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="fyp_hou_proposal_decisions",
    )
    decided_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-decided_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["proposal", "package_round"],
                name="uniq_fyp_hou_proposal_decision_proposal_round",
            )
        ]

    def __str__(self) -> str:
        return (
            f"FYPHoUProposalDecision proposal={self.proposal_id} "
            f"round={self.package_round} {self.decision}"
        )


class FYPPreviousTitleSourceType(models.TextChoices):
    PROPOSAL = "PROPOSAL", "Proposal"
    IMPORT = "IMPORT", "Import"
    MANUAL = "MANUAL", "Manual"


class FYPPreviousTitle(models.Model):
    """Completed workspace-ready FYP project bank for deterministic similarity checks (C5D)."""

    title = models.CharField(max_length=512)
    normalized_title = models.CharField(max_length=512, db_index=True)
    abstract_or_description = models.TextField(blank=True)
    objectives = models.TextField(blank=True)
    expected_outcomes = models.TextField(blank=True)
    nature_of_project = models.CharField(max_length=255, blank=True)
    software_used = models.CharField(max_length=255, blank=True)
    idea_source = models.CharField(max_length=255, blank=True)
    specialization = models.CharField(max_length=255)
    level = models.CharField(max_length=32, choices=ProjectCoordinatorLevel.choices)
    unit = models.CharField(max_length=255)
    branch = models.CharField(max_length=32, choices=UtasBranch.choices)
    academic_year = models.CharField(max_length=64)
    semester = models.CharField(max_length=64)
    semester_label = models.CharField(max_length=255, blank=True)
    semester_number = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    supervisor_name = models.CharField(max_length=255, blank=True)
    student_count = models.PositiveIntegerField(default=0)
    source_type = models.CharField(
        max_length=16,
        choices=FYPPreviousTitleSourceType.choices,
        default=FYPPreviousTitleSourceType.PROPOSAL,
    )
    source_proposal = models.ForeignKey(
        FYPProposal,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="previous_title_bank_entries",
    )
    source_cycle = models.ForeignKey(
        FYPUnitCycle,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="previous_title_bank_entries",
    )
    source_template = models.ForeignKey(
        FYPTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="previous_title_bank_entries",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_previous_titles_created",
    )

    class Meta:
        verbose_name = "Previous Completed FYP Project"
        verbose_name_plural = "Previous Completed FYP Projects"
        ordering = ["-academic_year", "-semester", "title"]
        indexes = [
            models.Index(fields=["specialization"]),
            models.Index(fields=["level"]),
            models.Index(fields=["academic_year"]),
            models.Index(fields=["semester"]),
            models.Index(fields=["source_type"]),
            models.Index(fields=["is_active"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["source_proposal"],
                condition=models.Q(is_active=True) & models.Q(source_proposal__isnull=False),
                name="uniq_fyp_previous_title_active_source_proposal",
            ),
        ]

    def __str__(self) -> str:
        return self.title[:80] if self.title else f"FYPPreviousTitle #{self.pk}"


class FYPProjectWorkspaceStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    ON_HOLD = "ON_HOLD", "On hold"
    COMPLETED = "COMPLETED", "Completed"
    ARCHIVED = "ARCHIVED", "Archived"


class FYPProjectWorkspace(models.Model):
    """Official operational container for one approved FYP project group (C6A)."""

    proposal = models.OneToOneField(
        FYPProposal,
        on_delete=models.CASCADE,
        related_name="project_workspace",
    )
    template = models.ForeignKey(
        FYPTemplate,
        on_delete=models.CASCADE,
        related_name="project_workspaces",
    )
    unit_cycle = models.ForeignKey(
        FYPUnitCycle,
        on_delete=models.CASCADE,
        related_name="project_workspaces",
    )
    title = models.CharField(max_length=512)
    approved_title = models.CharField(max_length=512, blank=True)
    level = models.CharField(max_length=32, choices=ProjectCoordinatorLevel.choices)
    specialization = models.CharField(max_length=255)
    unit = models.CharField(max_length=255)
    branch = models.CharField(max_length=32, choices=UtasBranch.choices)
    supervisor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_project_workspaces_supervised",
    )
    supervisor_name = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=16,
        choices=FYPProjectWorkspaceStatus.choices,
        default=FYPProjectWorkspaceStatus.ACTIVE,
    )
    student_count = models.PositiveSmallIntegerField(default=0)
    reference_code = models.CharField(max_length=32, blank=True)
    notes = models.TextField(blank=True)
    created_from_student_assignment = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_project_workspaces_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["level", "supervisor_id", "title", "pk"]
        indexes = [
            models.Index(fields=["template", "status", "level"]),
            models.Index(fields=["unit_cycle", "status"]),
            models.Index(fields=["branch", "unit", "specialization"]),
            models.Index(fields=["supervisor", "status"]),
        ]

    def __str__(self) -> str:
        return self.title[:80] if self.title else f"FYP workspace #{self.pk}"


class FYPAssessmentTaskPlanStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    SUBMITTED = "SUBMITTED", "Submitted"
    APPROVED = "APPROVED", "Approved"
    RETURNED = "RETURNED", "Returned"


class FYPAssessmentTaskType(models.TextChoices):
    LOGBOOK = "LOGBOOK", "Project logbook"
    SUPERVISOR_ASSESSMENT = "SUPERVISOR_ASSESSMENT", "Supervisor assessment"
    INTERIM_PRESENTATION = "INTERIM_PRESENTATION", "Interim presentation"
    FINAL_PRESENTATION_POSTER = "FINAL_PRESENTATION_POSTER", "Final presentation / poster"
    REPORT_REVIEW = "REPORT_REVIEW", "Report review"
    OTHER = "OTHER", "Other"


class FYPAssessmentTaskPlan(models.Model):
    """Specialization-level assessment task plan shell (C6A)."""

    template = models.OneToOneField(
        FYPTemplate,
        on_delete=models.CASCADE,
        related_name="assessment_task_plan",
    )
    unit_cycle = models.ForeignKey(
        FYPUnitCycle,
        on_delete=models.CASCADE,
        related_name="assessment_task_plans",
    )
    status = models.CharField(
        max_length=16,
        choices=FYPAssessmentTaskPlanStatus.choices,
        default=FYPAssessmentTaskPlanStatus.DRAFT,
    )
    prepared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_assessment_plans_prepared",
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_assessment_plans_submitted",
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_assessment_plans_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    returned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_assessment_plans_returned",
    )
    returned_at = models.DateTimeField(null=True, blank=True)
    return_remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]

    def __str__(self) -> str:
        return f"Assessment plan · {self.template.specialization} · {self.get_status_display()}"


class FYPAssessmentTaskPlanItem(models.Model):
    plan = models.ForeignKey(
        FYPAssessmentTaskPlan,
        on_delete=models.CASCADE,
        related_name="items",
    )
    task_type = models.CharField(max_length=32, choices=FYPAssessmentTaskType.choices)
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    weight = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    is_required = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "pk"]

    def __str__(self) -> str:
        return self.title


class FYPProjectLogbookEntryStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    SUBMITTED = "SUBMITTED", "Submitted"
    REVIEWED = "REVIEWED", "Reviewed"
    RETURNED = "RETURNED", "Returned"


class FYPProjectLogbookMeetingType(models.TextChoices):
    SUPERVISION_MEETING = "SUPERVISION_MEETING", "Supervision meeting"
    PROGRESS_UPDATE = "PROGRESS_UPDATE", "Progress update"
    TECHNICAL_WORK = "TECHNICAL_WORK", "Technical work"
    REPORT_WRITING = "REPORT_WRITING", "Report writing"
    OTHER = "OTHER", "Other"


class FYPProjectLogbookEntry(models.Model):
    """Supervisor-side project logbook entry for an FYP workspace (C6B)."""

    workspace = models.ForeignKey(
        FYPProjectWorkspace,
        on_delete=models.CASCADE,
        related_name="logbook_entries",
    )
    entry_no = models.PositiveIntegerField()
    entry_date = models.DateField()
    week_no = models.PositiveIntegerField(null=True, blank=True)
    meeting_type = models.CharField(
        max_length=32,
        choices=FYPProjectLogbookMeetingType.choices,
        default=FYPProjectLogbookMeetingType.SUPERVISION_MEETING,
    )
    work_completed = models.TextField()
    issues_or_challenges = models.TextField(blank=True)
    next_actions = models.TextField()
    supervisor_feedback = models.TextField(blank=True)
    status = models.CharField(
        max_length=16,
        choices=FYPProjectLogbookEntryStatus.choices,
        default=FYPProjectLogbookEntryStatus.DRAFT,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_logbook_entries_created",
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_logbook_entries_submitted",
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_logbook_entries_reviewed",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    returned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_logbook_entries_returned",
    )
    returned_at = models.DateTimeField(null=True, blank=True)
    return_remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-entry_date", "-entry_no", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "entry_no"],
                name="fyp_logbook_entry_no_unique_per_workspace",
            ),
        ]
        indexes = [
            models.Index(fields=["workspace", "status", "entry_date"]),
            models.Index(fields=["created_by", "status"]),
            models.Index(fields=["reviewed_by", "status"]),
        ]

    def __str__(self) -> str:
        return f"Logbook #{self.entry_no} · {self.workspace_id}"


class FYPProjectLogbookEntryAttendanceStatus(models.TextChoices):
    PRESENT = "PRESENT", "Present"
    ABSENT = "ABSENT", "Absent"
    LATE = "LATE", "Late"
    EXCUSED = "EXCUSED", "Excused"
    NOT_SET = "NOT_SET", "Not set"


class FYPProjectLogbookEntryStudentAttendance(models.Model):
    """Manual supervisor attendance per student for one logbook meeting (C6J5.1)."""

    entry = models.ForeignKey(
        FYPProjectLogbookEntry,
        on_delete=models.CASCADE,
        related_name="student_attendance",
    )
    proposal_student = models.ForeignKey(
        "FYPProposalStudent",
        on_delete=models.CASCADE,
        related_name="logbook_entry_attendance",
    )
    attendance_status = models.CharField(
        max_length=16,
        choices=FYPProjectLogbookEntryAttendanceStatus.choices,
        default=FYPProjectLogbookEntryAttendanceStatus.NOT_SET,
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["entry", "proposal_student"],
                name="fyp_logbook_entry_student_attendance_unique",
            ),
        ]
        ordering = ["proposal_student__student_name", "pk"]

    def __str__(self) -> str:
        return f"Attendance · entry {self.entry_id} · {self.proposal_student_id}"


class FYPProjectLogbookAssessmentStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    FINALIZED = "FINALIZED", "Finalized"


LOGBOOK_ASSESSMENT_TOTAL_MAX = 5


class FYPProjectLogbookAssessment(models.Model):
    """Project logbook score out of 5 for one FYP workspace (C6H)."""

    workspace = models.OneToOneField(
        FYPProjectWorkspace,
        on_delete=models.CASCADE,
        related_name="logbook_assessment",
    )
    status = models.CharField(
        max_length=16,
        choices=FYPProjectLogbookAssessmentStatus.choices,
        default=FYPProjectLogbookAssessmentStatus.DRAFT,
    )
    score = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    comments = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_logbook_assessments_created",
    )
    finalized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_logbook_assessments_finalized",
    )
    finalized_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["workspace", "status"]),
            models.Index(fields=["finalized_by", "status"]),
        ]

    def __str__(self) -> str:
        return f"Logbook assessment · workspace {self.workspace_id}"


class FYPProjectSupervisorAssessmentStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    FINALIZED = "FINALIZED", "Finalized"


SUPERVISOR_ASSESSMENT_COMPONENT_MAX = 8
SUPERVISOR_ASSESSMENT_TOTAL_MAX = 40


class FYPProjectSupervisorAssessment(models.Model):
    """Supervisor assessment marks for one FYP workspace (C6C)."""

    workspace = models.OneToOneField(
        FYPProjectWorkspace,
        on_delete=models.CASCADE,
        related_name="supervisor_assessment",
    )
    status = models.CharField(
        max_length=16,
        choices=FYPProjectSupervisorAssessmentStatus.choices,
        default=FYPProjectSupervisorAssessmentStatus.DRAFT,
    )
    comments = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_supervisor_assessments_created",
    )
    finalized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_supervisor_assessments_finalized",
    )
    finalized_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["workspace", "status"]),
            models.Index(fields=["finalized_by", "status"]),
        ]

    def __str__(self) -> str:
        return f"Supervisor assessment · workspace {self.workspace_id}"


class FYPProjectSupervisorAssessmentStudentMark(models.Model):
    assessment = models.ForeignKey(
        FYPProjectSupervisorAssessment,
        on_delete=models.CASCADE,
        related_name="student_marks",
    )
    proposal_student = models.ForeignKey(
        "FYPProposalStudent",
        on_delete=models.CASCADE,
        related_name="supervisor_assessment_marks",
    )
    student_id_snapshot = models.CharField(max_length=64, blank=True)
    student_name_snapshot = models.CharField(max_length=255, blank=True)
    task_1_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    task_2_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    task_3_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    task_4_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    final_report_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    total_mark = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["assessment", "proposal_student"],
                name="fyp_supervisor_assessment_student_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.student_name_snapshot or self.student_id_snapshot} · {self.assessment_id}"


class FYPProjectInterimPresentationAssessmentStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    FINALIZED = "FINALIZED", "Finalized"


INTERIM_PRESENTATION_TOTAL_MAX = 10


class FYPProjectInterimPresentationAssessment(models.Model):
    """Final averaged interim presentation result for one FYP workspace (C6D/C6D.1)."""

    workspace = models.OneToOneField(
        FYPProjectWorkspace,
        on_delete=models.CASCADE,
        related_name="interim_presentation_assessment",
    )
    source_assignment = models.OneToOneField(
        "FYPInterimPresentationAssignment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_assessment",
    )
    status = models.CharField(
        max_length=16,
        choices=FYPProjectInterimPresentationAssessmentStatus.choices,
        default=FYPProjectInterimPresentationAssessmentStatus.DRAFT,
    )
    panel_comments = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_interim_presentation_assessments_created",
    )
    finalized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_interim_presentation_assessments_finalized",
    )
    finalized_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["workspace", "status"]),
            models.Index(fields=["finalized_by", "status"]),
        ]

    def __str__(self) -> str:
        return f"Interim presentation · workspace {self.workspace_id}"


class FYPProjectInterimPresentationStudentMark(models.Model):
    assessment = models.ForeignKey(
        FYPProjectInterimPresentationAssessment,
        on_delete=models.CASCADE,
        related_name="student_marks",
    )
    proposal_student = models.ForeignKey(
        "FYPProposalStudent",
        on_delete=models.CASCADE,
        related_name="interim_presentation_marks",
    )
    student_id_snapshot = models.CharField(max_length=64, blank=True)
    student_name_snapshot = models.CharField(max_length=255, blank=True)
    technical_skills_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    questions_answers_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    communication_skills_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    time_management_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    progress_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    total_mark = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["assessment", "proposal_student"],
                name="fyp_interim_presentation_student_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.student_name_snapshot or self.student_id_snapshot} · {self.assessment_id}"


class FYPInterimPresentationPanelStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    ACTIVE = "ACTIVE", "Active"
    ARCHIVED = "ARCHIVED", "Archived"


class FYPInterimPresentationPanelMemberRole(models.TextChoices):
    HEAD = "HEAD", "Panel head"
    MEMBER = "MEMBER", "Panel member"


class FYPInterimPresentationAssignmentStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    TASKS_ISSUED = "TASKS_ISSUED", "Tasks issued"
    MARKING_IN_PROGRESS = "MARKING_IN_PROGRESS", "Marking in progress"
    READY_TO_FINALIZE = "READY_TO_FINALIZE", "Ready to finalize"
    FINALIZED = "FINALIZED", "Finalized"


class FYPInterimPresentationSubmissionStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    DRAFT = "DRAFT", "Draft"
    SUBMITTED = "SUBMITTED", "Submitted"


ACTIVE_INTERIM_ASSIGNMENT_STATUSES = (
    FYPInterimPresentationAssignmentStatus.DRAFT,
    FYPInterimPresentationAssignmentStatus.TASKS_ISSUED,
    FYPInterimPresentationAssignmentStatus.MARKING_IN_PROGRESS,
    FYPInterimPresentationAssignmentStatus.READY_TO_FINALIZE,
)


class FYPInterimPresentationPanel(models.Model):
    """Reusable interim presentation panel for a specialization level (C6D.1)."""

    template = models.ForeignKey(
        FYPTemplate,
        on_delete=models.CASCADE,
        related_name="interim_presentation_panels",
    )
    level = models.CharField(max_length=32, choices=ProjectCoordinatorLevel.choices)
    name = models.CharField(max_length=255)
    status = models.CharField(
        max_length=16,
        choices=FYPInterimPresentationPanelStatus.choices,
        default=FYPInterimPresentationPanelStatus.DRAFT,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_interim_panels_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["template", "level", "status"]),
        ]

    def __str__(self) -> str:
        return f"{self.name} · {self.get_level_display()}"


class FYPInterimPresentationPanelMember(models.Model):
    panel = models.ForeignKey(
        FYPInterimPresentationPanel,
        on_delete=models.CASCADE,
        related_name="members",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="fyp_interim_panel_memberships",
    )
    role = models.CharField(
        max_length=16,
        choices=FYPInterimPresentationPanelMemberRole.choices,
        default=FYPInterimPresentationPanelMemberRole.MEMBER,
    )
    display_order = models.PositiveIntegerField(default=1)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_interim_panel_members_added",
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["panel", "user"],
                name="fyp_interim_panel_member_unique",
            ),
        ]
        ordering = ["display_order", "pk"]

    def __str__(self) -> str:
        return f"{self.user_id} · {self.panel_id} · {self.role}"


class FYPInterimPresentationAssignment(models.Model):
    """Interim panel assigned to one workspace with schedule (C6D.1)."""

    workspace = models.ForeignKey(
        FYPProjectWorkspace,
        on_delete=models.CASCADE,
        related_name="interim_presentation_assignments",
    )
    panel = models.ForeignKey(
        FYPInterimPresentationPanel,
        on_delete=models.PROTECT,
        related_name="assignments",
    )
    scheduled_date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField(null=True, blank=True)
    venue = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=24,
        choices=FYPInterimPresentationAssignmentStatus.choices,
        default=FYPInterimPresentationAssignmentStatus.DRAFT,
    )
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_interim_assignments_initiated",
    )
    initiated_at = models.DateTimeField(null=True, blank=True)
    finalized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_interim_assignments_finalized",
    )
    finalized_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["workspace", "status"]),
            models.Index(fields=["panel", "status"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["workspace"],
                condition=models.Q(
                    status__in=[
                        FYPInterimPresentationAssignmentStatus.DRAFT,
                        FYPInterimPresentationAssignmentStatus.TASKS_ISSUED,
                        FYPInterimPresentationAssignmentStatus.MARKING_IN_PROGRESS,
                        FYPInterimPresentationAssignmentStatus.READY_TO_FINALIZE,
                    ]
                ),
                name="fyp_interim_one_active_assignment_per_workspace",
            ),
        ]

    def __str__(self) -> str:
        return f"Interim assignment · workspace {self.workspace_id}"


class FYPInterimPresentationPanelSubmission(models.Model):
    assignment = models.ForeignKey(
        FYPInterimPresentationAssignment,
        on_delete=models.CASCADE,
        related_name="submissions",
    )
    panel_member = models.ForeignKey(
        FYPInterimPresentationPanelMember,
        on_delete=models.CASCADE,
        related_name="submissions",
    )
    assessor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_interim_panel_submissions",
    )
    status = models.CharField(
        max_length=16,
        choices=FYPInterimPresentationSubmissionStatus.choices,
        default=FYPInterimPresentationSubmissionStatus.PENDING,
    )
    panel_comments = models.TextField(blank=True)
    signature_name = models.CharField(max_length=255, blank=True)
    signed_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["assignment", "panel_member"],
                name="fyp_interim_submission_member_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"Submission · assignment {self.assignment_id} · member {self.panel_member_id}"


class FYPInterimPresentationPanelSubmissionStudentMark(models.Model):
    submission = models.ForeignKey(
        FYPInterimPresentationPanelSubmission,
        on_delete=models.CASCADE,
        related_name="student_marks",
    )
    proposal_student = models.ForeignKey(
        "FYPProposalStudent",
        on_delete=models.CASCADE,
        related_name="interim_panel_submission_marks",
    )
    student_id_snapshot = models.CharField(max_length=64, blank=True)
    student_name_snapshot = models.CharField(max_length=255, blank=True)
    technical_skills_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    questions_answers_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    communication_skills_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    time_management_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    progress_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    total_mark = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["submission", "proposal_student"],
                name="fyp_interim_submission_student_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.student_name_snapshot or self.student_id_snapshot} · {self.submission_id}"


FINAL_PRESENTATION_TOTAL_MAX = 30


class FYPProjectFinalPresentationAssessmentStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    FINALIZED = "FINALIZED", "Finalized"


class FYPProjectFinalPresentationAssessment(models.Model):
    """Final averaged final presentation/poster result for one workspace (C6E)."""

    workspace = models.OneToOneField(
        FYPProjectWorkspace,
        on_delete=models.CASCADE,
        related_name="final_presentation_assessment",
    )
    source_assignment = models.OneToOneField(
        "FYPFinalPresentationAssignment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_assessment",
    )
    status = models.CharField(
        max_length=16,
        choices=FYPProjectFinalPresentationAssessmentStatus.choices,
        default=FYPProjectFinalPresentationAssessmentStatus.DRAFT,
    )
    merged_panel_comments = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_final_presentation_assessments_created",
    )
    finalized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_final_presentation_assessments_finalized",
    )
    finalized_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["workspace", "status"]),
            models.Index(fields=["finalized_by", "status"]),
        ]

    def __str__(self) -> str:
        return f"Final presentation · workspace {self.workspace_id}"


class FYPProjectFinalPresentationStudentMark(models.Model):
    assessment = models.ForeignKey(
        FYPProjectFinalPresentationAssessment,
        on_delete=models.CASCADE,
        related_name="student_marks",
    )
    proposal_student = models.ForeignKey(
        "FYPProposalStudent",
        on_delete=models.CASCADE,
        related_name="final_presentation_marks",
    )
    student_id_snapshot = models.CharField(max_length=64, blank=True)
    student_name_snapshot = models.CharField(max_length=255, blank=True)
    technical_skills_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    questions_answers_mark = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    communication_skills_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    time_management_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    objective_achievement_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    poster_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    total_mark = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["assessment", "proposal_student"],
                name="fyp_final_presentation_student_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.student_name_snapshot or self.student_id_snapshot} · {self.assessment_id}"


class FYPFinalPresentationPanelStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    ACTIVE = "ACTIVE", "Active"
    ARCHIVED = "ARCHIVED", "Archived"


class FYPFinalPresentationPanelMemberRole(models.TextChoices):
    HEAD = "HEAD", "Panel head"
    MEMBER = "MEMBER", "Panel member"


class FYPFinalPresentationAssignmentStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    TASKS_ISSUED = "TASKS_ISSUED", "Tasks issued"
    MARKING_IN_PROGRESS = "MARKING_IN_PROGRESS", "Marking in progress"
    READY_TO_FINALIZE = "READY_TO_FINALIZE", "Ready to finalize"
    FINALIZED = "FINALIZED", "Finalized"


class FYPFinalPresentationSubmissionStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    DRAFT = "DRAFT", "Draft"
    SUBMITTED = "SUBMITTED", "Submitted"


ACTIVE_FINAL_PRESENTATION_ASSIGNMENT_STATUSES = (
    FYPFinalPresentationAssignmentStatus.DRAFT,
    FYPFinalPresentationAssignmentStatus.TASKS_ISSUED,
    FYPFinalPresentationAssignmentStatus.MARKING_IN_PROGRESS,
    FYPFinalPresentationAssignmentStatus.READY_TO_FINALIZE,
)


class FYPFinalPresentationPanel(models.Model):
    template = models.ForeignKey(
        FYPTemplate,
        on_delete=models.CASCADE,
        related_name="final_presentation_panels",
    )
    level = models.CharField(max_length=32, choices=ProjectCoordinatorLevel.choices)
    name = models.CharField(max_length=255)
    status = models.CharField(
        max_length=16,
        choices=FYPFinalPresentationPanelStatus.choices,
        default=FYPFinalPresentationPanelStatus.DRAFT,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_final_presentation_panels_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["template", "level", "status"])]

    def __str__(self) -> str:
        return f"{self.name} · {self.get_level_display()}"


class FYPFinalPresentationPanelMember(models.Model):
    panel = models.ForeignKey(
        FYPFinalPresentationPanel,
        on_delete=models.CASCADE,
        related_name="members",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="fyp_final_presentation_panel_memberships",
    )
    role = models.CharField(
        max_length=16,
        choices=FYPFinalPresentationPanelMemberRole.choices,
        default=FYPFinalPresentationPanelMemberRole.MEMBER,
    )
    display_order = models.PositiveIntegerField(default=1)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_final_presentation_panel_members_added",
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["panel", "user"],
                name="fyp_final_presentation_panel_member_unique",
            ),
        ]
        ordering = ["display_order", "pk"]

    def __str__(self) -> str:
        return f"{self.user_id} · {self.panel_id} · {self.role}"


class FYPFinalPresentationAssignment(models.Model):
    workspace = models.ForeignKey(
        FYPProjectWorkspace,
        on_delete=models.CASCADE,
        related_name="final_presentation_assignments",
    )
    panel = models.ForeignKey(
        FYPFinalPresentationPanel,
        on_delete=models.PROTECT,
        related_name="assignments",
    )
    scheduled_date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField(null=True, blank=True)
    venue = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=24,
        choices=FYPFinalPresentationAssignmentStatus.choices,
        default=FYPFinalPresentationAssignmentStatus.DRAFT,
    )
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_final_presentation_assignments_initiated",
    )
    initiated_at = models.DateTimeField(null=True, blank=True)
    finalized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_final_presentation_assignments_finalized",
    )
    finalized_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["workspace", "status"]),
            models.Index(fields=["panel", "status"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["workspace"],
                condition=models.Q(
                    status__in=[
                        FYPFinalPresentationAssignmentStatus.DRAFT,
                        FYPFinalPresentationAssignmentStatus.TASKS_ISSUED,
                        FYPFinalPresentationAssignmentStatus.MARKING_IN_PROGRESS,
                        FYPFinalPresentationAssignmentStatus.READY_TO_FINALIZE,
                    ]
                ),
                name="fyp_final_one_active_assignment_per_workspace",
            ),
        ]

    def __str__(self) -> str:
        return f"Final presentation assignment · workspace {self.workspace_id}"


class FYPFinalPresentationExternalPanelMember(models.Model):
    assignment = models.ForeignKey(
        FYPFinalPresentationAssignment,
        on_delete=models.CASCADE,
        related_name="external_members",
    )
    name = models.CharField(max_length=255)
    affiliation = models.CharField(max_length=255, blank=True)
    email = models.EmailField(blank=True)
    display_order = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    access_token_hash = models.CharField(max_length=64, blank=True, db_index=True)
    token_created_at = models.DateTimeField(null=True, blank=True)
    token_expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_final_presentation_external_members_added",
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["display_order", "pk"]

    def __str__(self) -> str:
        return f"{self.name} · assignment {self.assignment_id}"


class FYPFinalPresentationPanelSubmission(models.Model):
    assignment = models.ForeignKey(
        FYPFinalPresentationAssignment,
        on_delete=models.CASCADE,
        related_name="submissions",
    )
    panel_member = models.ForeignKey(
        FYPFinalPresentationPanelMember,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="submissions",
    )
    external_member = models.ForeignKey(
        FYPFinalPresentationExternalPanelMember,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="submissions",
    )
    assessor_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_final_presentation_panel_submissions",
    )
    assessor_name_snapshot = models.CharField(max_length=255, blank=True)
    assessor_role_snapshot = models.CharField(max_length=64, blank=True)
    status = models.CharField(
        max_length=16,
        choices=FYPFinalPresentationSubmissionStatus.choices,
        default=FYPFinalPresentationSubmissionStatus.PENDING,
    )
    panel_comments = models.TextField(blank=True)
    signature_name = models.CharField(max_length=255, blank=True)
    signed_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(panel_member__isnull=False, external_member__isnull=True)
                    | models.Q(panel_member__isnull=True, external_member__isnull=False)
                ),
                name="fyp_final_submission_assessor_xor",
            ),
            models.UniqueConstraint(
                fields=["assignment", "panel_member"],
                condition=models.Q(panel_member__isnull=False),
                name="fyp_final_submission_panel_member_unique",
            ),
            models.UniqueConstraint(
                fields=["assignment", "external_member"],
                condition=models.Q(external_member__isnull=False),
                name="fyp_final_submission_external_member_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"Final submission · assignment {self.assignment_id}"


class FYPFinalPresentationPanelSubmissionStudentMark(models.Model):
    submission = models.ForeignKey(
        FYPFinalPresentationPanelSubmission,
        on_delete=models.CASCADE,
        related_name="student_marks",
    )
    proposal_student = models.ForeignKey(
        "FYPProposalStudent",
        on_delete=models.CASCADE,
        related_name="final_presentation_submission_marks",
    )
    student_id_snapshot = models.CharField(max_length=64, blank=True)
    student_name_snapshot = models.CharField(max_length=255, blank=True)
    technical_skills_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    questions_answers_mark = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    communication_skills_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    time_management_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    objective_achievement_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    poster_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    total_mark = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["submission", "proposal_student"],
                name="fyp_final_submission_student_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.student_name_snapshot or self.student_id_snapshot} · {self.submission_id}"


REPORT_REVIEW_TOTAL_MAX = 15
REPORT_REVIEW_CHAPTER_SECTION_MAX = 8
REPORT_REVIEW_SPELLING_MAX = 2
REPORT_REVIEW_STRUCTURE_FORMATTING_MAX = 3
REPORT_REVIEW_CITATIONS_REFERENCES_MAX = 2

DEFAULT_REPORT_REVIEW_CHAPTER_CRITERIA: list[tuple[str, str]] = [
    ("Problem statement and objectives", "Clarity and alignment of the problem statement and project objectives."),
    ("Literature/background relevance", "Quality and relevance of literature review and background context."),
    ("Methodology/design quality", "Soundness of methodology, design choices, and technical approach."),
    ("Implementation/analysis depth", "Depth of implementation, analysis, and technical execution."),
    ("Results, discussion, and evidence", "Quality of results presentation, discussion, and supporting evidence."),
    ("Conclusion and recommendations", "Strength of conclusions and practical recommendations."),
    ("Consistency with approved project scope", "Alignment with the approved proposal scope and objectives."),
    ("Completeness of required chapters", "Completeness of required report chapters and sections."),
]


def report_review_upload_path(instance, filename: str) -> str:
    workspace_id = instance.workspace_id or "unknown"
    return f"fyp/report_reviews/workspace_{workspace_id}/{filename}"


class FYPReportReviewCriteriaSetStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    ACTIVE = "ACTIVE", "Active"
    ARCHIVED = "ARCHIVED", "Archived"


class FYPReportReviewCriteriaSet(models.Model):
    template = models.ForeignKey(
        FYPTemplate,
        on_delete=models.CASCADE,
        related_name="report_review_criteria_sets",
    )
    level = models.CharField(
        max_length=32,
        choices=ProjectCoordinatorLevel.choices,
        blank=True,
    )
    name = models.CharField(max_length=255)
    status = models.CharField(
        max_length=16,
        choices=FYPReportReviewCriteriaSetStatus.choices,
        default=FYPReportReviewCriteriaSetStatus.DRAFT,
    )
    chapter_section_max = models.DecimalField(max_digits=4, decimal_places=2, default=8)
    spelling_max = models.DecimalField(max_digits=4, decimal_places=2, default=2)
    structure_formatting_max = models.DecimalField(max_digits=4, decimal_places=2, default=3)
    citations_references_max = models.DecimalField(max_digits=4, decimal_places=2, default=2)
    total_max = models.DecimalField(max_digits=4, decimal_places=2, default=15)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_report_review_criteria_sets_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["template", "status"])]

    def __str__(self) -> str:
        return f"{self.name} · {self.template_id}"


class FYPReportReviewChapterCriterion(models.Model):
    criteria_set = models.ForeignKey(
        FYPReportReviewCriteriaSet,
        on_delete=models.CASCADE,
        related_name="chapter_criteria",
    )
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    display_order = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["display_order", "pk"]

    def __str__(self) -> str:
        return self.title


class FYPProjectReportReviewStatus(models.TextChoices):
    NOT_STARTED = "NOT_STARTED", "Not started"
    REPORT_UPLOADED = "REPORT_UPLOADED", "Report uploaded"
    AI_REVIEW_REQUESTED = "AI_REVIEW_REQUESTED", "AI review requested"
    AI_REVIEW_COMPLETED = "AI_REVIEW_COMPLETED", "AI review completed"
    AI_REVIEW_FAILED = "AI_REVIEW_FAILED", "AI review failed"
    REVIEWER_1_IN_PROGRESS = "REVIEWER_1_IN_PROGRESS", "Reviewer 1 in progress"
    REVIEWER_1_SUBMITTED = "REVIEWER_1_SUBMITTED", "Reviewer 1 submitted"
    REVIEWER_2_IN_PROGRESS = "REVIEWER_2_IN_PROGRESS", "Reviewer 2 in progress"
    FINALIZED = "FINALIZED", "Finalized"


class FYPProjectReportReviewAIResultStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    COMPLETED = "COMPLETED", "Completed"
    FAILED = "FAILED", "Failed"
    STALE = "STALE", "Stale"


class FYPProjectReportReview(models.Model):
    workspace = models.OneToOneField(
        FYPProjectWorkspace,
        on_delete=models.CASCADE,
        related_name="report_review",
    )
    criteria_set = models.ForeignKey(
        FYPReportReviewCriteriaSet,
        on_delete=models.PROTECT,
        related_name="report_reviews",
    )
    status = models.CharField(
        max_length=32,
        choices=FYPProjectReportReviewStatus.choices,
        default=FYPProjectReportReviewStatus.NOT_STARTED,
    )
    report_file = models.FileField(
        upload_to=report_review_upload_path,
        blank=True,
    )
    report_uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_report_reviews_uploaded",
    )
    report_uploaded_at = models.DateTimeField(null=True, blank=True)
    report_input_hash = models.CharField(max_length=64, blank=True)
    ai_requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_report_reviews_ai_requested",
    )
    ai_requested_at = models.DateTimeField(null=True, blank=True)
    ai_completed_at = models.DateTimeField(null=True, blank=True)
    ai_error_code = models.CharField(max_length=64, blank=True)
    ai_user_message = models.TextField(blank=True)
    reviewer_1 = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_report_reviews_reviewer_1",
    )
    reviewer_1_comments = models.TextField(blank=True)
    reviewer_1_signature_name = models.CharField(max_length=255, blank=True)
    reviewer_1_signed_at = models.DateTimeField(null=True, blank=True)
    reviewer_1_submitted_at = models.DateTimeField(null=True, blank=True)
    reviewer_2 = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_report_reviews_reviewer_2",
    )
    reviewer_2_comments = models.TextField(blank=True)
    reviewer_2_signature_name = models.CharField(max_length=255, blank=True)
    reviewer_2_signed_at = models.DateTimeField(null=True, blank=True)
    reviewer_2_finalized_at = models.DateTimeField(null=True, blank=True)
    merged_reviewer_comments = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["criteria_set", "status"]),
        ]

    def __str__(self) -> str:
        return f"Report review · workspace {self.workspace_id}"


class FYPProjectReportReviewStudentMark(models.Model):
    report_review = models.ForeignKey(
        FYPProjectReportReview,
        on_delete=models.CASCADE,
        related_name="student_marks",
    )
    proposal_student = models.ForeignKey(
        "FYPProposalStudent",
        on_delete=models.CASCADE,
        related_name="report_review_marks",
    )
    student_id_snapshot = models.CharField(max_length=64, blank=True)
    student_name_snapshot = models.CharField(max_length=255, blank=True)
    chapter_section_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    spelling_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    structure_formatting_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    citations_references_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    total_mark = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    ai_suggested_chapter_section_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    ai_suggested_spelling_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    ai_suggested_structure_formatting_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    ai_suggested_citations_references_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    ai_suggested_total_mark = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    reviewer_1_chapter_section_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    reviewer_1_spelling_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    reviewer_1_structure_formatting_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    reviewer_1_citations_references_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    reviewer_1_total_mark = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["report_review", "proposal_student"],
                name="fyp_report_review_student_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.student_name_snapshot or self.student_id_snapshot} · {self.report_review_id}"


class FYPProjectReportReviewAIResult(models.Model):
    report_review = models.ForeignKey(
        FYPProjectReportReview,
        on_delete=models.CASCADE,
        related_name="ai_results",
    )
    status = models.CharField(
        max_length=16,
        choices=FYPProjectReportReviewAIResultStatus.choices,
        default=FYPProjectReportReviewAIResultStatus.PENDING,
    )
    input_hash = models.CharField(max_length=64, blank=True)
    model_name = models.CharField(max_length=128, blank=True)
    summary = models.TextField(blank=True)
    chapter_section_feedback = models.TextField(blank=True)
    spelling_feedback = models.TextField(blank=True)
    structure_formatting_feedback = models.TextField(blank=True)
    citations_references_feedback = models.TextField(blank=True)
    suggested_chapter_section_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    suggested_spelling_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    suggested_structure_formatting_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    suggested_citations_references_mark = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    suggested_total_mark = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    suggested_reviewer_comments = models.TextField(blank=True)
    limitations = models.TextField(blank=True)
    safe_error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self) -> str:
        return f"Report review AI · {self.report_review_id} · {self.status}"


class FYPProjectFinalAssessmentRecordStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    READY_TO_LOCK = "READY_TO_LOCK", "Ready to lock"
    LOCKED = "LOCKED", "Locked"


FINAL_ASSESSMENT_RECORD_TOTAL_MAX = 100


class FYPProjectFinalAssessmentRecord(models.Model):
    """Final assessment completion / readiness lock record (C6I)."""

    workspace = models.OneToOneField(
        FYPProjectWorkspace,
        on_delete=models.CASCADE,
        related_name="final_assessment_record",
    )
    status = models.CharField(
        max_length=16,
        choices=FYPProjectFinalAssessmentRecordStatus.choices,
        default=FYPProjectFinalAssessmentRecordStatus.DRAFT,
    )
    total_max = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=FINAL_ASSESSMENT_RECORD_TOTAL_MAX,
    )
    readiness_message = models.TextField(blank=True)
    component_snapshot_json = models.JSONField(default=dict, blank=True)
    notes = models.TextField(blank=True)
    locked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_final_assessment_records_locked",
    )
    locked_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_final_assessment_records_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["workspace", "status"]),
            models.Index(fields=["locked_by", "status"]),
        ]

    def __str__(self) -> str:
        return f"Final assessment record · workspace {self.workspace_id}"


class FYPProjectFinalAssessmentStudentTotal(models.Model):
    """Locked/preview student total row for a final assessment record (C6I)."""

    record = models.ForeignKey(
        FYPProjectFinalAssessmentRecord,
        on_delete=models.CASCADE,
        related_name="student_totals",
    )
    proposal_student = models.ForeignKey(
        "FYPProposalStudent",
        on_delete=models.CASCADE,
        related_name="final_assessment_totals",
    )
    student_id_snapshot = models.CharField(max_length=64, blank=True)
    student_name_snapshot = models.CharField(max_length=255, blank=True)
    logbook_mark = models.DecimalField(max_digits=4, decimal_places=2)
    supervisor_mark = models.DecimalField(max_digits=5, decimal_places=2)
    interim_mark = models.DecimalField(max_digits=4, decimal_places=2)
    final_presentation_mark = models.DecimalField(max_digits=5, decimal_places=2)
    report_review_mark = models.DecimalField(max_digits=4, decimal_places=2)
    total_mark = models.DecimalField(max_digits=5, decimal_places=2)
    total_max = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=FINAL_ASSESSMENT_RECORD_TOTAL_MAX,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["record", "proposal_student"],
                name="fyp_final_assessment_student_total_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.student_name_snapshot or self.student_id_snapshot} · {self.record_id}"


class FYPProposalStudent(models.Model):
    proposal = models.ForeignKey(
        FYPProposal,
        on_delete=models.CASCADE,
        related_name="students",
    )
    student_name = models.CharField(max_length=255)
    student_id = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["student_name", "pk"]


class FYPCorrectionRequestType(models.TextChoices):
    STUDENT_CORRECTION = "STUDENT_CORRECTION", "Student assignment correction"
    PROPOSAL_CORRECTION = "PROPOSAL_CORRECTION", "Proposal correction"
    PROJECT_METADATA_CORRECTION = "PROJECT_METADATA_CORRECTION", "Project metadata correction"
    OTHER = "OTHER", "Other correction"


class FYPCorrectionRequestStatus(models.TextChoices):
    REQUESTED = "REQUESTED", "Requested"
    RETURNED = "RETURNED", "Returned for clarification"
    LEVEL_RECOMMENDED = "LEVEL_RECOMMENDED", "Level coordinator recommended"
    LEVEL_NOT_RECOMMENDED = "LEVEL_NOT_RECOMMENDED", "Level coordinator not recommended"
    LPC_APPROVED_APPLIED = "LPC_APPROVED_APPLIED", "Accepted and applied by Level Project Coordinator"
    LPC_REJECTED = "LPC_REJECTED", "Rejected by Level Project Coordinator"
    PC_APPROVED_APPLIED = "PC_APPROVED_APPLIED", "Approved and applied by Program Coordinator"
    PC_REJECTED = "PC_REJECTED", "Rejected by Program Coordinator"
    UPC_APPROVED_APPLIED = "UPC_APPROVED_APPLIED", "Approved and applied by Unit Project Coordinator"
    CANCELLED = "CANCELLED", "Cancelled"


class FYPCorrectionRequest(models.Model):
    template = models.ForeignKey(
        FYPTemplate,
        on_delete=models.CASCADE,
        related_name="correction_requests",
    )
    proposal = models.ForeignKey(
        FYPProposal,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="correction_requests",
    )
    student = models.ForeignKey(
        FYPProposalStudent,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="correction_requests",
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="fyp_correction_requests_submitted",
    )
    request_type = models.CharField(max_length=40, choices=FYPCorrectionRequestType.choices)
    level = models.CharField(max_length=32, choices=ProjectCoordinatorLevel.choices, blank=True)
    current_snapshot = models.JSONField(default=dict, blank=True)
    requested_change = models.JSONField(default=dict, blank=True)
    reason = models.TextField()
    status = models.CharField(
        max_length=32,
        choices=FYPCorrectionRequestStatus.choices,
        default=FYPCorrectionRequestStatus.REQUESTED,
        db_index=True,
    )
    level_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_correction_requests_level_reviewed",
    )
    level_reviewed_at = models.DateTimeField(null=True, blank=True)
    level_recommendation_notes = models.TextField(blank=True)
    final_decision_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_correction_requests_decided",
    )
    final_decision_at = models.DateTimeField(null=True, blank=True)
    final_decision_notes = models.TextField(blank=True)
    applied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fyp_correction_requests_applied",
    )
    applied_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"FYP correction #{self.pk} · {self.get_request_type_display()} · {self.status}"


class FYPCorrectionRequestItemOperation(models.TextChoices):
    ADD = "ADD", "Add student"
    REMOVE = "REMOVE", "Remove student"
    UPDATE = "UPDATE", "Update student"


class FYPCorrectionRequestItem(models.Model):
    correction_request = models.ForeignKey(
        FYPCorrectionRequest,
        on_delete=models.CASCADE,
        related_name="items",
    )
    operation = models.CharField(max_length=16, choices=FYPCorrectionRequestItemOperation.choices)
    existing_student = models.ForeignKey(
        "FYPProposalStudent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="correction_request_items",
    )
    proposed_student_id = models.CharField(max_length=64, blank=True)
    proposed_student_name = models.CharField(max_length=255, blank=True)
    note = models.TextField(blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "pk"]

    def __str__(self):
        return f"Correction item #{self.pk} · {self.operation}"
