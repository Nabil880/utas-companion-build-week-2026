"""
Academic operations board: models, visibility, permissions, and derived overdue.
"""

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.accounts.role_policy import (
    user_may_create_academic_operations_task_department,
    user_may_create_academic_operations_task_unit,
)
from apps.academic_operations import models as am
from apps.academic_operations import services

User = get_user_model()

DEPT_EAT = "Engineering & Technology"
DEPT_PSC = "Preparatory Studies Centre"
UNIT_CE = "Electrical and Computer Engineering"


class AcademicOperationsModelAndServiceTests(TestCase):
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
        cls.role_hou, _ = Role.objects.get_or_create(
            key="HOU", defaults={"name": "Head of Unit"}
        )
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.manager = User.objects.create_user(
            username="ops_creator",
            email="ops@example.com",
            password="pw",
        )
        # Same department, different users (unit vs not used for department-wide task)
        cls.staff_eat_1 = User.objects.create_user(
            username="eat_u1", email="eat1@example.com", password="pw"
        )
        cls.staff_eat_2 = User.objects.create_user(
            username="eat_u2", email="eat2@example.com", password="pw"
        )
        cls.staff_psc = User.objects.create_user(
            username="psc_u", email="psc@example.com", password="pw"
        )
        # Same unit, department EAT
        cls.staff_ce_1 = User.objects.create_user(
            username="ce_1", email="ce1@example.com", password="pw"
        )
        cls.staff_ce_2 = User.objects.create_user(
            username="ce_2", email="ce2@example.com", password="pw"
        )
        # Different unit, same department
        cls.staff_mech = User.objects.create_user(
            username="mech_u", email="mech@example.com", password="pw"
        )
        StaffProfile.objects.create(
            user=cls.staff_eat_1,
            name="EAT One",
            email=cls.staff_eat_1.email,
            role=cls.role_lecturer,
            department=DEPT_EAT,
            unit=UNIT_CE,
        )
        StaffProfile.objects.create(
            user=cls.staff_eat_2,
            name="EAT Two",
            email=cls.staff_eat_2.email,
            role=cls.role_lecturer,
            department=DEPT_EAT,
            unit="Mechanical and Mechatronics Engineering",
        )
        StaffProfile.objects.create(
            user=cls.staff_psc,
            name="PSC",
            email=cls.staff_psc.email,
            role=cls.role_lecturer,
            department=DEPT_PSC,
            unit=DEPT_PSC,
        )
        StaffProfile.objects.create(
            user=cls.staff_ce_1,
            name="CE One",
            email=cls.staff_ce_1.email,
            role=cls.role_lecturer,
            department=DEPT_EAT,
            unit=UNIT_CE,
        )
        StaffProfile.objects.create(
            user=cls.staff_ce_2,
            name="CE Two",
            email=cls.staff_ce_2.email,
            role=cls.role_lecturer,
            department=DEPT_EAT,
            unit=UNIT_CE,
        )
        StaffProfile.objects.create(
            user=cls.staff_mech,
            name="Mech",
            email=cls.staff_mech.email,
            role=cls.role_lecturer,
            department=DEPT_EAT,
            unit="Mechanical and Mechatronics Engineering",
        )

    def _task_dept(self, **kwargs):
        defaults = dict(
            title="Dept task",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.manager,
        )
        defaults.update(kwargs)
        return am.OperationsTask.objects.create(**defaults)

    def _task_unit(self, **kwargs):
        defaults = dict(
            title="Unit task",
            scope_type=am.OperationsTask.SCOPE_UNIT,
            target_unit=UNIT_CE,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.manager,
        )
        defaults.update(kwargs)
        return am.OperationsTask.objects.create(**defaults)

    def test_department_task_visible_to_all_in_department(self):
        t = self._task_dept()
        ids_1 = set(
            services.list_visible_tasks_for_user(self.staff_eat_1).values_list(
                "id", flat=True
            )
        )
        ids_2 = set(
            services.list_visible_tasks_for_user(self.staff_eat_2).values_list(
                "id", flat=True
            )
        )
        self.assertIn(t.id, ids_1)
        self.assertIn(t.id, ids_2)

    def test_department_task_not_visible_to_other_department(self):
        t = self._task_dept()
        psc_ids = set(
            services.list_visible_tasks_for_user(self.staff_psc).values_list(
                "id", flat=True
            )
        )
        self.assertNotIn(t.id, psc_ids)

    def test_unit_task_only_visible_to_matching_unit(self):
        t = self._task_unit()
        ce1 = set(
            services.list_visible_tasks_for_user(self.staff_ce_1).values_list(
                "id", flat=True
            )
        )
        mech = set(
            services.list_visible_tasks_for_user(self.staff_mech).values_list(
                "id", flat=True
            )
        )
        self.assertIn(t.id, ce1)
        self.assertNotIn(t.id, mech)

    def test_permissions_coordinator_dept(self):
        user = User.objects.create_user(
            username="ocd", email="ocd@example.com", password="pw"
        )
        StaffProfile.objects.create(
            user=user,
            name="Coord",
            email=user.email,
            role=self.role_ops_dept,
            department=DEPT_EAT,
        )
        self.assertTrue(
            user_may_create_academic_operations_task_department(user)
        )
        self.assertFalse(
            user_may_create_academic_operations_task_department(
                self.staff_ce_1
            )
        )

    def test_permissions_hou_may_create_unit(self):
        user = User.objects.create_user(
            username="hou_ops", email="hou_ops@example.com", password="pw"
        )
        StaffProfile.objects.create(
            user=user,
            name="HoU",
            email=user.email,
            role=self.role_hou,
            unit=UNIT_CE,
            department=DEPT_EAT,
        )
        self.assertTrue(user_may_create_academic_operations_task_unit(user))
        self.assertFalse(
            user_may_create_academic_operations_task_department(user)
        )

    def test_user_can_create_wrappers(self):
        user = User.objects.create_user(
            username="ocd2", email="ocd2@example.com", password="pw"
        )
        StaffProfile.objects.create(
            user=user,
            name="C",
            email=user.email,
            role=self.role_ops_dept,
            department=DEPT_EAT,
        )
        self.assertTrue(services.user_can_create_department_scoped_tasks(user))
        self.assertFalse(services.user_can_create_unit_scoped_tasks(user))
        u2 = User.objects.create_user(
            username="ocu1", email="ocu1@example.com", password="pw"
        )
        StaffProfile.objects.create(
            user=u2,
            name="Coord U",
            email=u2.email,
            role=self.role_ops_unit,
            unit=UNIT_CE,
            department=DEPT_EAT,
        )
        self.assertTrue(services.user_can_create_unit_scoped_tasks(u2))

    def test_unread_count(self):
        a = self._task_dept(title="A")
        b = self._task_dept(title="B")
        self.assertEqual(services.count_unread_tasks_for_user(self.staff_eat_1), 2)
        am.OperationsTaskRead.objects.create(task=a, user=self.staff_eat_1)
        self.assertEqual(services.count_unread_tasks_for_user(self.staff_eat_1), 1)
        # Other user still has 2
        self.assertEqual(services.count_unread_tasks_for_user(self.staff_eat_2), 2)

    def test_acknowledgement_uniqueness(self):
        t = self._task_dept()
        am.OperationsTaskAcknowledgement.objects.create(
            task=t, user=self.staff_eat_1
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                am.OperationsTaskAcknowledgement.objects.create(
                    task=t, user=self.staff_eat_1
                )

    def test_overdue_is_derived(self):
        today = date(2026, 4, 24)
        t = self._task_dept(
            due_date=today - timedelta(days=1), status=am.OperationsTask.STATUS_NEW
        )
        self.assertTrue(
            am.operations_task_is_overdue(
                t, today=date(2026, 4, 24)
            )
        )
        t.status = am.OperationsTask.STATUS_DONE
        t.save()
        t.refresh_from_db()
        self.assertFalse(am.operations_task_is_overdue(t, today=today))
        t2 = self._task_dept(
            title="t2", due_date=None, status=am.OperationsTask.STATUS_IN_PROGRESS
        )
        self.assertFalse(am.operations_task_is_overdue(t2, today=today))
        t3 = self._task_dept(
            title="t3",
            due_date=today - timedelta(days=1),
            status=am.OperationsTask.STATUS_CANCELLED,
        )
        self.assertFalse(am.operations_task_is_overdue(t3, today=today))

    def test_unit_scope_rejects_mixed_target_fields(self):
        t = am.OperationsTask(
            title="invalid",
            scope_type=am.OperationsTask.SCOPE_UNIT,
            target_department=DEPT_EAT,
            target_unit=UNIT_CE,
            created_by=self.manager,
        )
        with self.assertRaises(ValidationError):
            t.full_clean()

    def test_count_due_soon_includes_seven_day_window(self):
        today = date(2026, 1, 10)
        # Due in 3 days: soon
        self._task_dept(
            title="soon",
            due_date=today + timedelta(days=3),
            status=am.OperationsTask.STATUS_NEW,
        )
        n = services.count_due_soon_visible_tasks_for_user(
            self.staff_eat_1, today=today, within_days=7
        )
        self.assertEqual(n, 1)

    def test_count_overdue_uses_due_and_status(self):
        today = date(2026, 6, 1)
        self._task_dept(
            title="late",
            due_date=today - timedelta(days=1),
            status=am.OperationsTask.STATUS_NEW,
        )
        self._task_dept(
            title="late_done",
            due_date=today - timedelta(days=2),
            status=am.OperationsTask.STATUS_DONE,
        )
        c = services.count_overdue_visible_tasks_for_user(
            self.staff_eat_1, today=today
        )
        self.assertEqual(c, 1)
