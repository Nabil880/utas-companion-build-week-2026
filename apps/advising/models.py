from django.conf import settings
from django.db import models
from django.db.models import Q


class AdvisingImportBatch(models.Model):
    STATUS_CHOICES = [
        ("IMPORTED", "Imported"),
        ("FAILED", "Failed"),
    ]

    uploaded_zip_artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advising_import_batches",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="advising_import_batches",
    )
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="IMPORTED")
    summary_json = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Advising import #{self.pk} ({self.status})"


class AdvisingImportSettings(models.Model):
    """Singleton-style row (code=DEFAULT) for transcript ZIP import behaviour."""

    code = models.CharField(max_length=32, unique=True, default="DEFAULT")
    transcript_anchor_term_label = models.CharField(
        max_length=64,
        blank=True,
        help_text="Catalog term label for import freshness (e.g. 2025 Spring). Empty = automatic anchor.",
    )
    max_semester_gap = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="Latest transcript semester must be within this many steps of the anchor; null = use ADVISING_IMPORT_MAX_SEMESTER_GAP env.",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_advising_import_settings",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"Advising import settings ({self.code})"


class AdvisingStudentProfile(models.Model):
    advisor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="advising_student_profiles",
        null=True,
        blank=True,
    )
    student_id = models.CharField(max_length=32)
    student_name = models.CharField(max_length=255, blank=True)
    utas_email = models.EmailField(blank=True)
    mobile_number = models.CharField(max_length=64, blank=True)
    status_code = models.CharField(max_length=64, blank=True)
    department = models.CharField(max_length=128, blank=True)
    unit = models.CharField(max_length=128, blank=True)
    specialization = models.CharField(max_length=255, blank=True)
    academic_level = models.CharField(max_length=128, blank=True)
    intake_semester = models.CharField(max_length=64, blank=True)
    dept_entry_term_label = models.CharField(max_length=32, blank=True)
    dept_entry_sem_number = models.PositiveIntegerField(null=True, blank=True)
    intake_regime = models.CharField(max_length=8, blank=True)
    intake_classification_basis = models.CharField(max_length=64, blank=True)
    current_semester_label = models.CharField(max_length=64, blank=True)
    total_advised_current_sem = models.PositiveIntegerField(null=True, blank=True)
    total_registered_current_sem = models.PositiveIntegerField(null=True, blank=True)
    cumulative_gpa = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    semester_gpa = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    level_gpa = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    level = models.CharField(max_length=128, blank=True)
    program = models.CharField(max_length=255, blank=True)
    academic_standing = models.CharField(max_length=128, blank=True)
    eligibility_status = models.CharField(max_length=128, blank=True)
    probation_label = models.CharField(max_length=128, blank=True)
    probation_status = models.CharField(max_length=128, blank=True)
    is_on_probation = models.BooleanField(default=False)
    fdl4_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    ielts_score = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    source_freshness_json = models.JSONField(default=dict, blank=True)
    analysis_status = models.CharField(max_length=16, blank=True, default="")
    analysis_json = models.JSONField(default=dict, blank=True)
    analysis_ran_at = models.DateTimeField(null=True, blank=True)
    analysis_model = models.CharField(max_length=128, blank=True)
    analysis_celery_task_id = models.CharField(max_length=128, blank=True, default="")
    transcript_summary_json = models.JSONField(default=dict, blank=True)
    latest_transcript_artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advising_student_profiles",
    )
    latest_import_batch = models.ForeignKey(
        AdvisingImportBatch,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="student_profiles",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["student_name", "student_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["advisor", "student_id"],
                name="advising_profile_unique_per_advisor_student",
            )
        ]

    def __str__(self):
        return f"{self.student_id} — {self.student_name or 'Student'}"


class StudentCurrentRegistration(models.Model):
    """
    Snapshot of courses the student is registered for in the current term, loaded from
    timetable PDFs in the transcript ZIP import (Phase 2). Replaced in full on each
    successful timetable import for that advisee profile.
    """

    profile = models.ForeignKey(
        AdvisingStudentProfile,
        on_delete=models.CASCADE,
        related_name="current_registrations",
    )
    course_code = models.CharField(max_length=32)
    course_title = models.CharField(max_length=255, blank=True)
    section = models.CharField(max_length=32, blank=True)
    session_slots = models.PositiveSmallIntegerField(
        default=1,
        help_text="Number of distinct timetable rows merged into this registration (lecture/lab/etc.).",
    )
    term_label = models.CharField(max_length=64, blank=True)
    source_path_in_zip = models.CharField(max_length=512, blank=True)
    import_batch = models.ForeignKey(
        "AdvisingImportBatch",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="current_registration_rows",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["course_code", "pk"]
        indexes = [
            models.Index(fields=["profile", "course_code"]),
        ]

    def __str__(self):
        return f"{self.profile_id}:{self.course_code}"


class AdvisingAIJob(models.Model):
    """Background Advising AI profile analysis job (Phase AI-7C)."""

    class Status(models.TextChoices):
        QUEUED = "QUEUED", "Queued"
        RUNNING = "RUNNING", "Running"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"

    profile = models.ForeignKey(
        AdvisingStudentProfile,
        on_delete=models.CASCADE,
        related_name="ai_jobs",
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="advising_ai_jobs_requested",
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    purpose = models.CharField(max_length=64, default="PROFILE_ANALYSIS")
    celery_task_id = models.CharField(max_length=255, blank=True, default="")
    correlation_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    model_used = models.CharField(max_length=255, blank=True, default="")
    error_code = models.CharField(max_length=64, blank=True, default="")
    user_message = models.TextField(blank=True, default="")
    admin_diagnostic_json = models.JSONField(default=dict, blank=True)
    privacy_summary_json = models.JSONField(default=dict, blank=True)
    input_hash = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["profile", "status"]),
            models.Index(fields=["status", "-created_at"]),
        ]

    def __str__(self):
        return f"AdvisingAIJob #{self.pk} (profile {self.profile_id}) — {self.status}"


class AdvisingAIOutput(models.Model):
    TYPE_STUDENT_INSIGHT = "STUDENT_INSIGHT"
    TYPE_RULE_EXPLANATION = "RULE_EXPLANATION"
    TYPE_TALKING_POINTS = "TALKING_POINTS"
    TYPE_STUDENT_DRAFT = "STUDENT_DRAFT"
    TYPE_PROJECTION_COMMENTARY = "PROJECTION_COMMENTARY"
    TYPE_ACTION_DRAFT = "ACTION_DRAFT"
    TYPE_CHOICES = [
        (TYPE_STUDENT_INSIGHT, "Student insight"),
        (TYPE_RULE_EXPLANATION, "Rule explanation"),
        (TYPE_TALKING_POINTS, "Advisor talking points"),
        (TYPE_STUDENT_DRAFT, "Student-facing draft"),
        (TYPE_PROJECTION_COMMENTARY, "Projection commentary"),
        (TYPE_ACTION_DRAFT, "Action drafting assistance"),
    ]

    STATUS_PENDING = "PENDING"
    STATUS_RUNNING = "RUNNING"
    STATUS_READY = "READY"
    STATUS_ERROR = "ERROR"
    STATUS_NOT_CONFIGURED = "NOT_CONFIGURED"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_RUNNING, "Running"),
        (STATUS_READY, "Ready"),
        (STATUS_ERROR, "Error"),
        (STATUS_NOT_CONFIGURED, "Not configured"),
    ]

    student = models.ForeignKey(
        AdvisingStudentProfile,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ai_outputs",
    )
    projection = models.ForeignKey(
        "StudentProjection",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ai_outputs",
    )
    action = models.ForeignKey(
        "AdvisingAction",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ai_outputs",
    )
    output_type = models.CharField(max_length=32, choices=TYPE_CHOICES)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING)
    content_json = models.JSONField(default=dict, blank=True)
    prompt_version = models.CharField(max_length=64, blank=True)
    model_name = models.CharField(max_length=128, blank=True)
    source_fingerprint = models.CharField(max_length=64, blank=True, db_index=True)
    stale = models.BooleanField(default=False)
    error_message = models.TextField(blank=True)
    generated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["output_type", "-generated_at", "-id"]

    def __str__(self):
        if self.student_id:
            subject = self.student.student_id
        elif self.projection_id:
            subject = f"projection:{self.projection_id}"
        elif self.action_id:
            subject = f"action:{self.action_id}"
        else:
            subject = "unknown"
        return f"{subject} · {self.output_type}"


