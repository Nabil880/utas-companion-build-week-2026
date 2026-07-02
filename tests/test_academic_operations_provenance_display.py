"""
Academic operations: provenance display (task detail + card hints).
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
UNIT_CE = "Electrical and Computer Engineering"


class ProvenanceHelpersTests(TestCase):
    def test_display_rows_full_metadata(self):
        mgr = User.objects.create_user(username="prov_m", email="m@e.com", password="pw")
        tmpl = am.OperationsTaskTemplate.objects.create(
            title="Week 3 Lab Preparation",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=mgr,
        )
        task = am.OperationsTask.objects.create(
            title="Run lab",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            source_template=tmpl,
            generation_metadata_json={
                "generation_mode": "academic_week",
                "academic_term_label": "2026 Spring",
                "term_start_date": "2026-02-15",
                "effective_academic_week_number": 3,
                "batch_academic_week_number": 3,
                "base_date_resolved": "2026-03-01",
            },
            created_by=mgr,
        )
        rows = services.task_provenance_display_rows(task)
        labels = [r["label"] for r in rows]
        self.assertIn("Source template", labels)
        self.assertIn("Generation mode", labels)
        self.assertIn("Academic term", labels)
        self.assertIn("Term start date", labels)
        self.assertIn("Academic week", labels)
        self.assertIn("Resolved base date", labels)
        by_l = {r["label"]: r["value"] for r in rows}
        self.assertEqual(by_l["Source template"], "Week 3 Lab Preparation")
        self.assertEqual(by_l["Generation mode"], "Academic week")
        self.assertEqual(by_l["Academic term"], "2026 Spring")
        self.assertEqual(by_l["Term start date"], "2026-02-15")
        self.assertEqual(by_l["Academic week"], "3")
        self.assertEqual(by_l["Resolved base date"], "2026-03-01")

    def test_display_rows_partial_metadata_no_crash(self):
        mgr = User.objects.create_user(username="prov_p", email="p@e.com", password="pw")
        task = am.OperationsTask.objects.create(
            title="T",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=mgr,
            generation_metadata_json={"term_start_date": "2025-01-10"},
        )
        rows = services.task_provenance_display_rows(task)
        self.assertTrue(any(r["label"] == "Term start date" for r in rows))
        self.assertTrue(services.task_has_provenance_for_display(task))

    def test_empty_metadata_unrecognized_no_rows_from_meta(self):
        mgr = User.objects.create_user(username="prov_e", email="e@e.com", password="pw")
        task = am.OperationsTask.objects.create(
            title="E",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=mgr,
            generation_metadata_json={"unknown": "x"},
        )
        rows = services.task_provenance_display_rows(task)
        self.assertEqual(rows, [])

    def test_mode_labels(self):
        mgr = User.objects.create_user(
            username="prov_l", email="l@e.com", password="pw"
        )
        for mode, expected in (
            ("custom_base_date", "Custom base date"),
            ("term_start", "Term start"),
            ("academic_week", "Academic week"),
        ):
            t = am.OperationsTask.objects.create(
                title=f"L-{mode}",
                scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
                target_department=DEPT_EAT,
                created_by=mgr,
                generation_metadata_json={"generation_mode": mode},
            )
            rows = services.task_provenance_display_rows(t)
            by_l = {r["label"]: r["value"] for r in rows}
            self.assertEqual(by_l.get("Generation mode"), expected, msg=mode)

    def test_card_hints(self):
        mgr = User.objects.create_user(username="prov_c", email="c@e.com", password="pw")
        tmpl = am.OperationsTaskTemplate.objects.create(
            title="C",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=mgr,
        )
        t1 = am.OperationsTask.objects.create(
            title="A",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            source_template=tmpl,
            created_by=mgr,
        )
        h1 = services.task_card_provenance_hints(t1)
        self.assertTrue(h1["from_template"])
        self.assertIsNone(h1["week_badge"])
        t2 = am.OperationsTask.objects.create(
            title="B",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=mgr,
            generation_metadata_json={"effective_academic_week_number": 3},
        )
        h2 = services.task_card_provenance_hints(t2)
        self.assertFalse(h2["from_template"])
        self.assertEqual(h2["week_badge"], "Week 3")


class ProvenanceViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )
        cls.mgr = User.objects.create_user(
            username="prov_vm", email="vm@e.com", password="pw"
        )
        cls.lecturer = User.objects.create_user(
            username="prov_vl", email="vl@e.com", password="pw"
        )
        StaffProfile.objects.create(
            user=cls.lecturer,
            name="L",
            email=cls.lecturer.email,
            role=cls.role,
            department=DEPT_EAT,
            unit=UNIT_CE,
            # Branch required after BS-3 Academic Operations branch scoping.
            branch=UtasBranch.MUSCAT,
        )
        cls.tmpl = am.OperationsTaskTemplate.objects.create(
            title="My Template",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=cls.mgr,
            target_branch=UtasBranch.MUSCAT,
        )
        cls.task_rich = am.OperationsTask.objects.create(
            title="Rich",
            description="D",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            due_date=date(2026, 6, 1),
            source_template=cls.tmpl,
            generation_metadata_json={
                "generation_mode": "term_start",
                "academic_term_label": "2026 Spring",
                "term_start_date": "2026-02-15",
                "effective_academic_week_number": 2,
                "base_date_resolved": "2026-02-15",
            },
            created_by=cls.mgr,
            target_branch=UtasBranch.MUSCAT,
        )
        cls.task_plain = am.OperationsTask.objects.create(
            title="Plain",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department=DEPT_EAT,
            created_by=cls.mgr,
            target_branch=UtasBranch.MUSCAT,
        )

    def test_task_detail_shows_provenance(self):
        c = Client()
        c.login(username="prov_vl", password="pw")
        r = c.get(
            reverse("academic_operations_task_detail", args=[self.task_rich.id])
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Task provenance")
        self.assertContains(r, "Source template")
        self.assertContains(r, "My Template")
        self.assertContains(r, "Term start")
        self.assertContains(r, "2026 Spring")
        self.assertNotContains(r, "generation_metadata_json")
        self.assertNotContains(r, "academic_term_id")
        self.assertNotContains(r, "custom_base_date")

    def test_task_detail_hides_provenance_when_empty(self):
        c = Client()
        c.login(username="prov_vl", password="pw")
        r = c.get(
            reverse("academic_operations_task_detail", args=[self.task_plain.id])
        )
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Task provenance")

    def test_board_shows_template_and_week(self):
        c = Client()
        c.login(username="prov_vl", password="pw")
        r = c.get(reverse("academic_operations_board"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "From template", count=1, html=True)
        self.assertContains(r, "Week 2", count=1, html=True)

    def test_notification_center_shows_hints(self):
        c = Client()
        c.login(username="prov_vl", password="pw")
        r = c.get(reverse("academic_operations_notifications"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "From template", html=True)
        self.assertContains(r, "Week 2", html=True)
