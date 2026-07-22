from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.accounts.utas_branches import UtasBranch


class CourseOffering(models.Model):
    """One delivered course instance for a term, branch, and org scope."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        ARCHIVED = "ARCHIVED", "Archived"

    course = models.ForeignKey(
        "catalog.Course",
        on_delete=models.PROTECT,
        related_name="workspace_offerings",
    )
    term = models.ForeignKey(
        "catalog.AcademicTermSequence",
        on_delete=models.PROTECT,
        related_name="workspace_offerings",
    )
    branch = models.CharField(max_length=32, choices=UtasBranch.choices)
    unit = models.CharField(max_length=255, blank=True)
    department = models.CharField(max_length=255, blank=True)
    specialization = models.CharField(max_length=128, blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="course_offerings_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="course_offerings_archived",
    )
    archived_at = models.DateTimeField(null=True, blank=True)
    archive_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-term__semester_number", "course__code", "branch"]
        constraints = [
            models.UniqueConstraint(
                fields=["course", "term", "branch", "unit", "specialization"],
                name="course_workspace_offering_unique_scope",
            ),
        ]
        indexes = [
            models.Index(fields=["branch", "status"]),
            models.Index(fields=["term", "status"]),
        ]

    def __str__(self):
        return (
            f"{self.course.code} · {self.term.term_label} · {self.branch}"
            f" · {self.specialization or self.unit or '—'}"
        )


class CourseStaffAssignment(models.Model):
    """Staff role on a course offering (coordinator / lecturer / instructor)."""

    class Role(models.TextChoices):
        COORDINATOR = "COORDINATOR", "Coordinator"
        LECTURER = "LECTURER", "Lecturer"
        INSTRUCTOR = "INSTRUCTOR", "Instructor"

    offering = models.ForeignKey(
        CourseOffering,
        on_delete=models.CASCADE,
        related_name="staff_assignments",
    )
    staff_profile = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.CASCADE,
        related_name="course_staff_assignments",
    )
    role = models.CharField(max_length=16, choices=Role.choices)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="course_staff_assignments_made",
    )
    assigned_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True, db_index=True)
    note = models.TextField(blank=True)

    class Meta:
        ordering = ["role", "staff_profile__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["offering", "staff_profile", "role"],
                condition=models.Q(is_active=True),
                name="course_workspace_active_assignment_unique",
            ),
            models.UniqueConstraint(
                fields=["offering"],
                condition=models.Q(role="COORDINATOR", is_active=True),
                name="course_workspace_one_active_coordinator",
            ),
        ]
        indexes = [
            models.Index(fields=["offering", "role", "is_active"]),
            models.Index(fields=["staff_profile", "is_active"]),
        ]

    def __str__(self):
        return (
            f"{self.get_role_display()} · {self.staff_profile.name}"
            f" · {self.offering.course.code}"
        )


class CourseTermArchiveRequest(models.Model):
    """
    HoU-approved request to archive all CourseOfferings for one branch + unit + term.

    Scope matches H1D PC manage scope (not specialization-only).
    """

    class Status(models.TextChoices):
        REQUESTED = "REQUESTED", "Requested"
        RETURNED = "RETURNED", "Returned"
        APPROVED = "APPROVED", "Approved"
        CANCELLED = "CANCELLED", "Cancelled"

    term = models.ForeignKey(
        "catalog.AcademicTermSequence",
        on_delete=models.PROTECT,
        related_name="course_term_archive_requests",
    )
    branch = models.CharField(max_length=32, choices=UtasBranch.choices)
    unit = models.CharField(max_length=255)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="course_term_archive_requests_made",
    )
    requested_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.REQUESTED,
        db_index=True,
    )
    request_note = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="course_term_archive_requests_reviewed",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-requested_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["term", "branch", "unit"],
                condition=models.Q(status="REQUESTED"),
                name="cw_one_pending_archive_request_per_scope",
            ),
        ]
        indexes = [
            models.Index(fields=["branch", "unit", "status"]),
            models.Index(fields=["term", "status"]),
        ]

    def __str__(self):
        return (
            f"Archive {self.term.term_label} · {self.branch} · {self.unit}"
            f" · {self.get_status_display()}"
        )


class StaffSemesterTimetable(models.Model):
    """One staff timetable for a staff member in a branch and term (H2B-B)."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        REVISION_DRAFT = "REVISION_DRAFT", "Draft revision"
        SUBMITTED = "SUBMITTED", "Submitted"
        RETURNED = "RETURNED", "Returned"
        APPROVED = "APPROVED", "Approved"
        ARCHIVED = "ARCHIVED", "Archived"

    staff_profile = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.CASCADE,
        related_name="staff_semester_timetables",
    )
    term = models.ForeignKey(
        "catalog.AcademicTermSequence",
        on_delete=models.PROTECT,
        related_name="staff_semester_timetables",
    )
    branch = models.CharField(max_length=32, choices=UtasBranch.choices)
    unit = models.CharField(max_length=255, blank=True)
    specialization = models.CharField(max_length=128, blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    project_hours = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    committee_hours = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    sunday_time_in_out = models.CharField(max_length=64, blank=True)
    monday_time_in_out = models.CharField(max_length=64, blank=True)
    tuesday_time_in_out = models.CharField(max_length=64, blank=True)
    wednesday_time_in_out = models.CharField(max_length=64, blank=True)
    thursday_time_in_out = models.CharField(max_length=64, blank=True)
    submitted_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_timetables_submitted_to",
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_timetables_reviewed",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_remarks = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="staff_timetables_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    archive_note = models.TextField(blank=True)
    generated_docx = models.FileField(
        upload_to="course_workspace_timetables/%Y/%m/",
        max_length=512,
        blank=True,
        null=True,
        help_text="Official Staff Timetable DOCX generated from the approved template.",
    )
    generated_at = models.DateTimeField(null=True, blank=True)
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_timetables_docx_generated",
    )
    generated_docx_version = models.CharField(
        max_length=50,
        blank=True,
        default="",
        help_text="DOCX generator version stamp used to detect stale official files.",
    )
    staff_signature = models.ImageField(
        upload_to="course_workspace_signatures/staff_timetables/%Y/%m/",
        max_length=512,
        blank=True,
        null=True,
        help_text="Staff signature captured at timetable submit (H2B-H).",
    )
    staff_signed_at = models.DateTimeField(null=True, blank=True)
    staff_signature_uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_timetables_staff_signed",
    )
    pc_signature = models.ImageField(
        upload_to="course_workspace_signatures/staff_timetables/%Y/%m/",
        max_length=512,
        blank=True,
        null=True,
        help_text="Program Coordinator / reviewer signature at approval (H2B-H).",
    )
    pc_signed_at = models.DateTimeField(null=True, blank=True)
    pc_signature_uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_timetables_pc_signed",
    )

    class Meta:
        ordering = ["-term__semester_number", "staff_profile__name", "branch"]
        constraints = [
            models.UniqueConstraint(
                fields=["staff_profile", "term", "branch"],
                condition=~models.Q(status="ARCHIVED"),
                name="cw_one_active_staff_timetable_per_term_branch",
            ),
        ]
        indexes = [
            models.Index(fields=["branch", "unit", "status"]),
            models.Index(fields=["term", "status"]),
            models.Index(fields=["staff_profile", "status"]),
        ]

    def __str__(self):
        return (
            f"{self.staff_profile.name} · {self.term.term_label} · {self.branch}"
            f" · {self.get_status_display()}"
        )


