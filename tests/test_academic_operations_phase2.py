"""
Academic operations phase 2: coordinator forms, views, scope enforcement, soft deactivate.
"""

from datetime import date

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, Client
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.academic_operations import models as am
from apps.academic_operations import services
from apps.academic_operations.forms import OperationsTaskForm

User = get_user_model()

DEPT_EAT = "Engineering & Technology"
DEPT_PSC = "Preparatory Studies Centre"
UNIT_CE = "Electrical and Computer Engineering"
UNIT_ME = "Mechanical and Mechatronics Engineering"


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


def _unit_post_data(overrides=None):
    d = {
        "title": "Unit reminder",
        "description": "Team meeting.",
        "scope_type": am.OperationsTask.SCOPE_UNIT,
        "target_department": "",
        "target_unit": UNIT_CE,
        "priority": am.OperationsTask.PRIORITY_LOW,
        "start_date": "",
        "due_date": "",
        "requires_acknowledgement": "on",
        "is_active": "on",
    }
    if overrides:
        d.update(overrides)
    return d


class AcademicOperationsPhase2Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_ops_dept, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_DEPARTMENT",
            defaults={"name": "Ops dept"},
        )
        cls.role_ops_unit, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_UNIT",
            defaults={"name": "Ops unit"},
        )
        cls.role_hou, _ = Role.objects.get_or_create(
            key="HOU", defaults={"name": "Head of Unit"}
        )
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )

        cls.coord_dept = User.objects.create_user(
            username="aos_cdept", email="cd@e.com", password="pw"
        )
        cls.coord_unit = User.objects.create_user(
            username="aos_cunit", email="cu@e.com", password="pw"
        )
        cls.hou_user = User.objects.create_user(
            username="aos_hou", email="h@e.com", password="pw"
        )
        cls.staff_plain = User.objects.create_user(
            username="aos_staff", email="p@e.com", password="pw"
        )
        cls.manager = User.objects.create_user(
            username="aos_mgr", email="m@e.com", password="pw"
        )
        StaffProfile.objects.create(
            user=cls.coord_dept,
            name="C Dept",
            email=cls.coord_dept.email,
            role=cls.role_ops_dept,
            department=DEPT_EAT,
            unit=UNIT_CE,
        )
        StaffProfile.objects.create(
            user=cls.coord_unit,
            name="C Unit",
            email=cls.coord_unit.email,
            role=cls.role_ops_unit,
            department=DEPT_EAT,
            unit=UNIT_CE,
        )
        StaffProfile.objects.create(
            user=cls.hou_user,
            name="HOU",
            email=cls.hou_user.email,
            role=cls.role_hou,
            department=DEPT_EAT,
            unit=UNIT_CE,
        )
        StaffProfile.objects.create(
            user=cls.staff_plain,
            name="Lec",
            email=cls.staff_plain.email,
            role=cls.role_lecturer,
            department=DEPT_EAT,
            unit=UNIT_ME,
        )
    def test_department_coordinator_cannot_create_unit_scoped(self):
        c = Client()
        c.login(username="aos_cdept", password="pw")
        # Malicious post toward unit scope — form forces department + own dept
        r = c.post(
            reverse("academic_operations_create"),
            {
                ** _dept_post_data(
                    {
                        "scope_type": am.OperationsTask.SCOPE_UNIT,
                        "target_unit": UNIT_ME,
                        "target_department": "",
                    }
                )
            },
        )
        self.assertEqual(r.status_code, 302)
        task = am.OperationsTask.objects.order_by("-id").first()
        self.assertIsNotNone(task)
        self.assertEqual(task.scope_type, am.OperationsTask.SCOPE_DEPARTMENT)
        self.assertEqual(task.target_department, DEPT_EAT)
        self.assertEqual(task.target_unit, "")

    def test_department_coordinator_creates_department_scoped(self):
        c = Client()
        c.login(username="aos_cdept", password="pw")
        r = c.post(
            reverse("academic_operations_create"),
            _dept_post_data({"title": "Dept op"}),
        )
        self.assertEqual(r.status_code, 302)
        t = am.OperationsTask.objects.get(title="Dept op")
        self.assertEqual(t.target_department, DEPT_EAT)
        self.assertEqual(t.created_by, self.coord_dept)

    def test_unit_coordinator_creates_own_unit(self):
        c = Client()
        c.login(username="aos_cunit", password="pw")
        r = c.post(
            reverse("academic_operations_create"),
            _unit_post_data({"title": "Unit op"}),
        )
        self.assertEqual(r.status_code, 302)
        t = am.OperationsTask.objects.get(title="Unit op")
        self.assertEqual(t.target_unit, UNIT_CE)

    def test_unit_coordinator_cannot_save_other_unit_even_if_post_tampers(self):
        c = Client()
        c.login(username="aos_cunit", password="pw")
        r = c.post(
            reverse("academic_operations_create"),
            _unit_post_data(
                {
                    "title": "Tamper",
                    "target_unit": UNIT_ME,
                }
            ),
        )
        self.assertEqual(r.status_code, 302)
        t = am.OperationsTask.objects.get(title="Tamper")
        self.assertEqual(t.target_unit, UNIT_CE)

    def test_hou_can_create_own_unit_task(self):
        c = Client()
        c.login(username="aos_hou", password="pw")
        r = c.post(
            reverse("academic_operations_create"),
            _unit_post_data({"title": "HoU task"}),
        )
        self.assertEqual(r.status_code, 302)
        t = am.OperationsTask.objects.get(title="HoU task")
        self.assertEqual(t.target_unit, UNIT_CE)
        self.assertEqual(t.created_by, self.hou_user)

    def test_plain_staff_blocked(self):
        c = Client()
        c.login(username="aos_staff", password="pw")
        for name in ("academic_operations_manage", "academic_operations_create"):
            self.assertEqual(c.get(reverse(name)).status_code, 403)

    def test_form_rejects_due_before_start(self):
        user = self.coord_dept
        s = date(2026, 2, 10)
        d = date(2026, 2, 5)
        form = OperationsTaskForm(
            user,
            data=_dept_post_data(
                {
                    "start_date": s.isoformat(),
                    "due_date": d.isoformat(),
                }
            ),
        )
        self.assertFalse(form.is_valid())
        self.assertIn("due_date", form.errors)

    def test_model_scope_validation_department_with_unit(self):
        t = am.OperationsTask(
            title="bad",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_unit="X",
            created_by=self.manager,
        )
        with self.assertRaises(ValidationError):
            t.full_clean()

    def test_soft_deactivate_preserves_row_and_created_by(self):
        t = am.OperationsTask.objects.create(
            title="Keep me",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.coord_dept,
        )
        pk = t.id
        created = t.created_by
        c = Client()
        c.login(username="aos_cdept", password="pw")
        r = c.post(reverse("academic_operations_deactivate", args=[t.id]))
        self.assertEqual(r.status_code, 302)
        t2 = am.OperationsTask.objects.get(pk=pk)
        self.assertFalse(t2.is_active)
        self.assertEqual(t2.created_by, created)
        self.assertIsNotNone(t2.updated_by)

    def test_other_user_cannot_edit_foreign_task(self):
        t = am.OperationsTask.objects.create(
            title="Foreign",
            scope_type=am.OperationsTask.SCOPE_UNIT,
            target_unit=UNIT_ME,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.manager,
        )
        c = Client()
        c.login(username="aos_cunit", password="pw")
        self.assertEqual(
            c.get(
                reverse("academic_operations_edit", args=[t.id])
            ).status_code,
            403,
        )

    def test_manage_list_renders_for_coordinator(self):
        c = Client()
        c.login(username="aos_cdept", password="pw")
        r = c.get(reverse("academic_operations_manage"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Academic operations tasks")

    def test_list_manageable_matches_service(self):
        t1 = am.OperationsTask.objects.create(
            title="M1",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.manager,
        )
        t2 = am.OperationsTask.objects.create(
            title="M2",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_PSC,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.manager,
        )
        qs = services.list_manageable_tasks_for_user(self.coord_dept)
        self.assertIn(t1, qs)
        self.assertNotIn(t2, qs)
