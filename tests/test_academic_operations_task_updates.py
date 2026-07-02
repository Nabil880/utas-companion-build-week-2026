"""
Academic operations: OperationsTaskUpdate stream and permissions.
"""

from datetime import date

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
UNIT_CE = "Electrical and Computer Engineering"


def _dept_post_data(overrides=None):
    d = {
        "title": "Q1 hand-in",
        "description": "Collect materials.",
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


class TaskUpdateServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.r_ops_d, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_DEPARTMENT",
            defaults={"name": "Ops dept"},
        )
        cls.r_lect, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )
        cls.mgr = User.objects.create_user(
            username="tu_mgr", email="tm@e.com", password="pw"
        )
        cls.coord = User.objects.create_user(
            username="tu_coord", email="tc@e.com", password="pw"
        )
        cls.lecturer = User.objects.create_user(
            username="tu_lec", email="tl@e.com", password="pw"
        )
        StaffProfile.objects.create(
            user=cls.coord,
            name="C",
            email=cls.coord.email,
            role=cls.r_ops_d,
            department=DEPT_EAT,
            unit=UNIT_CE,
            # Branch required after BS-3 Academic Operations branch scoping.
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.lecturer,
            name="L",
            email=cls.lecturer.email,
            role=cls.r_lect,
            department=DEPT_EAT,
            unit=UNIT_CE,
            # Branch required after BS-3 Academic Operations branch scoping.
            branch=UtasBranch.MUSCAT,
        )
        cls.task = am.OperationsTask.objects.create(
            title="T",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=cls.mgr,
            target_branch=UtasBranch.MUSCAT,
        )

    def test_visible_user_can_list_updates(self):
        services.append_system_task_update(self.task, "Hello.")
        rows = services.list_task_updates_for_user(self.lecturer, self.task)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].body, "Hello.")

    def test_coord_can_post_lecturer_cannot(self):
        self.assertTrue(services.user_can_post_task_update(self.coord, self.task))
        self.assertFalse(services.user_can_post_task_update(self.lecturer, self.task))
        u = services.create_task_update(self.task, self.coord, "Manual note.")
        self.assertFalse(u.is_system_generated)
        self.assertEqual(u.created_by_id, self.coord.id)
        with self.assertRaises(ValidationError):
            services.create_task_update(self.task, self.lecturer, "X")

    def test_empty_body_rejected(self):
        with self.assertRaises(ValidationError):
            services.create_task_update(self.task, self.coord, "   ")
        with self.assertRaises(ValidationError):
            services.create_task_update(self.task, self.coord, "")

    def test_system_update_requires_no_user(self):
        u = services.append_system_task_update(self.task, "Task created.")
        self.assertTrue(u.is_system_generated)
        self.assertIsNone(u.created_by_id)

    def test_invisible_user_gets_empty_list(self):
        other = User.objects.create_user(
            username="tu_other", email="to@e.com", password="pw"
        )
        StaffProfile.objects.create(
            user=other,
            name="O",
            email=other.email,
            role=self.r_lect,
            department="Preparatory Studies Centre",
            unit="",
        )
        services.append_system_task_update(self.task, "Secret.")
        self.assertEqual(services.list_task_updates_for_user(other, self.task), [])


class TaskUpdateViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.r_ops_d, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_DEPARTMENT",
            defaults={"name": "Ops dept"},
        )
        cls.r_lect, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )
        cls.mgr = User.objects.create_user(
            username="tv_mgr", email="vm@e.com", password="pw"
        )
        cls.coord = User.objects.create_user(
            username="tv_coord", email="vc@e.com", password="pw"
        )
        cls.lecturer = User.objects.create_user(
            username="tv_lec", email="vl@e.com", password="pw"
        )
        StaffProfile.objects.create(
            user=cls.coord,
            name="C",
            email=cls.coord.email,
            role=cls.r_ops_d,
            department=DEPT_EAT,
            unit=UNIT_CE,
            # Branch required after BS-3 Academic Operations branch scoping.
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.lecturer,
            name="L",
            email=cls.lecturer.email,
            role=cls.r_lect,
            department=DEPT_EAT,
            unit=UNIT_CE,
            # Branch required after BS-3 Academic Operations branch scoping.
            branch=UtasBranch.MUSCAT,
        )
        cls.task = am.OperationsTask.objects.create(
            title="View T",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            requires_acknowledgement=True,
            created_by=cls.mgr,
            target_branch=UtasBranch.MUSCAT,
        )
        services.append_system_task_update(cls.task, "Task created.")

    def test_detail_shows_system_as_system(self):
        c = Client()
        c.login(username="tv_lec", password="pw")
        r = c.get(reverse("academic_operations_task_detail", args=[self.task.id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Task updates")
        self.assertContains(r, "System")
        self.assertContains(r, "Task created.")

    def test_lecturer_cannot_post_via_form(self):
        c = Client()
        c.login(username="tv_lec", password="pw")
        r = c.get(reverse("academic_operations_task_detail", args=[self.task.id]))
        self.assertNotContains(r, "Post update", html=True)

    def test_coord_can_post(self):
        c = Client()
        c.login(username="tv_coord", password="pw")
        r = c.get(reverse("academic_operations_task_detail", args=[self.task.id]))
        self.assertContains(r, "Post update", html=True)
        r2 = c.post(
            reverse("academic_operations_task_detail", args=[self.task.id]),
            {"post_update": "1", "update_body": "From coordinator."},
        )
        self.assertEqual(r2.status_code, 302)
        self.assertTrue(
            am.OperationsTaskUpdate.objects.filter(
                task=self.task, body="From coordinator.", is_system_generated=False
            ).exists()
        )

    def test_ack_creates_system_update(self):
        c = Client()
        c.login(username="tv_lec", password="pw")
        before = am.OperationsTaskUpdate.objects.filter(task=self.task).count()
        c.post(
            reverse("academic_operations_task_detail", args=[self.task.id]),
            {"acknowledge": "1"},
        )
        self.assertEqual(
            am.OperationsTaskUpdate.objects.filter(task=self.task).count(),
            before + 1,
        )
        last = (
            am.OperationsTaskUpdate.objects.filter(task=self.task)
            .order_by("-id")
            .first()
        )
        self.assertTrue(last.is_system_generated)
        self.assertIn("Acknowledgement", last.body)

    def test_invisible_user_403(self):
        outsider = User.objects.create_user(
            username="tv_out", email="vo@e.com", password="pw"
        )
        StaffProfile.objects.create(
            user=outsider,
            name="O",
            email=outsider.email,
            role=self.r_lect,
            department="Preparatory Studies Centre",
            unit="",
        )
        c = Client()
        c.login(username="tv_out", password="pw")
        r = c.get(reverse("academic_operations_task_detail", args=[self.task.id]))
        self.assertEqual(r.status_code, 403)


class TaskUpdateCoordinatorFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.r_ops_d, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_DEPARTMENT",
            defaults={"name": "Ops dept"},
        )
        cls.mgr = User.objects.create_user(
            username="cf_mgr", email="cfm@e.com", password="pw"
        )
        cls.coord = User.objects.create_user(
            username="cf_coord", email="cfc@e.com", password="pw"
        )
        StaffProfile.objects.create(
            user=cls.coord,
            name="C",
            email=cls.coord.email,
            role=cls.r_ops_d,
            department=DEPT_EAT,
            unit=UNIT_CE,
            # Branch required after BS-3 Academic Operations branch scoping.
            branch=UtasBranch.MUSCAT,
        )

    def test_create_edit_deactivate_system_lines(self):
        c = Client()
        c.login(username="cf_coord", password="pw")
        c.post(
            reverse("academic_operations_create"),
            _dept_post_data({"title": "New one"}),
        )
        t = am.OperationsTask.objects.get(title="New one")
        self.assertTrue(
            am.OperationsTaskUpdate.objects.filter(
                task=t, is_system_generated=True, body="Task created."
            ).exists()
        )
        c.post(
            reverse("academic_operations_edit", args=[t.id]),
            _dept_post_data({"title": "Renamed"}),
        )
        self.assertTrue(
            am.OperationsTaskUpdate.objects.filter(
                task=t, body="Task details updated."
            ).exists()
        )
        c.post(reverse("academic_operations_deactivate", args=[t.id]), {})
        self.assertTrue(
            am.OperationsTaskUpdate.objects.filter(
                task=t, body="Task deactivated."
            ).exists()
        )


class TaskUpdateTemplateGenerationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.r_ops_d, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_DEPARTMENT",
            defaults={"name": "Ops dept"},
        )
        cls.mgr = User.objects.create_user(
            username="tg_mgr", email="tgm@e.com", password="pw"
        )
        cls.coord = User.objects.create_user(
            username="tg_coord", email="tgc@e.com", password="pw"
        )
        StaffProfile.objects.create(
            user=cls.coord,
            name="C",
            email=cls.coord.email,
            role=cls.r_ops_d,
            department=DEPT_EAT,
            unit=UNIT_CE,
            # Branch required after BS-3 Academic Operations branch scoping.
            branch=UtasBranch.MUSCAT,
        )
        cls.tmpl = am.OperationsTaskTemplate.objects.create(
            title="Tpl X",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=cls.mgr,
            target_branch=UtasBranch.MUSCAT,
        )

    def test_generate_from_template_system_line(self):
        out = services.generate_tasks_from_templates(
            [self.tmpl.id], self.coord, date(2026, 1, 1)
        )
        self.assertEqual(len(out), 1)
        task = out[0]
        u = am.OperationsTaskUpdate.objects.filter(task=task).first()
        self.assertIsNotNone(u)
        self.assertTrue(u.is_system_generated)
        self.assertIn("Tpl X", u.body)
