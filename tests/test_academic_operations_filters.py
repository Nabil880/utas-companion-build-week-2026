"""
Academic operations: GET filters / sort for board and notification center.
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


class BoardFilterServiceTests(TestCase):
    def setUp(self):
        self.mgr = User.objects.create_user(
            username="bf_mgr", email="bf@e.com", password="pw"
        )

    def _row(self, t, is_read=False, is_overdue=False, target="EAT"):
        return {
            "task": t,
            "is_read": is_read,
            "is_overdue": is_overdue,
            "description_snippet": "",
            "target_label": target,
        }

    def test_filter_unread_only(self):
        t1 = am.OperationsTask.objects.create(
            title="A",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.mgr,
        )
        t2 = am.OperationsTask.objects.create(
            title="B",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.mgr,
        )
        data = {
            "reference_date": date(2026, 4, 1),
            "columns": {
                services.BUCKET_THIS_WEEK: [
                    self._row(t1, is_read=False),
                    self._row(t2, is_read=True),
                ],
                services.BUCKET_NEXT_WEEK: [],
                services.BUCKET_LATER: [],
                services.BUCKET_COMPLETED: [],
            },
        }
        out = services.filter_board_data(data, unread="unread_only")
        tw = out["columns"][services.BUCKET_THIS_WEEK]
        self.assertEqual(len(tw), 1)
        self.assertEqual(tw[0]["task"].id, t1.id)

    def test_filter_bucket_shows_only_one_column(self):
        t1 = am.OperationsTask.objects.create(
            title="W1",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.mgr,
        )
        t2 = am.OperationsTask.objects.create(
            title="W2",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.mgr,
        )
        data = {
            "reference_date": date(2026, 4, 1),
            "columns": {
                services.BUCKET_THIS_WEEK: [self._row(t1)],
                services.BUCKET_NEXT_WEEK: [self._row(t2)],
                services.BUCKET_LATER: [],
                services.BUCKET_COMPLETED: [],
            },
        }
        out = services.filter_board_data(data, bucket="this_week")
        self.assertEqual(len(out["columns"][services.BUCKET_THIS_WEEK]), 1)
        self.assertEqual(len(out["columns"][services.BUCKET_NEXT_WEEK]), 0)
        self.assertEqual(out["columns"][services.BUCKET_THIS_WEEK][0]["task"].id, t1.id)

    def test_sort_due_asc(self):
        d1 = date(2026, 5, 1)
        d2 = date(2026, 4, 1)
        t1 = am.OperationsTask.objects.create(
            title="L",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            due_date=d1,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.mgr,
        )
        t2 = am.OperationsTask.objects.create(
            title="E",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            due_date=d2,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.mgr,
        )
        data = {
            "reference_date": date(2026, 4, 1),
            "columns": {
                services.BUCKET_THIS_WEEK: [self._row(t1), self._row(t2)],
                services.BUCKET_NEXT_WEEK: [],
                services.BUCKET_LATER: [],
                services.BUCKET_COMPLETED: [],
            },
        }
        out = services.filter_board_data(data, sort="due_asc")
        tw = out["columns"][services.BUCKET_THIS_WEEK]
        self.assertEqual([x["task"].id for x in tw], [t2.id, t1.id])

    def test_filter_ack_scope_priority(self):
        t_ack = am.OperationsTask.objects.create(
            title="ack",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            requires_acknowledgement=True,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.mgr,
        )
        t_no = am.OperationsTask.objects.create(
            title="nack",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            requires_acknowledgement=False,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.mgr,
        )
        t_unit = am.OperationsTask.objects.create(
            title="U",
            scope_type=am.OperationsTask.SCOPE_UNIT,
            target_unit=UNIT_CE,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.mgr,
        )
        t_lo = am.OperationsTask.objects.create(
            title="L",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            priority=am.OperationsTask.PRIORITY_LOW,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.mgr,
        )
        col = {
            services.BUCKET_THIS_WEEK: [
                self._row(t_ack),
                self._row(t_no),
                self._row(t_unit, target=UNIT_CE),
                self._row(t_lo),
            ],
            services.BUCKET_NEXT_WEEK: [],
            services.BUCKET_LATER: [],
            services.BUCKET_COMPLETED: [],
        }
        data = {"reference_date": date(2026, 1, 1), "columns": col}
        y = services.filter_board_data(data, require_ack="yes")
        self.assertEqual(len(y["columns"][services.BUCKET_THIS_WEEK]), 1)
        sc = services.filter_board_data(data, scope="unit")
        self.assertEqual(
            {x["task"].id for x in sc["columns"][services.BUCKET_THIS_WEEK]},
            {t_unit.id},
        )
        pr = services.filter_board_data(data, priority="low")
        self.assertEqual(
            {x["task"].id for x in pr["columns"][services.BUCKET_THIS_WEEK]},
            {t_lo.id},
        )


class NotificationFilterServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.mgr = User.objects.create_user(
            username="nf_mgr", email="n@e.com", password="pw"
        )

    @staticmethod
    def _item(t, **kw):
        d = {
            "task": t,
            "target_label": "EAT",
            "description_snippet": "",
            "is_read": False,
        }
        d.update(kw)
        return d

    def test_focus_only_overdue(self):
        t1 = am.OperationsTask.objects.create(
            title="O",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.mgr,
        )
        t2 = am.OperationsTask.objects.create(
            title="S",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.mgr,
        )
        n = {
            "reference_date": date(2026, 1, 1),
            "due_soon_days": 7,
            "overdue": [self._item(t1, is_overdue=True)],
            "due_soon": [self._item(t2, is_due_soon=True)],
            "unread": [],
            "other": [],
        }
        o = services.filter_notification_sections(n, focus="overdue")
        self.assertEqual(len(o["overdue"]), 1)
        self.assertEqual(len(o["due_soon"]), 0)
        self.assertEqual(len(o["unread"]), 0)
        self.assertEqual(len(o["other"]), 0)

    def test_section_ids_disjoint_after_filter(self):
        t1 = am.OperationsTask.objects.create(
            title="O",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.mgr,
        )
        t2 = am.OperationsTask.objects.create(
            title="D",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.mgr,
        )
        n = {
            "reference_date": date(2026, 1, 1),
            "due_soon_days": 7,
            "overdue": [self._item(t1, is_overdue=True)],
            "due_soon": [self._item(t2, is_due_soon=True)],
            "unread": [],
            "other": [],
        }
        o = services.filter_notification_sections(n, focus="all")
        seen: set[int] = set()
        for k in ("overdue", "due_soon", "unread", "other"):
            for it in o[k]:
                self.assertNotIn(it["task"].id, seen)
                seen.add(it["task"].id)

    def test_unread_filter_on_notification(self):
        tr = am.OperationsTask.objects.create(
            title="R",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.mgr,
        )
        tu = am.OperationsTask.objects.create(
            title="U",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            created_by=self.mgr,
        )
        n = {
            "reference_date": date(2026, 1, 1),
            "due_soon_days": 7,
            "overdue": [self._item(tr, is_read=True), self._item(tu, is_read=False)],
            "due_soon": [],
            "unread": [],
            "other": [],
        }
        o = services.filter_notification_sections(n, unread="unread_only")
        self.assertEqual(
            {x["task"].id for x in o["overdue"]},
            {tu.id},
        )


class BoardViewFilterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )
        cls.mgr = User.objects.create_user(
            username="bvf_m", email="bvf@e.com", password="pw"
        )
        cls.lecturer = User.objects.create_user(
            username="bvf_l", email="bvf_l@e.com", password="pw"
        )
        StaffProfile.objects.create(
            user=cls.lecturer,
            name="L",
            email=cls.lecturer.email,
            role=cls.role,
            department=DEPT_EAT,
            unit=UNIT_CE,
        )
        d = timezone.localdate()
        am.OperationsTask.objects.create(
            title="Alow",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_unit="",
            priority=am.OperationsTask.PRIORITY_LOW,
            status=am.OperationsTask.STATUS_NEW,
            due_date=d + timedelta(days=7),
            target_branch=UtasBranch.MUSCAT,
            created_by=cls.mgr,
        )
        am.OperationsTask.objects.create(
            title="Bmed",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_unit="",
            priority=am.OperationsTask.PRIORITY_MEDIUM,
            status=am.OperationsTask.STATUS_NEW,
            due_date=d + timedelta(days=8),
            target_branch=UtasBranch.MUSCAT,
            created_by=cls.mgr,
        )
        am.OperationsTask.objects.create(
            title="Cunit",
            scope_type=am.OperationsTask.SCOPE_UNIT,
            target_department="",
            target_unit=UNIT_CE,
            priority=am.OperationsTask.PRIORITY_LOW,
            status=am.OperationsTask.STATUS_NEW,
            due_date=d,
            target_branch=UtasBranch.MUSCAT,
            created_by=cls.mgr,
        )

    def test_board_200_with_query_params(self):
        c = Client()
        c.login(username="bvf_l", password="pw")
        r = c.get(
            reverse("academic_operations_board"),
            {"unread": "unread_only", "priority": "low", "sort": "newest", "bucket": "later"},
        )
        self.assertEqual(r.status_code, 200)

    def test_empty_column_still_renders(self):
        c = Client()
        c.login(username="bvf_l", password="pw")
        r = c.get(
            reverse("academic_operations_board"), {"priority": "high", "sort": "due_asc"}
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(
            r, "This week", html=True
        )
        # May show “No matching tasks” if filters clear all; columns still in page
        self.assertContains(r, "Next week", html=True)


class NotificationViewFilterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )
        cls.mgr = User.objects.create_user(
            username="nvf_m", email="nv@e.com", password="pw"
        )
        cls.lecturer = User.objects.create_user(
            username="nvf_l", email="nv_l@e.com", password="pw"
        )
        StaffProfile.objects.create(
            user=cls.lecturer,
            name="L",
            email=cls.lecturer.email,
            role=cls.role,
            department=DEPT_EAT,
            unit=UNIT_CE,
        )
        d = timezone.localdate() - timedelta(days=1)
        am.OperationsTask.objects.create(
            title="Od",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            status=am.OperationsTask.STATUS_NEW,
            due_date=d,
            target_branch=UtasBranch.MUSCAT,
            created_by=cls.mgr,
        )

    def test_notif_200(self):
        c = Client()
        c.login(username="nvf_l", password="pw")
        r = c.get(
            reverse("academic_operations_notifications"),
            {"focus": "overdue", "sort": "priority_desc"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Overdue", html=True)


class VisibilityUnchangedFilterTests(TestCase):
    def test_list_visible_unchanged_by_parsing_and_filter_stubs(self):
        r, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )
        m = User.objects.create_user(username="vu_m", email="v@e.com", password="pw")
        o = User.objects.create_user(username="vu_o", email="o@e.com", password="pw")
        StaffProfile.objects.create(
            user=o, name="L", email=o.email, role=r, department=DEPT_EAT, unit=UNIT_CE
        )
        t_vis = am.OperationsTask.objects.create(
            title="EAT t",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_branch=UtasBranch.MUSCAT,
            created_by=m,
        )
        am.OperationsTask.objects.create(
            title="PSC t",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department="Preparatory Studies Centre",
            target_branch=UtasBranch.MUSCAT,
            created_by=m,
        )
        a = list(
            services.list_visible_tasks_for_user(o, is_active=True).order_by("id")
        )
        _ = services.parse_board_filter_params(
            {"unread": "unread_only", "priority": "low", "sort": "newest", "bucket": "later"}
        )
        _ = services.parse_notification_filter_params(
            {"focus": "overdue", "unread": "unread_only"}
        )
        b = list(
            services.list_visible_tasks_for_user(o, is_active=True).order_by("id")
        )
        self.assertIn(t_vis, a)
        self.assertEqual(
            [x.id for x in a], [x.id for x in b]
        )
