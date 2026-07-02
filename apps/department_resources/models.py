from __future__ import annotations

import os
from datetime import datetime

from django.conf import settings
from django.db import models

from apps.accounts.utas_branches import UtasBranch


def department_resource_upload_to(_instance, filename: str) -> str:
    now = datetime.now()
    base_name = os.path.basename(filename or "document")
    return f"department_resources/{now:%Y/%m}/{base_name}"


class DepartmentResourceSection(models.Model):
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    branch = models.CharField(
        max_length=32,
        choices=UtasBranch.choices,
        blank=True,
        default="",
        db_index=True,
    )
    sort_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_department_resource_sections",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "title", "id"]

    def __str__(self) -> str:
        return self.title


class DepartmentResourceDocument(models.Model):
    section = models.ForeignKey(
        DepartmentResourceSection,
        on_delete=models.CASCADE,
        related_name="documents",
    )
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    file = models.FileField(upload_to=department_resource_upload_to, max_length=512)
    original_filename = models.CharField(max_length=255, blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_department_resource_documents",
    )
    sort_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "title", "id"]

    def __str__(self) -> str:
        return self.title

    def save(self, *args, **kwargs):
        if self.file and not self.original_filename:
            self.original_filename = os.path.basename(str(self.file.name))[:255]
        super().save(*args, **kwargs)