class StaffTimetableCourseLine(models.Model):
    """Dynamic course workload row for one assigned course offering."""

    timetable = models.ForeignKey(
        StaffSemesterTimetable,
        on_delete=models.CASCADE,
        related_name="course_lines",
    )
    course_offering = models.ForeignKey(
        CourseOffering,
        on_delete=models.PROTECT,
        related_name="staff_timetable_course_lines",
    )
    sections_raw = models.CharField(max_length=255)
    sections_normalized = models.JSONField(default=list)
    catalog_contact_hours = models.DecimalField(max_digits=6, decimal_places=2)
    course_hours = models.DecimalField(max_digits=6, decimal_places=2)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["timetable", "course_offering"],
                name="cw_staff_timetable_one_line_per_offering",
            ),
        ]

    def __str__(self):
        code = self.course_offering.course.code if self.course_offering_id else "?"
        return f"{code} · sections {self.sections_raw}"


class StaffTimetableGridBlock(models.Model):
    """Weekly grid placement: course-section or custom activity (H2B-D / H2B-D-B)."""

    class Day(models.TextChoices):
        SUN = "SUN", "Sunday"
        MON = "MON", "Monday"
        TUE = "TUE", "Tuesday"
        WED = "WED", "Wednesday"
        THU = "THU", "Thursday"

    class BlockType(models.TextChoices):
        COURSE_SECTION = "COURSE_SECTION", "Course section"
        CUSTOM = "CUSTOM", "Custom activity"

    timetable = models.ForeignKey(
        StaffSemesterTimetable,
        on_delete=models.CASCADE,
        related_name="grid_blocks",
    )
    block_type = models.CharField(
        max_length=16,
        choices=BlockType.choices,
        default=BlockType.COURSE_SECTION,
        db_index=True,
    )
    course_line = models.ForeignKey(
        StaffTimetableCourseLine,
        on_delete=models.CASCADE,
        related_name="grid_blocks",
        null=True,
        blank=True,
    )
    day = models.CharField(max_length=3, choices=Day.choices)
    start_minutes = models.PositiveIntegerField()
    end_minutes = models.PositiveIntegerField()
    section_number = models.PositiveIntegerField(null=True, blank=True)
    custom_label = models.CharField(max_length=48, blank=True)
    location = models.CharField(
        max_length=100,
        blank=True,
        help_text="Room/location for the block (required for course sections).",
    )
    label = models.CharField(max_length=160)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["day", "start_minutes", "pk"]
        indexes = [
            models.Index(fields=["timetable", "day", "start_minutes"]),
        ]

    def __str__(self):
        return f"{self.label} · {self.day} · {self.start_minutes}-{self.end_minutes}"


