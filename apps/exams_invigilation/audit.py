from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser

from apps.workflows.models import AuditLog


def log_invigilation(
    actor: AbstractBaseUser,
    action: str,
    entity_type: str,
    entity_id,
    *,
    before=None,
    after=None,
) -> AuditLog:
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        before=before,
        after=after,
    )
