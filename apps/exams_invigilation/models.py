from __future__ import annotations

import hashlib
from pathlib import Path

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.accounts.utas_branches import UtasBranch


def invigilation_source_pdf_upload_to(instance, filename: str) -> str:
    now = timezone.now()
    safe = Path(str(filename).replace("\\", "/")).name
    return f"exams_invigilation/source_pdfs/{now.year}/{now.month:02d}/{safe}"


class InvigilationCycle(models.Model):
    STATUS_DRAFT = "DRAFT"
    STATUS_UPLOADED = "UPLOADED"
    STATUS_EXTRACTED = "EXTRACTED"
    STATUS_NEEDS_REVIEW = "NEEDS_REVIEW"
    STATUS_PUBLISHED = "PUBLISHED"
    STATUS_LOCKED = "LOCKED"
    STATUS_ARCHIVED = "ARCHIVED"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_UPLOADED, "Uploaded"),
        (STATUS_EXTRACTED, "Extracted"),
        (STATUS_NEEDS_REVIEW, "Needs review"),
        (STATUS_PUBLISHED, "Published"),
        (STATUS_LOCKED, "Locked"),
        (STATUS_ARCHIVED, "Archived"),
    ]

    EXAM_TYPE_MIDTERM = "MIDTERM"
    EXAM_TYPE_FINAL = "FINAL"
    EXAM_TYPE_CHOICES = [
        (EXAM_TYPE_MIDTERM, "Midterm Exams"),
        (EXAM_TYPE_FINAL, "Final Exams"),
    ]

    title = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    exam_type = models.CharField(max_length=16, choices=EXAM_TYPE_CHOICES, default=EXAM_TYPE_FINAL)
    academic_year = models.CharField(max_length=64)
    semester = models.CharField(max_length=64)
    term_code = models.CharField(max_length=32, blank=True)
    unit = models.CharField(max_length=255)
    branch = models.CharField(max_length=32, choices=UtasBranch.choices)
    source_pdf = models.FileField(
        upload_to=invigilation_source_pdf_upload_to,
        max_length=512,
        blank=True,
    )
    source_pdf_original_name = models.CharField(max_length=255, blank=True)
    source_pdf_sha256 = models.CharField(max_length=64, blank=True)
    source_pdf_uploaded_at = models.DateTimeField(null=True, blank=True)
    source_pdf_uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_invigilation_pdfs",
    )
    committee_metadata_json = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_invigilation_cycles",
    )
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="published_invigilation_cycles",
    )
    published_at = models.DateTimeField(null=True, blank=True)
    extraction_confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="confirmed_invigilation_extractions",
    )
    extraction_confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["unit", "branch", "academic_year", "semester", "exam_type"],
                name="uniq_invig_cycle_scope_term_exam_type",
            ),
        ]
        verbose_name = "Invigilation cycle"
        verbose_name_plural = "Invigilation cycles"

    def __str__(self):
        return f"{self.display_title} ({self.get_status_display()})"

    @property
    def display_title(self) -> str:
        if (self.title or "").strip():
            return self.title.strip()
        from apps.exams_invigilation.cycle_display import build_invigilation_cycle_title

        return build_invigilation_cycle_title(
            exam_type=self.exam_type,
            semester=self.semester,
            academic_year=self.academic_year,
        )

    @property
    def exam_type_display(self) -> str:
        return self.get_exam_type_display()

    @property
    def is_published(self) -> bool:
        return self.status in {self.STATUS_PUBLISHED, self.STATUS_LOCKED}

    def compute_pdf_sha256(self) -> str:
        if not self.source_pdf:
            return ""
        self.source_pdf.open("rb")
        try:
            digest = hashlib.sha256(self.source_pdf.read()).hexdigest()
        finally:
            self.source_pdf.close()
        return digest