class CourseFileAudit(models.Model):
    """Official QA Course File Audit for one CourseOffering (H2C-A)."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        IN_REVIEW = "IN_REVIEW", "In review"
        RETURNED = "RETURNED", "Returned"
        COMPLETED = "COMPLETED", "Completed"
        ACKNOWLEDGED = "ACKNOWLEDGED", "Acknowledged"
        ARCHIVED = "ARCHIVED", "Archived"

    course_offering = models.ForeignKey(
        CourseOffering,
        on_delete=models.PROTECT,
        related_name="course_file_audits",
    )
    term = models.ForeignKey(
        "catalog.AcademicTermSequence",
        on_delete=models.PROTECT,
        related_name="course_file_audits",
    )
    course = models.ForeignKey(
        "catalog.Course",
        on_delete=models.PROTECT,
        related_name="course_file_audits",
    )
    branch = models.CharField(max_length=32, choices=UtasBranch.choices)
    unit = models.CharField(max_length=255, blank=True)
    specialization = models.CharField(max_length=128, blank=True)
    audited_staff_profile = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="course_file_audits_as_audited",
    )
    qa_auditor = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="course_file_audits_as_auditor",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    audit_date = models.DateField(null=True, blank=True)
    auditor_comments = models.TextField(blank=True)
    staff_acknowledged_by = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="course_file_audits_acknowledged",
    )
    staff_acknowledged_at = models.DateTimeField(null=True, blank=True)
    staff_signature_date = models.DateField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="course_file_audits_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    archive_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["course_offering"],
                condition=~models.Q(status="ARCHIVED"),
                name="cw_one_active_course_file_audit_per_offering",
            ),
        ]
        indexes = [
            models.Index(fields=["branch", "unit", "status"]),
            models.Index(fields=["term", "status"]),
            models.Index(fields=["course_offering", "status"]),
        ]

    def __str__(self):
        code = self.course.code if self.course_id else "?"
        return f"Course File Audit · {code} · {self.get_status_display()}"


class CourseFileAuditItem(models.Model):
    """Fixed checklist row (cf01–cf16) for one CourseFileAudit."""

    class SystemStatus(models.TextChoices):
        PENDING = "PENDING", "Pending"
        AVAILABLE = "AVAILABLE", "Available"
        NOT_OK = "NOT_OK", "Not OK"
        COMING_NEXT = "COMING_NEXT", "Coming next"
        NOT_APPLICABLE = "NOT_APPLICABLE", "Not applicable"

    class ReviewerResult(models.TextChoices):
        BLANK = "BLANK", "Blank"
        CHECKED = "CHECKED", "Checked"
        NOT_OK = "NOT_OK", "Not OK"
        NA = "NA", "N/A"

    audit = models.ForeignKey(
        CourseFileAudit,
        on_delete=models.CASCADE,
        related_name="items",
    )
    item_key = models.CharField(max_length=8)
    official_number = models.CharField(max_length=8)
    label = models.CharField(max_length=255)
    evidence_source = models.TextField(blank=True)
    system_status = models.CharField(
        max_length=16,
        choices=SystemStatus.choices,
        default=SystemStatus.PENDING,
    )
    reviewer_result = models.CharField(
        max_length=16,
        choices=ReviewerResult.choices,
        default=ReviewerResult.BLANK,
    )
    remarks = models.TextField(blank=True)
    source_module = models.CharField(max_length=64, blank=True)
    source_object_label = models.CharField(max_length=255, blank=True)
    source_object_id = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["item_key"]
        constraints = [
            models.UniqueConstraint(
                fields=["audit", "item_key"],
                name="cw_course_file_audit_item_unique_key",
            ),
        ]
        indexes = [
            models.Index(fields=["audit", "item_key"]),
        ]

    def __str__(self):
        return f"{self.item_key} · {self.label}"


class CourseDeliveryFollowupSchedule(models.Model):
    """PC-set Week 1 start date for a course offering (drives bi-weekly due dates)."""

    course_offering = models.OneToOneField(
        CourseOffering,
        on_delete=models.CASCADE,
        related_name="delivery_followup_schedule",
    )
    week1_start_date = models.DateField()
    set_by = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="delivery_followup_schedules_set",
    )
    set_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]

    def __str__(self):
        code = self.course_offering.course.code if self.course_offering_id else "?"
        return f"Follow-up schedule · {code} · week 1 {self.week1_start_date}"


class CourseDeliveryFollowup(models.Model):
    """Course Delivery Follow-up record for one course offering + staff member (cf03)."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        SUBMITTED = "SUBMITTED", "Submitted"
        RETURNED = "RETURNED", "Returned"
        COMPLETED = "COMPLETED", "Completed"

    course_offering = models.ForeignKey(
        CourseOffering,
        on_delete=models.CASCADE,
        related_name="delivery_followups",
    )
    staff_profile = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.CASCADE,
        related_name="delivery_followups",
    )
    term = models.ForeignKey(
        "catalog.AcademicTermSequence",
        on_delete=models.PROTECT,
        related_name="delivery_followups",
    )
    course = models.ForeignKey(
        "catalog.Course",
        on_delete=models.PROTECT,
        related_name="delivery_followups",
    )
    branch = models.CharField(max_length=32, choices=UtasBranch.choices)
    unit = models.CharField(max_length=255, blank=True)
    specialization = models.CharField(max_length=128, blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="delivery_followups_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["course_offering", "staff_profile"],
                name="cw_one_followup_per_offering_staff",
            ),
        ]
        indexes = [
            models.Index(fields=["branch", "unit", "status"]),
            models.Index(fields=["course_offering", "status"]),
            models.Index(fields=["staff_profile", "status"]),
        ]

    def __str__(self):
        code = self.course.code if self.course_id else "?"
        return f"Course Delivery Follow-up · {code} · {self.get_status_display()}"


