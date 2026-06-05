"""
Catalog course_type integer field: backfill behaviour and basic persistence.
"""

from django.db import connection
from django.test import TestCase

from apps.catalog.models import Course


class CatalogCourseTypeMigrationTests(TestCase):
    def test_existing_courses_default_to_type1(self):
        # Create a course without specifying course_type -> should default to 1.
        c = Course.objects.create(code="TYP1000", title="Type Course")
        self.assertEqual(c.course_type, 1)

        # Ensure DB stored value is 1.
        with connection.cursor() as cur:
            cur.execute("SELECT course_type FROM catalog_course WHERE id = %s", [c.id])
            (val,) = cur.fetchone()
        self.assertEqual(int(val), 1)

    def test_course_type_can_store_1_to_9(self):
        c = Course.objects.create(code="TYP1001", title="Type Course 2", course_type=9)
        self.assertEqual(c.course_type, 9)

