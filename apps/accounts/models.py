from django.db import models
from django.contrib.auth.models import User
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from pathlib import Path

from .utas_branches import UtasBranch


def user_saved_signature_upload_to(instance, filename):
    suffix = Path(filename).suffix.lower() or ".png"
    if suffix not in (".png", ".jpg", ".jpeg"):
        suffix = ".png"
    stamp = timezone.now().strftime("%Y/%m")
    return f"user_saved_signatures/{stamp}/user_{instance.user_id}{suffix}"


class Role(models.Model):
    key = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=128)

    def __str__(self):
        return self.name


class UserRole(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    role = models.ForeignKey(Role, on_delete=models.CASCADE)

    class Meta:
        unique_together = ("user", "role")

    def __str__(self):
        return f"{self.user.email} -> {self.role.key}"


class StaffProfile(models.Model):
    """
    Staff (lecturer) profile from config import. One per user.
    Role drives app logic (PC/HoU/HoD); sync from config or set in admin.
    Branch is the UTAS campus; defaults to Muscat for current Engineering rollout.
    initial_code = first-login code from config; once user sets a password it's no longer required.
    """
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="staff_profile",
    )
    name = models.CharField(max_length=255)
    email = models.EmailField()
    unit = models.CharField(max_length=255, blank=True)
    designation = models.CharField(max_length=128, blank=True)
    department = models.CharField(
        max_length=255,
        blank=True,
        help_text='Canonical name, e.g. "Engineering & Technology" (see admin dropdowns).',
    )
    branch = models.CharField(
        max_length=32,
        choices=UtasBranch.choices,
        default=UtasBranch.MUSCAT,
        help_text="UTAS campus/branch",
    )
    specialization = models.CharField(max_length=128, blank=True, help_text="e.g. Computer Engineering; used for PC audit scope")
    office = models.CharField(max_length=128, blank=True, help_text="Room/office from config")
    extension = models.CharField(max_length=64, blank=True, help_text="Office extension from config")
    mobile_number = models.CharField(
        max_length=30,
        blank=True,
        help_text="Optional mobile/contact number for official forms and modules.",
    )
    role = models.ForeignKey(
        Role,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_profiles",
        help_text="Program Coordinator, Head of Unit, etc.; used for audit dashboard and permissions",
    )
    initial_code = models.CharField(max_length=128, blank=True, help_text="First-login code from config; empty = no password until they set one")
    signature_image = models.ImageField(
        upload_to="staff_signatures/",
        blank=True,
        null=True,
        help_text="Optional image used in Course Grade Analysis DOCX when this staff member signs (PNG/JPEG recommended).",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.email})"


COMMITTEE_SCOPE_LEVEL_CHOICES = [
    ("UNIT", "Unit"),
    ("DEPARTMENT", "Department"),
    ("COLLEGE", "College"),
    ("BRANCH", "Branch"),
]


class CommitteeDefinition(models.Model):
    KIND_COMMITTEE = "COMMITTEE"
    KIND_COORDINATOR = "COORDINATOR"
    KIND_LAB_INCHARGE = "LAB_INCHARGE"
    KIND_CHOICES = [
        (KIND_COMMITTEE, "Committee"),
        (KIND_COORDINATOR, "Coordinator"),
        (KIND_LAB_INCHARGE, "Lab in-charge"),
    ]

    key = models.CharField(max_length=64, unique=True)
    display_name = models.CharField(max_length=255)
    definition_kind = models.CharField(max_length=16, choices=KIND_CHOICES)
    default_scope_level = models.CharField(
        max_length=16,
        choices=COMMITTEE_SCOPE_LEVEL_CHOICES,
        default="UNIT",
    )
    aliases = models.JSONField(default=list, blank=True)
    active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "display_name", "key"]

    def __str__(self):
        return f"{self.display_name} ({self.key})"


class Committee(models.Model):
    SCOPE_LEVEL_CHOICES = COMMITTEE_SCOPE_LEVEL_CHOICES

    name = models.CharField(max_length=128)
    definition = models.ForeignKey(
        CommitteeDefinition,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="committees",
    )
    scope_level = models.CharField(max_length=16, choices=SCOPE_LEVEL_CHOICES)
    branch = models.CharField(max_length=32, blank=True)
    unit = models.CharField(max_length=255, blank=True)
    department = models.CharField(max_length=255, blank=True)
    active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_committees",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["scope_level", "name", "branch", "unit", "department"]
        unique_together = ("name", "scope_level", "branch", "unit", "department")
        indexes = [
            models.Index(fields=["definition", "branch", "unit", "department"]),
        ]

    def __str__(self):
        scope = self.get_scope_level_display()
        parts = [scope]
        if self.branch:
            parts.append(self.branch)
        if self.unit:
            parts.append(self.unit)
        if self.department:
            parts.append(self.department)
        return f"{self.name} ({' · '.join(parts)})"


class CommitteeMembership(models.Model):
    ROLE_CHOICES = [
        ("MEMBER", "Member"),
        ("HEAD", "Head"),
    ]

    committee = models.ForeignKey(
        Committee,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    staff_profile = models.ForeignKey(
        StaffProfile,
        on_delete=models.CASCADE,
        related_name="committee_memberships",
    )
    role = models.CharField(max_length=16, choices=ROLE_CHOICES, default="MEMBER")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["committee__name", "role", "staff_profile__name"]
        unique_together = ("committee", "staff_profile")

    def __str__(self):
        return f"{self.staff_profile.name} -> {self.committee.name} ({self.role})"


class UserSavedSignature(models.Model):
    SOURCE_UPLOADED = "UPLOADED"
    SOURCE_DRAWN = "DRAWN"
    SOURCE_CHOICES = [
        (SOURCE_UPLOADED, "Uploaded"),
        (SOURCE_DRAWN, "Drawn"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="saved_signatures",
    )
    signature_image = models.ImageField(upload_to=user_saved_signature_upload_to)
    source_type = models.CharField(max_length=16, choices=SOURCE_CHOICES)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="saved_signatures_created",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="saved_signatures_updated",
    )

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user"],
                condition=Q(is_active=True),
                name="accounts_unique_active_saved_signature_per_user",
            )
        ]

    def __str__(self):
        state = "active" if self.is_active else "inactive"
        return f"Saved signature ({state}) for user {self.user_id}"
