from django.db import models
from django.contrib.auth.models import User

from apps.accounts.utas_branches import UtasBranch


class ExamModerationRequest(models.Model):
    STATUS_CHOICES = [
        ("DRAFT", "Draft"),
        ("SUBMITTED_TO_PROGRAM_COORDINATOR", "Submitted to Program Coordinator"),
        ("MODERATOR_ASSIGNED", "Moderator Assigned"),
        ("MODERATOR_COMPLETED", "Moderated — ready for Program Coordinator approval"),
        ("AWAITING_MAPPING_MATRIX", "Awaiting Mapping Matrix"),
        ("RETURNED_FOR_REVISION", "Returned for Revision"),
        (
            "MODERATION_COMPLETED",
            "Moderation completed — with Program Coordinator",
        ),
        ("MODERATION_APPROVED", "Moderation approved"),
        ("CANCELLED", "Cancelled"),
    ]

    SOURCE_TYPES = [
        ("COURSE_DB", "Course DB"),
        ("CDP_UPLOAD", "CDP Upload"),
        ("APPROVED_CDP", "Approved CDP"),
        ("MANUAL", "Manual"),
    ]

    TEMPLATE_USED_FOR_CHOICES = [
        ("MID", "MID"),
        ("FINAL", "FINAL"),
    ]

    created_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="exam_moderation_created",
    )
    owner = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="exam_moderation_owned",
    )
    program_coordinator = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="exam_moderation_pc",
    )
    moderator = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="exam_moderation_moderator",
    )

    source_type = models.CharField(max_length=16, choices=SOURCE_TYPES)
    source_course = models.ForeignKey(
        "catalog.Course",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_moderation_requests",
    )
    source_document = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_moderation_source_for",
    )
    source_cdp = models.ForeignKey(
        "cdp_builder.CDPDocument",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_moderation_requests",
    )
    branch = models.CharField(
        max_length=32,
        choices=UtasBranch.choices,
        blank=True,
        default="",
        help_text="Delivery branch snapshot from the approved source CDP when applicable.",
    )

    semester = models.CharField(max_length=32)
    academic_year = models.CharField(max_length=32)
    unit = models.CharField(max_length=255)
    course_code = models.CharField(max_length=32)
    course_title = models.CharField(max_length=255)
    nature_of_course = models.CharField(max_length=255, blank=True)
    level = models.CharField(max_length=64, blank=True)
    specialization = models.CharField(max_length=128, blank=True)

    template_used_for = models.CharField(
        max_length=8, choices=TEMPLATE_USED_FOR_CHOICES
    )
    number_of_students_enrolled = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Used to determine whether one or two exam paper versions are required.",
    )
    mid_sem_exam_marks = models.PositiveSmallIntegerField()
    final_exam_marks = models.PositiveSmallIntegerField()

    exam_paper_artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_moderation_exam_papers",
    )
    exam_paper_version_2_artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_moderation_exam_papers_version_2",
    )
    supporting_documents_artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_moderation_supporting_documents",
        help_text="Supporting documents (e.g., answer key / marking scheme) uploaded by the lecturer.",
    )
    tos_prepared_by_signature = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_moderation_tos_prepared_signatures",
    )
    tos_moderated_by_signature = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_moderation_tos_moderated_signatures",
    )
    tos_approved_by_pc_signature = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_moderation_tos_pc_approved_signatures",
        help_text="Program Coordinator ToS 'Approved by' signature (Step 4).",
    )
    tos_pc_signed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the Program Coordinator signed the Table of Specifications (Approved by).",
    )

    status = models.CharField(
        max_length=32, choices=STATUS_CHOICES, default="DRAFT"
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    moderator_assigned_at = models.DateTimeField(null=True, blank=True)
    returned_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)

    final_export_available_until = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Final package download window (24h after PC approval) for lecturer and HoU.",
    )
    final_export_downloaded_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="First final package download timestamp (any actor).",
    )
    final_export_downloaded_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    final_export_lecturer_downloaded_at = models.DateTimeField(null=True, blank=True)
    final_export_lecturer_downloaded_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    final_export_hou_downloaded_at = models.DateTimeField(null=True, blank=True)
    final_export_hou_downloaded_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    final_export_expired_at = models.DateTimeField(null=True, blank=True)
    secure_uploads_purged_at = models.DateTimeField(null=True, blank=True)
    secure_uploads_purged_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    # Step 5 Moderation Form (foundation): lecturer-entered; moderator/PC completion later
    date_of_examination = models.DateField(
        null=True,
        blank=True,
        help_text="Set by the course coordinator / lecturer; shown on the Moderation Form header.",
    )
    section_numbers_text = models.CharField(
        max_length=512,
        blank=True,
        help_text="Section numbers for the Moderation Form (lecturer-entered), e.g. 1, 2, 3.",
    )
    # Step 5 moderator completion (distinct from workflow return remarks / ToS moderator_signed_at)
    moderation_form_moderator_checklist = models.JSONField(
        default=dict,
        blank=True,
        help_text="Moderation Form checklist (boolean flags by key).",
    )
    moderation_form_moderator_remarks = models.TextField(
        blank=True,
        help_text="Remarks recorded on the Step 5 Moderation Form by the moderator.",
    )
    moderation_form_moderator_signature = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_moderation_moderation_form_moderator_signatures",
    )
    moderation_form_moderator_signed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the moderator signed the Step 5 Moderation Form.",
    )
    # Step 5 Program Coordinator completion (final moderation package sign-off)
    moderation_form_pc_checklist = models.JSONField(
        default=dict,
        blank=True,
        help_text="Moderation Form checklist (PC boolean flags by key).",
    )
    moderation_form_pc_remarks = models.TextField(
        blank=True,
        help_text="Remarks recorded on the Step 5 Moderation Form by the Program Coordinator.",
    )
    moderation_form_pc_signature = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_moderation_moderation_form_pc_signatures",
    )
    moderation_form_pc_signed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the Program Coordinator signed the Step 5 Moderation Form (final package complete).",
    )

    # Moderator decision / signoff
    moderator_decision = models.CharField(
        max_length=16,
        choices=[("APPROVED", "Approved"), ("RETURNED", "Returned")],
        blank=True,
    )
    moderator_comments = models.TextField(blank=True)
    moderator_signed_at = models.DateTimeField(null=True, blank=True)

    # Optional cached calculation snapshots / completion flags for lecturer stage
    mapping_matrix_summary = models.JSONField(null=True, blank=True)
    tos_snapshot = models.JSONField(null=True, blank=True)
    course_outcomes_complete = models.BooleanField(default=False)
    mapping_matrix_complete = models.BooleanField(default=False)
    tos_generated_ok = models.BooleanField(default=False)

    workflow = models.ForeignKey(
        "workflows.WorkflowInstance",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_moderation_requests",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def branch_display(self) -> str:
        """Human-readable delivery branch when persisted on the request."""
        b = (self.branch or "").strip()
        if not b:
            return ""
        return self.get_branch_display()

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"{self.course_code} ({self.template_used_for})"


class ExamModerationCourseModeratorAssignment(models.Model):
    """
    Per-course moderator assignment configured by a Program Coordinator (PC).

    Staff create moderation drafts from a course/CDP and submit directly to the assigned moderator.
    """

    course = models.OneToOneField(
        "catalog.Course",
        on_delete=models.CASCADE,
        related_name="exam_moderation_moderator_assignment",
    )
    moderator = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="exam_moderation_course_assignments_as_moderator",
    )
    assigned_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="exam_moderation_course_assignments_made",
    )
    assigned_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["course__code"]

    def __str__(self):
        return f"{self.course.code} -> {self.moderator.username}"


