from __future__ import annotations

from django.contrib.auth import get_user_model

from apps.workflows.audit_log import create_audit_log

User = get_user_model()


def log_fyp(actor: User, action: str, entity_type: str, entity_id, before=None, after=None):
    return create_audit_log(
        actor,
        action,
        entity_type,
        entity_id,
        before=before,
        after=after,
    )
