"""
CDP edit: catalog-derived sections (1, 3, 4, 5) are superuser-editable only; UI + POST enforcement.
"""

import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.cdp_builder.cdp_data import default_cdp_data, merge_data_with_doc
from apps.cdp_builder.models import CDPDocument

User = get_user_model()

_WEEKLY_ROW = {
    "topic": "Week topic",
    "contact_hours": "",
    "week_no": "1",
    "clos_covered": "",
    "gas_covered": "",
    "methods": "",
    "assessment_methods": "",
}


def _build_save_post(doc, **overrides):
    """Mirror CDP save POST shape for parse_cdp_post."""
    merge_data_with_doc(doc)
    d = doc.data
    course_type = d.get("course_type") or []
    if not isinstance(course_type, list):
        course_type = [course_type] if course_type else []

    objs = d.get("course_objectives") or []
    if not objs:
        objs = [""]
    clos = d.get("clos") or []
    if not clos:
        clos = [""]
    clos_str = [c if isinstance(c, str) else (c.get("description") or c.get("code") or "") for c in clos]

    data = {
        "course_code": doc.course_code,
        "course_title": doc.course_title,
        "academic_year": doc.academic_year,
        "credit_hours": str(d.get("credit_hours") or ""),
        "course_level": d.get("course_level") or "",
        "contact_hours_total": str(d.get("contact_hours_total") or ""),
        "contact_hours_theory": str(d.get("contact_hours_theory") or ""),
        "contact_hours_practical": str(d.get("contact_hours_practical") or ""),
        "semester_term": d.get("semester_term") or "Fall",
        "passing_grade": d.get("passing_grade") or "",
        "prerequisites": d.get("prerequisites") or "",
        "course_description": d.get("course_description") or "",
        "references_textbooks": d.get("references_textbooks") or "",
        "references_books": d.get("references_books") or "",
        "references_web": d.get("references_web") or "",
        "references_software": d.get("references_software") or "",
        "references_hardware": d.get("references_hardware") or "",
        "approved_by_user_id": str(d.get("approved_by_user_id") or ""),
        "faculty_json": json.dumps(d.get("faculty") or []),
        "weekly_theory_json": json.dumps(d.get("weekly_theory") or []),
        "weekly_practical_json": json.dumps(d.get("weekly_practical") or []),
        "assessments_theory_json": json.dumps(d.get("assessments_theory") or []),
        "assessments_practical_json": json.dumps(d.get("assessments_practical") or []),
        "prepared_by_json": json.dumps(d.get("prepared_by") or []),
        "course_type": course_type,
        "course_objectives": objs,
        "course_clos": clos_str,
    }
    data.update(overrides)
    return data


class CDPCatalogEditLockTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(
            username="cdp_staff_lock",
            email="staff_lock@example.com",
            password="pw-staff-lock",
        )
        self.superuser = User.objects.create_superuser(
            username="cdp_super_lock",
            email="super_lock@example.com",
            password="pw-super-lock",
        )
        base = default_cdp_data()
        base.update({
            "credit_hours": "3",
            "course_level": "Diploma FY",
            "contact_hours_theory": "2",
            "contact_hours_practical": "2",
            "semester_term": "Fall",
            "passing_grade": "C",
            "prerequisites": "PREREQ1",
            "course_type": ["Core"],
            "course_description": "ORIGINAL_DESCRIPTION",
            "course_objectives": ["Obj A", "Obj B"],
            "clos": ["CLO alpha", "CLO beta"],
            "weekly_theory": [_WEEKLY_ROW.copy()],
            "weekly_practical": [],
        })
        self.doc_staff = CDPDocument.objects.create(
            owner=self.staff,
            course_code="LOCK1",
            course_title="Original Title",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data=base,
        )
        self.doc_super = CDPDocument.objects.create(
            owner=self.superuser,
            course_code="LOCK2",
            course_title="Super Title",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data=json.loads(json.dumps(base)),
        )

    def test_staff_get_shows_lock_messaging_and_hides_catalog_controls(self):
        self.client.login(username="cdp_staff_lock", password="pw-staff-lock")
        r = self.client.get(reverse("cdp_edit", args=[self.doc_staff.id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "maintained from the course catalog")
        self.assertContains(r, "(You need to update this if required)")
        self.assertNotContains(r, "Pick Course")

    def test_superuser_get_shows_course_picker_and_no_catalog_lock_banner_in_section1(self):
        self.client.login(username="cdp_super_lock", password="pw-super-lock")
        r = self.client.get(reverse("cdp_edit", args=[self.doc_super.id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Pick Course")
        self.assertNotContains(r, "maintained from the course catalog")

    def test_staff_post_cannot_change_locked_section1_fields(self):
        self.client.login(username="cdp_staff_lock", password="pw-staff-lock")
        post = _build_save_post(self.doc_staff)
        post["course_code"] = "HACK"
        post["course_title"] = "Hacked Title"
        post["credit_hours"] = "99"
        self.client.post(reverse("cdp_edit", args=[self.doc_staff.id]), post)
        self.doc_staff.refresh_from_db()
        self.assertEqual(self.doc_staff.course_code, "LOCK1")
        self.assertEqual(self.doc_staff.course_title, "Original Title")
        self.assertEqual(self.doc_staff.data.get("credit_hours"), "3")

    def test_staff_post_cannot_change_course_description(self):
        self.client.login(username="cdp_staff_lock", password="pw-staff-lock")
        post = _build_save_post(self.doc_staff)
        post["course_description"] = "HACKED DESC"
        self.client.post(reverse("cdp_edit", args=[self.doc_staff.id]), post)
        self.doc_staff.refresh_from_db()
        self.assertEqual(self.doc_staff.data.get("course_description"), "ORIGINAL_DESCRIPTION")

    def test_staff_post_cannot_change_objectives_or_clos(self):
        self.client.login(username="cdp_staff_lock", password="pw-staff-lock")
        post = _build_save_post(self.doc_staff)
        post["course_objectives"] = ["X", "Y", "Z"]
        post["course_clos"] = ["bad", "bad2"]
        self.client.post(reverse("cdp_edit", args=[self.doc_staff.id]), post)
        self.doc_staff.refresh_from_db()
        self.assertEqual(self.doc_staff.data.get("course_objectives"), ["Obj A", "Obj B"])
        self.assertEqual(self.doc_staff.data.get("clos"), ["CLO alpha", "CLO beta"])

    def test_staff_can_update_weekly_theory_and_revision_increments(self):
        self.client.login(username="cdp_staff_lock", password="pw-staff-lock")
        rev0 = self.doc_staff.revision
        new_row = _WEEKLY_ROW.copy()
        new_row["topic"] = "Updated week topic"
        post = _build_save_post(self.doc_staff)
        post["weekly_theory_json"] = json.dumps([new_row])
        self.client.post(reverse("cdp_edit", args=[self.doc_staff.id]), post)
        self.doc_staff.refresh_from_db()
        self.assertEqual(self.doc_staff.revision, rev0 + 1)
        self.assertEqual(self.doc_staff.data.get("weekly_theory")[0].get("topic"), "Updated week topic")

    def test_superuser_can_change_locked_fields_via_post(self):
        self.client.login(username="cdp_super_lock", password="pw-super-lock")
        post = _build_save_post(self.doc_super)
        post["course_code"] = "LOCK2X"
        post["course_title"] = "New Super Title"
        post["course_description"] = "New desc"
        post["course_objectives"] = ["Only one"]
        post["course_clos"] = ["CLO single"]
        self.client.post(reverse("cdp_edit", args=[self.doc_super.id]), post)
        self.doc_super.refresh_from_db()
        self.assertEqual(self.doc_super.course_code, "LOCK2X")
        self.assertEqual(self.doc_super.course_title, "New Super Title")
        self.assertEqual(self.doc_super.data.get("course_description"), "New desc")
        self.assertEqual(self.doc_super.data.get("course_objectives"), ["Only one"])
        self.assertEqual(self.doc_super.data.get("clos"), ["CLO single"])


class CDPCatalogEditPageLoadsTests(TestCase):
    def test_edit_page_loads_for_owner(self):
        user = User.objects.create_user(username="cdp_owner", email="o@e.com", password="pw-o")
        d = CDPDocument.objects.create(
            owner=user,
            course_code="LOAD1",
            course_title="T",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data=default_cdp_data(),
        )
        self.client.login(username="cdp_owner", password="pw-o")
        r = self.client.get(reverse("cdp_edit", args=[d.id]))
        self.assertEqual(r.status_code, 200)
