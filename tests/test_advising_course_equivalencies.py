"""Legacy transcript → current plan code equivalencies (explicit map only)."""

from django.test import SimpleTestCase

from apps.advising.course_equivalencies import (
    canonicalize_advising_course_code,
    course_equivalency_note,
    frozenset_advising_identity_codes,
    is_legacy_equivalent_code,
    is_unmapped_watchlist_legacy,
    legacy_mapping_pairs_for_display,
)


class EquivalencyHelperTests(SimpleTestCase):
    def test_entw1200_maps_unen1203(self):
        self.assertEqual(canonicalize_advising_course_code("ENTW1200"), "UNEN1203")
        self.assertEqual(canonicalize_advising_course_code(" entw1200 "), "UNEN1203")
        self.assertTrue(is_legacy_equivalent_code("ENTW1200"))
        self.assertIn("TECHNICAL WRITING", course_equivalency_note("ENTW1200"))

    def test_phys1211_maps_phys1220(self):
        self.assertEqual(canonicalize_advising_course_code("PHYS1211"), "PHYS1220")

    def test_math1200_maps_math1202(self):
        self.assertEqual(canonicalize_advising_course_code("MATH1200"), "MATH1202")

    def test_eere2201_maps_egre1230(self):
        self.assertEqual(canonicalize_advising_course_code("EERE2201"), "EGRE1230")

    def test_bamg2111_maps_unep2109(self):
        self.assertEqual(canonicalize_advising_course_code("BAMG2111"), "UNEP2109")

    def test_itad1100_not_auto_mapped(self):
        self.assertEqual(canonicalize_advising_course_code("ITAD1100"), "ITAD1100")
        self.assertFalse(is_legacy_equivalent_code("ITAD1100"))
        self.assertTrue(is_unmapped_watchlist_legacy("ITAD1100"))

    def test_legacy_pairs_sorted_nonempty(self):
        pairs = legacy_mapping_pairs_for_display()
        self.assertGreater(len(pairs), 5)
        self.assertIn(("ENTW1200", "UNEN1203"), pairs)

    def test_registration_identity_set_applies_equivalency(self):
        fs = frozenset_advising_identity_codes(["ENTW1200", "EGCO2120P"])
        self.assertIn("UNEN1203", fs)
        self.assertIn("EGCO2120", fs)