class ExamModerationCLO(models.Model):
    INCLUDED_FOR_CHOICES = [
        ("MID", "MID"),
        ("FINAL", "FINAL"),
        ("MID_AND_FINAL", "MID & FINAL"),
    ]

    request = models.ForeignKey(
        ExamModerationRequest,
        on_delete=models.CASCADE,
        related_name="clos",
    )
    clo_no = models.CharField(max_length=32)
    clo_text = models.TextField()
    contact_hours = models.FloatField()
    included_for = models.CharField(
        max_length=16, choices=INCLUDED_FOR_CHOICES
    )
    sort_order = models.PositiveSmallIntegerField(default=0)

    mid_weightage_exact = models.FloatField(null=True, blank=True)
    mid_marks_exact = models.FloatField(null=True, blank=True)
    mid_marks_display = models.IntegerField(null=True, blank=True)

    final_weightage_exact = models.FloatField(null=True, blank=True)
    final_marks_exact = models.FloatField(null=True, blank=True)
    final_marks_display = models.IntegerField(null=True, blank=True)

    class Meta:
        ordering = ["sort_order", "id"]

    def __str__(self):
        return f"{self.request_id} – CLO {self.clo_no}"


class ExamModerationMappingRow(models.Model):
    QUESTION_TYPE_CHOICES = [
        ("MCQ_TF_MATCHING", "MULTIPLE CHOICE/TRUE OR FALSE/MATCHING"),
        ("SHORT_ANSWER", "SHORT ANSWERS"),
        ("LONG_ANSWER", "LONG ANSWERS"),
    ]
    COGNITIVE_LEVEL_CHOICES = [
        ("REMEMBER", "Remember"),
        ("UNDERSTAND", "Understand"),
        ("APPLY", "Apply"),
        ("ANALYZE", "Analyze"),
        ("EVALUATE", "Evaluate"),
        ("CREATE", "Create"),
    ]

    request = models.ForeignKey(
        ExamModerationRequest,
        on_delete=models.CASCADE,
        related_name="mapping_rows",
    )
    sort_order = models.PositiveSmallIntegerField(default=0)

    question_type = models.CharField(max_length=32, choices=QUESTION_TYPE_CHOICES)
    section_label = models.CharField(max_length=64, blank=True)
    question_no = models.CharField(max_length=32)
    clo_no = models.CharField(max_length=32)
    cognitive_level = models.CharField(max_length=16, choices=COGNITIVE_LEVEL_CHOICES)
    marks = models.DecimalField(max_digits=6, decimal_places=2)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "id"]

    def __str__(self):
        return f"{self.request_id} – {self.question_no} ({self.clo_no})"

