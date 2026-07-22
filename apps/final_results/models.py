from django.conf import settings
from django.db import models

from apps.accounts.utas_branches import UtasBranch


class FinalResultsOffering(models.Model):
    """One offering per (course, semester, academic_year, branch); sections live on roster rows."""

    STATUS_DRAFT = "DRAFT"
    STATUS_ROSTER_READY = "ROSTER_READY"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_ROSTER_READY, "Roster imported"),
    ]

    APPROVAL_DRAFT = "DRAFT"
    APPROVAL_SUBMITTED_TO_AC_VERIFIER = "SUBMITTED_TO_AC_VERIFIER"
    APPROVAL_RETURNED_FOR_CORRECTION = "RETURNED_FOR_CORRECTION"
    APPROVAL_AC_VERIFIED = "AC_VERIFIED"
    APPROVAL_SUBMITTED_TO_PC = "SUBMITTED_TO_PC"
    APPROVAL_PC_VERIFIED = "PC_VERIFIED"
    APPROVAL_SUBMITTED_TO_HOU = "SUBMITTED_TO_HOU"
    APPROVAL_APPROVED = "APPROVED"
    APPROVAL_STATUS_CHOICES = [
        (APPROVAL_DRAFT, "Draft"),
        (APPROVAL_SUBMITTED_TO_AC_VERIFIER, "Submitted to AC Verifier"),
        (APPROVAL_RETURNED_FOR_CORRECTION, "Returned for Correction"),
        (APPROVAL_AC_VERIFIED, "AC Verified"),
        (APPROVAL_SUBMITTED_TO_PC, "Submitted to Program Coordinator"),
        (APPROVAL_PC_VERIFIED, "PC Verified"),
        (APPROVAL_SUBMITTED_TO_HOU, "Submitted to HoU"),
        (APPROVAL_APPROVED, "Approved"),
    ]

    course = models.ForeignKey(
        "catalog.Course",
        on_delete=models.PROTECT,
        related_name="final_results_offerings",
    )
    semester = models.CharField(max_length=32)
    academic_year = models.CharField(max_length=32)
    branch = models.CharField(
        max_length=32,
        choices=UtasBranch.choices,
        blank=True,
        default="",
        help_text="Delivery branch for this offering (from source CDP when created from an approved CDP).",
    )
    source_cdp = models.ForeignKey(
        "cdp_builder.CDPDocument",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_results_offerings",
        help_text="Approved CDP used to start this Course Grade Analysis workspace, when applicable.",
    )
    mid_exam_date = models.DateField(null=True, blank=True)
    final_exam_date = models.DateField(null=True, blank=True)
    merged_report_observations = models.TextField(blank=True)
    merged_report_recommendations = models.TextField(blank=True)
    merged_report_total_registered = models.PositiveIntegerField(null=True, blank=True)
    merged_report_debar_count = models.PositiveIntegerField(null=True, blank=True)
    merged_report_mfe_count = models.PositiveIntegerField(null=True, blank=True)
    merged_report_cheating_cases_count = models.PositiveIntegerField(null=True, blank=True)
    merged_report_withdrawn_count = models.PositiveIntegerField(null=True, blank=True)
    merged_report_total_took_final = models.PositiveIntegerField(null=True, blank=True)
    high_a_percentage = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Snapshot of exact A (not A-) rate when justifications were last saved.",
    )
    fail_percentage = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Snapshot of fail rate vs course pass_grade when justifications were last saved.",
    )
    high_a_justification = models.TextField(blank=True)
    fail_justification = models.TextField(blank=True)
    grade_justification_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_results_grade_justification_updates",
    )
    grade_justification_updated_at = models.DateTimeField(null=True, blank=True)
    approval_status = models.CharField(
        max_length=64,
        choices=APPROVAL_STATUS_CHOICES,
        default=APPROVAL_DRAFT,
    )
    ac_verifier = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_results_offerings_to_verify",
    )
    lecturer_signed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_results_offerings_lecturer_signed",
    )
    lecturer_signed_at = models.DateTimeField(null=True, blank=True)
    ac_verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_results_offerings_ac_verified",
    )
    ac_verified_at = models.DateTimeField(null=True, blank=True)
    pc_assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_results_offerings_pc_assigned",
        help_text="Program Coordinator (or delegated Deputy PC) assigned to review at PC stage.",
    )
    pc_signed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_results_offerings_pc_signed",
    )
    pc_signed_at = models.DateTimeField(null=True, blank=True)
    final_approver_assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_results_final_approvals_assigned",
        help_text="When set, only this user may complete final approval (HoU-as-submitter path).",
    )
    hou_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_results_offerings_hou_approved",
    )
    hou_approved_at = models.DateTimeField(null=True, blank=True)
    lecturer_signature_image = models.ImageField(
        upload_to="final_results/signatures/",
        blank=True,
        null=True,
        help_text="Captured when the lecturer submits to the AC verifier.",
    )
    ac_verifier_signature_image = models.ImageField(
        upload_to="final_results/signatures/",
        blank=True,
        null=True,
        help_text="Captured when the AC verifier signs.",
    )
    pc_signature_image = models.ImageField(
        upload_to="final_results/signatures/",
        blank=True,
        null=True,
        help_text="Captured when the Program Coordinator signs.",
    )
    hou_signature_image = models.ImageField(
        upload_to="final_results/signatures/",
        blank=True,
        null=True,
        help_text="Captured when the HoU approves.",
    )
    returned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_results_offerings_returned",
    )
    returned_at = models.DateTimeField(null=True, blank=True)
    return_remarks = models.TextField(blank=True)
    submitted_to_ac_at = models.DateTimeField(null=True, blank=True)
    submitted_to_pc_at = models.DateTimeField(null=True, blank=True)
    submitted_to_hou_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    workflow = models.ForeignKey(
        "workflows.WorkflowInstance",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_results_offerings",
    )
    assessment_scheme_json = models.JSONField(
        default=dict,
        blank=True,
        help_text="Persisted assessment scheme snapshot (components + weights) for this offering.",
    )
    status = models.CharField(
        max_length=32,
        choices=STATUS_CHOICES,
        default=STATUS_DRAFT,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="final_results_offerings_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["course", "semester", "academic_year", "branch"],
                name="uniq_final_results_offering_course_term_branch",
            ),
        ]

    def __str__(self):
        base = f"{self.course.code} · {self.semester} · {self.academic_year}"
        if self.branch:
            return f"{base} · {self.branch}"
        return base

    def branch_display(self) -> str:
        if not self.branch:
            return ""
        return dict(UtasBranch.choices).get(self.branch, self.branch)

    def approval_ui_label(self) -> str:
        """Short user-facing approval label (list badge, detail header)."""
        return dict(self.APPROVAL_STATUS_CHOICES).get(self.approval_status, self.approval_status)

    def list_row_status_display(self) -> str:
        """Primary label on the module list: approval workflow when active, else roster import state."""
        if self.approval_status != self.APPROVAL_DRAFT:
            return self.approval_ui_label()
        return self.get_status_display()

    def list_row_term_subline_display(self) -> str:
        """Secondary line under the course title on the list (term + roster or approval hint)."""
        branch_part = f" · {self.branch_display()}" if self.branch else ""
        if self.approval_status == self.APPROVAL_DRAFT:
            return f"{self.semester} · {self.academic_year}{branch_part} · {self.get_status_display()}"
        return f"{self.semester} · {self.academic_year}{branch_part}"

    def list_row_badge_variant(self) -> str:
        """CSS suffix for `badge--{suffix}` on the module list row."""
        if self.approval_status == self.APPROVAL_APPROVED:
            return "approved"
        if self.approval_status == self.APPROVAL_RETURNED_FOR_CORRECTION:
            return "todo"
        if self.approval_status != self.APPROVAL_DRAFT:
            return "doing"
        if self.status == self.STATUS_ROSTER_READY:
            return "roster_ready"
        return "draft"


