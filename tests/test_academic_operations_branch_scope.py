"""
BS-3A: Academic Operations target_branch field, creation stamping, branch display.
Visibility enforcement is BS-3B (not covered here).
"""

from datetime import date

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.academic_operations import forms as acad_forms
from apps.academic_operations import models as am
from apps.academic_operations import services

User = get_user_model()

DEPT_EAT = "Engineering & Technology"
UNIT_CE = "Electrical and Computer Engineering"


def _dept_task_post(overrides=None):
    d = {
        "title": "Branch task",
        "description": "",
        "scope_type": am.OperationsTask.SCOPE_DEPARTMENT,
        "target_department": DEPT_EAT,
        "target_unit": "",
        "priority": am.OperationsTask.PRIORITY_MEDIUM,
        "start_date": "",
        "due_date": "",
        "is_active": "on",
    }
    if overrides:
        d.update(overrides)
    return d


def _dept_template_post(overrides=None):
    d = {
        "title": "Branch template",
        "description": "",
        "scope_type": am.OperationsTask.SCOPE_DEPARTMENT,
        "target_department": DEPT_EAT,
        "target_unit": "",
        "priority": am.OperationsTask.PRIORITY_MEDIUM,
        "default_requires_acknowledgement": "",
        "is_active": "on",
        "default_start_offset_days": "",
        "default_due_offset_days": "",
        "recommended_week_label": "",
        "planning_anchor_type": am.OperationsTaskTemplate.PLANNING_ANCHOR_CUSTOM,
        "recommended_week_number": "",
        "recommended_day_offset_within_week": "",
        "sort_order": "0",
    }
    if overrides:
        d.update(overrides)
    return d


