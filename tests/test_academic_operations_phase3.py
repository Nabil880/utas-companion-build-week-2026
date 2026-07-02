"""
Academic operations phase 3: staff board, bucketing, read/ack, visibility.
"""

from datetime import date

from django.contrib.auth import get_user_model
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


class AcademicOperationsPhase3Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )
        cls.lecturer = User.objects.create_user(
            username="p3_lecturer", email="lec3@e.com", password="pw"
        )
        cls.no_profile = User.objects.create_user(
            username="p3_noprof", email="np@e.com", password="pw"
        )
        cls.manager = User.objects.create_user(
            username="p3_mgr", email="mgr@e.com", password="pw"
        )
        StaffProfile.objects.create(
            user=cls.lecturer,
            name="Lec EAT",
            email=cls.lecturer.email,
            role=cls.role_lecturer,
            department=DEPT_EAT,
            unit=UNIT_CE,
            # Branch required after BS-3 Academic Operations branch scoping.
            branch=UtasBranch.MUSCAT,
        )

    def test_lecturer_sees_only_visible_department_or_unit_tasks(self):
        t_ok = am.OperationsTask.objects.create(
            title="Dept wide",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        t_unit = am.OperationsTask.objects.create(
            title="CE only",
            scope_type=am.OperationsTask.SCOPE_UNIT,
            target_unit=UNIT_CE,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        t_other = am.OperationsTask.objects.create(
            title="PSC",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_PSC,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        vis = list(services.list_visible_tasks_for_user(self.lecturer).values_list("id", flat=True))
        self.assertIn(t_ok.id, vis)
        self.assertIn(t_unit.id, vis)
        self.assertNotIn(t_other.id, vis)

    def test_no_staff_profile_graceful_board(self):
        c = Client()
        c.login(username="p3_noprof", password="pw")
        r = c.get(reverse("academic_operations_board"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "No staff profile")

    def test_bucket_overdue_in_this_week(self):
        dref = date(2026, 4, 20)  # Monday
        t = am.OperationsTask(
            title="over",
            due_date=date(2026, 4, 10),
            status=am.OperationsTask.STATUS_IN_PROGRESS,
        )
        col, ov = services.board_column_for_task(
            t,
            dref,
        )
        self.assertEqual(col, services.BUCKET_THIS_WEEK)
        self.assertTrue(ov)

    def test_bucket_next_week(self):
        dref = date(2026, 4, 20)  # Mon
        t = am.OperationsTask(
            title="nw",
            due_date=date(2026, 4, 28),  # next Tuesday
            status=am.OperationsTask.STATUS_NEW,
        )
        col, ov = services.board_column_for_task(t, dref)
        self.assertEqual(col, services.BUCKET_NEXT_WEEK)
        self.assertFalse(ov)

    def test_bucket_later(self):
        dref = date(2026, 4, 20)
        t = am.OperationsTask(
            title="lat",
            due_date=date(2026, 5, 15),
            status=am.OperationsTask.STATUS_NEW,
        )
        col, _ = services.board_column_for_task(t, dref)
        self.assertEqual(col, services.BUCKET_LATER)

    def test_bucket_no_due_later(self):
        t = am.OperationsTask(
            title="x",
            due_date=None,
            status=am.OperationsTask.STATUS_IN_PROGRESS,
        )
        col, _ = services.board_column_for_task(t, date(2026, 4, 20))
        self.assertEqual(col, services.BUCKET_LATER)

    def test_bucket_completed_done_and_cancelled(self):
        t1 = am.OperationsTask(
            title="d",
            status=am.OperationsTask.STATUS_DONE,
        )
        t2 = am.OperationsTask(
            title="c",
            status=am.OperationsTask.STATUS_CANCELLED,
        )
        for t in (t1, t2):
            c, o = services.board_column_for_task(t, date(2026, 1, 1))
            self.assertEqual(c, services.BUCKET_COMPLETED)
            self.assertFalse(o)

    def test_read_created_once(self):
        t = am.OperationsTask.objects.create(
            title="Read me",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        c = Client()
        c.login(username="p3_lecturer", password="pw")
        url = reverse("academic_operations_task_detail", args=[t.id])
        c.get(url)
        c.get(url)
        self.assertEqual(
            am.OperationsTaskRead.objects.filter(
                user=self.lecturer, task=t
            ).count(),
            1,
        )

    def test_invisible_task_403(self):
        t = am.OperationsTask.objects.create(
            title="PSC only",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_PSC,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        c = Client()
        c.login(username="p3_lecturer", password="pw")
        r = c.get(reverse("academic_operations_task_detail", args=[t.id]))
        self.assertEqual(r.status_code, 403)

    def test_acknowledgement_creates_one_row(self):
        t = am.OperationsTask.objects.create(
            title="Ack plz",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            requires_acknowledgement=True,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        c = Client()
        c.login(username="p3_lecturer", password="pw")
        url = reverse("academic_operations_task_detail", args=[t.id])
        c.post(url, {"acknowledge": "1"})
        c.post(url, {"acknowledge": "1"})
        self.assertEqual(
            am.OperationsTaskAcknowledgement.objects.filter(
                user=self.lecturer, task=t
            ).count(),
            1,
        )
        st = services.get_task_ack_state(self.lecturer, t)
        self.assertEqual(st, "acknowledged")

    def test_no_ack_button_when_not_required_in_response(self):
        t = am.OperationsTask.objects.create(
            title="No ack",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            requires_acknowledgement=False,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        c = Client()
        c.login(username="p3_lecturer", password="pw")
        r = c.get(reverse("academic_operations_task_detail", args=[t.id]))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'name="acknowledge"')
        self.assertContains(r, "Not required")

    def test_dashboard_shows_board_link_for_staff_with_profile(self):
        c = Client()
        c.login(username="p3_lecturer", password="pw")
        r = c.get(reverse("dashboard_home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(
            r,
            reverse("academic_operations_board"),
        )

    def test_inactive_task_not_on_board(self):
        t = am.OperationsTask.objects.create(
            title="Hidden",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            is_active=False,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        d = services.bucket_visible_tasks_for_user(
            self.lecturer, reference_date=date(2026, 1, 1)
        )
        all_ids = []
        for v in d["columns"].values():
            all_ids.extend(x["task"].id for x in v)
        self.assertNotIn(t.id, all_ids)

    def test_ack_state_not_required(self):
        t = am.OperationsTask.objects.create(
            title="nr",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            requires_acknowledgement=False,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        self.assertEqual(
            services.get_task_ack_state(self.lecturer, t),
            "not_required",
        )