class FinalResultsSectionContribution(models.Model):
    """Section-level marks workflow inside one Course Grade Analysis offering (Phase CGA-2B)."""

    STATUS_DRAFT = "DRAFT"
    STATUS_SUBMITTED = "SUBMITTED_TO_COORDINATOR"
    STATUS_RETURNED = "RETURNED_BY_COORDINATOR"
    STATUS_CONFIRMED = "CONFIRMED_BY_COORDINATOR"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_SUBMITTED, "Submitted to coordinator"),
        (STATUS_RETURNED, "Returned by coordinator"),
        (STATUS_CONFIRMED, "Confirmed by coordinator"),
    ]

    offering = models.ForeignKey(
        FinalResultsOffering,
        on_delete=models.CASCADE,
        related_name="section_contributions",
    )
    section_label = models.CharField(
        max_length=32,
        help_text="Normalized section label (matches roster section_number after normalization).",
    )
    lecturer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="final_results_section_contributions",
    )
    status = models.CharField(
        max_length=32,
        choices=STATUS_CHOICES,
        default=STATUS_DRAFT,
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_final_results_section_contributions",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    coordinator_notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["section_label", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["offering", "section_label"],
                name="uniq_fr_section_contribution",
            ),
        ]

    def __str__(self):
        return f"Section {self.section_label} · offering {self.offering_id}"

    def status_display(self) -> str:
        return dict(self.STATUS_CHOICES).get(self.status, self.status)