class PdfExtractionRun(models.Model):
    STATUS_RUNNING = "RUNNING"
    STATUS_COMPLETED = "COMPLETED"
    STATUS_FAILED = "FAILED"
    STATUS_CHOICES = [
        (STATUS_RUNNING, "Running"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_FAILED, "Failed"),
    ]

    cycle = models.ForeignKey(
        InvigilationCycle,
        on_delete=models.CASCADE,
        related_name="extraction_runs",
    )
    run_number = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_RUNNING)
    parser_version = models.CharField(max_length=32, default="1.0.0")
    row_count = models.PositiveIntegerField(default=0)
    issue_count = models.PositiveIntegerField(default=0)
    blocking_issue_count = models.PositiveIntegerField(default=0)
    preview_json = models.JSONField(default=list, blank=True)
    chart_summary_json = models.JSONField(default=dict, blank=True)
    reconciliation_summary_json = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    started_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="started_invigilation_extractions",
    )

    class Meta:
        ordering = ["-run_number", "-id"]
        unique_together = ("cycle", "run_number")

    def __str__(self):
        return f"Extraction run {self.run_number} for cycle {self.cycle_id}"


class PdfExtractionIssue(models.Model):
    SEVERITY_BLOCKING = "BLOCKING"
    SEVERITY_WARNING = "WARNING"
    SEVERITY_INFO = "INFO"
    SEVERITY_CHOICES = [
        (SEVERITY_BLOCKING, "Blocking"),
        (SEVERITY_WARNING, "Warning"),
        (SEVERITY_INFO, "Info"),
    ]

    extraction_run = models.ForeignKey(
        PdfExtractionRun,
        on_delete=models.CASCADE,
        related_name="issues",
    )
    severity = models.CharField(max_length=16, choices=SEVERITY_CHOICES)
    issue_code = models.CharField(max_length=64)
    message = models.TextField()
    row_index = models.IntegerField(null=True, blank=True)
    field_name = models.CharField(max_length=64, blank=True)
    raw_value = models.TextField(blank=True)
    resolved = models.BooleanField(default=False)

    class Meta:
        ordering = ["severity", "row_index", "id"]


class ExamSession(models.Model):
    """Date and time session within an invigilation cycle."""

    cycle = models.ForeignKey(
        InvigilationCycle,
        on_delete=models.CASCADE,
        related_name="exam_sessions",
    )
    exam_day = models.CharField(max_length=32, blank=True)
    exam_date = models.DateField(null=True, blank=True)
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    sort_key = models.CharField(max_length=64, blank=True, db_index=True)

    class Meta:
        ordering = ["sort_key", "exam_date", "start_time", "id"]
        indexes = [
            models.Index(fields=["cycle", "sort_key"]),
        ]

    def __str__(self):
        return f"{self.exam_date} {self.start_time}"


class ExamDuty(models.Model):
    """One exam row from the official schedule."""

    cycle = models.ForeignKey(
        InvigilationCycle,
        on_delete=models.CASCADE,
        related_name="exam_duties",
    )
    session = models.ForeignKey(
        ExamSession,
        on_delete=models.CASCADE,
        related_name="duties",
    )
    course_code = models.CharField(max_length=32, blank=True)
    course_title = models.CharField(max_length=512, blank=True)
    section = models.CharField(max_length=32, blank=True)
    student_count = models.PositiveIntegerField(null=True, blank=True)
    teacher_name_raw = models.CharField(max_length=255, blank=True)
    teacher_profile = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invigilation_teacher_duties",
    )
    room_number = models.CharField(max_length=64, blank=True)
    exam_index = models.CharField(max_length=32, blank=True)
    source_row_index = models.PositiveIntegerField(default=0)
    raw_row_json = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["session__sort_key", "source_row_index", "id"]
        verbose_name_plural = "Exam duties"


class StaffDutyChartRow(models.Model):
    """One staff row from the consolidated duty chart (pages 32–33)."""

    extraction_run = models.ForeignKey(
        PdfExtractionRun,
        on_delete=models.CASCADE,
        related_name="chart_rows",
    )
    serial_number = models.CharField(max_length=16)
    staff_name_raw = models.CharField(max_length=255)
    mobile_number = models.CharField(max_length=32, blank=True)
    remarks = models.CharField(max_length=255, blank=True)
    duty_count = models.PositiveIntegerField(null=True, blank=True)
    staff_profile = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invigilation_chart_rows",
    )
    match_status = models.CharField(max_length=16, blank=True)
    source_page = models.PositiveIntegerField(default=0)
    raw_row_json = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["serial_number", "id"]


