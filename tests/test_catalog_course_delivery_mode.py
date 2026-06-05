"""
Phase 2: optional course_delivery_mode on catalog Course.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.catalog.models import Course
from apps.cdp_builder.cdp_data import default_cdp_data
from apps.cdp_builder.models import CDPDocument

User = get_user_model()


class CatalogCourseDeliveryModeModelTests(TestCase):
    def test_defaults_to_null(self):
        c = Course.objects.create(code="DMZ1000", title="Delivery mode test")
        c.refresh_from_db()
        self.assertIsNone(c.course_delivery_mode)

    def test_accepts_choice_values(self):
        c = Course.objects.create(
            code="DMZ1001",
            title="Online course",
            course_delivery_mode=Course.CourseDeliveryMode.ONLINE,
        )
        c.refresh_from_db()
        self.assertEqual(c.course_delivery_mode, Course.CourseDeliveryMode.ONLINE)

        c.course_delivery_mode = Course.CourseDeliveryMode.HYBRID
        c.save()
        c.refresh_from_db()
        self.assertEqual(c.course_delivery_mode, Course.CourseDeliveryMode.HYBRID)


class CdpEditCourseDeliveryModeDisplayTests(TestCase):
    """Read-only Course Information line when a catalog row exists for the course code."""

    def setUp(self):
        self.owner = User.objects.create_user(
            username="cdp_dm_owner",
            email="cdp.dm@example.com",
            password="pw-cdp-dm",
        )
        self.course = Course.objects.create(
            code="DMZ2000",
            title="Catalog display test",
            course_delivery_mode=Course.CourseDeliveryMode.OFFLINE,
        )
        data = default_cdp_data()
        self.doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code=self.course.code,
            course_title=self.course.title,
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data=data,
        )

    def test_cdp_edit_shows_course_delivery_mode_from_catalog(self):
        self.client.login(username="cdp_dm_owner", password="pw-cdp-dm")
        r = self.client.get(reverse("cdp_edit", args=[self.doc.id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Course delivery mode")
        self.assertContains(r, "Offline")

    def test_cdp_edit_shows_not_set_when_null(self):
        self.course.course_delivery_mode = None
        self.course.save(update_fields=["course_delivery_mode"])
        self.client.login(username="cdp_dm_owner", password="pw-cdp-dm")
        r = self.client.get(reverse("cdp_edit", args=[self.doc.id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Course delivery mode")
        self.assertContains(r, "Not set")