class FinalResultsRosterEntry(models.Model):
    offering = models.ForeignKey(
        FinalResultsOffering,
        on_delete=models.CASCADE,
        related_name="roster_entries",
    )
    student_number = models.CharField(max_length=32, db_index=True)
    student_name = models.CharField(max_length=255)
    section_number = models.CharField(max_length=32, blank=True)
    absent_percentage = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Informational only (from Class Absent Percentage PDF).",
    )

    class Meta:
        ordering = ["student_number", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["offering", "student_number"],
                name="uniq_final_results_roster_offering_student",
            ),
        ]

    def __str__(self):
        return f"{self.student_number} ({self.offering_id})"


class FinalResultsTheoryMark(models.Model):
    """
    One theory mark record per roster entry (shared roster).
    Calculation logic comes later; this stores raw marks only.
    """

    EXAM_STATUS_TOOK_EXAM = "TOOK_EXAM"
    EXAM_STATUS_ABSENT = "ABSENT"
    EXAM_STATUS_DEBARRED = "DEBARRED"
    EXAM_STATUS_WITHDRAWN = "WITHDRAWN"
    EXAM_STATUS_CHEATING_CASE = "CHEATING_CASE"
    EXAM_STATUS_CHOICES = [
        (EXAM_STATUS_TOOK_EXAM, "Took exam"),
        (EXAM_STATUS_ABSENT, "Absent"),
        (EXAM_STATUS_DEBARRED, "Debarred"),
        (EXAM_STATUS_WITHDRAWN, "Withdrawn"),
        (EXAM_STATUS_CHEATING_CASE, "Cheating case"),
    ]

    roster_entry = models.OneToOneField(
        FinalResultsRosterEntry,
        on_delete=models.CASCADE,
        related_name="theory_marks",
    )
    test1_mark = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    mid_mark = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    test2_mark = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    final_exam_mark = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    exam_status = models.CharField(
        max_length=32,
        choices=EXAM_STATUS_CHOICES,
        default=EXAM_STATUS_TOOK_EXAM,
    )
    status_remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["roster_entry_id"]

    def __str__(self):
        return f"Theory marks for {self.roster_entry_id}"


class FinalResultsLabMark(models.Model):
    """
    One lab mark record per roster entry (shared roster).
    Individual activities/experiments live in child rows.
    """

    roster_entry = models.OneToOneField(
        FinalResultsRosterEntry,
        on_delete=models.CASCADE,
        related_name="lab_marks",
    )
    lab_mid_assessment_mark = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    lab_final_assessment_mark = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["roster_entry_id"]

    def __str__(self):
        return f"Lab marks for {self.roster_entry_id}"


