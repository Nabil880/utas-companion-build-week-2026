"""Tests for apps.catalog.leadership_course_scope (Observatory-ready; not audit_scope)."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.leadership_course_scope import (
    LeadershipScopeType,
    get_course_queryset_for_scope,
    get_courses_for_branch,
    get_courses_for_department,
    get_courses_for_unit,
    leadership_department_label_matches,
    leadership_unit_label_matches,
    resolve_leadership_course_scope,
)
from apps.catalog.models import Course

User = get_user_model()


class LeadershipPublicLabelMatchTests(TestCase):
    def test_unit_match_public_helper(self):
        self.assertTrue(
            leadership_unit_label_matches(
                "Electrical & Electronics Engineering",
                "Electrical, Electronics & Computer Engineering.",
            )
        )
        self.assertFalse(leadership_unit_label_matches("Civil Engineering", "Electrical & Electronics Engineering"))

    def test_department_match_public_helper(self):
        self.assertTrue(
            leadership_department_label_matches(
                "Engineering & Technology",
                "engineering & technology",
            )
        )


class LeadershipCourseQuerysetHelpersTests(TestCase):
    def test_get_courses_for_branch_muscat_vs_sohar(self):
        Course.objects.create(
            code="LC-BR-A",
            title="A",
            unit="EECE",
            branch=UtasBranch.MUSCAT,
        )
        Course.objects.create(
            code="LC-BR-B",
            title="B",
            unit="EECE",
            branch=UtasBranch.SOHAR,
        )
        m = get_courses_for_branch(UtasBranch.MUSCAT)
        self.assertEqual(set(m.values_list("code", flat=True)), {"LC-BR-A"})
        s = get_courses_for_branch("sohar")
        self.assertEqual(set(s.values_list("code", flat=True)), {"LC-BR-B"})

    def test_get_courses_for_branch_invalid_returns_empty(self):
        self.assertFalse(get_courses_for_branch("NotACampus").exists())

    def test_get_courses_for_unit_respects_branch(self):
        Course.objects.create(
            code="LC-U-1",
            title="U1",
            unit="Electrical & Electronics Engineering",
            branch=UtasBranch.MUSCAT,
        )
        Course.objects.create(
            code="LC-U-2",
            title="U2",
            unit="Electrical, Electronics & Computer Engineering.",
            branch=UtasBranch.SOHAR,
        )
        qs = get_courses_for_unit(
            "Electrical & Electronics Engineering",
            branch=UtasBranch.MUSCAT,
        )
        self.assertEqual(set(qs.values_list("code", flat=True)), {"LC-U-1"})

    def test_get_courses_for_department_respects_branch(self):
        Course.objects.create(
            code="LC-D-1",
            title="D1",
            department="Engineering",
            unit="U1",
            branch=UtasBranch.MUSCAT,
        )
        Course.objects.create(
            code="LC-D-2",
            title="D2",
            department="Engineering",
            unit="U2",
            branch=UtasBranch.SOHAR,
        )
        qs = get_courses_for_department("Engineering", branch=UtasBranch.MUSCAT)
        self.assertEqual(set(qs.values_list("code", flat=True)), {"LC-D-1"})


class ResolveLeadershipCourseScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER",
            defaults={"name": "Lecturer / Staff"},
        )
        cls.role_admin, _ = Role.objects.get_or_create(key="ADMIN", defaults={"name": "Admin"})
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR",
            defaults={"name": "Program Coordinator"},
        )

    def test_anonymous_none(self):
        s = resolve_leadership_course_scope(AnonymousUser())
        self.assertEqual(s.scope_type, LeadershipScopeType.NONE)
        self.assertIn("not_authenticated", s.warnings)

    def test_superuser_global_all_active(self):
        Course.objects.create(code="LC-SU-1", title="A", active=True)
        Course.objects.create(code="LC-SU-2", title="B", active=False)
        u = User.objects.create_superuser("lc_su", "lc_su@t.invalid", "x")
        s = resolve_leadership_course_scope(u)
        self.assertEqual(s.scope_type, LeadershipScopeType.GLOBAL)
        self.assertIn("LC-SU-1", s.course_codes)
        self.assertNotIn("LC-SU-2", s.course_codes)
        self.assertEqual(
            set(get_course_queryset_for_scope(s).values_list("code", flat=True)),
            {"LC-SU-1"},
        )

    def test_lecturer_none(self):
        u = User.objects.create_user("lc_lec", "lc_lec@t.invalid", "x")
        StaffProfile.objects.create(
            user=u,
            name="L",
            email=u.email,
            role=self.role_lec,
            unit="EECE",
            branch=UtasBranch.MUSCAT,
        )
        s = resolve_leadership_course_scope(u)
        self.assertEqual(s.scope_type, LeadershipScopeType.NONE)
        self.assertTrue(any(w.startswith("role_not_supported") for w in s.warnings))

    def test_admin_and_pc_none(self):
        for key, role in (("adm", self.role_admin), ("pc", self.role_pc)):
            u = User.objects.create_user(f"lc_{key}", f"lc_{key}@t.invalid", "x")
            StaffProfile.objects.create(
                user=u,
                name=key,
                email=u.email,
                role=role,
                unit="EECE",
                department="Engineering",
                branch=UtasBranch.MUSCAT,
            )
            s = resolve_leadership_course_scope(u)
            self.assertEqual(s.scope_type, LeadershipScopeType.NONE, msg=key)

    def test_hou_unit_and_branch(self):
        Course.objects.create(
            code="LC-HOU-1",
            title="C1",
            unit="Electrical & Electronics Engineering",
            branch=UtasBranch.MUSCAT,
        )
        Course.objects.create(
            code="LC-HOU-2",
            title="C2",
            unit="Electrical & Electronics Engineering",
            branch=UtasBranch.SOHAR,
        )
        u = User.objects.create_user("lc_hou", "lc_hou@t.invalid", "x")
        StaffProfile.objects.create(
            user=u,
            name="HoU",
            email=u.email,
            role=self.role_hou,
            unit="Electrical, Electronics & Computer Engineering.",
            branch=UtasBranch.MUSCAT,
        )
        s = resolve_leadership_course_scope(u)
        self.assertEqual(s.scope_type, LeadershipScopeType.UNIT)
        self.assertEqual(set(s.course_codes), {"LC-HOU-1"})
        self.assertTrue(any("org_labels" in w for w in s.warnings))

    def test_hod_department_and_branch(self):
        Course.objects.create(
            code="LC-HOD-1",
            title="D",
            department="Engineering",
            branch=UtasBranch.MUSCAT,
        )
        Course.objects.create(
            code="LC-HOD-2",
            title="D2",
            department="Engineering",
            branch=UtasBranch.SOHAR,
        )
        u = User.objects.create_user("lc_hod", "lc_hod@t.invalid", "x")
        StaffProfile.objects.create(
            user=u,
            name="HoD",
            email=u.email,
            role=self.role_hod,
            department="Engineering",
            branch=UtasBranch.MUSCAT,
        )
        s = resolve_leadership_course_scope(u)
        self.assertEqual(s.scope_type, LeadershipScopeType.DEPARTMENT)
        self.assertEqual(set(s.course_codes), {"LC-HOD-1"})

    def test_hou_empty_unit_no_crash(self):
        u = User.objects.create_user("lc_hou2", "lc_hou2@t.invalid", "x")
        StaffProfile.objects.create(
            user=u,
            name="HoU2",
            email=u.email,
            role=self.role_hou,
            unit="",
            branch=UtasBranch.MUSCAT,
        )
        s = resolve_leadership_course_scope(u)
        self.assertEqual(s.scope_type, LeadershipScopeType.NONE)
        self.assertIn("hou_empty_unit", s.warnings)

    def test_hod_empty_department_no_crash(self):
        u = User.objects.create_user("lc_hod2", "lc_hod2@t.invalid", "x")
        StaffProfile.objects.create(
            user=u,
            name="HoD2",
            email=u.email,
            role=self.role_hod,
            department="",
            branch=UtasBranch.MUSCAT,
        )
        s = resolve_leadership_course_scope(u)
        self.assertEqual(s.scope_type, LeadershipScopeType.NONE)
        self.assertIn("hod_empty_department", s.warnings)

    def test_hou_no_match_warns(self):
        u = User.objects.create_user("lc_hou3", "lc_hou3@t.invalid", "x")
        StaffProfile.objects.create(
            user=u,
            name="HoU3",
            email=u.email,
            role=self.role_hou,
            unit="Nonexistent Unit XYZ",
            branch=UtasBranch.MUSCAT,
        )
        s = resolve_leadership_course_scope(u)
        self.assertEqual(s.scope_type, LeadershipScopeType.UNIT)
        self.assertEqual(s.course_codes, tuple())
        self.assertIn("no_courses_match_scope", s.warnings)