class StaffDutyChartCell(models.Model):
    """One duty-code cell from the consolidated staff-duty chart."""

    chart_row = models.ForeignKey(
        StaffDutyChartRow,
        on_delete=models.CASCADE,
        related_name="cells",
    )
    column_index = models.PositiveIntegerField(default=0)
    date_label = models.CharField(max_length=64, blank=True)
    session_label = models.CharField(max_length=64, blank=True)
    duty_code_raw = models.CharField(max_length=64, blank=True)
    duty_code_normalized = models.CharField(max_length=64, blank=True)
    code_classification = models.CharField(max_length=32, blank=True)
    linked_exam_duty = models.ForeignKey(
        "ExamDuty",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="chart_cells",
    )

    class Meta:
        ordering = ["chart_row__serial_number", "column_index", "id"]


class InvigilationDutyLedgerEntry(models.Model):
    """Global per-staff duty ledger for a cycle extraction (schedule, standby, SRD, chart)."""

    DUTY_TYPE_REGULAR = "REGULAR"
    DUTY_TYPE_STANDBY = "STANDBY"
    DUTY_TYPE_SRD = "SRD"
    DUTY_TYPE_SPECIAL = "SPECIAL"
    DUTY_TYPE_ADMIN = "ADMIN"
    DUTY_TYPE_CHART_ONLY = "CHART_ONLY"
    DUTY_TYPE_CHOICES = [
        (DUTY_TYPE_REGULAR, "Regular schedule"),
        (DUTY_TYPE_STANDBY, "Standby"),
        (DUTY_TYPE_SRD, "Supporting requirements"),
        (DUTY_TYPE_SPECIAL, "Special"),
        (DUTY_TYPE_ADMIN, "Admin"),
        (DUTY_TYPE_CHART_ONLY, "Chart only"),
    ]

    SOURCE_MCE = "MCE"
    SOURCE_EECE = "EECE"
    SOURCE_CAE = "CAE"
    SOURCE_STANDBY = "STANDBY"
    SOURCE_SRD = "SRD"
    SOURCE_SUPPORTING_REQUIREMENTS = "SUPPORTING_REQUIREMENTS"
    SOURCE_CHART = "CHART"
    SOURCE_SPECIAL = "SPECIAL"
    SOURCE_SECTION_CHOICES = [
        (SOURCE_MCE, "MCE"),
        (SOURCE_EECE, "EECE"),
        (SOURCE_CAE, "CAE"),
        (SOURCE_STANDBY, "Standby schedule"),
        (SOURCE_SRD, "SRD"),
        (SOURCE_SUPPORTING_REQUIREMENTS, "Supporting requirements"),
        (SOURCE_CHART, "Consolidated chart"),
        (SOURCE_SPECIAL, "Special"),
    ]

    cycle = models.ForeignKey(
        InvigilationCycle,
        on_delete=models.CASCADE,
        related_name="duty_ledger_entries",
    )
    extraction_run = models.ForeignKey(
        PdfExtractionRun,
        on_delete=models.CASCADE,
        related_name="duty_ledger_entries",
    )
    raw_staff_name = models.CharField(max_length=255)
    normalized_identity_key = models.CharField(max_length=255, db_index=True)
    duty_code = models.CharField(max_length=64)
    duty_type = models.CharField(max_length=16, choices=DUTY_TYPE_CHOICES)
    source_section = models.CharField(max_length=32, choices=SOURCE_SECTION_CHOICES)
    source_page = models.PositiveIntegerField(default=0)
    linked_exam_duty = models.ForeignKey(
        ExamDuty,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="duty_ledger_entries",
    )
    staff_profile = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invigilation_duty_ledger_entries",
    )
    date_label = models.CharField(max_length=64, blank=True)
    session_label = models.CharField(max_length=64, blank=True)
    room_number = models.CharField(max_length=64, blank=True)
    course_code = models.CharField(max_length=64, blank=True)
    course_title = models.CharField(max_length=255, blank=True)
    counts_toward_official_total = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["normalized_identity_key", "duty_code", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "extraction_run",
                    "normalized_identity_key",
                    "duty_code",
                    "source_section",
                ],
                name="uniq_invig_ledger_run_identity_code_section",
            ),
        ]
        verbose_name = "Invigilation duty ledger entry"
        verbose_name_plural = "Invigilation duty ledger entries"

    def __str__(self):
        return f"{self.duty_code} ({self.duty_type}) — {self.raw_staff_name}"