class AdvisingAdvisorNote(models.Model):
    student = models.ForeignKey(
        AdvisingStudentProfile,
        on_delete=models.CASCADE,
        related_name="advisor_notes",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="advising_authored_notes",
    )
    body = models.TextField()
    pinned = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-pinned", "-updated_at", "-id"]

    def __str__(self):
        return f"Note for {self.student.student_id} by {self.author}"


class ProjectionSettings(models.Model):
    """Institution-wide defaults when no unit override exists (see UnitProjectionSettings)."""

    code = models.CharField(max_length=32, unique=True, default="DEFAULT")
    minimum_target_credits = models.PositiveSmallIntegerField(default=9)
    normal_target_credits = models.PositiveSmallIntegerField(default=12)
    upper_caution_credits = models.PositiveSmallIntegerField(default=15)
    max_recommended_courses_per_student = models.PositiveSmallIntegerField(default=8)
    include_failed_repeats_first = models.BooleanField(default=True)
    include_mixed_level_if_allowed = models.BooleanField(default=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_projection_settings",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"Projection settings {self.code}"


class UnitProjectionSettings(models.Model):
    """
    Per–academic-unit overrides for deterministic projection (credit bands, recovery ordering).
    Unit string must match canonical keys in staff_org (e.g. department teaching unit).
    """

    unit = models.CharField(max_length=128, unique=True, db_index=True)
    minimum_target_credits = models.PositiveSmallIntegerField(default=9)
    normal_target_credits = models.PositiveSmallIntegerField(default=12)
    upper_caution_credits = models.PositiveSmallIntegerField(default=15)
    max_recommended_courses_per_student = models.PositiveSmallIntegerField(default=8)
    include_failed_repeats_first = models.BooleanField(default=True)
    include_mixed_level_if_allowed = models.BooleanField(default=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_unit_projection_settings",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["unit"]

    def __str__(self):
        return f"Projection settings · {self.unit}"


class PolicyPack(models.Model):
    code = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class PolicyPackVersion(models.Model):
    STATUS_DRAFT = "DRAFT"
    STATUS_PUBLISHED = "PUBLISHED"
    STATUS_ARCHIVED = "ARCHIVED"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_PUBLISHED, "Published"),
        (STATUS_ARCHIVED, "Archived"),
    ]

    policy_pack = models.ForeignKey(
        PolicyPack,
        on_delete=models.CASCADE,
        related_name="versions",
    )
    version_number = models.PositiveIntegerField()
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    is_active = models.BooleanField(default=False)
    effective_from = models.DateField(null=True, blank=True)
    effective_to = models.DateField(null=True, blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_policy_pack_versions",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_policy_pack_versions",
    )
    cloned_from = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="clones",
    )
    notes = models.TextField(blank=True)
    changelog = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["policy_pack__name", "-version_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["policy_pack", "version_number"],
                name="advising_policy_version_unique_per_pack",
            ),
            models.UniqueConstraint(
                fields=["policy_pack"],
                condition=Q(status="PUBLISHED", is_active=True),
                name="advising_single_active_published_policy_version",
            ),
        ]

    def __str__(self):
        return f"{self.policy_pack.name} v{self.version_number}"


class RuleGroup(models.Model):
    code = models.CharField(max_length=64, unique=True)
    label = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "label"]

    def __str__(self):
        return self.label


class RuleDefinition(models.Model):
    VALUE_TYPE_BOOLEAN = "BOOLEAN"
    VALUE_TYPE_INTEGER = "INTEGER"
    VALUE_TYPE_DECIMAL = "DECIMAL"
    VALUE_TYPE_TEXT = "TEXT"
    VALUE_TYPE_JSON = "JSON"
    VALUE_TYPE_MIXED = "MIXED"
    VALUE_TYPE_CHOICES = [
        (VALUE_TYPE_BOOLEAN, "Boolean"),
        (VALUE_TYPE_INTEGER, "Integer"),
        (VALUE_TYPE_DECIMAL, "Decimal"),
        (VALUE_TYPE_TEXT, "Text"),
        (VALUE_TYPE_JSON, "JSON"),
        (VALUE_TYPE_MIXED, "Mixed"),
    ]

    group = models.ForeignKey(
        RuleGroup,
        on_delete=models.CASCADE,
        related_name="definitions",
    )
    code = models.CharField(max_length=64, unique=True)
    label = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    value_type = models.CharField(max_length=16, choices=VALUE_TYPE_CHOICES, default=VALUE_TYPE_JSON)
    comparator_type = models.CharField(max_length=64, blank=True)
    supports_multiple_rows = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["group__sort_order", "sort_order", "label"]

    def __str__(self):
        return self.label


class RuleValue(models.Model):
    policy_version = models.ForeignKey(
        PolicyPackVersion,
        on_delete=models.CASCADE,
        related_name="rule_values",
    )
    rule_definition = models.ForeignKey(
        RuleDefinition,
        on_delete=models.CASCADE,
        related_name="values",
    )
    scope_key = models.CharField(max_length=64, blank=True)
    scope_value = models.CharField(max_length=255, blank=True)
    specialization = models.CharField(max_length=128, blank=True)
    from_level = models.CharField(max_length=128, blank=True)
    to_level = models.CharField(max_length=128, blank=True)
    numeric_value = models.IntegerField(null=True, blank=True)
    decimal_value = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    text_value = models.TextField(blank=True)
    boolean_value = models.BooleanField(null=True, blank=True)
    json_value = models.JSONField(default=dict, blank=True)
    note = models.TextField(blank=True)
    active = models.BooleanField(default=True)
    needs_review = models.BooleanField(default=False)
    display_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = [
            "rule_definition__group__sort_order",
            "rule_definition__sort_order",
            "display_order",
            "id",
        ]

    def __str__(self):
        return f"{self.rule_definition.code} @ {self.policy_version}"


class RuleAuditLog(models.Model):
    ACTION_CREATED = "CREATED"
    ACTION_UPDATED = "UPDATED"
    ACTION_PUBLISHED = "PUBLISHED"
    ACTION_ARCHIVED = "ARCHIVED"
    ACTION_CLONED = "CLONED"
    ACTION_DELETED = "DELETED"
    ACTION_CHOICES = [
        (ACTION_CREATED, "Created"),
        (ACTION_UPDATED, "Updated"),
        (ACTION_PUBLISHED, "Published"),
        (ACTION_ARCHIVED, "Archived"),
        (ACTION_CLONED, "Cloned"),
        (ACTION_DELETED, "Deleted"),
    ]

    policy_version = models.ForeignKey(
        PolicyPackVersion,
        on_delete=models.CASCADE,
        related_name="audit_logs",
        null=True,
        blank=True,
    )
    rule_value = models.ForeignKey(
        RuleValue,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_logs",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advising_rule_audit_logs",
    )
    entity_type = models.CharField(max_length=64, blank=True)
    entity_id = models.CharField(max_length=64, blank=True)
    action = models.CharField(max_length=16, choices=ACTION_CHOICES)
    old_value = models.JSONField(default=dict, blank=True)
    new_value = models.JSONField(default=dict, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.action} {self.entity_type} {self.entity_id}"


class CurriculumPlan(models.Model):
    specialization = models.CharField(max_length=128)
    curriculum_version = models.CharField(max_length=64)
    title = models.CharField(max_length=255, blank=True)
    notes = models.TextField(blank=True)
    active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_curriculum_plans",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_curriculum_plans",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["specialization", "curriculum_version"]
        constraints = [
            models.UniqueConstraint(
                fields=["specialization", "curriculum_version"],
                name="advising_curriculum_plan_unique_specialization_version",
            )
        ]

    def __str__(self):
        return f"{self.specialization} ({self.curriculum_version})"


