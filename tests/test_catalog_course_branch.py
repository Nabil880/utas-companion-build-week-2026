"""Course.branch (UtasBranch) and catalog YAML import / admin wiring."""

import tempfile
from pathlib import Path
from unittest.mock import patch

import yaml
from django.contrib import admin
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.utas_branches import UtasBranch
from apps.catalog.admin import CourseAdmin
from apps.catalog.management.commands.import_courses_from_yaml import (
    resolve_branch_for_course_yaml_entry,
)
from apps.catalog.models import Course


class CourseBranchFieldTests(TestCase):
    def test_new_course_defaults_to_muscat_branch(self):
        c = Course.objects.create(code="TEST-BR-1", title="Branch default test")
        c.refresh_from_db()
        self.assertEqual(c.branch, UtasBranch.MUSCAT)
        self.assertEqual(c.branch, "Muscat")


class CourseBranchYamlResolveTests(TestCase):
    def test_resolve_branch_absent_key_returns_none(self):
        self.assertIsNone(resolve_branch_for_course_yaml_entry({"code": "X"}))

    def test_resolve_branch_present_blank_string_is_muscat(self):
        self.assertEqual(
            resolve_branch_for_course_yaml_entry({"branch": "", "code": "X"}),
            UtasBranch.MUSCAT,
        )

    def test_resolve_branch_present_none_is_muscat(self):
        self.assertEqual(
            resolve_branch_for_course_yaml_entry({"branch": None, "code": "X"}),
            UtasBranch.MUSCAT,
        )

    def test_resolve_branch_valid_value_normalized(self):
        self.assertEqual(
            resolve_branch_for_course_yaml_entry({"branch": "sohar", "code": "X"}),
            UtasBranch.SOHAR,
        )

    def test_resolve_branch_invalid_falls_back_to_muscat(self):
        self.assertEqual(
            resolve_branch_for_course_yaml_entry({"branch": "NotARealCampus", "code": "X"}),
            UtasBranch.MUSCAT,
        )


class CourseAdminBranchTests(TestCase):
    def test_course_admin_lists_branch_in_display_filter_and_fieldsets(self):
        ma = CourseAdmin(Course, admin.site)
        self.assertIn("branch", ma.list_display)
        self.assertIn("branch", ma.list_filter)
        org_fields = ()
        for name, opts in ma.fieldsets or ():
            if name == "Organization":
                org_fields = opts.get("fields") or ()
                break
        self.assertIn("branch", org_fields)


class ImportCoursesFromYamlBranchTests(TestCase):
    def _write_yaml(self, data: dict) -> Path:
        p = Path(tempfile.mkdtemp()) / "courses_test.yaml"
        p.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        return p

    @patch(
        "apps.catalog.management.commands.import_courses_from_yaml.get_courses_yaml_path",
    )
    def test_import_omitting_branch_key_preserves_existing_branch(self, mock_path):
        Course.objects.create(
            code="YAML-BR-1",
            title="Orig",
            branch=UtasBranch.SOHAR,
            course_level="Diploma",
        )
        mock_path.return_value = self._write_yaml(
            {
                "courses": [
                    {
                        "code": "YAML-BR-1",
                        "title": "Updated title",
                        "course_level": "Diploma First Year",
                        "prerequisites": [],
                    }
                ]
            }
        )
        call_command("import_courses_from_yaml")
        c = Course.objects.get(code="YAML-BR-1")
        self.assertEqual(c.branch, UtasBranch.SOHAR)
        self.assertEqual(c.title, "Updated title")

    @patch(
        "apps.catalog.management.commands.import_courses_from_yaml.get_courses_yaml_path",
    )
    def test_import_new_course_without_branch_key_defaults_muscat(self, mock_path):
        mock_path.return_value = self._write_yaml(
            {
                "courses": [
                    {
                        "code": "YAML-BR-2",
                        "title": "New course",
                        "course_level": "Diploma First Year",
                        "prerequisites": [],
                    }
                ]
            }
        )
        Course.objects.filter(code="YAML-BR-2").delete()
        call_command("import_courses_from_yaml")
        c = Course.objects.get(code="YAML-BR-2")
        self.assertEqual(c.branch, UtasBranch.MUSCAT)

    @patch(
        "apps.catalog.management.commands.import_courses_from_yaml.get_courses_yaml_path",
    )
    def test_import_with_explicit_branch_sets_branch(self, mock_path):
        mock_path.return_value = self._write_yaml(
            {
                "courses": [
                    {
                        "code": "YAML-BR-3",
                        "title": "Branch explicit",
                        "course_level": "Diploma First Year",
                        "prerequisites": [],
                        "branch": "nizwa",
                    }
                ]
            }
        )
        Course.objects.filter(code="YAML-BR-3").delete()
        call_command("import_courses_from_yaml")
        c = Course.objects.get(code="YAML-BR-3")
        self.assertEqual(c.branch, UtasBranch.NIZWA)
