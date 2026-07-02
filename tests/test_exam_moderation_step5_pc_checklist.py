from django.test import SimpleTestCase

from apps.exam_moderation.step5_pc import (
    MODERATION_FORM_PC_CHECKLIST_KEYS,
    pc_checklist_signoff_error_message,
)


class PcChecklistSignoffErrorMessageTests(SimpleTestCase):
    def test_none_when_all_yes(self):
        checklist = {k: "YES" for k in MODERATION_FORM_PC_CHECKLIST_KEYS}
        self.assertIsNone(pc_checklist_signoff_error_message(checklist))

    def test_missing_item_lists_label(self):
        checklist = {k: "YES" for k in MODERATION_FORM_PC_CHECKLIST_KEYS}
        checklist["front_page_layout_ok"] = ""
        msg = pc_checklist_signoff_error_message(checklist)
        self.assertIsNotNone(msg)
        self.assertIn("Still unanswered", msg)
        self.assertIn("Front page layout", msg)

    def test_non_yes_lists_label(self):
        checklist = {k: "YES" for k in MODERATION_FORM_PC_CHECKLIST_KEYS}
        checklist["marks_distribution_ok"] = "NO"
        msg = pc_checklist_signoff_error_message(checklist)
        self.assertIsNotNone(msg)
        self.assertIn("must be marked Yes", msg)
        self.assertIn("Distribution of marks", msg)