class CurriculumPlanCourse(models.Model):
    REQUIREMENT_COLLEGE = "COLLEGE"
    REQUIREMENT_DEPARTMENT = "DEPARTMENT"
    REQUIREMENT_SPECIALIZATION = "SPECIALIZATION"
    REQUIREMENT_ELECTIVE = "ELECTIVE"
    REQUIREMENT_SUPPORT = "SUPPORT"
    REQUIREMENT_FOUNDATION = "FOUNDATION"
    REQUIREMENT_ENGLISH = "ENGLISH"
    REQUIREMENT_TYPE_CHOICES = [
        (REQUIREMENT_COLLEGE, "College"),
        (REQUIREMENT_DEPARTMENT, "Department"),
        (REQUIREMENT_SPECIALIZATION, "Specialization"),
        (REQUIREMENT_ELECTIVE, "Elective"),
        (REQUIREMENT_SUPPORT, "Support"),
        (REQUIREMENT_FOUNDATION, "Foundation"),
        (REQUIREMENT_ENGLISH, "English"),
    ]

    SEMESTER_IN_LEVEL_1 = "SEM1"
    SEMESTER_IN_LEVEL_2 = "SEM2"
    SEMESTER_IN_LEVEL_CHOICES = [
        (SEMESTER_IN_LEVEL_1, "Semester 1"),
        (SEMESTER_IN_LEVEL_2, "Semester 2"),
    ]

    LEVEL_BUCKET_DFY = "Diploma First Year"
    LEVEL_BUCKET_DSY = "Diploma Second Year"
    LEVEL_BUCKET_ADV_DIPLOMA = "Advanced Diploma"
    LEVEL_BUCKET_BACHELOR = "Bachelor"
    LEVEL_BUCKET_CHOICES = [
        (LEVEL_BUCKET_DFY, "Diploma First Year"),
        (LEVEL_BUCKET_DSY, "Diploma Second Year"),
        (LEVEL_BUCKET_ADV_DIPLOMA, "Advanced Diploma"),
        (LEVEL_BUCKET_BACHELOR, "Bachelor"),
    ]

    COURSE_TYPE_NAME_UNIVERSITY = "University"
    COURSE_TYPE_NAME_COLLEGE = "College"
    COURSE_TYPE_NAME_DEPARTMENT = "Department"
    COURSE_TYPE_NAME_DEPT_ELECTIVE_I = "Department Elective I"
    COURSE_TYPE_NAME_DEPT_ELECTIVE_II = "Department Elective II"
    COURSE_TYPE_NAME_DEPT_ELECTIVE_III = "Department Elective III"
    COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE = "University Elective"
    COURSE_TYPE_NAME_CHOICES = [
        (COURSE_TYPE_NAME_UNIVERSITY, "University"),
        (COURSE_TYPE_NAME_COLLEGE, "College"),
        (COURSE_TYPE_NAME_DEPARTMENT, "Department"),
        (COURSE_TYPE_NAME_DEPT_ELECTIVE_I, "Department Elective I"),
        (COURSE_TYPE_NAME_DEPT_ELECTIVE_II, "Department Elective II"),
        (COURSE_TYPE_NAME_DEPT_ELECTIVE_III, "Department Elective III"),
        (COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE, "University Elective"),
    ]

    COURSE_TYPE_CATEGORY_UNIVERSITY = "UNIVERSITY"
    COURSE_TYPE_CATEGORY_COLLEGE = "COLLEGE"
    COURSE_TYPE_CATEGORY_DEPARTMENT = "DEPARTMENT"
    COURSE_TYPE_CATEGORY_DEPARTMENT_ELECTIVE = "DEPARTMENT_ELECTIVE"
    COURSE_TYPE_CATEGORY_UNIVERSITY_ELECTIVE = "UNIVERSITY_ELECTIVE"
    COURSE_TYPE_CATEGORY_OTHER_ELECTIVE = "OTHER_ELECTIVE"
    COURSE_TYPE_CATEGORY_ENGLISH = "ENGLISH"
    COURSE_TYPE_CATEGORY_OTHER = "OTHER"
    COURSE_TYPE_CATEGORY_CHOICES = [
        (COURSE_TYPE_CATEGORY_UNIVERSITY, "University"),
        (COURSE_TYPE_CATEGORY_COLLEGE, "College"),
        (COURSE_TYPE_CATEGORY_DEPARTMENT, "Department"),
        (COURSE_TYPE_CATEGORY_DEPARTMENT_ELECTIVE, "Department elective"),
        (COURSE_TYPE_CATEGORY_UNIVERSITY_ELECTIVE, "University elective"),
        (COURSE_TYPE_CATEGORY_OTHER_ELECTIVE, "Other elective"),
        (COURSE_TYPE_CATEGORY_ENGLISH, "English"),
        (COURSE_TYPE_CATEGORY_OTHER, "Other"),
    ]

    plan = models.ForeignKey(
        CurriculumPlan,
        on_delete=models.CASCADE,
        related_name="plan_courses",
    )
    course = models.ForeignKey(
        "catalog.Course",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="advising_curriculum_plan_courses",
    )
    planned_course_code = models.CharField(
        max_length=32,
        blank=True,
        help_text="Used when this course is not in catalog_course yet (plan-only identity).",
    )
    planned_course_title = models.CharField(max_length=255, blank=True)
    workbook_course_title = models.CharField(
        max_length=255,
        blank=True,
        help_text="Exact workbook title for this curriculum row; overrides catalog title on the Curriculum Board when set.",
    )
    level_bucket = models.CharField(max_length=64)
    # Legacy/compat: historically arbitrary ("Fall", "Spring", etc.). Phase-1 migration
    # rewrites to "Semester 1"/"Semester 2" when inferable.
    recommended_semester = models.CharField(max_length=64, blank=True)
    semester_in_level = models.CharField(
        max_length=16,
        choices=SEMESTER_IN_LEVEL_CHOICES,
        blank=True,
        db_index=True,
    )
    course_type_name = models.CharField(
        max_length=128,
        blank=True,
        db_index=True,
        help_text="Workbook-facing Course Type Name (e.g. Department Elective II).",
    )
    credit_hours = models.PositiveSmallIntegerField(null=True, blank=True)
    prerequisite_code = models.CharField(max_length=255, blank=True)
    corequisite_code = models.CharField(max_length=255, blank=True)
    course_type_category = models.CharField(
        max_length=32,
        choices=COURSE_TYPE_CATEGORY_CHOICES,
        blank=True,
        db_index=True,
        help_text="Optional internal normalized category derived from Course Type Name.",
    )
    requirement_type = models.CharField(max_length=32, choices=REQUIREMENT_TYPE_CHOICES)
    active = models.BooleanField(default=True)
    available_for_next_projection_cycle = models.BooleanField(
        default=True,
        help_text="If false, the row remains in the curriculum but is excluded from next-cycle elective selection/projection.",
    )
    equivalent_course = models.ForeignKey(
        "catalog.Course",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="advising_equivalent_for",
    )
    replacement_course = models.ForeignKey(
        "catalog.Course",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="advising_replacement_for",
    )
    display_order = models.PositiveIntegerField(default=0)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["plan__specialization", "plan__curriculum_version", "level_bucket", "display_order", "planned_course_code", "pk"]
        constraints = [
            models.CheckConstraint(
                check=Q(course__isnull=False) | ~Q(planned_course_code=""),
                name="advising_curriculum_plan_course_or_planned_code",
            ),
        ]

    def __str__(self):
        return f"{self.plan} · {self.entry_code}"

    @property
    def entry_code(self) -> str:
        if self.course_id:
            return self.course.code
        return (self.planned_course_code or "").strip() or "?"

    @property
    def entry_title(self) -> str:
        wb = (self.workbook_course_title or "").strip()
        if wb:
            return wb
        if self.course_id:
            return self.course.title
        t = (self.planned_course_title or "").strip()
        return t or self.entry_code

    def board_semester_group_key(self) -> str:
        """SEM1/SM2 when known; infer from recommended_semester when semester_in_level was never backfilled."""
        s = (self.semester_in_level or "").strip()
        if s == self.SEMESTER_IN_LEVEL_1:
            return self.SEMESTER_IN_LEVEL_1
        if s == self.SEMESTER_IN_LEVEL_2:
            return self.SEMESTER_IN_LEVEL_2
        from apps.catalog.eece_workbook import normalize_semester_in_level

        inferred = normalize_semester_in_level(self.recommended_semester or "")
        return inferred if inferred else ""

    @property
    def board_credit_hours(self) -> int | None:
        """Persisted workbook snapshot preferred; catalog fallback only when snapshot is absent."""
        if self.credit_hours is not None:
            return int(self.credit_hours)
        if self.course_id:
            co_hours = getattr(self.course, "credit_hours", None)
            if co_hours is not None:
                return int(co_hours)
        return None

    def _backfill_official_course_type_name_from_legacy_if_blank(self) -> None:
        """
        When ``course_type_name`` is empty, set the official workbook label from ``requirement_type``.

        This is data normalization on save only — Projection Engine v2 does not read ``requirement_type``
        for classification. Elective subtypes cannot be inferred from ``requirement_type`` alone; those
        rows must have an explicit official ``course_type_name``.
        """
        if (self.course_type_name or "").strip():
            return
        rt = (self.requirement_type or "").strip()
        if rt == self.REQUIREMENT_SUPPORT:
            self.course_type_name = self.COURSE_TYPE_NAME_UNIVERSITY
        elif rt == self.REQUIREMENT_SPECIALIZATION:
            self.course_type_name = self.COURSE_TYPE_NAME_DEPARTMENT
        elif rt in (self.REQUIREMENT_FOUNDATION, self.REQUIREMENT_COLLEGE):
            self.course_type_name = self.COURSE_TYPE_NAME_COLLEGE
        elif rt == self.REQUIREMENT_DEPARTMENT:
            self.course_type_name = self.COURSE_TYPE_NAME_DEPARTMENT

    def save(self, *args, **kwargs):
        self._backfill_official_course_type_name_from_legacy_if_blank()
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        code_ok = bool((self.planned_course_code or "").strip())
        if not self.course_id and not code_ok:
            from django.core.exceptions import ValidationError

            raise ValidationError("Link a catalog course or enter a planned course code.")
        self._backfill_official_course_type_name_from_legacy_if_blank()
        from apps.advising.curriculum_course_type_integrity import validate_course_type_name_value

        validate_course_type_name_value(self.course_type_name)

    @classmethod
    def derive_requirement_type(cls, *, course_type_name: str, course_code: str = "") -> str:
        """
        Transitional compatibility only: derive legacy requirement_type from workbook-facing taxonomy.
        The authoritative field is ``course_type_name``.
        """
        ctn = " ".join(str(course_type_name or "").strip().upper().split())
        code = (course_code or "").strip().upper()
        if not ctn and code.startswith("UNEN"):
            return cls.REQUIREMENT_ENGLISH
        if ctn in {
            "UNIVERSITY ELECTIVE",
            "DEPARTMENT ELECTIVE I",
            "DEPARTMENT ELECTIVE II",
            "DEPARTMENT ELECTIVE III",
        }:
            return cls.REQUIREMENT_ELECTIVE
        if ctn == "COLLEGE":
            return cls.REQUIREMENT_FOUNDATION
        if ctn == "UNIVERSITY":
            return cls.REQUIREMENT_SUPPORT
        if ctn == "DEPARTMENT":
            return cls.REQUIREMENT_SPECIALIZATION
        if not ctn and code.startswith("UN"):
            return cls.REQUIREMENT_SUPPORT
        return cls.REQUIREMENT_SPECIALIZATION

    @classmethod
    def derive_course_type_category(cls, *, course_type_name: str, course_code: str = "") -> str:
        """
        Transitional/internal only: if a normalizer is needed temporarily, derive it from
        ``course_type_name`` rather than treating the stored field as business truth.
        """
        ctn = " ".join(str(course_type_name or "").strip().upper().split())
        code = (course_code or "").strip().upper()
        if not ctn and code.startswith("UNEN"):
            return cls.COURSE_TYPE_CATEGORY_ENGLISH
        if ctn == "UNIVERSITY":
            return cls.COURSE_TYPE_CATEGORY_UNIVERSITY
        if ctn == "COLLEGE":
            return cls.COURSE_TYPE_CATEGORY_COLLEGE
        if ctn == "DEPARTMENT":
            return cls.COURSE_TYPE_CATEGORY_DEPARTMENT
        if ctn.startswith("DEPARTMENT ELECTIVE"):
            return cls.COURSE_TYPE_CATEGORY_DEPARTMENT_ELECTIVE
        if ctn == "UNIVERSITY ELECTIVE":
            return cls.COURSE_TYPE_CATEGORY_UNIVERSITY_ELECTIVE
        return cls.COURSE_TYPE_CATEGORY_OTHER