class InvigilationAssignment(models.Model):
    ROLE_INVIGILATOR_1 = "INVIGILATOR_1"
    ROLE_INVIGILATOR_2 = "INVIGILATOR_2"
    ROLE_CHOICES = [
        (ROLE_INVIGILATOR_1, "Invigilator 1"),
        (ROLE_INVIGILATOR_2, "Invigilator 2"),
    ]

    STATUS_DRAFT = "DRAFT"
    STATUS_ACTIVE = "ACTIVE"
    STATUS_SUPERSEDED = "SUPERSEDED"
    STATUS_CANCELLED = "CANCELLED"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_ACTIVE, "Active"),
        (STATUS_SUPERSEDED, "Superseded"),
        (STATUS_CANCELLED, "Cancelled"),
    ]

    MATCH_MATCHED = "MATCHED"
    MATCH_UNMATCHED = "UNMATCHED"
    MATCH_AMBIGUOUS = "AMBIGUOUS"
    MATCH_CONFIRMED = "CONFIRMED"
    MATCH_ALIAS_MATCHED = "ALIAS_MATCHED"
    MATCH_CHOICES = [
        (MATCH_MATCHED, "Matched"),
        (MATCH_UNMATCHED, "Unmatched"),
        (MATCH_AMBIGUOUS, "Ambiguous"),
        (MATCH_CONFIRMED, "Confirmed manually"),
        (MATCH_ALIAS_MATCHED, "Alias matched"),
    ]

    cycle = models.ForeignKey(
        InvigilationCycle,
        on_delete=models.CASCADE,
        related_name="assignments",
    )
    exam_duty = models.ForeignKey(
        ExamDuty,
        on_delete=models.CASCADE,
        related_name="assignments",
    )
    role = models.CharField(max_length=16, choices=ROLE_CHOICES)
    staff_name_raw = models.CharField(max_length=255, blank=True)
    staff_profile = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invigilation_assignments",
    )
    match_status = models.CharField(max_length=16, choices=MATCH_CHOICES, default=MATCH_UNMATCHED)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_DRAFT)

    class Meta:
        ordering = ["exam_duty__session__sort_key", "exam_duty__source_row_index", "role", "id"]
        indexes = [
            models.Index(fields=["cycle", "status"]),
            models.Index(fields=["staff_profile", "status"]),
        ]


class InvigilationStaffNameMatch(models.Model):
    """Cycle-scoped manual staff name resolution for schedule/chart invigilator names."""

    SOURCE_SCHEDULE = "SCHEDULE"
    SOURCE_CHART = "CHART"
    SOURCE_BOTH = "BOTH"
    SOURCE_CHOICES = [
        (SOURCE_SCHEDULE, "Schedule"),
        (SOURCE_CHART, "Chart"),
        (SOURCE_BOTH, "Schedule and chart"),
    ]

    STATUS_PENDING = "PENDING"
    STATUS_CONFIRMED = "CONFIRMED"
    STATUS_LEFT_UNRESOLVED = "LEFT_UNRESOLVED"
    STATUS_AMBIGUOUS = "AMBIGUOUS"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending review"),
        (STATUS_CONFIRMED, "Confirmed"),
        (STATUS_LEFT_UNRESOLVED, "Left unresolved"),
        (STATUS_AMBIGUOUS, "Ambiguous"),
    ]

    cycle = models.ForeignKey(
        InvigilationCycle,
        on_delete=models.CASCADE,
        related_name="staff_name_matches",
    )
    raw_name = models.CharField(max_length=255)
    normalized_name = models.CharField(max_length=255, db_index=True)
    staff_profile = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invigilation_name_matches",
    )
    mobile_number = models.CharField(max_length=32, blank=True)
    source = models.CharField(max_length=16, choices=SOURCE_CHOICES, default=SOURCE_SCHEDULE)
    auto_match_status = models.CharField(max_length=16, blank=True)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_PENDING)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="confirmed_invigilation_staff_matches",
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["raw_name", "id"]
        unique_together = ("cycle", "normalized_name")
        verbose_name = "Invigilation staff name match"
        verbose_name_plural = "Invigilation staff name matches"


