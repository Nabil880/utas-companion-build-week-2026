"""
Academic operations phase 4: notification summary, center sections, header context.
"""

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.academic_operations import models as am
from apps.academic_operations import services

User = get_user_model()

DEPT_EAT = "Engineering & Technology"
UNIT_CE = "Electrical and Computer Engineering"


class AcademicOperationsPhase4Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )
        cls.lecturer = User.objects.create_user(
            username="p4_lect", email="p4@e.com", password="pw"
        )
        cls.no_profile = User.objects.create_user(
            username="p4_none", email="n@e.com", password="pw"
        )
        cls.manager = User.objects.create_user(
            username="p4_mgr", email="m4@e.com", password="pw"
        )
        StaffProfile.objects.create(
            user=cls.lecturer,
            name="Lect",
            email=cls.lecturer.email,
            role=cls.role_lecturer,
            department=DEPT_EAT,
            unit=UNIT_CE,
            # Branch required after BS-3 Academic Operations branch scoping.
            branch=UtasBranch.MUSCAT,
        )

    def test_no_staff_profile_zero_summary(self):
        s = services.build_academic_operations_notification_summary(self.no_profile)
        self.assertEqual(s["unread_count"], 0)
        self.assertEqual(s["overdue_count"], 0)
        self.assertEqual(s["due_soon_count"], 0)
        self.assertEqual(s["total_attention_count"], 0)
        self.assertFalse(s["has_any_notifications"])

    def test_unread_count_only_visible(self):
        am.OperationsTask.objects.create(
            title="A",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        am.OperationsTask.objects.create(
            title="B",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department="Other Dept",
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        self.assertEqual(services.count_unread_tasks_for_user(self.lecturer), 1)

    def test_overdue_only_incomplete(self):
        today = date(2026, 5, 10)
        d_past = today - timedelta(days=1)
        am.OperationsTask.objects.create(
            title="late",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            due_date=d_past,
            status=am.OperationsTask.STATUS_IN_PROGRESS,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        am.OperationsTask.objects.create(
            title="late_done",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            due_date=d_past,
            status=am.OperationsTask.STATUS_DONE,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        self.assertEqual(
            services.count_overdue_visible_tasks_for_user(self.lecturer, today=today),
            1,
        )

    def test_due_soon_excludes_overdue_and_done(self):
        today = date(2026, 5, 10)
        am.OperationsTask.objects.create(
            title="over",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            due_date=today - timedelta(days=1),
            status=am.OperationsTask.STATUS_NEW,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        am.OperationsTask.objects.create(
            title="soon",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            due_date=today + timedelta(days=2),
            status=am.OperationsTask.STATUS_NEW,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        self.assertEqual(
            services.count_due_soon_visible_tasks_for_user(
                self.lecturer, today=today, within_days=7
            ),
            1,
        )

    def test_total_attention_unique(self):
        now = timezone.localdate()
        am.OperationsTask.objects.create(
            title="u",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            due_date=now - timedelta(days=2),
            status=am.OperationsTask.STATUS_NEW,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        s = services.build_academic_operations_notification_summary(self.lecturer)
        self.assertEqual(s["unread_count"], 1)
        self.assertEqual(s["overdue_count"], 1)
        self.assertEqual(
            s["unread_count"] + s["overdue_count"] + s["due_soon_count"],
            2,
        )
        self.assertEqual(s["total_attention_count"], 1)

    def test_notification_center_no_duplicate_ids_across_sections(self):
        d = services.build_academic_operations_notification_sections(
            self.lecturer, reference_date=date(2026, 1, 15)
        )
        s = set()
        for key in ("overdue", "due_soon", "unread", "other"):
            for row in d[key]:
                tid = row["task"].id
                self.assertNotIn(tid, s, msg=f"duplicate in {key}")
                s.add(tid)

    def test_completed_excluded_from_sections(self):
        am.OperationsTask.objects.create(
            title="done",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            status=am.OperationsTask.STATUS_DONE,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        d = services.build_academic_operations_notification_sections(
            self.lecturer, reference_date=date(2026, 1, 15)
        )
        n = sum(
            1
            for k in ("overdue", "due_soon", "unread", "other")
            for row in d[k]
        )
        self.assertEqual(n, 0)

    def test_read_once_via_notification_center_to_detail(self):
        t = am.OperationsTask.objects.create(
            title="read flow",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        c = Client()
        c.login(username="p4_lect", password="pw")
        c.get(reverse("academic_operations_notifications"))
        c.get(reverse("academic_operations_task_detail", args=[t.id]))
        c.get(reverse("academic_operations_task_detail", args=[t.id]))
        self.assertEqual(
            am.OperationsTaskRead.objects.filter(
                user=self.lecturer, task=t
            ).count(),
            1,
        )

    def test_invisible_task_detail_403(self):
        t = am.OperationsTask.objects.create(
            title="X",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department="Elsewhere",
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        c = Client()
        c.login(username="p4_lect", password="pw")
        self.assertEqual(
            c.get(reverse("academic_operations_task_detail", args=[t.id])).status_code, 403
        )

    def test_header_shows_for_staff_with_profile(self):
        c = Client()
        c.login(username="p4_lect", password="pw")
        r = c.get(reverse("dashboard_home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, reverse("academic_operations_notifications"))
        self.assertContains(r, "Academic ops", html=False)
        self.assertContains(r, "Open notifications", html=False)

    def test_ack_appears_only_if_required_in_detail_from_phase3_contract(self):
        t = am.OperationsTask.objects.create(
            title="N",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            requires_acknowledgement=False,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        c = Client()
        c.login(username="p4_lect", password="pw")
        r = c.get(reverse("academic_operations_task_detail", args=[t.id]))
        self.assertNotContains(r, 'name="acknowledge"')

    def test_due_soon_in_section_not_overdue(self):
        today = date(2026, 8, 1)
        am.OperationsTask.objects.create(
            title="soon1",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            due_date=today + timedelta(days=3),
            status=am.OperationsTask.STATUS_NEW,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        d = services.build_academic_operations_notification_sections(
            self.lecturer, reference_date=today, due_soon_days=7
        )
        self.assertEqual(len(d["due_soon"]), 1)
        self.assertEqual(len(d["overdue"]), 0)

    def test_unread_not_duplicated_in_overdue_slot(self):
        today = date(2026, 4, 1)
        t = am.OperationsTask.objects.create(
            title="o",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            due_date=today - timedelta(days=1),
            status=am.OperationsTask.STATUS_NEW,
            created_by=self.manager,
            target_branch=UtasBranch.MUSCAT,
        )
        d = services.build_academic_operations_notification_sections(
            self.lecturer, reference_date=today
        )
        in_overdue = any(x["task"].id == t.id for x in d["overdue"])
        in_unread = any(x["task"].id == t.id for x in d["unread"])
        self.assertTrue(in_overdue)
        self.assertFalse(in_unread)