class AcademicOperationsBranchScopeBS3ATests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_ops_dept, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_DEPARTMENT",
            defaults={"name": "Operations coordinator (department)"},
        )
        cls.role_ops_unit, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_UNIT",
            defaults={"name": "Operations coordinator (unit)"},
        )
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.superuser = User.objects.create_superuser(
            username="su_ops_branch",
            email="su_ops_branch@example.com",
            password="pw",
        )
        cls.coord_muscat = User.objects.create_user(
            username="coord_muscat",
            email="coord_muscat@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=cls.coord_muscat,
            name="Muscat Coord",
            email=cls.coord_muscat.email,
            role=cls.role_ops_dept,
            department=DEPT_EAT,
            branch=UtasBranch.MUSCAT,
        )
        cls.coord_nizwa = User.objects.create_user(
            username="coord_nizwa",
            email="coord_nizwa@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=cls.coord_nizwa,
            name="Nizwa Coord",
            email=cls.coord_nizwa.email,
            role=cls.role_ops_dept,
            department=DEPT_EAT,
            branch=UtasBranch.NIZWA,
        )
        cls.coord_no_branch = User.objects.create_user(
            username="coord_no_branch",
            email="coord_no_branch@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=cls.coord_no_branch,
            name="No Branch",
            email=cls.coord_no_branch.email,
            role=cls.role_ops_dept,
            department=DEPT_EAT,
            branch="",
        )
        cls.staff_viewer = User.objects.create_user(
            username="staff_viewer",
            email="staff_viewer@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=cls.staff_viewer,
            name="Viewer",
            email=cls.staff_viewer.email,
            role=cls.role_lecturer,
            department=DEPT_EAT,
            branch=UtasBranch.MUSCAT,
        )

    def test_non_superuser_form_stamps_target_branch_from_profile(self):
        form = acad_forms.OperationsTaskForm(
            self.coord_muscat, data=_dept_task_post()
        )
        self.assertTrue(form.is_valid(), form.errors)
        task = form.save(commit=False)
        task.created_by = self.coord_muscat
        task.save()
        self.assertEqual(task.target_branch, UtasBranch.MUSCAT)

    def test_superuser_create_requires_explicit_target_branch(self):
        form = acad_forms.OperationsTaskForm(
            self.superuser,
            data=_dept_task_post(),
        )
        self.assertFalse(form.is_valid())
        self.assertIn("target_branch", form.errors)

        form_ok = acad_forms.OperationsTaskForm(
            self.superuser,
            data=_dept_task_post({"target_branch": UtasBranch.NIZWA}),
        )
        self.assertTrue(form_ok.is_valid(), form_ok.errors)
        task = form_ok.save(commit=False)
        task.created_by = self.superuser
        task.save()
        self.assertEqual(task.target_branch, UtasBranch.NIZWA)

    def test_template_create_stamps_target_branch_from_creator_profile(self):
        form = acad_forms.OperationsTaskTemplateForm(
            self.coord_nizwa, data=_dept_template_post()
        )
        self.assertTrue(form.is_valid(), form.errors)
        tmpl = form.save(commit=False)
        tmpl.created_by = self.coord_nizwa
        tmpl.save()
        self.assertEqual(tmpl.target_branch, UtasBranch.NIZWA)

    def test_generated_task_copies_target_branch_from_template(self):
        tmpl = am.OperationsTaskTemplate.objects.create(
            title="Tmpl",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.coord_muscat,
        )
        task = services.generate_task_from_template(
            tmpl,
            self.coord_muscat,
            base_date=date(2026, 1, 15),
        )
        self.assertEqual(task.target_branch, UtasBranch.MUSCAT)

    def test_blank_profile_branch_blocks_non_superuser_create(self):
        form = acad_forms.OperationsTaskForm(
            self.coord_no_branch, data=_dept_task_post()
        )
        self.assertFalse(form.is_valid())
        non_field = list(form.non_field_errors())
        self.assertTrue(
            any("branch" in str(e).lower() for e in non_field)
            or "target_branch" in form.errors
        )

    def test_resolve_target_branch_for_creator_raises_when_blank(self):
        with self.assertRaises(ValidationError):
            services.resolve_target_branch_for_creator(self.coord_no_branch)

    def test_legacy_blank_target_branch_hidden_from_normal_staff(self):
        legacy = am.OperationsTask.objects.create(
            title="Legacy no branch",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch="",
            created_by=self.coord_muscat,
        )
        legacy.full_clean()
        self.assertFalse(services.user_can_view_task(self.staff_viewer, legacy))
        client = Client()
        client.force_login(self.staff_viewer)
        url = reverse("academic_operations_task_detail", args=[legacy.pk])
        resp = client.get(url)
        self.assertEqual(resp.status_code, 403)

    def test_superuser_can_view_legacy_blank_branch_task(self):
        legacy = am.OperationsTask.objects.create(
            title="Legacy superuser view",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch="",
            created_by=self.coord_muscat,
        )
        self.assertTrue(services.user_can_view_task(self.superuser, legacy))

    def test_branch_display_on_manage_list(self):
        task = am.OperationsTask.objects.create(
            title="Muscat visible task",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.coord_muscat,
        )
        client = Client()
        client.force_login(self.coord_muscat)
        resp = client.get(reverse("academic_operations_manage"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Muscat visible task")
        self.assertContains(resp, UtasBranch.MUSCAT)

    def test_new_model_requires_target_branch_on_full_clean(self):
        t = am.OperationsTask(
            title="needs branch",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch="",
            created_by=self.coord_muscat,
        )
        with self.assertRaises(ValidationError) as ctx:
            t.full_clean()
        self.assertIn("target_branch", ctx.exception.message_dict)

    def test_existing_legacy_row_allows_blank_branch_on_full_clean(self):
        legacy = am.OperationsTask.objects.create(
            title="existing legacy",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch="",
            created_by=self.coord_muscat,
        )
        legacy.full_clean()


class AcademicOperationsBranchScopeBS3BTests(TestCase):
    """BS-3B: branch-enforced visibility, management, notifications, duplicate guard."""

    @classmethod
    def setUpTestData(cls):
        from apps.catalog.models import AcademicTermSequence

        cls.role_ops_dept, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_DEPARTMENT",
            defaults={"name": "Operations coordinator (department)"},
        )
        cls.role_ops_unit, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_UNIT",
            defaults={"name": "Operations coordinator (unit)"},
        )
        cls.role_hou, _ = Role.objects.get_or_create(
            key="HOU", defaults={"name": "Head of Unit"}
        )
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.superuser = User.objects.create_superuser(
            username="su_b3b",
            email="su_b3b@example.com",
            password="pw",
        )
        cls.mgr = User.objects.create_user(
            username="b3b_mgr", email="b3b_mgr@example.com", password="pw"
        )
        cls.coord_muscat = User.objects.create_user(
            username="b3b_coord_muscat",
            email="b3b_coord_muscat@example.com",
            password="pw",
        )
        cls.coord_nizwa = User.objects.create_user(
            username="b3b_coord_nizwa",
            email="b3b_coord_nizwa@example.com",
            password="pw",
        )
        cls.hou_muscat = User.objects.create_user(
            username="b3b_hou_muscat",
            email="b3b_hou_muscat@example.com",
            password="pw",
        )
        cls.staff_muscat = User.objects.create_user(
            username="b3b_staff_muscat",
            email="b3b_staff_muscat@example.com",
            password="pw",
        )
        cls.staff_nizwa = User.objects.create_user(
            username="b3b_staff_nizwa",
            email="b3b_staff_nizwa@example.com",
            password="pw",
        )
        cls.staff_no_branch = User.objects.create_user(
            username="b3b_staff_no_branch",
            email="b3b_staff_no_branch@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=cls.coord_muscat,
            name="Muscat Dept Coord",
            email=cls.coord_muscat.email,
            role=cls.role_ops_dept,
            department=DEPT_EAT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.coord_nizwa,
            name="Nizwa Dept Coord",
            email=cls.coord_nizwa.email,
            role=cls.role_ops_dept,
            department=DEPT_EAT,
            branch=UtasBranch.NIZWA,
        )
        StaffProfile.objects.create(
            user=cls.hou_muscat,
            name="Muscat HoU",
            email=cls.hou_muscat.email,
            role=cls.role_hou,
            department=DEPT_EAT,
            unit=UNIT_CE,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.staff_muscat,
            name="Muscat Staff",
            email=cls.staff_muscat.email,
            role=cls.role_lecturer,
            department=DEPT_EAT,
            unit=UNIT_CE,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.staff_nizwa,
            name="Nizwa Staff",
            email=cls.staff_nizwa.email,
            role=cls.role_lecturer,
            department=DEPT_EAT,
            unit=UNIT_CE,
            branch=UtasBranch.NIZWA,
        )
        StaffProfile.objects.create(
            user=cls.staff_no_branch,
            name="No Branch Staff",
            email=cls.staff_no_branch.email,
            role=cls.role_lecturer,
            department=DEPT_EAT,
            unit=UNIT_CE,
            branch="",
        )
        cls.term = AcademicTermSequence.objects.create(
            term_label="BS3B Term",
            year=2098,
            term_code=AcademicTermSequence.TERM_SPRING,
            semester_number=8098,
            sort_order=8098,
            is_active=True,
        )

    def _dept_task(self, branch, title="dept task"):
        return am.OperationsTask.objects.create(
            title=title,
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=branch,
            created_by=self.mgr,
        )

    def _unit_task(self, branch, title="unit task"):
        return am.OperationsTask.objects.create(
            title=title,
            scope_type=am.OperationsTask.SCOPE_UNIT,
            target_unit=UNIT_CE,
            target_branch=branch,
            created_by=self.mgr,
        )

    def test_same_department_name_muscat_staff_sees_muscat_only(self):
        muscat = self._dept_task(UtasBranch.MUSCAT, title="Muscat dept")
        nizwa = self._dept_task(UtasBranch.NIZWA, title="Nizwa dept")
        vis = set(
            services.list_visible_tasks_for_user(self.staff_muscat).values_list(
                "id", flat=True
            )
        )
        self.assertIn(muscat.id, vis)
        self.assertNotIn(nizwa.id, vis)

    def test_same_unit_name_muscat_staff_sees_muscat_only(self):
        muscat = self._unit_task(UtasBranch.MUSCAT, title="Muscat unit")
        nizwa = self._unit_task(UtasBranch.NIZWA, title="Nizwa unit")
        vis = set(
            services.list_visible_tasks_for_user(self.staff_muscat).values_list(
                "id", flat=True
            )
        )
        self.assertIn(muscat.id, vis)
        self.assertNotIn(nizwa.id, vis)

    def test_blank_profile_branch_sees_no_tasks(self):
        self._dept_task(UtasBranch.MUSCAT)
        self.assertEqual(
            services.list_visible_tasks_for_user(self.staff_no_branch).count(), 0
        )

    def test_muscat_dept_coord_cannot_manage_nizwa_dept_task(self):
        nizwa = self._dept_task(UtasBranch.NIZWA)
        self.assertFalse(services.user_can_manage_task(self.coord_muscat, nizwa))
        self.assertNotIn(
            nizwa,
            services.list_manageable_tasks_for_user(self.coord_muscat),
        )

    def test_muscat_unit_coord_cannot_manage_nizwa_unit_task(self):
        unit_coord = User.objects.create_user(
            username="b3b_uc_m", email="b3b_uc_m@e.com", password="pw"
        )
        StaffProfile.objects.create(
            user=unit_coord,
            name="UC Muscat",
            email=unit_coord.email,
            role=self.role_ops_unit,
            department=DEPT_EAT,
            unit=UNIT_CE,
            branch=UtasBranch.MUSCAT,
        )
        nizwa = self._unit_task(UtasBranch.NIZWA)
        self.assertFalse(services.user_can_manage_task(unit_coord, nizwa))

    def test_hou_muscat_cannot_manage_nizwa_unit_task(self):
        nizwa = self._unit_task(UtasBranch.NIZWA)
        self.assertFalse(services.user_can_manage_task(self.hou_muscat, nizwa))

    def test_muscat_dept_coord_cannot_manage_nizwa_template(self):
        tmpl = am.OperationsTaskTemplate.objects.create(
            title="Nizwa tmpl",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.NIZWA,
            created_by=self.mgr,
        )
        self.assertFalse(services.user_can_manage_template(self.coord_muscat, tmpl))

    def test_superuser_manages_all_branches(self):
        muscat = self._dept_task(UtasBranch.MUSCAT)
        nizwa = self._dept_task(UtasBranch.NIZWA)
        qs = services.list_manageable_tasks_for_user(self.superuser)
        self.assertIn(muscat, qs)
        self.assertIn(nizwa, qs)
        self.assertTrue(services.user_can_manage_task(self.superuser, nizwa))

    def test_notification_summary_counts_same_branch_only(self):
        self._dept_task(UtasBranch.MUSCAT, title="m1")
        self._dept_task(UtasBranch.NIZWA, title="n1")
        summary = services.build_academic_operations_notification_summary(
            self.staff_muscat
        )
        self.assertEqual(summary["unread_count"], 1)

    def test_notification_sections_exclude_cross_branch(self):
        self._dept_task(UtasBranch.MUSCAT, title="m notif")
        self._dept_task(UtasBranch.NIZWA, title="n notif")
        sections = services.build_academic_operations_notification_sections(
            self.staff_muscat
        )
        titles = {
            item["task"].title
            for key in ("overdue", "due_soon", "unread", "other")
            for item in sections[key]
        }
        self.assertIn("m notif", titles)
        self.assertNotIn("n notif", titles)

    def test_ack_rejected_for_cross_branch_task(self):
        nizwa = self._dept_task(UtasBranch.NIZWA)
        nizwa.requires_acknowledgement = True
        nizwa.save()
        client = Client()
        client.force_login(self.staff_muscat)
        url = reverse("academic_operations_task_detail", args=[nizwa.pk])
        resp = client.post(url, {"acknowledge": "1"})
        self.assertEqual(resp.status_code, 403)

    def test_duplicate_guard_allows_different_branches(self):
        tmpl_m = am.OperationsTaskTemplate.objects.create(
            title="Week tmpl M",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            planning_anchor_type=am.OperationsTaskTemplate.PLANNING_ANCHOR_ACADEMIC_WEEK,
            recommended_week_number=1,
            default_start_offset_days=0,
            default_due_offset_days=2,
            created_by=self.coord_muscat,
        )
        tmpl_n = am.OperationsTaskTemplate.objects.create(
            title="Week tmpl N",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.NIZWA,
            planning_anchor_type=am.OperationsTaskTemplate.PLANNING_ANCHOR_ACADEMIC_WEEK,
            recommended_week_number=1,
            default_start_offset_days=0,
            default_due_offset_days=2,
            created_by=self.coord_nizwa,
        )
        meta = {
            "academic_term_id": self.term.id,
            "effective_academic_week_number": 1,
        }
        am.OperationsTask.objects.create(
            title="Existing Muscat",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            status=am.OperationsTask.STATUS_NEW,
            is_active=True,
            source_template=tmpl_m,
            generation_metadata_json=meta,
            created_by=self.coord_muscat,
        )
        self.assertFalse(
            services._generation_duplicate_exists(
                template=tmpl_n,
                academic_term=self.term,
                effective_academic_week_number=1,
            )
        )
        self.assertTrue(
            services._generation_duplicate_exists(
                template=tmpl_m,
                academic_term=self.term,
                effective_academic_week_number=1,
            )
        )

    def test_legacy_blank_branch_not_manageable_by_coordinator(self):
        legacy = am.OperationsTask.objects.create(
            title="legacy manage",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch="",
            created_by=self.mgr,
        )
        self.assertFalse(services.user_can_manage_task(self.coord_muscat, legacy))
        self.assertTrue(services.user_can_manage_task(self.superuser, legacy))