class CourseAdvisingMeta(models.Model):
    PAIRING_ROLE_NONE = "NONE"
    PAIRING_ROLE_THEORY = "THEORY"
    PAIRING_ROLE_PRACTICAL = "PRACTICAL"
    PAIRING_ROLE_COMBINED = "COMBINED"
    PAIRING_ROLE_CHOICES = [
        (PAIRING_ROLE_NONE, "None"),
        (PAIRING_ROLE_THEORY, "Theory"),
        (PAIRING_ROLE_PRACTICAL, "Practical"),
        (PAIRING_ROLE_COMBINED, "Combined"),
    ]

    course = models.OneToOneField(
        "catalog.Course",
        on_delete=models.CASCADE,
        related_name="advising_meta",
    )
    offered_in_fall = models.BooleanField(default=False)
    offered_in_spring = models.BooleanField(default=False)
    offered_in_summer = models.BooleanField(default=False)
    theory_practical_pairing_group = models.CharField(max_length=128, blank=True)
    pairing_role = models.CharField(
        max_length=16,
        choices=PAIRING_ROLE_CHOICES,
        default=PAIRING_ROLE_NONE,
        blank=True,
    )
    progression_category = models.CharField(max_length=128, blank=True)
    advisory_tags = models.JSONField(default=list, blank=True)
    manual_removed_tags = models.JSONField(default=list, blank=True)
    manual_notes = models.TextField(blank=True)
    future_flags = models.JSONField(default=dict, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_course_advising_meta",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["course__code"]

    def __str__(self):
        return f"Advising meta for {self.course.code}"


class StudentRuleEvaluation(models.Model):
    SEVERITY_INFO = "INFO"
    SEVERITY_WARNING = "WARNING"
    SEVERITY_BLOCK = "BLOCK"
    SEVERITY_REVIEW = "REVIEW"
    SEVERITY_CHOICES = [
        (SEVERITY_INFO, "Info"),
        (SEVERITY_WARNING, "Warning"),
        (SEVERITY_BLOCK, "Block"),
        (SEVERITY_REVIEW, "Needs review"),
    ]

    student = models.ForeignKey(
        AdvisingStudentProfile,
        on_delete=models.CASCADE,
        related_name="rule_evaluations",
    )
    rule_code = models.CharField(max_length=64)
    policy_version = models.ForeignKey(
        PolicyPackVersion,
        on_delete=models.PROTECT,
        related_name="student_rule_evaluations",
    )
    input_snapshot = models.JSONField(default=dict, blank=True)
    computed_result = models.JSONField(default=dict, blank=True)
    reason = models.TextField(blank=True)
    severity = models.CharField(max_length=16, choices=SEVERITY_CHOICES, default=SEVERITY_INFO)
    evaluated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-evaluated_at", "-id"]

    def __str__(self):
        return f"{self.student.student_id} · {self.rule_code} · {self.severity}"


class StudentRuleEvaluationRun(models.Model):
    OVERALL_CLEAR = "CLEAR"
    OVERALL_WARNING = "WARNING"
    OVERALL_BLOCKED = "BLOCKED"
    OVERALL_NEEDS_REVIEW = "NEEDS_REVIEW"
    OVERALL_CHOICES = [
        (OVERALL_CLEAR, "Clear"),
        (OVERALL_WARNING, "Warning"),
        (OVERALL_BLOCKED, "Blocked"),
        (OVERALL_NEEDS_REVIEW, "Needs review"),
    ]

    student = models.ForeignKey(
        AdvisingStudentProfile,
        on_delete=models.CASCADE,
        related_name="evaluation_runs",
    )
    policy_version = models.ForeignKey(
        PolicyPackVersion,
        on_delete=models.PROTECT,
        related_name="evaluation_runs",
    )
    curriculum_plan = models.ForeignKey(
        CurriculumPlan,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="evaluation_runs",
    )
    snapshot_fingerprint = models.CharField(max_length=64, db_index=True)
    target_courses_json = models.JSONField(default=list, blank=True)
    simulation_mode = models.BooleanField(default=False)
    simulation_overrides_json = models.JSONField(default=dict, blank=True)
    overall_status = models.CharField(max_length=16, choices=OVERALL_CHOICES, default=OVERALL_NEEDS_REVIEW)
    top_issues = models.JSONField(default=list, blank=True)
    top_recommendations = models.JSONField(default=list, blank=True)
    result_count_by_status = models.JSONField(default=dict, blank=True)
    evaluated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-evaluated_at", "-id"]

    def __str__(self):
        return f"{self.student.student_id} · {self.overall_status} · {self.evaluated_at:%Y-%m-%d %H:%M}"


class StudentRuleEvaluationItem(models.Model):
    STATUS_PASS = "PASS"
    STATUS_WARN = "WARN"
    STATUS_BLOCK = "BLOCK"
    STATUS_INFO = "INFO"
    STATUS_UNKNOWN = "UNKNOWN"
    STATUS_CHOICES = [
        (STATUS_PASS, "Pass"),
        (STATUS_WARN, "Warn"),
        (STATUS_BLOCK, "Block"),
        (STATUS_INFO, "Info"),
        (STATUS_UNKNOWN, "Unknown"),
    ]

    SEVERITY_LOW = "low"
    SEVERITY_MEDIUM = "medium"
    SEVERITY_HIGH = "high"
    SEVERITY_CRITICAL = "critical"
    SEVERITY_CHOICES = [
        (SEVERITY_LOW, "Low"),
        (SEVERITY_MEDIUM, "Medium"),
        (SEVERITY_HIGH, "High"),
        (SEVERITY_CRITICAL, "Critical"),
    ]

    run = models.ForeignKey(
        StudentRuleEvaluationRun,
        on_delete=models.CASCADE,
        related_name="items",
    )
    order_index = models.PositiveIntegerField(default=0)
    rule_code = models.CharField(max_length=64)
    rule_label = models.CharField(max_length=255)
    category = models.CharField(max_length=64)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_UNKNOWN)
    allowed = models.BooleanField(null=True, blank=True)
    severity = models.CharField(max_length=16, choices=SEVERITY_CHOICES, default=SEVERITY_LOW)
    short_reason = models.CharField(max_length=255, blank=True)
    detailed_reason = models.TextField(blank=True)
    data_used = models.JSONField(default=dict, blank=True)
    source_rule_reference = models.CharField(max_length=128, blank=True)
    recommendation = models.TextField(blank=True)
    needs_registrar_review = models.BooleanField(default=False)
    target_course_code = models.CharField(max_length=32, blank=True)
    evaluated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["order_index", "id"]

    def __str__(self):
        return f"{self.rule_code} · {self.status}"


