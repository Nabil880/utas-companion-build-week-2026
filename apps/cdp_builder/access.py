from __future__ import annotations

from django.contrib.auth.models import User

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


def _user_matches_cdp_staff_row(user, row: dict) -> bool:
    if not isinstance(row, dict):
        return False
    staff_user_id = str(row.get("staff_user_id") or "").strip()
    if staff_user_id and staff_user_id == str(user.id):
        return True
    email = (row.get("email") or "").strip().casefold()
    if email and email in _normalized_emails_for_user(user):
        return True
    return False


def _faculty_row_has_schedule(row: dict) -> bool:
    schedule = row.get("schedule") or []
    if not isinstance(schedule, list) or not schedule:
        return False
    for entry in schedule:
        if not isinstance(entry, dict):
            continue
        if (entry.get("section") or "").strip():
            return True
        if (entry.get("days") or "").strip() or (entry.get("time") or "").strip():
            return True
    return False


def get_cdp_coordinator(cdp: CDPDocument) -> User | None:
    return cdp.owner


def get_cdp_scheduled_teaching_staff(cdp: CDPDocument) -> list[dict]:
    """Faculty rows with schedule/section assignment (teaching staff, not signature-only)."""
    data = cdp.data or {}
    faculty = data.get("faculty") or []
    if not isinstance(faculty, list):
        return []
    return [row for row in faculty if isinstance(row, dict) and _faculty_row_has_schedule(row)]


def get_cdp_signature_staff(cdp: CDPDocument) -> list[dict]:
    """Prepared/agreed-by signers from JSON; excludes the document owner/coordinator."""
    data = cdp.data or {}
    rows = data.get("prepared_by") or []
    if not isinstance(rows, list):
        return []
    owner_id = str(cdp.owner_id or "")
    out: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("staff_user_id") or "").strip() == owner_id:
            continue
        out.append(row)
    return out


def user_is_listed_in_cdp_faculty(user, doc: CDPDocument) -> bool:
    user_emails = _normalized_emails_for_user(user)
    if not user_emails:
        return False
    return bool(user_emails & cdp_faculty_emails(doc))


def user_is_scheduled_teaching_staff(user, doc: CDPDocument) -> bool:
    for row in get_cdp_scheduled_teaching_staff(doc):
        if _user_matches_cdp_staff_row(user, row):
            return True
    return False


def user_is_cdp_signature_staff(user, doc: CDPDocument) -> bool:
    uid = str(user.id)
    for row in get_cdp_signature_staff(doc):
        if str(row.get("staff_user_id") or "").strip() == uid:
            return True
    return doc.signoffs.filter(
        assigned_to_id=user.id,
        signoff_key__startswith="PREPARED_BY_",
    ).exclude(signoff_key="PREPARED_BY_1").exists()


def user_can_view_approved_cdp(user, doc: CDPDocument) -> bool:
    """
    CDP Builder read-only visibility for approved CDPs.

    Coordinator, scheduled teaching staff, or prepared/agreed-by signature staff.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if doc.owner_id == user.id:
        return True
    if doc.status != "APPROVED":
        return False
    if user_is_scheduled_teaching_staff(user, doc):
        return True
    if user_is_cdp_signature_staff(user, doc):
        return True
    return False


def user_can_download_approved_cdp_exports(user, doc: CDPDocument) -> bool:
    """Approved DOCX / approved JSON download inside CDP Builder."""
    if doc.status != "APPROVED":
        return False
    return user_can_view_approved_cdp(user, doc)


def user_can_use_cdp_for_exam_moderation(user, doc: CDPDocument) -> bool:
    """Exam Moderation: approved CDP coordinator/owner only."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if doc.status != "APPROVED":
        return False
    return doc.owner_id == user.id


def approved_cdps_for_exam_moderation(user):
    """Approved CDPs the user may use to start Exam Moderation (coordinator/owner only)."""
    if not user or not getattr(user, "is_authenticated", False):
        return CDPDocument.objects.none()

    base_qs = CDPDocument.objects.filter(status="APPROVED").select_related("owner").order_by("-updated_at")
    visible_ids = [doc.id for doc in base_qs if user_can_use_cdp_for_exam_moderation(user, doc)]
    if not visible_ids:
        return CDPDocument.objects.none()
    return CDPDocument.objects.filter(id__in=visible_ids).select_related("owner").order_by("-updated_at")


def user_can_use_cdp_for_course_audit(user, doc: CDPDocument) -> bool:
    """Course Audit: approved CDP coordinator/owner only."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if doc.status != "APPROVED":
        return False
    return doc.owner_id == user.id


def approved_cdps_for_course_audit(user):
    """Approved CDPs the user may use to start Course Audit (coordinator/owner only)."""
    if not user or not getattr(user, "is_authenticated", False):
        return CDPDocument.objects.none()

    base_qs = CDPDocument.objects.filter(status="APPROVED").select_related("owner").order_by("-updated_at")
    visible_ids = [doc.id for doc in base_qs if user_can_use_cdp_for_course_audit(user, doc)]
    if not visible_ids:
        return CDPDocument.objects.none()
    return CDPDocument.objects.filter(id__in=visible_ids).select_related("owner").order_by("-updated_at")


def user_can_use_cdp_for_course_grade_analysis(user, doc: CDPDocument) -> bool:
    """
    Course Grade Analysis: approved CDP coordinator/owner or scheduled teaching staff.

    Signature-only staff and read-only CDP viewers are excluded.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if doc.status != "APPROVED":
        return False
    if doc.owner_id == user.id:
        return True
    return user_is_scheduled_teaching_staff(user, doc)


def approved_cdps_for_course_grade_analysis(user):
    """Approved CDPs the user may use to start Course Grade Analysis."""
    if not user or not getattr(user, "is_authenticated", False):
        return CDPDocument.objects.none()

    base_qs = CDPDocument.objects.filter(status="APPROVED").select_related("owner").order_by("-updated_at")
    visible_ids = [doc.id for doc in base_qs if user_can_use_cdp_for_course_grade_analysis(user, doc)]
    if not visible_ids:
        return CDPDocument.objects.none()
    return CDPDocument.objects.filter(id__in=visible_ids).select_related("owner").order_by("-updated_at")


def user_may_access_approved_cdp(user, doc: CDPDocument) -> bool:
    """
    Legacy approved-CDP access (owner or faculty email match).

    Retained for Observatory and other read paths; not used for cross-module CDP usage.
    """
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


def approved_cdps_for_cdp_builder(user):
    """Approved CDPs the user may view read-only in CDP Builder (excludes owned docs)."""
    if not user or not getattr(user, "is_authenticated", False):
        return CDPDocument.objects.none()

    base_qs = (
        CDPDocument.objects.filter(status="APPROVED")
        .exclude(owner=user)
        .select_related("owner")
        .order_by("-updated_at")
    )
    visible_ids = [doc.id for doc in base_qs if user_can_view_approved_cdp(user, doc)]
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
            "can_download_exports": doc.status == "APPROVED",
        }
        for doc in owned_docs
    ]

    attached_docs = approved_cdps_for_cdp_builder(user)
    for doc in attached_docs:
        if doc.id in seen_ids:
            continue
        visible.append(
            {
                "doc": doc,
                "can_edit": False,
                "can_download_exports": True,
            }
        )
        seen_ids.add(doc.id)

    visible.sort(key=lambda item: item["doc"].updated_at, reverse=True)
    return visible