class CourseDeliveryFollowupSection(models.Model):
    """A section handled by the staff member for this follow-up record."""

    followup = models.ForeignKey(
        CourseDeliveryFollowup,
        on_delete=models.CASCADE,
        related_name="sections",
    )
    section_number = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["section_number", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["followup", "section_number"],
                name="cw_followup_section_unique",
            ),
        ]

    def __str__(self):
        return f"Section {self.section_number}"


class CourseDeliveryFollowupEntry(models.Model):
    """One bi-weekly follow-up row for a section (8 periods, weeks 2–16)."""

    class Status(models.TextChoices):
        NOT_STARTED = "NOT_STARTED", "Not started"
        SAVED = "SAVED", "Saved"
        SUBMITTED = "SUBMITTED", "Submitted"

    followup = models.ForeignKey(
        CourseDeliveryFollowup,
        on_delete=models.CASCADE,
        related_name="entries",
    )
    section = models.ForeignKey(
        CourseDeliveryFollowupSection,
        on_delete=models.CASCADE,
        related_name="entries",
    )
    section_number = models.PositiveIntegerField()
    period_no = models.PositiveSmallIntegerField()
    week_no = models.PositiveSmallIntegerField()
    cdp_week_start = models.PositiveSmallIntegerField()
    cdp_week_end = models.PositiveSmallIntegerField()
    planned_topics = models.TextField(blank=True)
    actual_topics_delivered = models.TextField(blank=True)
    actual_topic_keys = models.JSONField(default=list, blank=True)
    delay_reason = models.TextField(blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.NOT_STARTED,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["section_number", "period_no", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["followup", "section_number", "period_no"],
                name="cw_followup_entry_unique",
            ),
        ]
        indexes = [
            models.Index(fields=["followup", "status"]),
        ]

    def __str__(self):
        return f"Sec {self.section_number} · Week {self.week_no}"