class ExamModerationModeratorRemark(models.Model):
    """Persistent record when the moderator returns the request to the lecturer with remarks."""

    exam_moderation_request = models.ForeignKey(
        ExamModerationRequest,
        on_delete=models.CASCADE,
        related_name="moderator_remarks",
    )
    body = models.TextField()
    created_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="exam_moderation_remarks_authored",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"Remark on {self.exam_moderation_request_id} at {self.created_at}"


class SecureExamPaper(models.Model):
    """Encrypted exam paper at rest (EM-SEC-1). Legacy Artifact uploads may still exist."""

    VERSION_EXAM_1 = 1
    VERSION_EXAM_2 = 2
    VERSION_KEY_ANSWERS = 3
    VERSION_CHOICES = [
        (VERSION_EXAM_1, "Exam paper — Version 1"),
        (VERSION_EXAM_2, "Exam paper — Version 2"),
        (VERSION_KEY_ANSWERS, "Key answers / marking scheme"),
    ]

    moderation_request = models.ForeignKey(
        ExamModerationRequest,
        on_delete=models.CASCADE,
        related_name="secure_exam_papers",
    )
    version = models.PositiveSmallIntegerField(choices=VERSION_CHOICES)
    original_filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=120, default="application/pdf")
    encrypted_file = models.FileField(
        max_length=512,
        upload_to="exam_moderation/secure_papers/%Y/%m/",
    )
    file_nonce = models.BinaryField(max_length=12)
    aad_context = models.CharField(max_length=255)
    storage_wrap_nonce = models.BinaryField(max_length=12)
    storage_wrapped_dek = models.BinaryField()
    access_wrap_nonce = models.BinaryField(max_length=12, null=True, blank=True)
    access_wrapped_dek = models.BinaryField(null=True, blank=True)
    uploaded_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="secure_exam_papers_uploaded",
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True)
    superseded_at = models.DateTimeField(null=True, blank=True)
    purged_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When ciphertext was removed after lecturer final export (EM-SEC-4C).",
    )

    class Meta:
        ordering = ["-uploaded_at"]
        indexes = [
            models.Index(
                fields=["moderation_request", "version", "is_active"],
                name="em_sec_paper_req_ver_act",
            ),
        ]

    def __str__(self):
        return f"Secure paper v{self.version} for request {self.moderation_request_id}"


