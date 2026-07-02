from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.accounts.utas_branches import UtasBranch


class CertificateRequest(models.Model):
    """Formal certificate / appreciation request — draft → HoU → HoD workflow; DOCX outputs (Phase 3B)."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        SUBMITTED_TO_HOU = "SUBMITTED_TO_HOU", "Submitted to Head of Unit"
        RETURNED_BY_HOU = "RETURNED_BY_HOU", "Returned by Head of Unit"
        HOU_APPROVED_PENDING_HOD = (
            "HOU_APPROVED_PENDING_HOD",
            "Head of Unit approved — pending Head of Department",
        )
        RETURNED_BY_HOD = "RETURNED_BY_HOD", "Returned by Head of Department"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    class CertificateType(models.TextChoices):
        APPRECIATION = "APPRECIATION", "Appreciation"
        PARTICIPATION = "PARTICIPATION", "Participation"

    class Category(models.TextChoices):
        GUEST_SPEAKER = "GUEST_SPEAKER", "Guest Speaker"
        WORKSHOP_FACILITATOR = "WORKSHOP_FACILITATOR", "Workshop Facilitator"
        SEMINAR_SPEAKER = "SEMINAR_SPEAKER", "Seminar Speaker"
        INDUSTRY_VISIT = "INDUSTRY_VISIT", "Industry Visit / Company Support"
        SPONSORSHIP = "SPONSORSHIP", "Sponsorship / Event Support"
        PROGRAM_COORDINATION = "PROGRAM_COORDINATION", "Program Coordination / Service"
        EVENT_PARTICIPATION = "EVENT_PARTICIPATION", "Event Participation"
        EVENT_ORGANIZATION = "EVENT_ORGANIZATION", "Event Organization"
        PROJECT_EXHIBITION = "PROJECT_EXHIBITION", "Project Exhibition"
        BEST_PROJECT = "BEST_PROJECT", "Best Project"

    class AcademicLevel(models.TextChoices):
        BACHELOR = "BACHELOR", "Bachelor"
        ADVANCED_DIPLOMA = "ADVANCED_DIPLOMA", "Advanced Diploma"
        MASTER = "MASTER", "Master"
        OTHER = "OTHER", "Other"

    class Semester(models.TextChoices):
        SEMESTER_1 = "SEMESTER_1", "Semester 1"
        SEMESTER_2 = "SEMESTER_2", "Semester 2"
        SUMMER = "SUMMER", "Summer"

    reference_number = models.CharField(
        max_length=32,
        unique=True,
        editable=False,
        null=True,
        blank=True,
        db_index=True,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="certificate_requests_created",
    )
    unit_snapshot = models.CharField(max_length=255, blank=True)
    department_snapshot = models.CharField(max_length=255, blank=True)
    branch_snapshot = models.CharField(
        max_length=32,
        choices=UtasBranch.choices,
        blank=True,
        default="",
        db_index=True,
    )
    status = models.CharField(
        max_length=40,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    certificate_type = models.CharField(
        max_length=32,
        choices=CertificateType.choices,
        blank=True,
    )
    category = models.CharField(
        max_length=40,
        choices=Category.choices,
        blank=True,
    )
    activity_type = models.CharField(
        max_length=255,
        blank=True,
        help_text="Optional free-text activity detail when category alone is not enough.",
    )
    event_name = models.CharField(max_length=255, blank=True)
    event_date = models.DateField(null=True, blank=True)
    certificate_date = models.DateField(null=True, blank=True)
    academic_year = models.CharField(max_length=32, blank=True)
    semester = models.CharField(
        max_length=20,
        choices=Semester.choices,
        blank=True,
    )
    academic_level = models.CharField(
        max_length=24,
        choices=AcademicLevel.choices,
        blank=True,
    )
    specialization = models.CharField(max_length=255, blank=True)
    project_title = models.CharField(max_length=255, blank=True)
    lecture_or_topic_title = models.CharField(max_length=255, blank=True)
    external_organization = models.CharField(max_length=255, blank=True)
    supporting_evidence = models.FileField(
        upload_to="certificates/supporting_evidence/%Y/%m/",
        max_length=512,
        blank=True,
        null=True,
    )
    current_assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="certificate_requests_assigned",
    )
    hou_reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="certificate_requests_hou_review",
    )
    hod_reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="certificate_requests_hod_review",
    )
    hou_approved_at = models.DateTimeField(null=True, blank=True)
    hod_approved_at = models.DateTimeField(null=True, blank=True)
    hou_signature_image = models.ImageField(
        upload_to="certificates/signatures/",
        blank=True,
        null=True,
        help_text="Snapshot of HoU signature at unit approval.",
    )
    hod_signature_image = models.ImageField(
        upload_to="certificates/signatures/",
        blank=True,
        null=True,
        help_text="Snapshot of HoD signature at department approval.",
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    preview_pdf = models.FileField(
        upload_to="certificates/preview/%Y/%m/",
        max_length=512,
        blank=True,
        null=True,
        help_text="Legacy PDF preview slot; Phase 3B uses preview_docx for Word output.",
    )
    final_pdf = models.FileField(
        upload_to="certificates/final/%Y/%m/",
        max_length=512,
        blank=True,
        null=True,
        help_text="Legacy PDF final slot; Phase 3B uses final_docx for Word output.",
    )
    preview_docx = models.FileField(
        upload_to="certificates/generated/preview/%Y/%m/",
        max_length=512,
        blank=True,
        null=True,
        help_text="Generated preview certificate (.docx).",
    )
    final_docx = models.FileField(
        upload_to="certificates/generated/final/%Y/%m/",
        max_length=512,
        blank=True,
        null=True,
        help_text="Generated final certificate (.docx); only for COMPLETED requests.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        if self.reference_number:
            return f"{self.reference_number} ({self.get_status_display()})"
        return f"Certificate request #{self.pk or ''} ({self.get_status_display()})"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.reference_number:
            rn = f"CR-{timezone.now().year}-{self.pk:06d}"
            CertificateRequest.objects.filter(pk=self.pk).update(reference_number=rn)
            self.reference_number = rn


class CertificateRecipient(models.Model):
    class RecipientType(models.TextChoices):
        STUDENT = "STUDENT", "Student"
        STAFF = "STAFF", "Staff"
        EXTERNAL_GUEST = "EXTERNAL_GUEST", "External Guest"
        ORGANIZATION = "ORGANIZATION", "Organization"
        GROUP = "GROUP", "Group"

    class TitlePrefix(models.TextChoices):
        MR = "MR", "Mr."
        MS = "MS", "Ms."
        DR = "DR", "Dr."
        ENG = "ENG", "Eng."
        PROF = "PROF", "Prof."
        NONE = "NONE", "None"

    class PronounStyle(models.TextChoices):
        HIS = "HIS", "his"
        HER = "HER", "her"
        THEIR = "THEIR", "their"

    request = models.ForeignKey(
        CertificateRequest,
        on_delete=models.CASCADE,
        related_name="recipients",
    )
    recipient_type = models.CharField(
        max_length=32,
        choices=RecipientType.choices,
        blank=True,
    )
    title_prefix = models.CharField(
        max_length=16,
        choices=TitlePrefix.choices,
        blank=True,
    )
    full_name = models.CharField(max_length=255, blank=True)
    designation = models.CharField(max_length=255, blank=True)
    organization = models.CharField(max_length=255, blank=True)
    pronoun_style = models.CharField(
        max_length=16,
        choices=PronounStyle.choices,
        blank=True,
    )
    role_in_activity = models.CharField(max_length=255, blank=True)
    display_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["display_order", "pk"]

    def __str__(self):
        return self.full_name or f"Recipient #{self.pk}"


class CertificateActionLog(models.Model):
    request = models.ForeignKey(
        CertificateRequest,
        on_delete=models.CASCADE,
        related_name="action_logs",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="certificate_action_logs",
    )
    action = models.CharField(max_length=64)
    from_status = models.CharField(max_length=40, blank=True)
    to_status = models.CharField(max_length=40, blank=True)
    remarks = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-timestamp"]

    def __str__(self):
        return f"{self.action} ({self.timestamp})"