class CourseElearningVerification(models.Model):
    """Student e-learning verification record for one offering + staff (cf13/14/15)."""

    class Status(models.TextChoices):
        NOT_OPEN = "NOT_OPEN", "Not open"
        OPEN = "OPEN", "Open"
        CLOSED = "CLOSED", "Closed"

    course_offering = models.ForeignKey(
        CourseOffering,
        on_delete=models.CASCADE,
        related_name="elearning_verifications",
    )
    staff_profile = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.CASCADE,
        related_name="elearning_verifications",
    )
    term = models.ForeignKey(
        "catalog.AcademicTermSequence",
        on_delete=models.PROTECT,
        related_name="elearning_verifications",
    )
    course = models.ForeignKey(
        "catalog.Course",
        on_delete=models.PROTECT,
        related_name="elearning_verifications",
    )
    branch = models.CharField(max_length=32, choices=UtasBranch.choices)
    unit = models.CharField(max_length=255, blank=True)
    specialization = models.CharField(max_length=128, blank=True)
    token = models.CharField(max_length=64, unique=True, db_index=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.NOT_OPEN,
        db_index=True,
    )
    opened_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="elearning_verifications_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["course_offering", "staff_profile"],
                name="cw_one_elearning_verification_per_offering_staff",
            ),
        ]
        indexes = [
            models.Index(fields=["branch", "unit", "status"]),
            models.Index(fields=["course_offering", "status"]),
        ]

    def __str__(self):
        code = self.course.code if self.course_id else "?"
        return f"E-learning Verification · {code} · {self.get_status_display()}"


