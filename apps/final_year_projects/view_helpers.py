"""Shared FYP view helpers (kept separate from views.py for safe autoreload)."""

from __future__ import annotations

from django.core.exceptions import PermissionDenied
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404

from apps.accounts.role_policy import user_may_use_final_year_projects

from . import permissions as perm
from .models import FYPProjectWorkspace


def _guard_entry(user):
    if not user_may_use_final_year_projects(user):
        raise PermissionDenied("You do not have access to Final Year Projects.")


def _get_scoped_workspace(request, workspace_pk: int):
    workspace = get_object_or_404(
        FYPProjectWorkspace.objects.select_related(
            "proposal",
            "template",
            "unit_cycle",
            "supervisor",
            "supervisor__staff_profile",
        ).prefetch_related("proposal__students"),
        pk=workspace_pk,
    )
    if not perm.user_may_view_project_workspace(request.user, workspace):
        return workspace, HttpResponseForbidden("You cannot view this workspace.")
    return workspace, None