class ExamModerationPackageSecret(models.Model):
    """Shared package access secret (EM-SEC-4B). Plaintext never persisted."""

    ACCESS_SHARED_SECRET = "SHARED_SECRET"
    ACCESS_LEGACY_GRANT = "LEGACY_GRANT"
    ACCESS_MODEL_CHOICES = [
        (ACCESS_SHARED_SECRET, "Shared package secret"),
        (ACCESS_LEGACY_GRANT, "Legacy per-grant keys"),
    ]

    moderation_request = models.OneToOneField(
        ExamModerationRequest,
        on_delete=models.CASCADE,
        related_name="package_secret",
    )
    salt = models.BinaryField(max_length=32)
    key_fingerprint = models.CharField(max_length=64)
    generation = models.PositiveIntegerField(default=1)
    access_model = models.CharField(
        max_length=32,
        choices=ACCESS_MODEL_CHOICES,
        default=ACCESS_SHARED_SECRET,
    )
    server_wrap_seal_nonce = models.BinaryField(
        max_length=12,
        null=True,
        blank=True,
        help_text="Server-sealed copy of shared secret for upload re-wrap only (not plaintext).",
    )
    server_wrap_sealed_secret = models.BinaryField(
        null=True,
        blank=True,
        help_text="Server-sealed copy of shared secret for upload re-wrap only (not plaintext).",
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="exam_moderation_package_secrets_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    rotated_at = models.DateTimeField(null=True, blank=True)
    owner_key_revealed_at = models.DateTimeField(null=True, blank=True)
    owner_key_revealed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_moderation_package_secrets_acknowledged",
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Package secret gen {self.generation} for request {self.moderation_request_id}"


class SecureExamPaperAccessGrant(models.Model):
    """
    Legacy per-file access grant (EM-SEC-1 / EM-SEC-2).

    Retained for historical audit compatibility. New requests use
    ExamModerationPackageSecret (EM-SEC-4B shared package secret).
    """

    ROLE_LECTURER_OWNER = "LECTURER_OWNER"
    ROLE_MODERATOR = "MODERATOR"
    ROLE_PROGRAM_COORDINATOR = "PROGRAM_COORDINATOR"
    ROLE_CHOICES = [
        (ROLE_LECTURER_OWNER, "Lecturer owner"),
        (ROLE_MODERATOR, "Moderator"),
        (ROLE_PROGRAM_COORDINATOR, "Program Coordinator"),
    ]
    STATUS_ACTIVE = "ACTIVE"
    STATUS_REVOKED = "REVOKED"
    STATUS_CHOICES = [
        (STATUS_ACTIVE, "Active"),
        (STATUS_REVOKED, "Revoked"),
    ]

    secure_paper = models.ForeignKey(
        SecureExamPaper,
        on_delete=models.CASCADE,
        related_name="access_grants",
    )
    recipient = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="secure_exam_paper_grants",
    )
    role = models.CharField(max_length=32, choices=ROLE_CHOICES)
    status = models.CharField(
        max_length=16,
        choices=STATUS_CHOICES,
        default=STATUS_ACTIVE,
    )
    key_fingerprint = models.CharField(max_length=64)
    salt = models.BinaryField(max_length=32)
    wrap_nonce = models.BinaryField(max_length=12)
    wrapped_dek = models.BinaryField()
    created_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="secure_exam_paper_grants_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    key_revealed_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="secure_exam_paper_grants_revoked",
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Grant {self.role} on paper {self.secure_paper_id} ({self.status})"