class ProjectionRun(models.Model):
    TERM_FALL = "FALL"
    TERM_SPRING = "SPRING"
    TERM_SUMMER = "SUMMER"
    TERM_ANY = "ANY"
    TERM_CHOICES = [
        (TERM_ANY, "All terms"),
        (TERM_FALL, "Fall"),
        (TERM_SPRING, "Spring"),
        (TERM_SUMMER, "Summer"),
    ]

    STATUS_DRAFT = "DRAFT"
    STATUS_READY = "READY"
    STATUS_FINALIZED = "FINALIZED"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_READY, "Ready for export"),
        (STATUS_FINALIZED, "Finalized"),
    ]

    advisor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="advising_projection_runs",
    )
    target_term = models.CharField(max_length=16, choices=TERM_CHOICES)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    policy_version = models.ForeignKey(
        "PolicyPackVersion",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="projection_runs",
    )
    settings = models.ForeignKey(
        ProjectionSettings,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="projection_runs",
    )
    curriculum_versions_json = models.JSONField(default=dict, blank=True)
    generation_summary_json = models.JSONField(default=dict, blank=True)
    engine_config_json = models.JSONField(default=dict, blank=True)
    stale = models.BooleanField(default=False)
    ready_for_export = models.BooleanField(default=False)
    generated_at = models.DateTimeField(auto_now_add=True)
    finalized_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-generated_at", "-id"]

    def __str__(self):
        return f"Projection run #{self.pk} · {self.advisor} · {self.target_term}"


class RegistrarProjectionRequest(models.Model):
    SCOPE_UNIT = "UNIT"
    SCOPE_DEPARTMENT = "DEPARTMENT"
    SCOPE_CHOICES = [
        (SCOPE_UNIT, "Unit"),
        (SCOPE_DEPARTMENT, "Department"),
    ]

    STATUS_OPEN = "OPEN"
    STATUS_CLOSED = "CLOSED"
    STATUS_ARCHIVED = "ARCHIVED"
    STATUS_CHOICES = [
        (STATUS_OPEN, "Open"),
        (STATUS_CLOSED, "Closed"),
        (STATUS_ARCHIVED, "Archived"),
    ]

    title = models.CharField(max_length=255)
    target_academic_year = models.CharField(max_length=32, blank=True)
    target_term_label = models.CharField(max_length=16, choices=ProjectionRun.TERM_CHOICES, default=ProjectionRun.TERM_ANY)
    scope_level = models.CharField(max_length=16, choices=SCOPE_CHOICES, default=SCOPE_UNIT)
    target_department = models.CharField(max_length=128, blank=True)
    target_unit = models.CharField(max_length=128, blank=True)
    due_date = models.DateField(null=True, blank=True)
    note = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_OPEN)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_projection_requests",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.title} · {self.target_term_label} · {self.status}"


class ProjectionRunSubmission(models.Model):
    STATUS_SUBMITTED = "SUBMITTED"
    STATUS_RETURNED = "RETURNED"
    STATUS_ACCEPTED = "ACCEPTED"
    STATUS_CHOICES = [
        (STATUS_SUBMITTED, "Submitted"),
        (STATUS_RETURNED, "Returned"),
        (STATUS_ACCEPTED, "Accepted"),
    ]

    request = models.ForeignKey(
        RegistrarProjectionRequest,
        on_delete=models.PROTECT,
        related_name="submissions",
    )
    advisor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="projection_run_submissions",
    )
    projection_run = models.ForeignKey(
        ProjectionRun,
        on_delete=models.PROTECT,
        related_name="submissions",
    )
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_SUBMITTED)
    submitted_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_projection_run_submissions",
    )
    return_note = models.TextField(blank=True)
    activity_log_json = models.JSONField(default=list, blank=True)
    snapshot_json = models.JSONField(default=dict, blank=True)
    snapshot_refreshed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-submitted_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["request", "advisor"],
                name="advising_projection_submission_unique_request_advisor",
            ),
            models.UniqueConstraint(
                fields=["request", "projection_run"],
                name="advising_projection_submission_unique_request_run",
            ),
        ]

    def __str__(self):
        return f"{self.request_id} · {self.advisor_id} · run {self.projection_run_id}"