class CourseElearningVerificationResponse(models.Model):
    """One student's Yes/No response to the three verification questions."""

    verification = models.ForeignKey(
        CourseElearningVerification,
        on_delete=models.CASCADE,
        related_name="responses",
    )
    student_id = models.CharField(max_length=32)
    section_number = models.PositiveIntegerField()
    q1_uses_platform = models.BooleanField()
    q2_materials_available = models.BooleanField()
    q3_marks_shared = models.BooleanField()
    comment = models.TextField(blank=True)
    submitted_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["student_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["verification", "student_id"],
                name="cw_elearning_response_unique_student",
            ),
        ]
        indexes = [
            models.Index(fields=["verification", "section_number"]),
        ]

    def __str__(self):
        return f"Response · {self.student_id}"


class CourseAttendanceSelfAssessment(models.Model):
    """Staff self-assessment for attendance checklist rows cf04–cf08 (H2C-A-D).

    This is a staff self-declaration, not a QA-verified result. Final verification
    happens later in the Course File Audit QA Review UI.
    """

    class Answer(models.TextChoices):
        BLANK = "BLANK", "—"
        YES = "YES", "Yes"
        NO = "NO", "No"

    class AnswerNA(models.TextChoices):
        BLANK = "BLANK", "—"
        YES = "YES", "Yes"
        NO = "NO", "No"
        NA = "NA", "N/A"

    course_offering = models.ForeignKey(
        CourseOffering,
        on_delete=models.CASCADE,
        related_name="attendance_self_assessments",
    )
    staff_profile = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.CASCADE,
        related_name="attendance_self_assessments",
    )
    term = models.ForeignKey(
        "catalog.AcademicTermSequence",
        on_delete=models.PROTECT,
        related_name="attendance_self_assessments",
    )
    course = models.ForeignKey(
        "catalog.Course",
        on_delete=models.PROTECT,
        related_name="attendance_self_assessments",
    )
    branch = models.CharField(max_length=32, choices=UtasBranch.choices)
    unit = models.CharField(max_length=255, blank=True)
    specialization = models.CharField(max_length=128, blank=True)

    cf04_attendance_record = models.CharField(
        max_length=8, choices=Answer.choices, default=Answer.BLANK
    )
    cf05_classroom_attendance = models.CharField(
        max_length=8, choices=Answer.choices, default=Answer.BLANK
    )
    cf06_cims_uploaded_regularly = models.CharField(
        max_length=8, choices=Answer.choices, default=Answer.BLANK
    )
    cf07_cims_sample_available = models.CharField(
        max_length=8, choices=Answer.choices, default=Answer.BLANK
    )
    cf08_warning_letters = models.CharField(
        max_length=8, choices=AnswerNA.choices, default=AnswerNA.BLANK
    )

    remarks = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_self_assessments_created",
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["course_offering", "staff_profile"],
                name="cw_one_attendance_self_assessment_per_offering_staff",
            ),
        ]
        indexes = [
            models.Index(fields=["branch", "unit"]),
            models.Index(fields=["course_offering"]),
        ]

    def __str__(self):
        code = self.course.code if self.course_id else "?"
        return f"Attendance self-assessment · {code}"


