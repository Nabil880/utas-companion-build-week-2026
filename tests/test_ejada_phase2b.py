from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.catalog.models import AcademicTermSequence
from apps.ejada.models import EjadaCycle, EjadaKeyResult, EjadaStaffPlan
from apps.ejada.term_helpers import EJADA_CYCLE_NOT_CONFIGURED

User = get_user_model()

SHARED_UNIT = "Computer Engineering"
SHARED_DEPT = "Engineering & Technology"

FALL_2025_SEMESTER_NUMBER = 68
SPRING_2026_SEMESTER_NUMBER = 69


class EjadaPhase2BTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_ejada_role_templates", stdout=StringIO())

        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.user_hou = User.objects.create_user(
            username="ejada2b_hou", email="ejada2b_hou@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU One",
            email="ejada2b_hou@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Head of Unit",
        )

        cls.user_hou_shinas = User.objects.create_user(
            username="ejada2b_hou_shinas",
            email="ejada2b_hou_shinas@example.com",
            password="testpass123",
        )
        StaffProfile.objects.create(
            user=cls.user_hou_shinas,
            name="HoU Shinas",
            email="ejada2b_hou_shinas@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Shinas",
            designation="Head of Unit",
        )

        cls.user_lecturer = User.objects.create_user(
            username="ejada2b_lec", email="ejada2b_lec@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_lecturer,
            name="Lecturer Two",
            email="ejada2b_lec@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

    def _fall_2025_term_row(self):
        row = AcademicTermSequence.objects.filter(semester_number=FALL_2025_SEMESTER_NUMBER).first()
        self.assertIsNotNone(row)
        self.assertEqual(row.term_code, AcademicTermSequence.TERM_FALL)
        return row

    @override_settings(EJADA_CURRENT_SEMESTER_NUMBER=FALL_2025_SEMESTER_NUMBER)
    def test_hou_can_start_current_cycle_one_click(self):
        client = Client()
        client.force_login(self.user_hou)
        list_resp = client.get(reverse("ejada:cycle_list"))
        self.assertContains(list_resp, "Start current Ejada cycle")

        before = EjadaCycle.objects.count()
        resp = client.post(reverse("ejada:cycle_start_current"), follow=False)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(EjadaCycle.objects.count(), before + 1)

        cycle = EjadaCycle.objects.latest("pk")
        self.assertEqual(cycle.title, "Ejada Cycle 1 (2025\u20132026)")
        self.assertEqual(cycle.academic_year, "2025-26")
        self.assertEqual(cycle.semester, "Fall 2025-26")
        self.assertEqual(cycle.unit, SHARED_UNIT)
        self.assertEqual(cycle.branch, "Muscat")
        self.assertEqual(cycle.created_by_id, self.user_hou.id)

        detail = client.get(reverse("ejada:cycle_detail", kwargs={"pk": cycle.pk}))
        self.assertEqual(detail.status_code, 200)

    @override_settings(EJADA_CURRENT_SEMESTER_NUMBER=FALL_2025_SEMESTER_NUMBER)
    def test_duplicate_start_redirects_to_existing_cycle(self):
        existing = EjadaCycle.objects.create(
            title="Ejada Cycle 1 (2025\u20132026)",
            academic_year="2025-26",
            semester="Fall 2025-26",
            term_code=AcademicTermSequence.TERM_FALL,
            unit=SHARED_UNIT,
            branch="Muscat",
            created_by=self.user_hou,
        )
        client = Client()
        client.force_login(self.user_hou)
        before = EjadaCycle.objects.count()
        resp = client.post(reverse("ejada:cycle_start_current"), follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(EjadaCycle.objects.count(), before)
        self.assertContains(resp, "already exists")
        self.assertEqual(resp.request["PATH_INFO"], reverse("ejada:cycle_detail", kwargs={"pk": existing.pk}))

    @override_settings(EJADA_CURRENT_SEMESTER_NUMBER=FALL_2025_SEMESTER_NUMBER)
    def test_start_current_cycle_respects_branch_unit_uniqueness(self):
        client = Client()
        client.force_login(self.user_hou_shinas)
        resp = client.post(reverse("ejada:cycle_start_current"))
        self.assertEqual(resp.status_code, 302)
        cycle = EjadaCycle.objects.latest("pk")
        self.assertEqual(cycle.branch, "Shinas")
        self.assertEqual(cycle.unit, SHARED_UNIT)

        muscat_cycle = EjadaCycle.objects.create(
            title="Muscat copy",
            academic_year="2025-26",
            semester="Fall 2025-26",
            unit=SHARED_UNIT,
            branch="Muscat",
            created_by=self.user_hou,
        )
        self.assertNotEqual(cycle.pk, muscat_cycle.pk)

    @override_settings(EJADA_CURRENT_SEMESTER_NUMBER=None)
    def test_start_current_fails_closed_when_not_configured(self):
        client = Client()
        client.force_login(self.user_hou)
        list_resp = client.get(reverse("ejada:cycle_list"))
        self.assertContains(list_resp, EJADA_CYCLE_NOT_CONFIGURED)
        self.assertNotContains(list_resp, "Start current Ejada cycle")

        before = EjadaCycle.objects.count()
        resp = client.post(reverse("ejada:cycle_start_current"), follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(EjadaCycle.objects.count(), before)
        self.assertContains(resp, EJADA_CYCLE_NOT_CONFIGURED)

    @override_settings(EJADA_CURRENT_SEMESTER_NUMBER=SPRING_2026_SEMESTER_NUMBER)
    def test_generated_title_for_spring_cycle_two(self):
        row = AcademicTermSequence.objects.filter(semester_number=SPRING_2026_SEMESTER_NUMBER).first()
        self.assertIsNotNone(row)
        self.assertEqual(row.term_code, AcademicTermSequence.TERM_SPRING)

        client = Client()
        client.force_login(self.user_hou)
        client.post(reverse("ejada:cycle_start_current"))
        cycle = EjadaCycle.objects.latest("pk")
        self.assertEqual(cycle.title, "Ejada Cycle 2 (2025\u20132026)")
        self.assertEqual(cycle.semester, "Spring 2025-26")

    @override_settings(EJADA_CURRENT_SEMESTER_NUMBER=FALL_2025_SEMESTER_NUMBER)
    def test_staff_workspace_shows_kr_style_labels_not_internal_codes(self):
        client = Client()
        client.force_login(self.user_hou)
        client.post(reverse("ejada:cycle_start_current"))
        cycle = EjadaCycle.objects.latest("pk")
        client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": cycle.pk}))

        plan = EjadaStaffPlan.objects.get(cycle=cycle, staff_profile__user=self.user_lecturer)
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        resp = lec_client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": plan.pk}))
        self.assertContains(resp, "KR 1.1: Course Delivery &amp; QA Compliance")
        self.assertContains(resp, "Objective 1: Provide quality teaching and learning")
        self.assertNotContains(resp, "<div class=\"list__title\">O1.1</div>")

    @override_settings(EJADA_CURRENT_SEMESTER_NUMBER=FALL_2025_SEMESTER_NUMBER)
    def test_objective_three_over_selection_shows_warning_in_ui(self):
        client = Client()
        client.force_login(self.user_hou)
        client.post(reverse("ejada:cycle_start_current"))
        cycle = EjadaCycle.objects.latest("pk")
        client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": cycle.pk}))
        plan = EjadaStaffPlan.objects.get(cycle=cycle, staff_profile__user=self.user_lecturer)

        optional = list(
            EjadaKeyResult.objects.filter(
                objective__staff_plan=plan,
                contributes_to_optional_pool=True,
            ).order_by("sort_order", "pk")
        )
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        resp = lec_client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": plan.pk}))
        self.assertContains(resp, "Selected:")
        self.assertContains(resp, "Required: 30.00%")

        post_resp = lec_client.post(
            reverse("ejada:staff_plan_confirm", kwargs={"plan_id": plan.pk}),
            {"selected_kr": [kr.pk for kr in optional[:3]]},
            follow=True,
        )
        self.assertEqual(post_resp.status_code, 200)
        plan.refresh_from_db()
        self.assertEqual(plan.status, EjadaStaffPlan.STATUS_AWAITING_STAFF_CONFIRMATION)

    @override_settings(EJADA_CURRENT_SEMESTER_NUMBER=FALL_2025_SEMESTER_NUMBER)
    def test_objective_three_exact_weight_confirmation_still_works(self):
        client = Client()
        client.force_login(self.user_hou)
        client.post(reverse("ejada:cycle_start_current"))
        cycle = EjadaCycle.objects.latest("pk")
        client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": cycle.pk}))
        plan = EjadaStaffPlan.objects.get(cycle=cycle, staff_profile__user=self.user_lecturer)

        optional = list(
            EjadaKeyResult.objects.filter(
                objective__staff_plan=plan,
                contributes_to_optional_pool=True,
            ).order_by("sort_order", "pk")
        )
        selected = [optional[0].pk, optional[1].pk]
        selected_weight = sum((kr.weight for kr in optional[:2]), Decimal("0"))
        self.assertEqual(selected_weight, Decimal("30"))

        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        resp = lec_client.post(
            reverse("ejada:staff_plan_confirm", kwargs={"plan_id": plan.pk}),
            {"selected_kr": selected},
        )
        self.assertEqual(resp.status_code, 302)
        plan.refresh_from_db()
        self.assertEqual(plan.status, EjadaStaffPlan.STATUS_CONFIRMED)

    @override_settings(EJADA_CURRENT_SEMESTER_NUMBER=FALL_2025_SEMESTER_NUMBER)
    def test_staff_view_hides_not_applicable_block_after_confirmation(self):
        client = Client()
        client.force_login(self.user_hou)
        client.post(reverse("ejada:cycle_start_current"))
        cycle = EjadaCycle.objects.latest("pk")
        client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": cycle.pk}))
        plan = EjadaStaffPlan.objects.get(cycle=cycle, staff_profile__user=self.user_lecturer)

        optional = list(
            EjadaKeyResult.objects.filter(
                objective__staff_plan=plan,
                contributes_to_optional_pool=True,
            ).order_by("sort_order", "pk")
        )
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        lec_client.post(
            reverse("ejada:staff_plan_confirm", kwargs={"plan_id": plan.pk}),
            {"selected_kr": [optional[0].pk, optional[1].pk]},
        )
        resp = lec_client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": plan.pk}))
        self.assertNotContains(resp, "Not applicable key results")
        self.assertNotContains(resp, "Other optional activities not selected")

    @override_settings(EJADA_CURRENT_SEMESTER_NUMBER=FALL_2025_SEMESTER_NUMBER)
    def test_staff_cannot_see_performance_labels_before_hou_approval(self):
        client = Client()
        client.force_login(self.user_hou)
        client.post(reverse("ejada:cycle_start_current"))
        cycle = EjadaCycle.objects.latest("pk")
        client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": cycle.pk}))
        plan = EjadaStaffPlan.objects.get(cycle=cycle, staff_profile__user=self.user_lecturer)

        optional = list(
            EjadaKeyResult.objects.filter(
                objective__staff_plan=plan,
                contributes_to_optional_pool=True,
            ).order_by("sort_order", "pk")
        )
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        lec_client.post(
            reverse("ejada:staff_plan_confirm", kwargs={"plan_id": plan.pk}),
            {"selected_kr": [optional[0].pk, optional[1].pk]},
        )

        kr = EjadaKeyResult.objects.get(objective__staff_plan=plan, code="O1.2")
        lec_client.post(
            reverse("ejada:staff_plan_kr_upload_evidence", kwargs={"plan_id": plan.pk, "kr_id": kr.pk}),
            {
                "title": "Evidence",
                "file": SimpleUploadedFile("ev.pdf", b"x", content_type="application/pdf"),
            },
        )
        lec_client.post(
            reverse("ejada:staff_plan_kr_submit", kwargs={"plan_id": plan.pk, "kr_id": kr.pk}),
        )
        kr.refresh_from_db()
        self.assertEqual(kr.reviewer_user_id, self.user_hou.id)

        hou_client = Client()
        hou_client.force_login(self.user_hou)
        hou_client.post(
            reverse("ejada:reviewer_detail", kwargs={"kr_id": kr.pk}),
            {
                "action": "mark_reviewed",
                "performance_level": EjadaKeyResult.PERFORMANCE_MEET,
                "reviewer_remarks": "Good work",
            },
        )

        resp = lec_client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": plan.pk}))
        self.assertNotContains(resp, "Meet Expectation")
        self.assertNotContains(resp, "Below Expectation")
        self.assertNotContains(resp, "Above Expectation")
        self.assertNotContains(resp, "Performance index preview")
        self.assertContains(resp, "awaiting Head of Unit approval")

    @override_settings(EJADA_CURRENT_SEMESTER_NUMBER=FALL_2025_SEMESTER_NUMBER)
    def test_hou_review_still_shows_performance_details(self):
        client = Client()
        client.force_login(self.user_hou)
        client.post(reverse("ejada:cycle_start_current"))
        cycle = EjadaCycle.objects.latest("pk")
        client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": cycle.pk}))
        plan = EjadaStaffPlan.objects.get(cycle=cycle, staff_profile__user=self.user_lecturer)

        optional = list(
            EjadaKeyResult.objects.filter(
                objective__staff_plan=plan,
                contributes_to_optional_pool=True,
            ).order_by("sort_order", "pk")
        )
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        lec_client.post(
            reverse("ejada:staff_plan_confirm", kwargs={"plan_id": plan.pk}),
            {"selected_kr": [optional[0].pk, optional[1].pk]},
        )

        kr = EjadaKeyResult.objects.get(objective__staff_plan=plan, code="O1.2")
        lec_client.post(
            reverse("ejada:staff_plan_kr_upload_evidence", kwargs={"plan_id": plan.pk, "kr_id": kr.pk}),
            {
                "title": "Evidence",
                "file": SimpleUploadedFile("ev.pdf", b"x", content_type="application/pdf"),
            },
        )
        lec_client.post(
            reverse("ejada:staff_plan_kr_submit", kwargs={"plan_id": plan.pk, "kr_id": kr.pk}),
        )
        client.post(
            reverse("ejada:reviewer_detail", kwargs={"kr_id": kr.pk}),
            {
                "action": "mark_reviewed",
                "performance_level": EjadaKeyResult.PERFORMANCE_MEET,
            },
        )

        hou_resp = client.get(reverse("ejada:hou_staff_plan_review", kwargs={"plan_id": plan.pk}))
        self.assertContains(hou_resp, "Meet Expectation")
        self.assertContains(hou_resp, "Reviewed key results")