class StudentProjection(models.Model):
    STATUS_DRAFT = "DRAFT"
    STATUS_REVIEWED = "REVIEWED"
    STATUS_FINALIZED = "FINALIZED"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_REVIEWED, "Reviewed"),
        (STATUS_FINALIZED, "Finalized"),
    ]

    CONFIDENCE_RECOVERY = "RECOVERY_FOCUSED"
    CONFIDENCE_STANDARD = "STANDARD"
    CONFIDENCE_REVIEW = "ADVISOR_REVIEW"
    CONFIDENCE_CHOICES = [
        (CONFIDENCE_RECOVERY, "Recovery focused"),
        (CONFIDENCE_STANDARD, "Standard"),
        (CONFIDENCE_REVIEW, "Needs advisor review"),
    ]

    run = models.ForeignKey(
        ProjectionRun,
        on_delete=models.CASCADE,
        related_name="student_projections",
    )
    student = models.ForeignKey(
        AdvisingStudentProfile,
        on_delete=models.CASCADE,
        related_name="projection_rows",
    )
    policy_version = models.ForeignKey(
        "PolicyPackVersion",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="student_projections",
    )
    curriculum_plan = models.ForeignKey(
        "CurriculumPlan",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="student_projections",
    )
    evaluation_run = models.ForeignKey(
        "StudentRuleEvaluationRun",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="student_projections",
    )
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    confidence_type = models.CharField(max_length=24, choices=CONFIDENCE_CHOICES, default=CONFIDENCE_STANDARD)
    advisor_review_required = models.BooleanField(default=True)
    stale = models.BooleanField(default=False)
    summary_text = models.TextField(blank=True)
    warning_flags_json = models.JSONField(default=list, blank=True)
    candidate_summary_json = models.JSONField(default=dict, blank=True)
    recommendation_status = models.CharField(max_length=32, blank=True, default="")
    recommendation_reasoning = models.TextField(blank=True)
    rule_flags_json = models.JSONField(default=list, blank=True)
    engine_payload_json = models.JSONField(default=dict, blank=True)
    input_fingerprint = models.CharField(max_length=64, db_index=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    finalized_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["student__student_name", "student__student_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["run", "student"],
                name="advising_projection_unique_student_per_run",
            )
        ]

    def __str__(self):
        return f"{self.student.student_id} · {self.run_id} · {self.status}"


class StudentProjectionItem(models.Model):
    SOURCE_FAILED_RECOVERY = "FAILED_RECOVERY"
    SOURCE_WITHDRAWN_RECOVERY = "WITHDRAWN_RECOVERY"
    SOURCE_CURRICULUM_DUE = "CURRICULUM_DUE"
    SOURCE_NEXT_LEVEL = "NEXT_LEVEL_ALLOWED"
    SOURCE_SUPPORT_ELECTIVE = "SUPPORT_ELECTIVE"
    SOURCE_REPEAT_TO_IMPROVE = "REPEAT_TO_IMPROVE"
    SOURCE_MANUAL = "MANUAL"
    SOURCE_CHOICES = [
        (SOURCE_FAILED_RECOVERY, "Failed recovery"),
        (SOURCE_WITHDRAWN_RECOVERY, "Withdrawn recovery"),
        (SOURCE_CURRICULUM_DUE, "Curriculum due"),
        (SOURCE_NEXT_LEVEL, "Next-level allowed"),
        (SOURCE_SUPPORT_ELECTIVE, "Support / elective"),
        (SOURCE_REPEAT_TO_IMPROVE, "Repeat to improve"),
        (SOURCE_MANUAL, "Manual advisor override"),
    ]

    REASON_FAILED_REQUIRED_RETAKE = "FAILED_REQUIRED_RETAKE"
    REASON_WITHDRAWN_REQUIRED_RETAKE = "WITHDRAWN_REQUIRED_RETAKE"
    REASON_CURRICULUM_DUE_NOW = "CURRICULUM_DUE_NOW"
    REASON_NEXT_LEVEL_ALLOWED = "NEXT_LEVEL_ALLOWED"
    REASON_SUPPORTING_FOUNDATION_GAP = "SUPPORTING_FOUNDATION_GAP"
    REASON_REPEAT_TO_IMPROVE = "REPEAT_TO_IMPROVE"
    REASON_MANUAL_ADVISOR_OVERRIDE = "MANUAL_ADVISOR_OVERRIDE"

    # Warning codes stored on projection items (warning_flags_json), not exclusion reasons
    WARNING_ENGLISH_GATE = "ENGLISH_GATE_WARNING"

    projection = models.ForeignKey(
        StudentProjection,
        on_delete=models.CASCADE,
        related_name="items",
    )
    course = models.ForeignKey(
        "catalog.Course",
        on_delete=models.PROTECT,
        related_name="advising_projection_items",
    )
    credits = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    source_bucket = models.CharField(max_length=32, choices=SOURCE_CHOICES)
    reason_code = models.CharField(max_length=64)
    reason_text = models.TextField(blank=True)
    warning_flags_json = models.JSONField(default=list, blank=True)
    manually_added = models.BooleanField(default=False)
    manually_removed = models.BooleanField(default=False)
    included = models.BooleanField(default=True)
    override_reason = models.TextField(blank=True)
    sort_order = models.PositiveIntegerField(default=0)
    metadata_json = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "course__code", "id"]

    def __str__(self):
        return f"{self.projection.student.student_id} · {self.course.code}"


class StudentProjectionExclusion(models.Model):
    REASON_BLOCKED_PREREQUISITE = "BLOCKED_PREREQUISITE"
    REASON_BLOCKED_PROGRESS_RULE = "BLOCKED_PROGRESS_RULE"
    REASON_BLOCKED_MIXING_RULE = "BLOCKED_MIXING_RULE"
    REASON_NOT_OFFERED_THIS_TERM = "NOT_OFFERED_THIS_TERM"
    REASON_ALREADY_PASSED = "ALREADY_PASSED"
    REASON_CURRENTLY_REGISTERED = "CURRENTLY_REGISTERED"
    REASON_CREDIT_LIMIT_REACHED = "CREDIT_LIMIT_REACHED"
    REASON_POLICY_RESTRICTION = "POLICY_RESTRICTION"
    REASON_PAIRING_WARNING = "PAIRING_WARNING"
    REASON_BLOCKED_ENGLISH_GATE = "BLOCKED_ENGLISH_GATE"
    REASON_BLOCKED_STUDY_DURATION = "BLOCKED_STUDY_DURATION"
    REASON_DEFERRED_BELOW_PRIORITY = "DEFERRED_BELOW_PRIORITY"
    REASON_OUTSIDE_LEVEL_ENVELOPE = "OUTSIDE_LEVEL_ENVELOPE"
    REASON_PAIRING_COVERED_BY_REGISTRATION = "PAIRING_COVERED_BY_REGISTRATION"
    REASON_DEFERRED_PROGRESSION_GATE = "DEFERRED_PROGRESSION_GATE"
    REASON_INVALID_CURRICULUM_COURSE_TYPE = "INVALID_CURRICULUM_COURSE_TYPE"

    projection = models.ForeignKey(
        StudentProjection,
        on_delete=models.CASCADE,
        related_name="exclusions",
    )
    course = models.ForeignKey(
        "catalog.Course",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advising_projection_exclusions",
    )
    course_code = models.CharField(max_length=32, blank=True)
    course_title = models.CharField(max_length=255, blank=True)
    source_bucket = models.CharField(max_length=32, blank=True)
    reason_code = models.CharField(max_length=64)
    reason_text = models.TextField(blank=True)
    warning_flags_json = models.JSONField(default=list, blank=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "course_code", "id"]

    def __str__(self):
        return f"{self.projection.student.student_id} excluded {self.course_code or self.course_id}"


class ProjectionOverrideLog(models.Model):
    ACTION_MANUAL_ADD = "MANUAL_ADD"
    ACTION_MANUAL_REMOVE = "MANUAL_REMOVE"
    ACTION_MARK_REVIEWED = "MARK_REVIEWED"
    ACTION_MARK_FINALIZED = "MARK_FINALIZED"
    ACTION_RESET_REVIEW = "RESET_REVIEW"
    ACTION_CHOICES = [
        (ACTION_MANUAL_ADD, "Manual add"),
        (ACTION_MANUAL_REMOVE, "Manual remove"),
        (ACTION_MARK_REVIEWED, "Mark reviewed"),
        (ACTION_MARK_FINALIZED, "Mark finalized"),
        (ACTION_RESET_REVIEW, "Reset review"),
    ]

    projection = models.ForeignKey(
        StudentProjection,
        on_delete=models.CASCADE,
        related_name="override_logs",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advising_projection_override_logs",
    )
    action = models.CharField(max_length=24, choices=ACTION_CHOICES)
    course = models.ForeignKey(
        "catalog.Course",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advising_projection_override_logs",
    )
    override_reason = models.TextField(blank=True)
    metadata_json = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.projection.student.student_id} · {self.action}"