class CourseReviewVerificationEntry(models.Model):
    """Staff/course worklist entry with attendance and final QA confirmation."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        REMOVED = "REMOVED", "Removed"
        CONFIRMED = "CONFIRMED", "Confirmed"

    class FinalResult(models.TextChoices):
        BELOW_EXPECTATIONS = "BELOW_EXPECTATIONS", "Below Expectations"
        MEET_EXPECTATIONS = "MEET_EXPECTATIONS", "Meet Expectations"
        EXCEED_EXPECTATIONS = "EXCEED_EXPECTATIONS", "Exceed Expectations"

    course_offering = models.ForeignKey(
        CourseOffering,
        on_delete=models.CASCADE,
        related_name="review_verification_entries",
    )
    staff_profile = models.ForeignKey(
        "accounts.StaffProfile",
        on_delete=models.CASCADE,
        related_name="course_review_verification_entries",
    )
    role_snapshot = models.CharField(max_length=16)
    course_display_code_snapshot = models.CharField(max_length=64)
    branch_snapshot = models.CharField(max_length=32)
    unit_snapshot = models.CharField(max_length=255)
    specialization_snapshot = models.CharField(max_length=128, blank=True)
    term_label_snapshot = models.CharField(max_length=64)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    queued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="course_review_verifications_queued",
    )
    queued_at = models.DateTimeField()
    removed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="course_review_verifications_removed",
    )
    removed_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="course_review_verifications_confirmed",
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    final_score = models.DecimalField(
        max_digits=5, decimal_places=1, null=True, blank=True
    )
    final_result = models.CharField(
        max_length=32, choices=FinalResult.choices, blank=True
    )
    final_confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="course_review_verifications_final_confirmed",
    )
    final_confirmed_at = models.DateTimeField(null=True, blank=True)
    final_remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-queued_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["course_offering", "staff_profile"],
                condition=models.Q(status__in=["PENDING", "CONFIRMED"]),
                name="cw_one_active_course_review_verification",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "branch_snapshot"]),
            models.Index(fields=["course_offering", "status"]),
        ]

    def __str__(self):
        return (
            f"{self.course_display_code_snapshot} · {self.staff_profile_id}"
            f" · {self.status}"
        )


class CourseReviewVerificationItem(models.Model):
    """Manual QA result for one active Course File evidence row."""

    class Answer(models.TextChoices):
        BLANK = "BLANK", "Select"
        YES = "YES", "Yes"
        NO = "NO", "No"
        NA = "NA", "N/A"

    ATTENDANCE_ITEM_KEYS = ("cf04", "cf05", "cf06", "cf07", "cf08")
    ACTIVE_ITEM_KEYS = tuple(f"cf{number:02d}" for number in range(1, 16))
    INSTRUCTOR_NA_ITEM_KEYS = ("cf09", "cf10", "cf11", "cf12")

    verification_entry = models.ForeignKey(
        CourseReviewVerificationEntry,
        on_delete=models.CASCADE,
        related_name="verification_items",
    )
    item_key = models.CharField(max_length=8)
    staff_value_snapshot = models.CharField(max_length=8, blank=True)
    staff_source_snapshot = models.CharField(max_length=255, blank=True)
    current_status_snapshot = models.CharField(max_length=32, blank=True)
    current_source_snapshot = models.CharField(max_length=500, blank=True)
    qa_value = models.CharField(
        max_length=8,
        choices=Answer.choices,
        default=Answer.BLANK,
    )
    qa_remarks = models.TextField(blank=True)
    confirmed_value_snapshot = models.CharField(max_length=8, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="course_review_verification_items_confirmed",
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["item_key"]
        constraints = [
            models.UniqueConstraint(
                fields=["verification_entry", "item_key"],
                name="cw_one_course_review_item_per_entry_key",
            ),
        ]

    def clean(self):
        super().clean()
        if self.item_key not in self.ACTIVE_ITEM_KEYS:
            raise ValidationError({"item_key": "Only active evidence items cf01-cf15 are supported."})
        allowed = {self.Answer.BLANK, self.Answer.YES, self.Answer.NO}
        role = (getattr(self.verification_entry, "role_snapshot", "") or "").upper()
        allow_na = (
            self.item_key == "cf08"
            or self.current_status_snapshot == "NOT_APPLICABLE"
            or (role == "INSTRUCTOR" and self.item_key in self.INSTRUCTOR_NA_ITEM_KEYS)
        )
        if allow_na:
            allowed.add(self.Answer.NA)
        for field_name in ("qa_value", "confirmed_value_snapshot"):
            value = getattr(self, field_name, "") or ""
            if value and value not in allowed:
                raise ValidationError({field_name: f"{value} is not allowed for {self.item_key}."})

    def __str__(self):
        return f"{self.verification_entry_id} · {self.item_key} · {self.qa_value}"
