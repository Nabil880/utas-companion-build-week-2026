import hashlib
import mimetypes
from pathlib import Path

from django.db import models
from django.contrib.auth.models import User


def artifact_upload_to(instance, filename):
    """Generate upload path: artifacts/{artifact_type}/{sha256[:2]}/{sha256[2:4]}/{filename}"""
    # We'll compute sha256 in save(), so for now use a placeholder
    # The actual path will be set after file is saved
    return f"artifacts/{instance.artifact_type or 'unknown'}/{filename}"


class Artifact(models.Model):
    artifact_type = models.CharField(max_length=64)
    workflow = models.ForeignKey(
        "workflows.WorkflowInstance",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="artifacts"
    )
    uploaded_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="uploaded_artifacts"
    )
    file = models.FileField(upload_to=artifact_upload_to, max_length=512)
    sha256 = models.CharField(max_length=64, blank=True)
    size_bytes = models.BigIntegerField(default=0)
    mime_type = models.CharField(max_length=120, blank=True)
    original_name = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.artifact_type} - {self.original_name or self.file.name}"

    def _compute_file_properties(self):
        """Compute sha256, size_bytes, and mime_type from the file."""
        if not self.file:
            return

        try:
            # Read file content
            self.file.seek(0)
            content = self.file.read()
            self.file.seek(0)  # Reset to beginning

            # Compute SHA256
            sha256_hash = hashlib.sha256(content).hexdigest()
            self.sha256 = sha256_hash

            # Get file size
            self.size_bytes = len(content)

            # Detect MIME type
            if self.original_name:
                mime_type, _ = mimetypes.guess_type(self.original_name)
                if mime_type:
                    self.mime_type = mime_type
                else:
                    self.mime_type = "application/octet-stream"
            else:
                self.mime_type = "application/octet-stream"

        except Exception as e:
            # If computation fails, set defaults
            self.sha256 = ""
            self.size_bytes = 0
            self.mime_type = "application/octet-stream"

    def save(self, *args, **kwargs):
        # Store original_name if not set and file is provided
        if self.file and not self.original_name:
            raw = self.file.name.split("/")[-1] if "/" in self.file.name else self.file.name
            self.original_name = Path(str(raw).replace("\\", "/")).name

        if self.original_name:
            self.original_name = self.original_name[:255]

        # Compute file properties before saving (only if file exists and properties not set)
        if self.file and (not self.sha256 or not self.size_bytes):
            self._compute_file_properties()

        super().save(*args, **kwargs)
