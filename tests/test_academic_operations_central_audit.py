"""
Central AuditLog coverage for academic operations (Phase 3B).
"""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.academic_operations import models as am
from apps.dashboard.audit_scope import get_audit_logs_for_user
from apps.workflows.models import AuditLog

User = get_user_model()

DEPT_EAT = "Engineering & Technology"
DEPT_PSC = "Preparatory Studies Centre"
UNIT_CE = "Electrical and Computer Engineering"


def _dept_task_post(overrides=None):
    d = {
        "title": "Audit task",
        "description": "d",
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


def _unit_task_post(overrides=None):
    d = {
        "title": "Unit audit task",
        "description": "",
        "scope_type": am.OperationsTask.SCOPE_UNIT,
        "target_department": "",
        "target_unit": UNIT_CE,
        "priority": am.OperationsTask.PRIORITY_MEDIUM,
        "start_date": "",
        "due_date": "",
        "requires_acknowledgement": "on",
        "is_active": "on",
    }
    if overrides:
        d.update(overrides)
    return d


def _dept_template_post(overrides=None):
    d = {
        "title": "Audit template",
        "description": "",
        "scope_type": am.OperationsTask.SCOPE_DEPARTMENT,
        "target_department": DEPT_EAT,
        "target_unit": "",
        "priority": am.OperationsTask.PRIORITY_MEDIUM,
        "default_requires_acknowledgement": "",
        "is_active": "on",
        "default_start_offset_days": "0",
        "default_due_offset_days": "1",
        "recommended_week_label": "",
        "planning_anchor_type": am.OperationsTaskTemplate.PLANNING_ANCHOR_CUSTOM,
        "recommended_week_number": "",
        "recommended_day_offset_within_week": "",
        "sort_order": "0",
    }
    if overrides:
        d.update(overrides)
    return d


def _academic_ops_audit_qs():
    return AuditLog.objects.filter(action__startswith="ACADEMIC_OPS_")


class AcademicOperationsCentralAuditLogTests(TestCase):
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
        cls.r_lect, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )
        cls.coord_dept = User.objects.create_user(
            username="aud_cd", email="acd@e.com", password="pw"
        )
        cls.coord_unit = User.objects.create_user(
            username="aud_cu", email="acu@e.com", password="pw"
        )
        cls.staff_ce = User.objects.create_user(
            username="aud_sce", email="sce@e.com", password="pw"
        )
        cls.staff_psc = User.objects.create_user(
            username="aud_psc", email="psc@e.com", password="pw"
        )
        StaffProfile.objects.create(
            user=cls.coord_dept,
            name="Coord Dept",
            email=cls.coord_dept.email,
            role=cls.r_ops_d,
            department=DEPT_EAT,
            unit=UNIT_CE,
        )
        StaffProfile.objects.create(
            user=cls.coord_unit,
            name="Coord Unit",
            email=cls.coord_unit.email,
            role=cls.r_ops_u,
            department=DEPT_EAT,
            unit=UNIT_CE,
        )
        StaffProfile.objects.create(
            user=cls.staff_ce,
            name="CE Staff",
            email=cls.staff_ce.email,
            role=cls.r_lect,
            department=DEPT_EAT,
            unit=UNIT_CE,
        )
        StaffProfile.objects.create(
            user=cls.staff_psc,
            name="PSC Staff",
            email=cls.staff_psc.email,
            role=cls.r_lect,
            department=DEPT_PSC,
            unit=DEPT_PSC,
        )

    def test_task_create_logs_created(self):
        c = Client()
        c.login(username="aud_cd", password="pw")
        c.post(
            reverse("academic_operations_create"),
            _dept_task_post({"title": "Created via audit test"}),
        )
        t = am.OperationsTask.objects.get(title="Created via audit test")
        log = AuditLog.objects.get(
            action="ACADEMIC_OPS_TASK_CREATED",
            entity_type="OperationsTask",
            entity_id=str(t.pk),
        )
        self.assertEqual(log.actor, self.coord_dept)
        self.assertEqual(log.after.get("title"), "Created via audit test")

    def test_task_edit_logs_updated(self):
        c = Client()
        c.login(username="aud_cd", password="pw")
        c.post(
            reverse("academic_operations_create"),
            _dept_task_post({"title": "Edit me"}),
        )
        t = am.OperationsTask.objects.get(title="Edit me")
        c.post(
            reverse("academic_operations_edit", args=[t.id]),
            _dept_task_post({"title": "Renamed"}),
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="ACADEMIC_OPS_TASK_UPDATED",
                entity_type="OperationsTask",
                entity_id=str(t.id),
            ).exists()
        )

    def test_task_deactivate_logs(self):
        c = Client()
        c.login(username="aud_cd", password="pw")
        c.post(
            reverse("academic_operations_create"),
            _dept_task_post({"title": "Deactivate me"}),
        )
        t = am.OperationsTask.objects.get(title="Deactivate me")
        c.post(reverse("academic_operations_deactivate", args=[t.id]), {})
        log = AuditLog.objects.get(
            action="ACADEMIC_OPS_TASK_DEACTIVATED",
            entity_id=str(t.id),
        )
        self.assertFalse(log.after.get("is_active", True))

    def test_task_status_change_logs(self):
        c = Client()
        c.login(username="aud_cd", password="pw")
        c.post(
            reverse("academic_operations_create"),
            _dept_task_post({"title": "Status me"}),
        )
        t = am.OperationsTask.objects.get(title="Status me")
        c.post(
            reverse("academic_operations_change_status", args=[t.id]),
            {"new_status": am.OperationsTask.STATUS_IN_PROGRESS},
        )
        log = AuditLog.objects.get(
            action="ACADEMIC_OPS_TASK_STATUS_CHANGED",
            entity_id=str(t.id),
        )
        self.assertEqual(log.before.get("status"), am.OperationsTask.STATUS_NEW)
        self.assertEqual(log.after.get("status"), am.OperationsTask.STATUS_IN_PROGRESS)

    def test_coordinator_post_update_logs(self):
        c = Client()
        c.login(username="aud_cd", password="pw")
        c.post(
            reverse("academic_operations_create"),
            _dept_task_post({"title": "Update me"}),
        )
        t = am.OperationsTask.objects.get(title="Update me")
        c.post(
            reverse("academic_operations_task_detail", args=[t.id]),
            {"post_update": "1", "update_body": "Short note for audit."},
        )
        log = AuditLog.objects.get(
            action="ACADEMIC_OPS_TASK_UPDATE_POSTED",
            entity_id=str(t.id),
        )
        self.assertIn("update_id", log.after or {})

    def test_acknowledgement_logs(self):
        c = Client()
        c.login(username="aud_cu", password="pw")
        c.post(
            reverse("academic_operations_create"),
            _unit_task_post({"title": "Ack task"}),
        )
        t = am.OperationsTask.objects.get(title="Ack task")
        self.assertTrue(t.requires_acknowledgement)
        c.logout()
        c.login(username="aud_sce", password="pw")
        c.post(
            reverse("academic_operations_task_detail", args=[t.id]),
            {"acknowledge": "1"},
        )
        log = AuditLog.objects.get(
            action="ACADEMIC_OPS_TASK_ACKNOWLEDGED",
            entity_id=str(t.id),
        )
        self.assertEqual(log.after.get("acknowledged_by_id"), self.staff_ce.id)

    def test_template_create_edit_deactivate_logs(self):
        c = Client()
        c.login(username="aud_cd", password="pw")
        c.post(
            reverse("academic_operations_template_create"),
            _dept_template_post({"title": "Tpl audit"}),
        )
        tmpl = am.OperationsTaskTemplate.objects.get(title="Tpl audit")
        self.assertTrue(
            AuditLog.objects.filter(
                action="ACADEMIC_OPS_TEMPLATE_CREATED",
                entity_type="OperationsTaskTemplate",
                entity_id=str(tmpl.id),
            ).exists()
        )
        c.post(
            reverse("academic_operations_template_edit", args=[tmpl.id]),
            _dept_template_post({"title": "Tpl audit renamed"}),
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="ACADEMIC_OPS_TEMPLATE_UPDATED",
                entity_id=str(tmpl.id),
            ).exists()
        )
        c.post(
            reverse("academic_operations_template_deactivate", args=[tmpl.id]),
            {},
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="ACADEMIC_OPS_TEMPLATE_DEACTIVATED",
                entity_id=str(tmpl.id),
            ).exists()
        )

    def test_batch_generation_single_audit_row(self):
        from apps.catalog.models import AcademicTermSequence

        term = AcademicTermSequence.objects.create(
            term_label="Audit batch term",
            year=2088,
            term_code=AcademicTermSequence.TERM_SPRING,
            semester_number=888,
            sort_order=888,
            is_active=True,
        )
        tmpl = am.OperationsTaskTemplate.objects.create(
            title="Batch tpl",
            description="",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            target_unit="",
            priority=am.OperationsTask.PRIORITY_MEDIUM,
            default_requires_acknowledgement=False,
            is_active=True,
            planning_anchor_type=am.OperationsTaskTemplate.PLANNING_ANCHOR_ACADEMIC_WEEK,
            recommended_week_number=None,
            recommended_day_offset_within_week=0,
            default_start_offset_days=0,
            default_due_offset_days=1,
            sort_order=1,
            created_by=self.coord_dept,
            updated_by=self.coord_dept,
        )
        c = Client()
        c.login(username="aud_cd", password="pw")
        url = reverse("academic_operations_template_batch_generate")
        before = AuditLog.objects.filter(
            action="ACADEMIC_OPS_BATCH_TASKS_GENERATED"
        ).count()
        c.post(
            url,
            {
                "generation_mode": "academic_week",
                "base_date": "",
                "academic_term": str(term.id),
                "term_start_date": date(2026, 2, 2).isoformat(),
                "academic_week_number": "3",
                "template_ids": [str(tmpl.id)],
            },
        )
        after = AuditLog.objects.filter(
            action="ACADEMIC_OPS_BATCH_TASKS_GENERATED"
        ).count()
        self.assertEqual(after, before + 1)
        log = AuditLog.objects.filter(
            action="ACADEMIC_OPS_BATCH_TASKS_GENERATED"
        ).latest("created_at")
        self.assertEqual(log.entity_type, "OperationsTaskTemplate")
        meta = log.after or {}
        self.assertEqual(meta.get("created_count"), 1)
        self.assertEqual(meta.get("skipped_count"), 0)
        self.assertEqual(meta.get("template_ids"), [tmpl.id])

    def test_board_and_notification_get_do_not_log(self):
        c = Client()
        c.login(username="aud_sce", password="pw")
        n0 = _academic_ops_audit_qs().count()
        self.assertEqual(c.get(reverse("academic_operations_board")).status_code, 200)
        self.assertEqual(_academic_ops_audit_qs().count(), n0)
        self.assertEqual(
            c.get(reverse("academic_operations_notifications")).status_code, 200
        )
        self.assertEqual(_academic_ops_audit_qs().count(), n0)

    def test_task_detail_get_read_marker_does_not_log(self):
        c = Client()
        c.login(username="aud_cd", password="pw")
        c.post(
            reverse("academic_operations_create"),
            _dept_task_post({"title": "Read marker task"}),
        )
        t = am.OperationsTask.objects.get(title="Read marker task")
        c.logout()
        c.login(username="aud_sce", password="pw")
        n0 = _academic_ops_audit_qs().count()
        self.assertEqual(
            c.get(
                reverse("academic_operations_task_detail", args=[t.id])
            ).status_code,
            200,
        )
        self.assertEqual(_academic_ops_audit_qs().count(), n0)

    def test_invalid_task_create_does_not_log(self):
        c = Client()
        c.login(username="aud_cd", password="pw")
        n0 = _academic_ops_audit_qs().count()
        c.post(
            reverse("academic_operations_create"),
            _dept_task_post({"title": ""}),
        )
        self.assertEqual(_academic_ops_audit_qs().count(), n0)

    def test_manager_sees_task_audit_scope(self):
        c = Client()
        c.login(username="aud_cd", password="pw")
        c.post(
            reverse("academic_operations_create"),
            _dept_task_post({"title": "Scope dept task"}),
        )
        t = am.OperationsTask.objects.get(title="Scope dept task")
        ids = {log.id for log in get_audit_logs_for_user(self.coord_dept, limit=500)}
        self.assertIn(
            AuditLog.objects.get(
                action="ACADEMIC_OPS_TASK_CREATED",
                entity_id=str(t.id),
            ).id,
            ids,
        )

    def test_visible_staff_sees_task_audit_scope(self):
        c = Client()
        c.login(username="aud_cd", password="pw")
        c.post(
            reverse("academic_operations_create"),
            _dept_task_post({"title": "Scope staff sees"}),
        )
        t = am.OperationsTask.objects.get(title="Scope staff sees")
        ids = {log.id for log in get_audit_logs_for_user(self.staff_ce, limit=500)}
        self.assertIn(
            AuditLog.objects.get(
                action="ACADEMIC_OPS_TASK_CREATED",
                entity_id=str(t.id),
            ).id,
            ids,
        )

    def test_other_department_staff_does_not_see_task_audit(self):
        c = Client()
        c.login(username="aud_cd", password="pw")
        c.post(
            reverse("academic_operations_create"),
            _dept_task_post({"title": "EAT only task"}),
        )
        t = am.OperationsTask.objects.get(title="EAT only task")
        log = AuditLog.objects.get(
            action="ACADEMIC_OPS_TASK_CREATED",
            entity_id=str(t.id),
        )
        ids = {x.id for x in get_audit_logs_for_user(self.staff_psc, limit=500)}
        self.assertNotIn(log.id, ids)

    def test_lecturer_does_not_see_template_audit(self):
        c = Client()
        c.login(username="aud_cd", password="pw")
        c.post(
            reverse("academic_operations_template_create"),
            _dept_template_post({"title": "Tpl hidden from lect"}),
        )
        tmpl = am.OperationsTaskTemplate.objects.get(title="Tpl hidden from lect")
        log = AuditLog.objects.get(
            action="ACADEMIC_OPS_TEMPLATE_CREATED",
            entity_id=str(tmpl.id),
        )
        ids = {x.id for x in get_audit_logs_for_user(self.staff_ce, limit=500)}
        self.assertNotIn(log.id, ids)