class FinalResultsLabActivityMark(models.Model):
    """
    Repeated lab activity marks (e.g., experiment 1..N) per student.
    """

    lab_mark = models.ForeignKey(
        FinalResultsLabMark,
        on_delete=models.CASCADE,
        related_name="activities",
    )
    activity_no = models.PositiveSmallIntegerField()
    mark = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    label = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["lab_mark_id", "activity_no", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["lab_mark", "activity_no"],
                name="uniq_final_results_lab_activity_per_student",
            )
        ]

    def __str__(self):
        return f"Lab activity {self.activity_no} for {self.lab_mark_id}"


class FinalResultsLabEntryRequest(models.Model):
    STATUS_SENT = "SENT"
    STATUS_IN_PROGRESS = "IN_PROGRESS"
    STATUS_RETURNED = "RETURNED"
    STATUS_CHOICES = [
        (STATUS_SENT, "Sent"),
        (STATUS_IN_PROGRESS, "In progress"),
        (STATUS_RETURNED, "Returned"),
    ]

    offering = models.ForeignKey(
        FinalResultsOffering,
        on_delete=models.CASCADE,
        related_name="lab_entry_requests",
    )
    task = models.OneToOneField(
        "workflows.Task",
        on_delete=models.PROTECT,
        related_name="final_results_lab_entry_request",
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="final_results_lab_entry_requests_created",
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="final_results_lab_entry_requests_assigned",
    )
    status = models.CharField(
        max_length=32,
        choices=STATUS_CHOICES,
        default=STATUS_SENT,
    )
    opened_at = models.DateTimeField(null=True, blank=True)
    returned_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Lab entry request {self.id} for offering {self.offering_id}"


class FinalResultsImport(models.Model):
    IMPORT_TYPE_CANONICAL_ABSENT_PDF = "CANONICAL_ABSENT_PDF"
    IMPORT_TYPE_CHOICES = [
        (IMPORT_TYPE_CANONICAL_ABSENT_PDF, "Class Absent Percentage PDF"),
    ]

    STATUS_PARSED = "PARSED"
    STATUS_CONFIRMED = "CONFIRMED"
    STATUS_FAILED = "FAILED"
    STATUS_CHOICES = [
        (STATUS_PARSED, "Parsed — awaiting confirmation"),
        (STATUS_CONFIRMED, "Confirmed"),
        (STATUS_FAILED, "Failed"),
    ]

    offering = models.ForeignKey(
        FinalResultsOffering,
        on_delete=models.CASCADE,
        related_name="imports",
    )
    artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.PROTECT,
        related_name="final_results_imports",
    )
    import_type = models.CharField(max_length=64, choices=IMPORT_TYPE_CHOICES)
    status = models.CharField(
        max_length=32,
        choices=STATUS_CHOICES,
        default=STATUS_PARSED,
    )
    parsed_summary_json = models.JSONField(default=dict, blank=True)
    parsed_rows_json = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="final_results_imports_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Import {self.import_type} ({self.status}) for offering {self.offering_id}"


