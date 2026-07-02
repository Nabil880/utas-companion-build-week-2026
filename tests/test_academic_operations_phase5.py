"""
Academic operations phase 5: task templates and batch generation.
"""

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.academic_operations import models as am
from apps.academic_operations import services

User = get_user_model()

DEPT_EAT = "Engineering & Technology"
DEPT_PSC = "Preparatory Studies Centre"
UNIT_CE = "Electrical and Computer Engineering"
UNIT_ME = "Mechanical and Mechatronics Engineering"


class AcademicOperationsPhase5Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.r_ops_d, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_DEPARTMENT",
            defaults={"name": "Ops dept"},
        )
        cls.r_ops_u, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_UNIT",
            defaults={"name": "Ops unit"},
        )
        cls.r_hou, _ = Role.objects.get_or_create(
            key="HOU", defaults={"name": "Head of Unit"}
        )
        cls.r_lect, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )
        cls.mgr = User.objects.create_user(
            username="p5_mgr", email="m5@e.com", password="pw"
        )
        cls.dept_user = User.objects.create_user(
            username="p5_dept", email="d5@e.com", password="pw"
        )
        cls.unit_user = User.objects.create_user(
            username="p5_unit", email="u5@e.com", password="pw"
        )
        cls.hou_user = User.objects.create_user(
            username="p5_hou", email="h5@e.com", password="pw"
        )
        cls.super = User.objects.create_user(
            username="p5_sup", email="s5@e.com", password="pw", is_superuser=True
        )
        # Branch required after BS-3 Academic Operations branch scoping.
        StaffProfile.objects.create(
            user=cls.dept_user,
            name="D",
            email=cls.dept_user.email,
            role=cls.r_ops_d,
            department=DEPT_EAT,
            unit=UNIT_CE,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.unit_user,
            name="U",
            email=cls.unit_user.email,
            role=cls.r_ops_u,
            department=DEPT_EAT,
            unit=UNIT_CE,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.hou_user,
            name="H",
            email=cls.hou_user.email,
            role=cls.r_hou,
            department=DEPT_EAT,
            unit=UNIT_CE,
            branch=UtasBranch.MUSCAT,
        )

    def test_dept_can_list_own_templates(self):
        t = am.OperationsTaskTemplate.objects.create(
            title="D1",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
        )
        qs = services.list_manageable_templates_for_user(self.dept_user)
        self.assertIn(t, qs)

    def test_dept_cannot_manage_unit_template_other_unit(self):
        t = am.OperationsTaskTemplate.objects.create(
            title="U1",
            scope_type=am.OperationsTask.SCOPE_UNIT,
            target_unit=UNIT_ME,
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
        )
        self.assertFalse(
            services.user_can_manage_template(self.dept_user, t)
        )

    def test_unit_cannot_manage_dept_template(self):
        t = am.OperationsTaskTemplate.objects.create(
            title="D2",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
        )
        self.assertFalse(
            services.user_can_manage_template(self.unit_user, t)
        )

    def test_hou_can_manage_own_unit_template(self):
        t = am.OperationsTaskTemplate.objects.create(
            title="H1",
            scope_type=am.OperationsTask.SCOPE_UNIT,
            target_unit=UNIT_CE,
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
        )
        self.assertTrue(
            services.user_can_manage_template(self.hou_user, t)
        )

    def test_batch_creates_expected_count_and_provenance(self):
        a = am.OperationsTaskTemplate.objects.create(
            title="A",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            default_start_offset_days=0,
            default_due_offset_days=7,
            default_requires_acknowledgement=True,
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
        )
        b = am.OperationsTaskTemplate.objects.create(
            title="B",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            default_requires_acknowledgement=False,
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
        )
        base = date(2026, 2, 1)
        out = services.generate_tasks_from_templates(
            [a.id, b.id], self.dept_user, base, mode="offset_based"
        )
        self.assertEqual(len(out), 2)
        for t in out:
            self.assertIsNotNone(t.source_template)
            self.assertEqual(t.source_template_id, t.source_template.id)
        first = {x.source_template_id: x for x in out}
        self.assertEqual(first[a.id].title, "A")
        self.assertEqual(first[a.id].start_date, base)
        self.assertEqual(first[a.id].due_date, base + timedelta(days=7))
        self.assertTrue(first[a.id].requires_acknowledgement)
        self.assertEqual(first[b.id].title, "B")
        self.assertIsNone(first[b.id].start_date)
        self.assertIsNone(first[b.id].due_date)

    def test_null_offsets_null_dates(self):
        tmpl = am.OperationsTaskTemplate.objects.create(
            title="N",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
        )
        t = services.generate_task_from_template(
            tmpl, self.dept_user, base_date=date(2026, 1, 1)
        )
        self.assertIsNone(t.start_date)
        self.assertIsNone(t.due_date)

    def test_inactive_not_in_batch_queryset(self):
        t = am.OperationsTaskTemplate.objects.create(
            title="off",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            is_active=False,
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
        )
        with self.assertRaises(ValidationError):
            services.generate_tasks_from_templates(
                [t.id], self.dept_user, date(2026, 1, 1)
            )

    def test_cross_scope_invalid_id_raises(self):
        t = am.OperationsTaskTemplate.objects.create(
            title="psc",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_PSC,
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
        )
        with self.assertRaises(ValidationError):
            services.generate_tasks_from_templates(
                [t.id], self.dept_user, date(2026, 1, 1)
            )

    def test_detail_read_still_idempotent(self):
        tmpl = am.OperationsTaskTemplate.objects.create(
            title="R",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
        )
        task = services.generate_task_from_template(
            tmpl, self.dept_user, base_date=date(2026, 1, 1)
        )
        c = Client()
        c.login(username="p5_dept", password="pw")
        url = reverse("academic_operations_task_detail", args=[task.id])
        c.get(url)
        c.get(url)
        self.assertEqual(
            am.OperationsTaskRead.objects.filter(
                user=self.dept_user, task=task
            ).count(),
            1,
        )
