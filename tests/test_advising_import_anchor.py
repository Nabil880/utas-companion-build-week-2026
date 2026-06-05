from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.advising.import_settings import get_effective_anchor_term_label, get_effective_max_semester_gap
from apps.advising.models import AdvisingImportSettings

User = get_user_model()


class AdvisingImportAnchorSettingsTests(TestCase):
    def setUp(self):
        self.superuser = User.objects.create_superuser("su_anchor", "su_anchor@example.com", "anchor-pass-9")

    def test_effective_anchor_prefers_database_over_empty_env(self):
        AdvisingImportSettings.objects.update_or_create(
            code="DEFAULT",
            defaults={"transcript_anchor_term_label": "2025 Spring"},
        )
        self.assertEqual(get_effective_anchor_term_label(), "2025 Spring")

    def test_superuser_can_save_and_clear_anchor_via_post(self):
        self.client.login(username="su_anchor", password="anchor-pass-9")
        r = self.client.post(
            reverse("advising_import_anchor_settings"),
            {"transcript_anchor_term_label": "2025 Fall", "action": "save"},
        )
        self.assertEqual(r.status_code, 302)
        row = AdvisingImportSettings.objects.get(code="DEFAULT")
        self.assertEqual(row.transcript_anchor_term_label, "2025 Fall")

        r2 = self.client.post(
            reverse("advising_import_anchor_settings"),
            {"action": "clear_pivot"},
        )
        self.assertEqual(r2.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.transcript_anchor_term_label, "")

    def test_superuser_can_save_and_clear_semester_gap(self):
        self.client.login(username="su_anchor", password="anchor-pass-9")
        r = self.client.post(
            reverse("advising_import_anchor_settings"),
            {
                "transcript_anchor_term_label": "",
                "max_semester_gap": "20",
                "action": "save",
            },
        )
        self.assertEqual(r.status_code, 302)
        row = AdvisingImportSettings.objects.get(code="DEFAULT")
        self.assertEqual(row.max_semester_gap, 20)
        self.assertEqual(get_effective_max_semester_gap(), 20)

        r2 = self.client.post(
            reverse("advising_import_anchor_settings"),
            {"action": "clear_gap"},
        )
        self.assertEqual(r2.status_code, 302)
        row.refresh_from_db()
        self.assertIsNone(row.max_semester_gap)

    def test_non_superuser_cannot_post(self):
        User.objects.create_user("staff_only", "s@example.com", "x")
        self.client.login(username="staff_only", password="x")
        r = self.client.post(
            reverse("advising_import_anchor_settings"),
            {"transcript_anchor_term_label": "2025 Spring", "action": "save"},
        )
        self.assertEqual(r.status_code, 403)