class AdvisingAction(models.Model):
    TYPE_MEETING = "MEETING"
    TYPE_WITHDRAWAL = "WITHDRAWAL"
    TYPE_POSTPONEMENT = "POSTPONEMENT"
    TYPE_UNDERTAKING = "UNDERTAKING"
    TYPE_ESCALATION = "ESCALATION"
    TYPE_GENERAL = "GENERAL"
    TYPE_FORM_ADVISING_SESSION = "FORM_ADVISING_SESSION"
    TYPE_FORM_PROBATION_UNDERTAKING = "FORM_PROBATION_UNDERTAKING"
    TYPE_FORM_LEVEL_MIXING_UNDERTAKING = "FORM_LEVEL_MIXING_UNDERTAKING"
    TYPE_CHOICES = [
        (TYPE_MEETING, "Advising meeting"),
        (TYPE_WITHDRAWAL, "Course withdrawal"),
        (TYPE_POSTPONEMENT, "Postponement"),
        (TYPE_UNDERTAKING, "Undertaking"),
        (TYPE_ESCALATION, "Registrar escalation"),
        (TYPE_GENERAL, "General advisory action"),
        (TYPE_FORM_ADVISING_SESSION, "Academic Advising Session"),
        (TYPE_FORM_PROBATION_UNDERTAKING, "Academic Probation Student Undertaking"),
        (TYPE_FORM_LEVEL_MIXING_UNDERTAKING, "Mixing Higher Level Courses Undertaking"),
    ]

    OFFICIAL_FORM_TYPES = frozenset(
        {
            TYPE_FORM_ADVISING_SESSION,
            TYPE_FORM_PROBATION_UNDERTAKING,
            TYPE_FORM_LEVEL_MIXING_UNDERTAKING,
        }
    )

    STATUS_DRAFT = "DRAFT"
    STATUS_OPEN = "OPEN"
    STATUS_SUBMITTED = "SUBMITTED"
    STATUS_NEEDS_REVIEW = "NEEDS_REVIEW"
    STATUS_APPROVED = "APPROVED"
    STATUS_REJECTED = "REJECTED"
    STATUS_COMPLETED = "COMPLETED"
    STATUS_CANCELLED = "CANCELLED"
    STATUS_ADVISOR_SIGNED = "ADVISOR_SIGNED"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_OPEN, "Open"),
        (STATUS_SUBMITTED, "Submitted"),
        (STATUS_NEEDS_REVIEW, "Needs review"),
        (STATUS_APPROVED, "Approved"),
        (STATUS_REJECTED, "Rejected"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_CANCELLED, "Cancelled"),
        (STATUS_ADVISOR_SIGNED, "Advisor signed"),
    ]

    MODE_IN_PERSON = "IN_PERSON"
    MODE_TEAMS = "TEAMS"
    MODE_PHONE = "PHONE"
    MODE_OTHER = "OTHER"
    MEETING_MODE_CHOICES = [
        (MODE_IN_PERSON, "In person"),
        (MODE_TEAMS, "Teams"),
        (MODE_PHONE, "Phone"),
        (MODE_OTHER, "Other"),
    ]

    URGENCY_LOW = "LOW"
    URGENCY_MEDIUM = "MEDIUM"
    URGENCY_HIGH = "HIGH"
    URGENCY_CRITICAL = "CRITICAL"
    URGENCY_CHOICES = [
        (URGENCY_LOW, "Low"),
        (URGENCY_MEDIUM, "Medium"),
        (URGENCY_HIGH, "High"),
        (URGENCY_CRITICAL, "Critical"),
    ]

    student = models.ForeignKey(
        AdvisingStudentProfile,
        on_delete=models.CASCADE,
        related_name="actions",
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="owned_advising_actions",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_advising_actions",
    )
    action_type = models.CharField(max_length=32, choices=TYPE_CHOICES)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    title = models.CharField(max_length=255)
    summary = models.TextField(blank=True)
    student_reason = models.TextField(blank=True)
    advisor_remarks = models.TextField(blank=True)
    concerns_discussed = models.TextField(blank=True)
    agreed_actions = models.TextField(blank=True)
    undertaking_reason = models.TextField(blank=True)
    undertaking_trigger = models.CharField(max_length=128, blank=True)
    escalation_reason = models.TextField(blank=True)
    recommended_decision = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    next_step = models.CharField(max_length=255, blank=True)
    meeting_date = models.DateField(null=True, blank=True)
    meeting_mode = models.CharField(max_length=16, choices=MEETING_MODE_CHOICES, blank=True)
    follow_up_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_advising_actions",
    )
    escalated_to = models.CharField(max_length=255, blank=True)
    urgency = models.CharField(max_length=16, choices=URGENCY_CHOICES, default=URGENCY_MEDIUM)
    typed_student_name = models.CharField(max_length=255, blank=True)
    typed_advisor_name = models.CharField(max_length=255, blank=True)
    acknowledgment_checked = models.BooleanField(default=False)
    requires_rule_snapshot = models.BooleanField(default=False)
    rule_snapshot_json = models.JSONField(default=dict, blank=True)
    structured_payload_json = models.JSONField(default=dict, blank=True)
    form_template_key = models.CharField(max_length=64, blank=True, db_index=True)
    advisor_signature_artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    advisor_signed_at = models.DateTimeField(null=True, blank=True)
    student_signature_artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    student_signed_at = models.DateTimeField(null=True, blank=True)
    payload_frozen_at = models.DateTimeField(null=True, blank=True)
    latest_status_note = models.TextField(blank=True)
    latest_status_changed_at = models.DateTimeField(null=True, blank=True)
    latest_status_changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="latest_changed_advising_actions",
    )
    latest_evaluation_run = models.ForeignKey(
        "StudentRuleEvaluationRun",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advising_actions",
    )
    related_projection = models.ForeignKey(
        "StudentProjection",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advising_actions",
    )
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-id"]

    def __str__(self):
        return f"{self.student.student_id} · {self.get_action_type_display()} · {self.title}"

    @property
    def is_official_form(self) -> bool:
        return self.action_type in self.OFFICIAL_FORM_TYPES

    @property
    def is_payload_frozen(self) -> bool:
        return self.payload_frozen_at is not None


class AdvisingActionCourse(models.Model):
    action = models.ForeignKey(
        AdvisingAction,
        on_delete=models.CASCADE,
        related_name="linked_courses",
    )
    course = models.ForeignKey(
        "catalog.Course",
        on_delete=models.PROTECT,
        related_name="advising_action_links",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["course__code"]
        constraints = [
            models.UniqueConstraint(
                fields=["action", "course"],
                name="advising_action_unique_course_link",
            )
        ]

    def __str__(self):
        return f"{self.action_id} · {self.course.code}"


class AdvisingActionAttachment(models.Model):
    action = models.ForeignKey(
        AdvisingAction,
        on_delete=models.CASCADE,
        related_name="attachments",
    )
    artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.CASCADE,
        related_name="advising_action_attachments",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="uploaded_advising_action_attachments",
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    label = models.CharField(max_length=255, blank=True)
    file_type = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["-uploaded_at", "-id"]

    def __str__(self):
        return f"{self.action_id} attachment {self.artifact_id}"


class AdvisingActionGeneratedDocument(models.Model):
    KIND_RECORD = "RECORD"
    KIND_SUMMARY = "SUMMARY"
    KIND_OFFICIAL_FORM_DOCX = "OFFICIAL_FORM_DOCX"
    KIND_OFFICIAL_FORM_DOCX_FINAL = "OFFICIAL_FORM_DOCX_FINAL"
    KIND_CHOICES = [
        (KIND_RECORD, "Record"),
        (KIND_SUMMARY, "Summary"),
        (KIND_OFFICIAL_FORM_DOCX, "Official form DOCX"),
        (KIND_OFFICIAL_FORM_DOCX_FINAL, "Official form DOCX (final)"),
    ]

    action = models.ForeignKey(
        AdvisingAction,
        on_delete=models.CASCADE,
        related_name="generated_documents",
    )
    artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.CASCADE,
        related_name="advising_action_generated_documents",
    )
    kind = models.CharField(max_length=24, choices=KIND_CHOICES, default=KIND_RECORD)
    template_key = models.CharField(max_length=64, blank=True)
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="generated_advising_action_documents",
    )
    generated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-generated_at", "-id"]

    def __str__(self):
        return f"{self.action_id} document {self.artifact_id}"


