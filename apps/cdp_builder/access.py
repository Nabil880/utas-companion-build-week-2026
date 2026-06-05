from __future__ import annotations

from apps.cdp_builder.models import CDPDocument


def _normalized_emails_for_user(user) -> set[str]:
    emails: set[str] = set()
    if not user:
        return emails
    for value in [
        getattr(user, "email", ""),
        getattr(getattr(user, "staff_profile", None), "email", ""),
    ]:
        norm = (value or "").strip().casefold()
        if norm:
            emails.add(norm)
    return emails


def cdp_faculty_emails(doc: CDPDocument) -> set[str]:
    data = doc.data or {}
    faculty = data.get("faculty") or []
    out: set[str] = set()
    if not isinstance(faculty, list):
        return out
    for row in faculty:
        if not isinstance(row, dict):
            continue
        email = (row.get("email") or "").strip().casefold()
        if email:
            out.add(email)
    return out


def user_is_listed_in_cdp_faculty(user, doc: CDPDocument) -> bool:
    user_emails = _normalized_emails_for_user(user)
    if not user_emails:
        return False
    return bool(user_emails & cdp_faculty_emails(doc))


def user_may_access_approved_cdp(user, doc: CDPDocument) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if doc.owner_id == user.id:
        return True
    if doc.status != "APPROVED":
        return False
    return user_is_listed_in_cdp_faculty(user, doc)


def approved_cdps_visible_to_user(user):
    if not user or not getattr(user, "is_authenticated", False):
        return CDPDocument.objects.none()

    base_qs = CDPDocument.objects.filter(status="APPROVED").select_related("owner").order_by("-updated_at")
    docs = list(base_qs)
    visible_ids = [
        doc.id
        for doc in docs
        if user_may_access_approved_cdp(user, doc)
    ]
    if not visible_ids:
        return CDPDocument.objects.none()
    return CDPDocument.objects.filter(id__in=visible_ids).select_related("owner").order_by("-updated_at")


def user_may_run_cdp_approval_ai_review(user, doc: CDPDocument) -> bool:
    """
    True if the user may invoke the CDP PC approval AI review endpoint for ``doc``.

    **Phase AI-0 rule (narrow, workflow-aligned):**
    - Superusers may always run the review (support / validation).
    - Otherwise the user must be the assignee on an **active** ``CDP_APPROVAL_SIGN`` task
      (``TODO`` or ``DOING``) in the document's CDP approval workflow, with payload
      ``cdp_document_id`` matching this document.

    This intentionally does **not** treat HoU/HoD or catalog roles as approvers unless
    they hold the active ``CDP_APPROVAL_SIGN`` assignment (current product only creates a
    Program Coordinator approval task for this path). Extend here if multi-step approver
    AI is added later.
    """
    from apps.workflows.models import Task

    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    wf_id = doc.workflow_id
    if not wf_id:
        return False

    payloads = Task.objects.filter(
        workflow_id=wf_id,
        workflow__workflow_type="CDP_APPROVAL",
        task_type="CDP_APPROVAL_SIGN",
        assigned_to_id=user.id,
        status__in=("TODO", "DOING"),
    ).values_list("payload", flat=True)
    for payload in payloads:
        if (payload or {}).get("cdp_document_id") == doc.id:
            return True
    return False


def cdp_list_visible_to_user(user):
    if not user or not getattr(user, "is_authenticated", False):
        return []

    owned_docs = list(CDPDocument.objects.filter(owner=user).select_related("owner").order_by("-updated_at"))
    seen_ids = {doc.id for doc in owned_docs}
    visible = [
        {
            "doc": doc,
            "can_edit": True,
        }
        for doc in owned_docs
    ]

    faculty_docs = approved_cdps_visible_to_user(user)
    for doc in faculty_docs:
        if doc.id in seen_ids:
            continue
        visible.append(
            {
                "doc": doc,
                "can_edit": False,
            }
        )
        seen_ids.add(doc.id)

    visible.sort(key=lambda item: item["doc"].updated_at, reverse=True)
    return visible
