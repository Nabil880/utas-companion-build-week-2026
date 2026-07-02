from django.db import models

from apps.accounts.utas_branches import UtasBranch


class AcademicTermSequence(models.Model):
    TERM_FALL = "FALL"
    TERM_SPRING = "SPRING"
    TERM_SUMMER = "SUMMER"
    TERM_CHOICES = [
        (TERM_FALL, "Fall"),
        (TERM_SPRING, "Spring"),
        (TERM_SUMMER, "Summer"),
    ]

    term_label = models.CharField(max_length=32, unique=True)
    year = models.PositiveIntegerField()
    term_code = models.CharField(max_length=16, choices=TERM_CHOICES)
    semester_number = models.PositiveIntegerField(unique=True)
    sort_order = models.IntegerField(blank=True, null=True)
    start_date = models.DateField(
        null=True,
        blank=True,
        help_text="Optional inclusive start of this term for calendar-based current-term resolution.",
    )
    end_date = models.DateField(
        null=True,
        blank=True,
        help_text="Optional inclusive end of this term for calendar-based current-term resolution.",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "semester_number", "year", "term_code"]
        constraints = [
            models.UniqueConstraint(fields=["year", "term_code"], name="catalog_unique_term_year_code"),
        ]

    def __str__(self):
        return f"{self.term_label} ({self.semester_number})"


class Course(models.Model):
    """Canonical course record for CDP, exam moderation, and course audit. Admin-editable."""

    class CourseDeliveryMode(models.TextChoices):
        ONLINE = "online", "Online"
        OFFLINE = "offline", "Offline"
        HYBRID = "hybrid", "Hybrid"

    code = models.CharField(max_length=32, unique=True)
    title = models.CharField(max_length=255)
    credit_hours = models.PositiveSmallIntegerField(default=3)
    hours_theory = models.PositiveSmallIntegerField(default=2, help_text="Contact hours (theory) per week")
    hours_practical = models.PositiveSmallIntegerField(default=2, help_text="Contact hours (practical) per week")
    course_level = models.CharField(max_length=64, blank=True)  # e.g. Advanced Diploma, Bachelor
    pass_mark = models.PositiveSmallIntegerField(default=67, help_text="Numeric passing mark")
    pass_grade = models.CharField(max_length=16, blank=True, help_text="Letter grade e.g. C")
    semester_number = models.PositiveIntegerField(default=69, help_text="Institution semester sequence number, e.g. 69")
    # Legacy descriptive classification used by CDP templates/imports (kept for stability).
    course_type_text = models.CharField(max_length=64, blank=True)
    COURSE_TYPE_CHOICES = [(i, f"Type {i}") for i in range(1, 10)]
    course_type = models.PositiveSmallIntegerField(
        choices=COURSE_TYPE_CHOICES,
        default=1,
        help_text="Assessment scheme course type (1–9) used by Course Grade Analysis.",
    )
    prerequisites = models.ManyToManyField(
        "self",
        symmetrical=False,
        related_name="prerequisite_for",
        blank=True,
    )
    department = models.CharField(max_length=128, default="Engineering")
    unit = models.CharField(max_length=255, blank=True)
    specialization = models.CharField(max_length=128, blank=True)
    branch = models.CharField(
        max_length=32,
        choices=UtasBranch.choices,
        default=UtasBranch.MUSCAT,
        help_text="UTAS campus/branch (same vocabulary as StaffProfile.branch).",
    )
    course_delivery_mode = models.CharField(
        max_length=16,
        choices=CourseDeliveryMode.choices,
        null=True,
        blank=True,
        default=None,
        help_text="Optional: Online, Offline, or Hybrid. Leave unset until populated manually.",
    )
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} — {self.title}"
