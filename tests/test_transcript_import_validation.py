from django.test import TestCase, override_settings
from django.utils import timezone

from apps.advising.transcript_import_validation import (
    _anchor_term_row_for_import,
    validate_transcript_semester_freshness,
)


class TranscriptImportValidationTests(TestCase):
    def test_anchor_term_is_not_after_current_calendar_year(self):
        anchor = _anchor_term_row_for_import()
        self.assertIsNotNone(anchor)
        self.assertLessEqual(anchor.year, timezone.now().year)

    @override_settings(ADVISING_IMPORT_ANCHOR_TERM_LABEL="2025 Spring")
    def test_explicit_anchor_term_label_override(self):
        anchor = _anchor_term_row_for_import()
        self.assertEqual(anchor.term_label, "2025 Spring")

    def test_validate_accepts_typical_latest_semester(self):
        ok, err = validate_transcript_semester_freshness("2025 Fall")
        self.assertTrue(ok, err)
