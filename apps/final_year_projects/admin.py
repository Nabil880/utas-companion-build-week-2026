from django.contrib import admin

from .models import (
    FYPAssessmentTaskPlan,
    FYPAssessmentTaskPlanItem,
    FYPCorrectionRequest,
    FYPCorrectionRequestItem,
    FYPHoUProposalDecision,
    FYPPanelReview,
    FYPPreviousTitle,
    FYPProjectWorkspace,
    FYPProposal,
    FYPProposalAIReview,
    FYPProposalCoordinatorReview,
    FYPProposalStudent,
    FYPSupervisorAssignment,
    FYPTemplate,
    FYPTemplatePanelMember,
    FYPTemplateProjectCoordinator,
    FYPUnitCycle,
)


class FYPTemplateSpecializationInline(admin.TabularInline):
    model = FYPTemplate
    fk_name = "unit_cycle"
    extra = 0
    fields = ("specialization", "status", "proposal_deadline")


@admin.register(FYPUnitCycle)
class FYPUnitCycleAdmin(admin.ModelAdmin):
    list_display = ("id", "display_name", "unit", "branch", "semester", "academic_year", "status", "created_at")
    list_filter = ("status", "branch")
    search_fields = ("unit", "display_name", "academic_year", "semester")
    raw_id_fields = ("created_by", "archived_by")
    inlines = [FYPTemplateSpecializationInline]


class FYPTemplateProjectCoordinatorInline(admin.TabularInline):
    model = FYPTemplateProjectCoordinator
    extra = 0


class FYPTemplatePanelMemberInline(admin.TabularInline):
    model = FYPTemplatePanelMember
    extra = 0
    fields = ("level", "user")


@admin.register(FYPTemplate)
class FYPTemplateAdmin(admin.ModelAdmin):
    list_display = ("id", "specialization", "unit", "branch", "semester", "academic_year", "status", "created_at")
    list_filter = ("status", "branch")
    search_fields = ("unit", "specialization", "academic_year", "semester")
    raw_id_fields = ("created_by", "workflow")
    inlines = [FYPTemplateProjectCoordinatorInline, FYPTemplatePanelMemberInline]


class FYPSupervisorAssignmentInline(admin.TabularInline):
    model = FYPSupervisorAssignment
    raw_id_fields = ("supervisor", "assigned_by")
    extra = 0


class FYPProposalInline(admin.TabularInline):
    model = FYPProposal
    extra = 0


@admin.register(FYPSupervisorAssignment)
class FYPSupervisorAssignmentAdmin(admin.ModelAdmin):
    list_display = ("id", "template", "level", "supervisor", "required_proposal_count")
    list_filter = ("level",)
    raw_id_fields = ("template", "supervisor", "assigned_by")


@admin.register(FYPProposal)
class FYPProposalAdmin(admin.ModelAdmin):
    list_display = ("id", "assignment", "slot", "status", "title")
    list_filter = ("status",)
    raw_id_fields = ("assignment",)


@admin.register(FYPPanelReview)
class FYPPanelReviewAdmin(admin.ModelAdmin):
    list_display = ("id", "proposal", "panelist", "decision", "created_at")
    raw_id_fields = ("proposal", "panelist")


@admin.register(FYPProposalAIReview)
class FYPProposalAIReviewAdmin(admin.ModelAdmin):
    list_display = ("id", "proposal", "status", "recommendation", "created_at", "completed_at")
    list_filter = ("status", "recommendation")
    raw_id_fields = ("proposal", "requested_by")


@admin.register(FYPProposalCoordinatorReview)
class FYPProposalCoordinatorReviewAdmin(admin.ModelAdmin):
    list_display = ("id", "proposal", "review_round", "decision", "decided_by", "decided_at")
    list_filter = ("decision",)
    raw_id_fields = ("proposal", "decided_by", "ai_review")


@admin.register(FYPHoUProposalDecision)
class FYPHoUProposalDecisionAdmin(admin.ModelAdmin):
    list_display = ("id", "proposal", "template", "package_round", "decision", "decided_by", "decided_at")
    list_filter = ("decision", "package_round")
    raw_id_fields = ("proposal", "template", "decided_by")


@admin.register(FYPPreviousTitle)
class FYPPreviousTitleAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "specialization",
        "level",
        "academic_year",
        "semester",
        "student_count",
        "source_type",
        "is_active",
    )
    list_filter = ("source_type", "is_active", "specialization", "level", "academic_year")
    search_fields = ("title", "supervisor_name", "specialization")
    raw_id_fields = ("source_proposal", "source_cycle", "source_template", "created_by")


@admin.register(FYPProposalStudent)
class FYPProposalStudentAdmin(admin.ModelAdmin):
    list_display = ("id", "proposal", "student_name", "student_id")
    raw_id_fields = ("proposal",)


@admin.register(FYPProjectWorkspace)
class FYPProjectWorkspaceAdmin(admin.ModelAdmin):
    list_display = ("id", "title", "template", "level", "status", "student_count", "supervisor")
    list_filter = ("status", "level", "branch")
    search_fields = ("title", "reference_code", "specialization", "unit")
    raw_id_fields = ("proposal", "template", "unit_cycle", "supervisor", "created_by")


class FYPAssessmentTaskPlanItemInline(admin.TabularInline):
    model = FYPAssessmentTaskPlanItem
    extra = 0


@admin.register(FYPAssessmentTaskPlan)
class FYPAssessmentTaskPlanAdmin(admin.ModelAdmin):
    list_display = ("id", "template", "status", "submitted_at", "approved_at")
    list_filter = ("status",)
    raw_id_fields = ("template", "unit_cycle", "prepared_by", "submitted_by", "approved_by", "returned_by")
    inlines = [FYPAssessmentTaskPlanItemInline]


@admin.register(FYPCorrectionRequest)
class FYPCorrectionRequestAdmin(admin.ModelAdmin):
    list_display = ("id", "template", "request_type", "status", "level", "requested_by", "created_at")
    list_filter = ("status", "request_type", "level")
    raw_id_fields = (
        "template",
        "proposal",
        "student",
        "requested_by",
        "level_reviewed_by",
        "final_decision_by",
        "applied_by",
    )


@admin.register(FYPCorrectionRequestItem)
class FYPCorrectionRequestItemAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "correction_request",
        "operation",
        "existing_student",
        "proposed_student_id",
        "sort_order",
    )
    list_filter = ("operation",)
    raw_id_fields = ("correction_request", "existing_student")
