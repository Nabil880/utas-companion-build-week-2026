"""
Academic operations: controlled task status changes and activity stream.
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
UNIT_CE = "Electrical and Computer Engineering"


class TaskStatusServiceTests(TestCase):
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
            username="ts_mgr", email="tsm@e.com", password="pw"
        )
        cls.coord = User.objects.create_user(
            username="ts_coord", email="tsc@e.com", password="pw"
        )
        cls.lecturer = User.objects.create_user(
            username="ts_lec", email="tsl@e.com", password="pw"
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

    def setUp(self):
        self.task = am.OperationsTask.objects.create(
            title="Status T",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
            status=am.OperationsTask.STATUS_NEW,
        )

    def test_coordinator_lifecycle_system_lines(self):
        self.assertEqual(
            services.allowed_task_status_transitions(self.task, self.coord),
            [
                am.OperationsTask.STATUS_IN_PROGRESS,
                am.OperationsTask.STATUS_DONE,
                am.OperationsTask.STATUS_CANCELLED,
            ],
        )
        services.change_task_status(
            self.task, self.coord, am.OperationsTask.STATUS_IN_PROGRESS
        )
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, am.OperationsTask.STATUS_IN_PROGRESS)
        self.assertEqual(self.task.updated_by_id, self.coord.id)
        self.assertTrue(
            am.OperationsTaskUpdate.objects.filter(
                task=self.task,
                is_system_generated=True,
                body="Task marked in progress.",
            ).exists()
        )
        services.change_task_status(self.task, self.coord, am.OperationsTask.STATUS_DONE)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, am.OperationsTask.STATUS_DONE)
        self.assertTrue(
            am.OperationsTaskUpdate.objects.filter(
                task=self.task, body="Task marked done."
            ).exists()
        )

    def test_cancel(self):
        services.change_task_status(
            self.task, self.coord, am.OperationsTask.STATUS_CANCELLED
        )
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, am.OperationsTask.STATUS_CANCELLED)
        self.assertTrue(
            am.OperationsTaskUpdate.objects.filter(
                task=self.task, body="Task cancelled."
            ).exists()
        )

    def test_viewer_cannot_change(self):
        self.assertFalse(services.user_can_change_task_status(self.lecturer, self.task))
        with self.assertRaises(ValidationError):
            services.change_task_status(
                self.lecturer, self.lecturer, am.OperationsTask.STATUS_DONE
            )

    def test_noop_rejected(self):
        with self.assertRaises(ValidationError):
            services.change_task_status(
                self.task, self.coord, am.OperationsTask.STATUS_NEW
            )

    def test_invalid_status_string_rejected(self):
        with self.assertRaises(ValidationError):
            services.change_task_status(self.task, self.coord, "bogus")

    def test_note_creates_user_authored_update(self):
        before = am.OperationsTaskUpdate.objects.filter(task=self.task).count()
        services.change_task_status(
            self.task,
            self.coord,
            am.OperationsTask.STATUS_IN_PROGRESS,
            note="Shipped to faculty.",
        )
        rows = list(
            am.OperationsTaskUpdate.objects.filter(task=self.task).order_by("id")
        )
        self.assertEqual(len(rows), before + 2)
        self.assertTrue(rows[-2].is_system_generated)
        self.assertFalse(rows[-1].is_system_generated)
        self.assertEqual(rows[-1].body, "Shipped to faculty.")
        self.assertEqual(rows[-1].created_by_id, self.coord.id)

    def test_inactive_task_no_transitions(self):
        self.task.is_active = False
        self.task.save()
        self.assertEqual(
            services.allowed_task_status_transitions(self.task, self.coord), []
        )
        with self.assertRaises(ValidationError):
            services.change_task_status(
                self.task, self.coord, am.OperationsTask.STATUS_IN_PROGRESS
            )


class TaskStatusBoardNotificationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.r_lect, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )
        cls.mgr = User.objects.create_user(
            username="tsb_mgr", email="tsbm@e.com", password="pw"
        )
        cls.lecturer = User.objects.create_user(
            username="tsb_lec", email="tsbl@e.com", password="pw"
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

    def test_done_moves_to_completed_bucket(self):
        today = date(2026, 4, 20)
        t = am.OperationsTask.objects.create(
            title="Bucket",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            due_date=today + timedelta(days=3),
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
            status=am.OperationsTask.STATUS_NEW,
        )
        col, _ = services.board_column_for_task(t, today)
        self.assertNotEqual(col, services.BUCKET_COMPLETED)
        t.status = am.OperationsTask.STATUS_DONE
        col2, _ = services.board_column_for_task(t, today)
        self.assertEqual(col2, services.BUCKET_COMPLETED)

    def test_done_omitted_from_notification_sections(self):
        today = date(2026, 4, 20)
        t = am.OperationsTask.objects.create(
            title="N1",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            due_date=today - timedelta(days=1),
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
            status=am.OperationsTask.STATUS_DONE,
        )
        notif = services.build_academic_operations_notification_sections(
            self.lecturer, reference_date=today
        )
        all_ids = []
        for key in ("overdue", "due_soon", "unread", "other"):
            for row in notif.get(key) or []:
                all_ids.append(row["task"].id)
        self.assertNotIn(t.id, all_ids)


class TaskStatusViewTests(TestCase):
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
            username="tsv_mgr", email="tsvm@e.com", password="pw"
        )
        cls.coord = User.objects.create_user(
            username="tsv_coord", email="tsvc@e.com", password="pw"
        )
        cls.lecturer = User.objects.create_user(
            username="tsv_lec", email="tsvl@e.com", password="pw"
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

    def setUp(self):
        self.task = am.OperationsTask.objects.create(
            title="View status",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=self.mgr,
            target_branch=UtasBranch.MUSCAT,
            status=am.OperationsTask.STATUS_NEW,
        )

    def test_manage_post_changes_status(self):
        c = Client()
        c.login(username="tsv_coord", password="pw")
        url = reverse("academic_operations_change_status", args=[self.task.id])
        r = c.post(
            url,
            {"new_status": am.OperationsTask.STATUS_IN_PROGRESS, "next": "manage"},
        )
        self.assertEqual(r.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, am.OperationsTask.STATUS_IN_PROGRESS)

    def test_detail_post_changes_status_with_note(self):
        c = Client()
        c.login(username="tsv_coord", password="pw")
        detail = reverse("academic_operations_task_detail", args=[self.task.id])
        r = c.post(
            detail,
            {
                "new_status": am.OperationsTask.STATUS_DONE,
                "status_note": "All clear.",
            },
        )
        self.assertEqual(r.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, am.OperationsTask.STATUS_DONE)
        self.assertTrue(
            am.OperationsTaskUpdate.objects.filter(
                task=self.task, body="All clear.", is_system_generated=False
            ).exists()
        )

    def test_lecturer_detail_no_status_controls(self):
        c = Client()
        c.login(username="tsv_lec", password="pw")
        r = c.get(reverse("academic_operations_task_detail", args=[self.task.id]))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Update status")

    def test_lecturer_post_status_rejected(self):
        c = Client()
        c.login(username="tsv_lec", password="pw")
        detail = reverse("academic_operations_task_detail", args=[self.task.id])
        r = c.post(
            detail,
            {"new_status": am.OperationsTask.STATUS_DONE},
        )
        self.assertEqual(r.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, am.OperationsTask.STATUS_NEW)
        r2 = c.get(detail)
        msgs = [m.message for m in r2.context["messages"]]
        self.assertTrue(any("cannot change" in m.lower() for m in msgs))

    def test_inactive_manage_post_rejected(self):
        self.task.is_active = False
        self.task.save()
        c = Client()
        c.login(username="tsv_coord", password="pw")
        url = reverse("academic_operations_change_status", args=[self.task.id])
        r = c.post(
            url,
            {"new_status": am.OperationsTask.STATUS_IN_PROGRESS, "next": "manage"},
        )
        self.assertEqual(r.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, am.OperationsTask.STATUS_NEW)

    def test_lecturer_still_sees_task_detail(self):
        c = Client()
        c.login(username="tsv_lec", password="pw")
        r = c.get(reverse("academic_operations_task_detail", args=[self.task.id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "View status")
