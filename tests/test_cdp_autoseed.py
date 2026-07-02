"""
CDP edit: auto-seed current user into Faculty / Prepared & Agreed By when empty;
branch on prepared_by is derived from StaffProfile on save.
"""

import json
import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.cdp_builder.cdp_data import (
    default_cdp_data,
    merge_data_with_doc,
    resolve_prepared_by_branches_from_staff,
)
from apps.cdp_builder.models import CDPDocument

User = get_user_model()


def _doc_data_from_edit_response(response):
    html = response.content.decode()
    m = re.search(
        r'<script id="doc-data"[^>]*type="application/json">\s*(.*?)\s*</script>',
        html,
        re.DOTALL,
    )
    if not m:
        m = re.search(r'<script id="doc-data"[^>]*>(.*?)</script>', html, re.DOTALL)
    assert m, "doc-data script not found"
    return json.loads(m.group(1))


class CDPAutoseedGetTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="cdp_seed_u",
            email="cdp_seed_u@example.com",
            password="pw-seed-cdp",
        )
        self.profile = StaffProfile.objects.create(
            user=self.user,
            name="Seed Faculty Name",
            email=self.user.email,
            office="R-101",
            extension="5555",
            branch=UtasBranch.SOHAR,
        )

    def test_empty_cdp_seeds_creator_into_faculty_and_prepared_by(self):
        doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="SEED1",
            course_title="Seed Course",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            branch=UtasBranch.SOHAR,
            data=default_cdp_data(),
        )
        self.client.login(username="cdp_seed_u", password="pw-seed-cdp")
        r = self.client.get(reverse("cdp_edit", args=[doc.id]))
        self.assertEqual(r.status_code, 200)
        payload = _doc_data_from_edit_response(r)
        fac = payload.get("faculty") or []
        self.assertEqual(len(fac), 1)
        self.assertEqual(fac[0].get("name"), "Seed Faculty Name")
        self.assertEqual(fac[0].get("email"), self.user.email)
        self.assertEqual(fac[0].get("room_no"), "R-101")
        self.assertEqual(fac[0].get("office_extension"), "5555")
        self.assertEqual(fac[0].get("staff"), "Seed Faculty Name")
        pb = payload.get("prepared_by") or []
        # Owner signs separately on the edit page; prepared_by lists additional signers only.
        self.assertEqual(len(pb), 0)
        html = r.content.decode()
        self.assertIn("Seed Faculty Name", html)
        self.assertIn(f"Branch: {UtasBranch.SOHAR}", html)

    def test_existing_faculty_not_overwritten_on_get(self):
        doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="SEED2",
            course_title="Seed Course",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data={
                **default_cdp_data(),
                "faculty": [
                    {
                        "staff": "",
                        "name": "Existing Colleague",
                        "room_no": "",
                        "office_hours": "",
                        "office_extension": "",
                        "email": "colleague@example.com",
                        "schedule": [],
                    }
                ],
            },
        )
        self.client.login(username="cdp_seed_u", password="pw-seed-cdp")
        r = self.client.get(reverse("cdp_edit", args=[doc.id]))
        payload = _doc_data_from_edit_response(r)
        fac = payload.get("faculty") or []
        self.assertEqual(len(fac), 1)
        self.assertEqual(fac[0].get("name"), "Existing Colleague")

    def test_branch_inputs_are_readonly_in_markup(self):
        doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="SEED3",
            course_title="Seed Course",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data=default_cdp_data(),
        )
        self.client.login(username="cdp_seed_u", password="pw-seed-cdp")
        r = self.client.get(reverse("cdp_edit", args=[doc.id]))
        self.assertContains(r, 'title="Set by staff profile when you select staff"')
        # readonly branch field (Prepared & Agreed By)
        self.assertIn(b"readonly", r.content)


class CDPAutoseedSaveTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="cdp_save_u",
            email="cdp_save_u@example.com",
            password="pw-save-cdp",
        )
        self.other = User.objects.create_user(
            username="cdp_other_u",
            email="cdp_other_u@example.com",
            password="pw-other-cdp",
        )
        StaffProfile.objects.create(
            user=self.owner,
            name="Owner Name",
            email=self.owner.email,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=self.other,
            name="Other Name",
            email=self.other.email,
            branch=UtasBranch.SALALAH,
        )

    def _minimal_save_post(self, doc, **overrides):
        merge_data_with_doc(doc)
        d = doc.data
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
            "course_type": d.get("course_type") or [],
            "course_objectives": d.get("course_objectives") or [""],
            "course_clos": d.get("clos") or [""],
        }
        data.update(overrides)
        return data

    def test_save_derives_branch_from_staffprofile_not_post_text(self):
        doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="BR1",
            course_title="Branch test",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data=default_cdp_data(),
        )
        merge_data_with_doc(doc)
        doc.data["prepared_by"] = [
            {
                "staff_user_id": str(self.other.id),
                "staff_name": "Other Name",
                "branch": "UserTypedFakeBranch",
                "signature_image": "",
                "submission_date": "",
            }
        ]
        doc.save()
        self.client.login(username="cdp_save_u", password="pw-save-cdp")
        post = self._minimal_save_post(doc)
        post["prepared_by_json"] = json.dumps(
            [
                {
                    "staff_user_id": str(self.other.id),
                    "staff_name": "Other Name",
                    "branch": "UserTypedFakeBranch",
                    "signature_image": "",
                    "submission_date": "",
                }
            ]
        )
        self.client.post(reverse("cdp_edit", args=[doc.id]), post)
        doc.refresh_from_db()
        self.assertEqual(doc.data["prepared_by"][0]["branch"], UtasBranch.SALALAH)

    def test_staff_can_edit_faculty_name_and_save(self):
        doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="EDIT1",
            course_title="Edit test",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data=default_cdp_data(),
        )
        merge_data_with_doc(doc)
        doc.data["faculty"] = [
            {
                "staff": "Owner Name",
                "name": "Owner Name",
                "room_no": "",
                "office_hours": "",
                "office_extension": "",
                "email": self.owner.email,
                "schedule": [],
            }
        ]
        doc.save()
        self.client.login(username="cdp_save_u", password="pw-save-cdp")
        post = self._minimal_save_post(doc)
        fac = doc.data["faculty"]
        fac[0]["name"] = "Edited Display Name"
        post["faculty_json"] = json.dumps(fac)
        self.client.post(reverse("cdp_edit", args=[doc.id]), post)
        doc.refresh_from_db()
        self.assertEqual(doc.data["faculty"][0]["name"], "Edited Display Name")


class CDPPreparedByResolveUnitTests(TestCase):
    def test_resolve_prepared_by_branches_from_staff(self):
        u = User.objects.create_user(username="u1", email="u1@e.com", password="p")
        StaffProfile.objects.create(
            user=u,
            name="N",
            email=u.email,
            branch=UtasBranch.IBRI,
        )
        data = {
            "prepared_by": [
                {"staff_user_id": str(u.id), "staff_name": "N", "branch": "bogus", "signature_image": ""}
            ]
        }
        resolve_prepared_by_branches_from_staff(data)
        self.assertEqual(data["prepared_by"][0]["branch"], UtasBranch.IBRI)
