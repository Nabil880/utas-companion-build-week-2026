"""
Academic operations: batch generation skipped-duplicates feedback.
"""

from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.academic_operations import models as am
from apps.catalog.models import AcademicTermSequence

User = get_user_model()

DEPT_EAT = "Engineering & Technology"
UNIT_CE = "Electrical and Computer Engineering"


class TemplateBatchFeedbackTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.r_ops_d, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR_DEPARTMENT",
            defaults={"name": "Ops dept"},
        )
        cls.coord = User.objects.create_user(
            username="fb_coord", email="fb@e.com", password="pw"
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
        cls.term = AcademicTermSequence.objects.create(
            term_label="FB Term",
            year=2091,
            term_code=AcademicTermSequence.TERM_SPRING,
            semester_number=901,
            sort_order=901,
            is_active=True,
        )
        cls.tmpl1 = am.OperationsTaskTemplate.objects.create(
            title="Tpl A",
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
            created_by=cls.coord,
            updated_by=cls.coord,
            target_branch=UtasBranch.MUSCAT,
        )
        cls.tmpl2 = am.OperationsTaskTemplate.objects.create(
            title="Tpl B",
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
            sort_order=2,
            created_by=cls.coord,
            updated_by=cls.coord,
            target_branch=UtasBranch.MUSCAT,
        )

    def _post_payload(self, template_ids):
        return {
            "generation_mode": "academic_week",
            "base_date": "",
            "academic_term": str(self.term.id),
            "term_start_date": date(2026, 2, 2).isoformat(),
            "academic_week_number": "3",
            "template_ids": [str(i) for i in template_ids],
        }

    def test_skipped_duplicate_titles_appear(self):
        c = Client()
        c.login(username="fb_coord", password="pw")
        url = reverse("academic_operations_template_batch_generate")
        c.post(url, self._post_payload([self.tmpl1.id]))
        r = c.post(url, self._post_payload([self.tmpl1.id]), follow=True)
        msgs = [m.message for m in get_messages(r.wsgi_request)]
        self.assertTrue(any("Skipped duplicates:" in m for m in msgs))
        self.assertTrue(any("Tpl A" in m for m in msgs))

    def test_multiple_skipped_duplicates_render_cleanly(self):
        c = Client()
        c.login(username="fb_coord", password="pw")
        url = reverse("academic_operations_template_batch_generate")
        c.post(url, self._post_payload([self.tmpl1.id, self.tmpl2.id]))
        r = c.post(url, self._post_payload([self.tmpl1.id, self.tmpl2.id]), follow=True)
        msgs = [m.message for m in get_messages(r.wsgi_request)]
        line = next(m for m in msgs if "Skipped duplicates:" in m)
        self.assertIn("Tpl A", line)
        self.assertIn("Tpl B", line)
        self.assertTrue(line.endswith("."))

    def test_no_skipped_titles_message_when_none_skipped(self):
        c = Client()
        c.login(username="fb_coord", password="pw")
        url = reverse("academic_operations_template_batch_generate")
        r = c.post(url, self._post_payload([self.tmpl1.id]), follow=True)
        msgs = [m.message for m in get_messages(r.wsgi_request)]
        self.assertFalse(any("Skipped duplicates:" in m for m in msgs))