class InvigilationStaffNameAlias(models.Model):
    """Reusable raw-name → StaffProfile mapping across invigilation cycles."""

    SOURCE_MANUAL_CONFIRMATION = "MANUAL_CONFIRMATION"
    SOURCE_BULK_CONFIRMATION = "BULK_CONFIRMATION"
    SOURCE_IMPORTED = "IMPORTED"
    SOURCE_SYSTEM_SUGGESTED = "SYSTEM_SUGGESTED"
    SOURCE_CHOICES = [
        (SOURCE_MANUAL_CONFIRMATION, "Manual confirmation"),
        (SOURCE_BULK_CONFIRMATION, "Bulk confirmation"),
        (SOURCE_IMPORTED, "Imported"),
        (SOURCE_SYSTEM_SUGGESTED, "System suggested"),
    ]

    STATUS_ACTIVE = "ACTIVE"
    STATUS_DISABLED = "DISABLED"
    STATUS_CONFLICTED = "CONFLICTED"
    STATUS_CHOICES = [
        (STATUS_ACTIVE, "Active"),
        (STATUS_DISABLED, "Disabled"),
        (STATUS_CONFLICTED, "Conflicted"),
    ]

    raw_name = models.CharField(max_length=255)
    normalized_name = models.CharField(max_length=255, db_index=True)
    staff_profile = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.PROTECT,
        related_name="invigilation_staff_aliases",
    )
    unit = models.CharField(max_length=255, blank=True)
    department = models.CharField(max_length=255, blank=True)
    branch = models.CharField(max_length=32, blank=True)
    mobile_number = models.CharField(max_length=32, blank=True)
    source = models.CharField(max_length=24, choices=SOURCE_CHOICES, default=SOURCE_MANUAL_CONFIRMATION)
    confidence = models.DecimalField(max_digits=4, decimal_places=3, null=True, blank=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_ACTIVE)
    source_cycle = models.ForeignKey(
        InvigilationCycle,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_staff_aliases",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_invigilation_staff_aliases",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["normalized_name", "id"]
        indexes = [
            models.Index(fields=["normalized_name", "unit", "branch", "status"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["normalized_name", "unit", "branch"],
                condition=models.Q(status="ACTIVE"),
                name="uniq_active_invig_alias_scope",
            ),
        ]
        verbose_name = "Invigilation staff name alias"
        verbose_name_plural = "Invigilation staff name aliases"


class ExamInvigilationContactSetting(models.Model):
    """Branch/unit-scoped exam contact numbers managed by Assessment Committee Head (INV-R2A)."""

    CONTACT_TYPE_CLINIC = "CLINIC"
    CONTACT_TYPE_EMERGENCY = "EMERGENCY"
    CONTACT_TYPE_EXAM_OFFICE = "EXAM_OFFICE"
    CONTACT_TYPE_OTHER = "OTHER"
    CONTACT_TYPE_CHOICES = [
        (CONTACT_TYPE_CLINIC, "Clinic"),
        (CONTACT_TYPE_EMERGENCY, "Emergency"),
        (CONTACT_TYPE_EXAM_OFFICE, "Exam office"),
        (CONTACT_TYPE_OTHER, "Other"),
    ]

    branch = models.CharField(max_length=32, choices=UtasBranch.choices)
    unit = models.CharField(max_length=255)
    department = models.CharField(max_length=255, blank=True)
    contact_type = models.CharField(max_length=16, choices=CONTACT_TYPE_CHOICES)
    display_label = models.CharField(max_length=128)
    phone_number = models.CharField(max_length=64)
    alternate_phone_number = models.CharField(max_length=64, blank=True)
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_exam_invigilation_contact_settings",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_exam_invigilation_contact_settings",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["branch", "unit", "department", "contact_type", "display_label"]
        constraints = [
            models.UniqueConstraint(
                fields=["branch", "unit", "department", "contact_type"],
                condition=models.Q(is_active=True),
                name="uniq_active_exam_invig_contact_scope_type",
            ),
        ]
        verbose_name = "Exam invigilation contact setting"
        verbose_name_plural = "Exam invigilation contact settings"

    def __str__(self):
        return f"{self.get_contact_type_display()} · {self.unit} · {self.branch}"
