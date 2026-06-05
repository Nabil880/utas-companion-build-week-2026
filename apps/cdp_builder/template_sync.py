"""
Sync catalog CDPTemplate from approved CDP content (backend-only; not triggered by UI buttons).
"""
import copy

from apps.catalog.models import Course

from .cdp_data import merge_data_with_doc
from .models import CDPTemplate


def template_data_from_cdp_doc(doc):
    """
    JSON snapshot for CDPTemplate.data: same shape as CDPDocument.data,
    without per-instance sign-off / staff rows that should not carry into the next CDP.
    """
    merge_data_with_doc(doc)
    data = copy.deepcopy(doc.data or {})
    data["approved_by_user_id"] = ""
    data["approval"] = {}
    data["prepared_by"] = []
    data["faculty"] = []
    return data


def sync_course_template_from_approved_cdp(doc):
    """
    Upsert CDPTemplate for the catalog Course matching doc.course_code.
    Call only after the document is approved (status APPROVED) and saved.

    Returns the CDPTemplate instance, or None if skipped (not approved, missing code,
    or no matching Course in the catalog).
    """
    if doc.status != "APPROVED":
        return None
    code = (doc.course_code or "").strip()
    if not code:
        return None
    course = Course.objects.filter(code=code).first()
    if not course:
        return None

    template_data = template_data_from_cdp_doc(doc)
    rev = doc.revision or 0
    revision_label = f"Revision {rev}" if rev else ""

    tpl, _created = CDPTemplate.objects.update_or_create(
        course=course,
        defaults={
            "title": (doc.course_title or course.title or "")[:255],
            "revision_label": revision_label[:64],
            "data": template_data,
            "source": "APPROVED_CDP",
            "active": True,
        },
    )
    return tpl
