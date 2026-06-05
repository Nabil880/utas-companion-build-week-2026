"""Phase 4C filter preview helpers remain importable; primary UI moved to scope constellation (Phase 5A)."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.catalog.models import Course
from apps.observatory.services.filter_preview import build_preview_leadership_scope

User = get_user_model()


@override_settings(OPENAI_API_KEY="sk-test-filter-preview")
class ObservatoryFilterPreviewModuleTests(TestCase):
    """Filter preview service is unchanged; dropdown lab is no longer on /observatory/."""

    def test_build_preview_leadership_scope_still_works(self):
        scope = build_preview_leadership_scope({})
        self.assertTrue(scope.display_label)

    def test_overview_has_no_preview_dropdown_fields(self):
        Course.objects.create(
            code="FPX1",
            title="x",
            unit="U",
            branch="Muscat",
            department="D",
            active=True,
        )
        su = User.objects.create_superuser("fp_su", "fp_su@t.invalid", "x")
        client = Client()
        client.force_login(su)
        r = client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'name="preview_academic_year"', html=False)