class SecureExamPaperKeyHandoff(models.Model):
    """
    Legacy EM-SEC-2 in-app key handoff model.

    Retained for historical audit compatibility. New requests use
    ExamModerationPackageSecret. In-app pickup was retired in EM-SEC-4D.
    """

    STATUS_PENDING = "PENDING"
    STATUS_PICKED_UP = "PICKED_UP"
    STATUS_EXPIRED = "EXPIRED"
    STATUS_REVOKED = "REVOKED"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending pickup"),
        (STATUS_PICKED_UP, "Picked up"),
        (STATUS_EXPIRED, "Expired"),
        (STATUS_REVOKED, "Revoked"),
    ]

    moderation_request = models.ForeignKey(
        ExamModerationRequest,
        on_delete=models.CASCADE,
        related_name="secure_key_handoffs",
    )
    secure_exam_paper = models.ForeignKey(
        SecureExamPaper,
        on_delete=models.CASCADE,
        related_name="key_handoffs",
    )
    access_grant = models.ForeignKey(
        SecureExamPaperAccessGrant,
        on_delete=models.CASCADE,
        related_name="key_handoffs",
    )
    recipient = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="secure_exam_paper_key_handoffs",
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="secure_exam_paper_key_handoffs_created",
    )
    role = models.CharField(
        max_length=32,
        choices=SecureExamPaperAccessGrant.ROLE_CHOICES,
    )
    status = models.CharField(
        max_length=16,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
    )
    paper_version = models.PositiveSmallIntegerField()
    sealed_nonce = models.BinaryField(max_length=12, null=True, blank=True)
    sealed_key_blob = models.BinaryField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    picked_up_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["moderation_request", "recipient", "status"],
                name="em_handoff_req_rcpt_st",
            ),
            models.Index(
                fields=["secure_exam_paper", "role", "status"],
                name="em_handoff_paper_role_st",
            ),
        ]

    def __str__(self):
        return f"Handoff {self.pk} ({self.role}, {self.status})"


class ExamModerationExamFormsExport(models.Model):
    """ClassAbsentList-driven export pack for approved exam moderation (envelope, attendance, door list)."""

    STATUS_UPLOAD_REQUIRED = "UPLOAD_REQUIRED"
    STATUS_ROSTER_PARSED = "ROSTER_PARSED"
    STATUS_ATTENDANCE_CONFIRMED = "ATTENDANCE_CONFIRMED"
    STATUS_CHOICES = [
        (STATUS_UPLOAD_REQUIRED, "Upload class absent list"),
        (STATUS_ROSTER_PARSED, "Review student attendance"),
        (STATUS_ATTENDANCE_CONFIRMED, "Ready to export"),
    ]

    moderation_request = models.OneToOneField(
        ExamModerationRequest,
        on_delete=models.CASCADE,
        related_name="exam_forms_export",
    )
    status = models.CharField(
        max_length=32,
        choices=STATUS_CHOICES,
        default=STATUS_UPLOAD_REQUIRED,
    )
    classabsentlist_artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_moderation_exam_forms_absentlist",
    )
    parsed_summary_json = models.JSONField(default=dict, blank=True)
    students_json = models.JSONField(default=list, blank=True)
    manual_fields_json = models.JSONField(default=dict, blank=True)
    attendance_confirmed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="exam_moderation_exam_forms_exports_created",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"Exam forms export · {self.moderation_request_id} · {self.status}"

