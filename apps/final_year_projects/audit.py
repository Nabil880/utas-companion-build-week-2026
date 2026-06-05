from __future__ import annotations

from django.contrib.auth import get_user_model

from apps.workflows.models import AuditLog

User = get_user_model()


def log_fyp(actor: User, action: str, entity_type: str, entity_id, before=None, after=None):
    AuditLog.objects.create(
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        before=before,
        after=after,
    )