class FinalResultsCimsVerificationPackage(models.Model):
    """Handler-scoped CIMS verification package (offering + handler + assigned sections)."""

    STATUS_NOT_UPLOADED = "NOT_UPLOADED"
    STATUS_PARTIALLY_UPLOADED = "PARTIALLY_UPLOADED"
    STATUS_MATCHED = "MATCHED"
    STATUS_DIFFERENCES_FOUND = "DIFFERENCES_FOUND"
    STATUS_SUBMITTED_TO_AC_HEAD = "SUBMITTED_TO_AC_HEAD"
    STATUS_NEEDS_CORRECTION = "NEEDS_CORRECTION"
    STATUS_CHOICES = [
        (STATUS_NOT_UPLOADED, "Not uploaded"),
        (STATUS_PARTIALLY_UPLOADED, "Partially uploaded"),
        (STATUS_MATCHED, "Matched"),
        (STATUS_DIFFERENCES_FOUND, "Differences found"),
        (STATUS_SUBMITTED_TO_AC_HEAD, "Submitted to AC Head"),
        (STATUS_NEEDS_CORRECTION, "Needs correction"),
    ]

    offering = models.ForeignKey(
        FinalResultsOffering,
        on_delete=models.CASCADE,
        related_name="cims_verification_packages",
    )
    handler = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="final_results_cims_verification_packages_handled",
    )
    assigned_sections_json = models.JSONField(default=list, blank=True)
    status = models.CharField(
        max_length=32,
        choices=STATUS_CHOICES,
        default=STATUS_NOT_UPLOADED,
    )
    comparison_summary_json = models.JSONField(default=dict, blank=True)
    comparison_rows_json = models.JSONField(default=list, blank=True)
    compared_at = models.DateTimeField(null=True, blank=True)
    submitted_to_ac_head_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_results_cims_packages_submitted_to_ac_head",
    )
    submitted_to_ac_head_at = models.DateTimeField(null=True, blank=True)
    remarks = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["offering_id", "handler_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["offering", "handler"],
                name="uniq_fr_cims_package_offering_handler",
            ),
        ]
        indexes = [
            models.Index(fields=["offering", "status"], name="fr_cims_pkg_offering_status"),
            models.Index(fields=["handler"], name="fr_cims_pkg_handler"),
        ]

    def __str__(self):
        sections = ", ".join(self.assigned_sections_json or [])
        handler_name = self.handler.get_username() if self.handler_id else "—"
        course_code = getattr(getattr(self.offering, "course", None), "code", "") or f"offering {self.offering_id}"
        return f"{course_code} · handler {handler_name} · sections [{sections}] · {self.status}"


class FinalResultsCimsVerification(models.Model):
    """Post-approval CIMS marks PDF upload linked to a handler verification package."""

    STATUS_UPLOADED_PENDING_REVIEW = "UPLOADED_PENDING_REVIEW"
    STATUS_MATCHED = "MATCHED"
    STATUS_DIFFERENCES_FOUND = "DIFFERENCES_FOUND"
    STATUS_SUBMITTED_TO_AC_HEAD = "SUBMITTED_TO_AC_HEAD"
    STATUS_NEEDS_CORRECTION = "NEEDS_CORRECTION"
    STATUS_CHOICES = [
        (STATUS_UPLOADED_PENDING_REVIEW, "Uploaded — pending review"),
        (STATUS_MATCHED, "Matched"),
        (STATUS_DIFFERENCES_FOUND, "Differences found"),
        (STATUS_SUBMITTED_TO_AC_HEAD, "Submitted to AC Head"),
        (STATUS_NEEDS_CORRECTION, "Needs correction"),
    ]

    PARSE_PENDING = "PENDING"
    PARSE_PARSED = "PARSED"
    PARSE_FAILED = "FAILED"
    PARSE_STATUS_CHOICES = [
        (PARSE_PENDING, "Pending"),
        (PARSE_PARSED, "Parsed"),
        (PARSE_FAILED, "Failed"),
    ]

    package = models.ForeignKey(
        FinalResultsCimsVerificationPackage,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploads",
    )
    offering = models.ForeignKey(
        FinalResultsOffering,
        on_delete=models.CASCADE,
        related_name="cims_verifications",
    )
    uploaded_artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.PROTECT,
        related_name="final_results_cims_verifications",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="final_results_cims_verifications_uploaded",
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(
        max_length=32,
        choices=STATUS_CHOICES,
        default=STATUS_UPLOADED_PENDING_REVIEW,
    )
    parsed_section = models.CharField(max_length=32, blank=True, default="")
    parse_status = models.CharField(
        max_length=16,
        choices=PARSE_STATUS_CHOICES,
        default=PARSE_PENDING,
    )
    parse_error = models.TextField(blank=True, default="")
    extracted_summary_json = models.JSONField(default=dict, blank=True)
    extracted_rows_json = models.JSONField(default=list, blank=True)
    comparison_summary_json = models.JSONField(default=dict, blank=True)
    comparison_rows_json = models.JSONField(default=list, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_results_cims_verifications_confirmed",
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    submitted_to_ac_head_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_results_cims_verifications_submitted_to_ac_head",
    )
    submitted_to_ac_head_at = models.DateTimeField(null=True, blank=True)
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self):
        return f"CIMS verification ({self.status}) for offering {self.offering_id}"
