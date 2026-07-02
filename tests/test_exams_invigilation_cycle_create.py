"""INVIG-1P — simplified invigilation cycle creation UX."""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.exams_invigilation.cycle_display import build_invigilation_cycle_title
from apps.exams_invigilation.models import InvigilationCycle
from apps.exams_invigilation.services import cycle_services
from apps.workflows.models import AuditLog
from tests.test_exams_invigilation_permissions import SHARED_BRANCH, SHARED_UNIT, _create_ac_head_user, _create_staff_user

User = get_user_model()

SPRING_2026 = date(2026, 3, 15)


class InvigilationCycleCreateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ac_head = _create_ac_head_user("invig_create_head")
        cls.lecturer = _create_staff_user("invig_create_lecturer", "Lecturer Only")

    def test_head_sees_midterm_and_final_cards(self):
        client = Client()
        client.force_login(self.ac_head)
        with patch("apps.exams_invigilation.services.cycle_services.resolve_current_invigilation_term") as mock_term:
            mock_term.return_value = (
                type(
                    "Cfg",
                    (),
                    {
                        "semester": "S2",
                        "academic_year": "2025-26",
                        "term_code": "SPRING",
                        "term_label": "2026 Spring",
                        "season_term_label": "Spring 2026",
                    },
                )(),
                "",
            )
            resp = client.get(reverse("exams_invigilation:cycle_create"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Midterm Exams")
        self.assertContains(resp, "Final Exams")
        self.assertNotContains(resp, 'name="academic_year"')
        self.assertNotContains(resp, 'name="unit"')

    def test_lecturer_cannot_access_create_page(self):
        client = Client()
        client.force_login(self.lecturer)
        resp = client.get(reverse("exams_invigilation:cycle_create"))
        self.assertEqual(resp.status_code, 403)

    def test_head_can_create_final_cycle(self):
        result = cycle_services.create_invigilation_cycle(
            user=self.ac_head,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            today=SPRING_2026,
        )
        self.assertTrue(result.ok, result.error_message)
        self.assertTrue(result.created)
        self.assertEqual(result.cycle.unit, SHARED_UNIT)
        self.assertEqual(result.cycle.branch, SHARED_BRANCH)
        self.assertEqual(result.cycle.semester, "S2")
        self.assertEqual(result.cycle.academic_year, "2025-26")
        self.assertEqual(result.cycle.term_code, "SPRING")
        self.assertEqual(result.cycle.title, "Spring 2026 — Final Exams")

    def test_head_can_create_midterm_cycle(self):
        result = cycle_services.create_invigilation_cycle(
            user=self.ac_head,
            exam_type=InvigilationCycle.EXAM_TYPE_MIDTERM,
            today=SPRING_2026,
        )
        self.assertTrue(result.ok, result.error_message)
        self.assertTrue(result.created)
        self.assertEqual(result.cycle.exam_type, InvigilationCycle.EXAM_TYPE_MIDTERM)
        self.assertEqual(result.cycle.title, "Spring 2026 — Midterm Exams")

    def test_midterm_and_final_coexist_same_term(self):
        mid = cycle_services.create_invigilation_cycle(
            user=self.ac_head,
            exam_type=InvigilationCycle.EXAM_TYPE_MIDTERM,
            today=SPRING_2026,
        )
        final = cycle_services.create_invigilation_cycle(
            user=self.ac_head,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            today=SPRING_2026,
        )
        self.assertTrue(mid.created)
        self.assertTrue(final.created)
        self.assertNotEqual(mid.cycle.pk, final.cycle.pk)

    def test_duplicate_final_opens_existing(self):
        first = cycle_services.create_invigilation_cycle(
            user=self.ac_head,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            today=SPRING_2026,
        )
        second = cycle_services.create_invigilation_cycle(
            user=self.ac_head,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            today=SPRING_2026,
        )
        self.assertTrue(second.ok)
        self.assertFalse(second.created)
        self.assertEqual(first.cycle.pk, second.cycle.pk)

    def test_duplicate_midterm_opens_existing(self):
        first = cycle_services.create_invigilation_cycle(
            user=self.ac_head,
            exam_type=InvigilationCycle.EXAM_TYPE_MIDTERM,
            today=SPRING_2026,
        )
        second = cycle_services.create_invigilation_cycle(
            user=self.ac_head,
            exam_type=InvigilationCycle.EXAM_TYPE_MIDTERM,
            today=SPRING_2026,
        )
        self.assertFalse(second.created)
        self.assertEqual(first.cycle.pk, second.cycle.pk)

    def test_title_generated_from_term_helpers(self):
        title = build_invigilation_cycle_title(
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            semester="S1",
            academic_year="2025-26",
        )
        self.assertEqual(title, "Fall 2025 — Final Exams")

    def test_missing_term_config_blocks_create(self):
        with patch(
            "apps.exams_invigilation.services.cycle_services.resolve_current_invigilation_term",
            return_value=(None, "Academic calendar is not configured."),
        ):
            result = cycle_services.create_invigilation_cycle(
                user=self.ac_head,
                exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            )
        self.assertFalse(result.ok)
        self.assertIn("configured", result.error_message.lower())

    def test_audit_on_create_includes_exam_type(self):
        result = cycle_services.create_invigilation_cycle(
            user=self.ac_head,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            today=SPRING_2026,
        )
        audit = AuditLog.objects.filter(
            action="INVIGILATION_CYCLE_CREATED",
            entity_type="InvigilationCycle",
            entity_id=result.cycle.pk,
        ).first()
        self.assertIsNotNone(audit)
        self.assertEqual(audit.after.get("exam_type"), InvigilationCycle.EXAM_TYPE_FINAL)

    def test_post_create_redirects_to_detail(self):
        client = Client()
        client.force_login(self.ac_head)
        resp = client.post(
            reverse("exams_invigilation:cycle_create"),
            {"exam_type": InvigilationCycle.EXAM_TYPE_FINAL},
        )
        self.assertEqual(resp.status_code, 302)
        cycle = InvigilationCycle.objects.get(exam_type=InvigilationCycle.EXAM_TYPE_FINAL, unit=SHARED_UNIT)
        resp = client.get(reverse("exams_invigilation:cycle_detail", kwargs={"pk": cycle.pk}))
        self.assertEqual(resp.status_code, 200)

    def test_cycle_list_still_loads_for_head(self):
        cycle_services.create_invigilation_cycle(
            user=self.ac_head,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            today=SPRING_2026,
        )
        client = Client()
        client.force_login(self.ac_head)
        resp = client.get(reverse("exams_invigilation:cycle_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Final Exams")
