from django.test import SimpleTestCase

from apps.advising.data.prerequisite_storage import (
    normalize_prerequisite_corequisite_storage,
    normalize_prerequisite_corequisite_storage_with_catalog_aliases,
)


class PrerequisiteNormalizeTests(SimpleTestCase):
    def test_none_and_blank(self):
        self.assertEqual(normalize_prerequisite_corequisite_storage(""), "")
        self.assertEqual(normalize_prerequisite_corequisite_storage("NONE"), "")

    def test_single_code_spaces_removed(self):
        self.assertEqual(normalize_prerequisite_corequisite_storage("MATH 3121"), "MATH3121")

    def test_and_conjunction(self):
        self.assertEqual(
            normalize_prerequisite_corequisite_storage("EGEC2120 and EGEC2130"),
            "EGEC2120 and EGEC2130",
        )


class CatalogAliasTests(SimpleTestCase):
    """``PREREQ_CODE_FIXES`` maps legacy workbook tokens (e.g. MATH1200 → MATH1202)."""

    def test_math1200_aliases_to_math1202(self):
        self.assertEqual(normalize_prerequisite_corequisite_storage_with_catalog_aliases("MATH1200"), "MATH1202")

    def test_compound_first_token_alias(self):
        self.assertEqual(
            normalize_prerequisite_corequisite_storage_with_catalog_aliases("MATH1200 and MATH2110"),
            "MATH1202 and MATH2110",
        )