class AdvisingActionStatusLog(models.Model):
    action = models.ForeignKey(
        AdvisingAction,
        on_delete=models.CASCADE,
        related_name="status_logs",
    )
    status = models.CharField(max_length=24, choices=AdvisingAction.STATUS_CHOICES)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="advising_action_status_changes",
    )
    status_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"{self.action_id} · {self.status}"


class AdvisingActionAuditLog(models.Model):
    ACTION_CREATED = "CREATED"
    ACTION_UPDATED = "UPDATED"
    ACTION_ATTACHMENT_ADDED = "ATTACHMENT_ADDED"
    ACTION_DOCUMENT_GENERATED = "DOCUMENT_GENERATED"
    ACTION_STATUS_CHANGED = "STATUS_CHANGED"
    ACTION_ADVISOR_SIGNED = "ADVISOR_SIGNED"
    ACTION_PUBLIC_LINK_CREATED = "PUBLIC_LINK_CREATED"
    ACTION_PUBLIC_LINK_REVOKED = "PUBLIC_LINK_REVOKED"
    ACTION_STUDENT_SIGNED = "STUDENT_SIGNED"
    ACTION_CHOICES = [
        (ACTION_CREATED, "Created"),
        (ACTION_UPDATED, "Updated"),
        (ACTION_ATTACHMENT_ADDED, "Attachment added"),
        (ACTION_DOCUMENT_GENERATED, "Document generated"),
        (ACTION_STATUS_CHANGED, "Status changed"),
        (ACTION_ADVISOR_SIGNED, "Advisor signed"),
        (ACTION_PUBLIC_LINK_CREATED, "Public link created"),
        (ACTION_PUBLIC_LINK_REVOKED, "Public link revoked"),
        (ACTION_STUDENT_SIGNED, "Student signed"),
    ]

    action = models.ForeignKey(
        AdvisingAction,
        on_delete=models.CASCADE,
        related_name="audit_logs",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="advising_action_audit_logs",
    )
    event_type = models.CharField(max_length=32, choices=ACTION_CHOICES)
    old_value = models.JSONField(default=dict, blank=True)
    new_value = models.JSONField(default=dict, blank=True)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.action_id} · {self.event_type}"


class AdvisingActionPublicSignToken(models.Model):
    token_hash = models.CharField(max_length=64, unique=True, db_index=True)
    action = models.ForeignKey(
        AdvisingAction,
        on_delete=models.CASCADE,
        related_name="public_sign_tokens",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_advising_public_sign_tokens",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"public sign token for action {self.action_id}"


class AdvisoryAuditRun(models.Model):
    STATUS_COMPLETED = "COMPLETED"
    STATUS_FAILED = "FAILED"
    STATUS_CHOICES = [
        (STATUS_COMPLETED, "Completed"),
        (STATUS_FAILED, "Failed"),
    ]

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="advisory_audit_runs",
    )
    scope_unit = models.CharField(max_length=128, blank=True)
    scope_json = models.JSONField(default=dict, blank=True)
    target_term_code = models.CharField(max_length=16, blank=True)
    target_term_label = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_COMPLETED)
    selected_advisor_ids = models.JSONField(default=list, blank=True)
    summary_json = models.JSONField(default=dict, blank=True)
    workflow = models.ForeignKey(
        "workflows.WorkflowInstance",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advisory_audit_runs",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"Advisory audit #{self.pk} · {self.scope_unit or 'scope'}"

    @property
    def audit_semester_label(self) -> str:
        return (self.target_term_label or "").strip()

    @property
    def audit_semester_code(self) -> str:
        return (self.target_term_code or "").strip()


class AdvisoryAuditAdvisorRow(models.Model):
    STATUS_REVIEW_READY = "REVIEW_READY"
    STATUS_SENT_TO_ADVISOR = "SENT_TO_ADVISOR"
    STATUS_RETURNED_BY_ADVISOR = "RETURNED_BY_ADVISOR"
    STATUS_ADVISOR_SIGNED = "ADVISOR_SIGNED"
    STATUS_COMPLETED = "COMPLETED"
    STATUS_CHOICES = [
        (STATUS_REVIEW_READY, "Review ready"),
        (STATUS_SENT_TO_ADVISOR, "Sent to advisor"),
        (STATUS_RETURNED_BY_ADVISOR, "Returned by advisor"),
        (STATUS_ADVISOR_SIGNED, "Advisor signed"),
        (STATUS_COMPLETED, "Completed"),
    ]

    run = models.ForeignKey(
        AdvisoryAuditRun,
        on_delete=models.CASCADE,
        related_name="advisor_rows",
    )
    advisor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="advisory_audit_advisor_rows",
    )
    selected = models.BooleanField(default=True)
    has_pt_advisees = models.BooleanField(default=False)
    advisee_count = models.PositiveIntegerField(default=0)
    sample_size = models.PositiveSmallIntegerField(default=0)
    system_auditor_comments = models.TextField(blank=True)
    registrar_auditor_comments = models.TextField(blank=True)
    final_auditor_comments = models.TextField(blank=True)
    comments_updated_at = models.DateTimeField(null=True, blank=True)
    comments_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advisory_audit_comment_updates",
    )
    status = models.CharField(
        max_length=24,
        choices=STATUS_CHOICES,
        default=STATUS_REVIEW_READY,
    )
    related_task = models.ForeignKey(
        "workflows.Task",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advisory_audit_advisor_rows",
    )
    sent_to_advisor_at = models.DateTimeField(null=True, blank=True)
    sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advisory_audit_rows_sent",
    )
    advisor_signature_artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    advisor_signed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    advisor_signed_at = models.DateTimeField(null=True, blank=True)
    signed_docx_artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    signed_docx_generated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["advisor__first_name", "advisor__last_name", "advisor__username", "id"]
        constraints = [
            models.UniqueConstraint(fields=["run", "advisor"], name="advisory_audit_unique_run_advisor"),
        ]

    def __str__(self):
        return f"Audit run {self.run_id} · advisor {self.advisor_id}"


class AdvisoryAuditAdvisorReturn(models.Model):
    advisor_row = models.ForeignKey(
        AdvisoryAuditAdvisorRow,
        on_delete=models.CASCADE,
        related_name="advisor_returns",
    )
    task = models.ForeignKey(
        "workflows.Task",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advisory_audit_advisor_returns",
    )
    returned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advisory_audit_advisor_returns",
    )
    remarks = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"Advisor return · row {self.advisor_row_id} · {self.created_at}"


class AdvisoryAuditAdvisorReturnUpload(models.Model):
    return_event = models.ForeignKey(
        AdvisoryAuditAdvisorReturn,
        on_delete=models.CASCADE,
        related_name="uploads",
    )
    artifact = models.ForeignKey(
        "artifacts.Artifact",
        on_delete=models.CASCADE,
        related_name="advisory_audit_return_uploads",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advisory_audit_return_uploads",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"Return upload · return {self.return_event_id}"


class AdvisoryAuditSampleRow(models.Model):
    advisor_row = models.ForeignKey(
        AdvisoryAuditAdvisorRow,
        on_delete=models.CASCADE,
        related_name="sample_rows",
    )
    profile = models.ForeignKey(
        AdvisingStudentProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advisory_audit_samples",
    )
    student_id = models.CharField(max_length=32)
    student_name = models.CharField(max_length=255, blank=True)
    academic_level = models.CharField(max_length=128, blank=True)
    specialization = models.CharField(max_length=255, blank=True)
    checks_json = models.JSONField(default=dict, blank=True)
    stratification_tags = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["student_name", "student_id", "id"]

    def __str__(self):
        return f"{self.student_id} · audit {self.advisor_row_id}"
