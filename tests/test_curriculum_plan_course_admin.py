"""CurriculumPlanCourse admin editability, CE MATH3121 prerequisite repair, and preflight."""

import importlib

from django.apps import apps as django_apps
from django.contrib.admin.sites import site
from django.contrib.auth import get_user_model
from django.test import Client, TestCase

from apps.accounts.models import Role, StaffProfile
from apps.advising.admin import CurriculumPlanCourseAdmin, CurriculumPlanCourseAdminForm
from apps.advising.advising_preflight_audit import PreflightResult, audit_prerequisites_for_plan
from apps.advising.data.computer_engineering_canonical import COMPUTER_ENGINEERING_SPECIALIZATION
from apps.advising.models import CurriculumPlan, CurriculumPlanCourse as CPC
from apps.catalog.models import Course

User = get_user_model()


class CurriculumPlanCourseAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role, _ = Role.objects.get_or_create(key="LECTURER_CPC_ADMIN", defaults={"name": "Lecturer"})
        cls.superuser = User.objects.create_superuser("cpc_admin_su", "su@test.invalid", "secret123!")
        cls.advisor = User.objects.create_user("cpc_admin_adv", "adv@test.invalid", "secret123!")
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Adv",
            email=cls.advisor.email,
            role=role,
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        cls.plan = CurriculumPlan.objects.create(
            specialization=COMPUTER_ENGINEERING_SPECIALIZATION,
            curriculum_version="2026",
            title="CE 2026 admin test",
            active=True,
            created_by=cls.advisor,
            updated_by=cls.advisor,
        )
        cls.course_m3121 = Course.objects.create(
            code="MATH3121",
            title="ENGINEERING MATHEMATICS",
            credit_hours=3,
            specialization="Computer Engineering",
            unit="EECE",
        )
        cls.course_m2110 = Course.objects.create(
            code="MATH2110",
            title="CALCULUS II",
            credit_hours=3,
            specialization="Computer Engineering",
            unit="EECE",
        )

    def test_prerequisite_and_corequisite_not_readonly(self):
        ma = CurriculumPlanCourseAdmin(CPC, site)
        self.assertNotIn("prerequisite_code", ma.readonly_fields)
        self.assertNotIn("corequisite_code", ma.readonly_fields)

    def test_requirement_type_remains_readonly(self):
        ma = CurriculumPlanCourseAdmin(CPC, site)
        self.assertIn("requirement_type", ma.readonly_fields)

    def test_admin_form_normalizes_prerequisite_alias(self):
        row = CPC.objects.create(
            plan=self.plan,
            course=self.course_m3121,
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            requirement_type=CPC.REQUIREMENT_FOUNDATION,
            prerequisite_code="",
            corequisite_code="",
            course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
            credit_hours=3,
        )
        form = CurriculumPlanCourseAdminForm(
            data={
                "plan": self.plan.pk,
                "course": self.course_m3121.pk,
                "planned_course_code": "",
                "planned_course_title": "",
                "workbook_course_title": "",
                "level_bucket": CPC.LEVEL_BUCKET_ADV_DIPLOMA,
                "semester_in_level": CPC.SEMESTER_IN_LEVEL_1,
                "recommended_semester": "",
                "course_type_name": CPC.COURSE_TYPE_NAME_COLLEGE,
                "credit_hours": 3,
                "prerequisite_code": "MATH2100",
                "corequisite_code": "NONE",
                "requirement_type": CPC.REQUIREMENT_FOUNDATION,
                "active": True,
                "available_for_next_projection_cycle": True,
                "display_order": 1,
                "notes": "",
            },
            instance=row,
        )
        self.assertTrue(form.is_valid(), form.errors)
        saved = form.save()
        self.assertEqual(saved.prerequisite_code, "MATH2110")

    def test_migration_0045_repairs_math2100_prerequisite(self):
        row = CPC.objects.create(
            plan=self.plan,
            course=self.course_m3121,
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            requirement_type=CPC.REQUIREMENT_FOUNDATION,
            prerequisite_code="MATH2100",
            corequisite_code="",
            course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
            credit_hours=3,
        )
        mod = importlib.import_module("apps.advising.migrations.0045_ce_math3121_prerequisite_m2110")
        mod.forwards(django_apps, None)
        row.refresh_from_db()
        self.assertEqual(row.prerequisite_code, "MATH2110")

    def test_preflight_no_math2100_warning_for_math3121_when_prereq_m2110(self):
        plan = CurriculumPlan.objects.create(
            specialization=COMPUTER_ENGINEERING_SPECIALIZATION,
            curriculum_version="2026-preflight-sanity",
            title="Preflight CE",
            active=True,
            created_by=self.advisor,
            updated_by=self.advisor,
        )
        CPC.objects.create(
            plan=plan,
            course=self.course_m2110,
            level_bucket=CPC.LEVEL_BUCKET_DSY,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            requirement_type=CPC.REQUIREMENT_COLLEGE,
            prerequisite_code="",
            course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
            credit_hours=3,
        )
        CPC.objects.create(
            plan=plan,
            course=self.course_m3121,
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            requirement_type=CPC.REQUIREMENT_FOUNDATION,
            prerequisite_code="MATH2110",
            course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
            credit_hours=3,
        )
        r = PreflightResult()
        audit_prerequisites_for_plan(plan, allowed_external_prereq=frozenset({"FPMP0003"}), result=r)
        msgs = " ".join(x.message for x in r.issues)
        self.assertNotIn("MATH2100", msgs)
        self.assertFalse(any("MATH3121" in x.message and "MATH2100" in x.message for x in r.issues))

    def test_admin_post_updates_prerequisite_via_http(self):
        row = CPC.objects.create(
            plan=self.plan,
            course=self.course_m3121,
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            requirement_type=CPC.REQUIREMENT_FOUNDATION,
            prerequisite_code="MATH2110",
            corequisite_code="",
            course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
            credit_hours=3,
        )
        c = Client(enforce_csrf_checks=False)
        c.force_login(self.superuser)
        url = f"/admin/advising/curriculumplancourse/{row.pk}/change/"
        get_resp = c.get(url)
        self.assertEqual(get_resp.status_code, 200)
        post_data = {
            "plan": str(self.plan.pk),
            "course": str(self.course_m3121.pk),
            "planned_course_code": "",
            "planned_course_title": "",
            "workbook_course_title": "",
            "level_bucket": CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            "semester_in_level": CPC.SEMESTER_IN_LEVEL_1,
            "recommended_semester": "",
            "course_type_name": CPC.COURSE_TYPE_NAME_COLLEGE,
            "credit_hours": "3",
            "prerequisite_code": "MATH2110 and EGCO2210",
            "corequisite_code": "NONE",
            "equivalent_course": "",
            "replacement_course": "",
            "active": "on",
            "available_for_next_projection_cycle": "on",
            "display_order": "0",
            "notes": "",
            "_save": "Save",
        }
        post_resp = c.post(url, post_data, follow=True)
        self.assertEqual(post_resp.status_code, 200)
        row.refresh_from_db()
        self.assertIn("MATH2110", row.prerequisite_code)
        self.assertIn("EGCO2210", row.prerequisite_code.replace(" ", ""))
