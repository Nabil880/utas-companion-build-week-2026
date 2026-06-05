"""
CDPTemplate upsert when a CDP is approved (sync_course_template_from_approved_cdp).
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.catalog.models import Course
from apps.cdp_builder.cdp_data import default_cdp_data
from apps.cdp_builder.models import CDPDocument, CDPTemplate
from apps.cdp_builder.template_sync import sync_course_template_from_approved_cdp

User = get_user_model()


def _owner():
    return User.objects.create_user(
        username="tpl_sync_u",
        email="tpl_sync@example.com",
        password="pw-tpl-sync",
    )


class CDPApprovalTemplateSyncTests(TestCase):
    def setUp(self):
        self.course = Course.objects.create(
            code="SYNCT1",
            title="Sync Test Course",
            credit_hours=3,
        )
        self.owner = _owner()

    def _approved_doc(self, **data_overrides):
        d = default_cdp_data()
        d.update(
            {
                "course_description": "Desc from CDP",
                "prepared_by": [{"staff_user_id": "1", "staff_name": "X"}],
                "faculty": [{"name": "Faculty A"}],
            }
        )
        d.update(data_overrides)
        return CDPDocument.objects.create(
            owner=self.owner,
            course_code="SYNCT1",
            course_title="Sync Test Course",
            semester="Fall",
            academic_year="2025-26",
            status="APPROVED",
            revision=2,
            data=d,
        )

    def test_sync_creates_template_when_missing(self):
        doc = self._approved_doc()
        self.assertFalse(CDPTemplate.objects.filter(course=self.course).exists())

        tpl = sync_course_template_from_approved_cdp(doc)
        self.assertIsNotNone(tpl)
        tpl.refresh_from_db()
        self.assertEqual(tpl.course_id, self.course.id)
        self.assertEqual(tpl.source, "APPROVED_CDP")
        self.assertTrue(tpl.active)
        self.assertEqual(tpl.data.get("course_description"), "Desc from CDP")
        self.assertEqual(tpl.data.get("prepared_by"), [])
        self.assertEqual(tpl.data.get("faculty"), [])
        self.assertEqual(tpl.data.get("approved_by_user_id"), "")
        self.assertIn("Revision 2", tpl.revision_label)

    def test_sync_updates_existing_template(self):
        CDPTemplate.objects.create(
            course=self.course,
            title="Old",
            data={"course_description": "OLD", "foo": "bar"},
            source="DOCX",
            active=True,
        )
        doc = self._approved_doc(course_description="NEW DESCRIPTION")
        tpl = sync_course_template_from_approved_cdp(doc)
        self.assertIsNotNone(tpl)
        self.assertEqual(CDPTemplate.objects.filter(course=self.course).count(), 1)
        tpl.refresh_from_db()
        self.assertEqual(tpl.data.get("course_description"), "NEW DESCRIPTION")
        self.assertEqual(tpl.source, "APPROVED_CDP")

    def test_later_approval_for_same_course_replaces_template_content(self):
        doc1 = self._approved_doc(course_description="First approval")
        sync_course_template_from_approved_cdp(doc1)

        doc2 = CDPDocument.objects.create(
            owner=self.owner,
            course_code="SYNCT1",
            course_title="Updated title",
            semester="Spring",
            academic_year="2026-27",
            status="APPROVED",
            revision=5,
            data={**default_cdp_data(), "course_description": "Second approval"},
        )
        sync_course_template_from_approved_cdp(doc2)

        self.assertEqual(CDPTemplate.objects.filter(course=self.course).count(), 1)
        tpl = CDPTemplate.objects.get(course=self.course)
        self.assertEqual(tpl.data.get("course_description"), "Second approval")
        self.assertEqual(tpl.title[:20], "Updated title"[:20])
        self.assertIn("Revision 5", tpl.revision_label)

    def test_sync_skips_when_not_approved(self):
        CDPTemplate.objects.create(
            course=self.course,
            title="Seed",
            data={"seed": True},
            source="DOCX",
            active=True,
        )
        doc = self._approved_doc()
        doc.status = "SUBMITTED"
        doc.save(update_fields=["status"])

        out = sync_course_template_from_approved_cdp(doc)
        self.assertIsNone(out)
        tpl = CDPTemplate.objects.get(course=self.course)
        self.assertEqual(tpl.data.get("seed"), True)

    def test_sync_skips_when_no_catalog_course(self):
        doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="NOCAT99",
            course_title="No catalog row",
            semester="Fall",
            academic_year="2025-26",
            status="APPROVED",
            data=default_cdp_data(),
        )
        self.assertIsNone(sync_course_template_from_approved_cdp(doc))
        self.assertEqual(CDPTemplate.objects.count(), 0)
