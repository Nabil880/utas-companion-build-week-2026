from django.db import models
from django.contrib.auth.models import User

from .utas_branches import UtasBranch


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


class Committee(models.Model):
    SCOPE_LEVEL_CHOICES = [
        ("UNIT", "Unit"),
        ("DEPARTMENT", "Department"),
        ("COLLEGE", "College"),
        ("BRANCH", "Branch"),
    ]

    name = models.CharField(max_length=128)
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
