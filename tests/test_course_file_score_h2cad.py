"""COURSE-WORKSPACE-H2C-A-D — current evidence score + result bands."""

from dataclasses import dataclass

from django.test import Client, TestCase
from django.urls import reverse

from apps.course_workspace.course_file_audit_constants import (
    SCORE_WEIGHTS,
    SYSTEM_AVAILABLE,
    SYSTEM_COMING_NEXT,
    SYSTEM_NOT_APPLICABLE,
    SYSTEM_NOT_OK,
    SYSTEM_PENDING,
)
from apps.course_workspace.course_file_score import (
    compute_course_file_score,
    result_band,
)

from tests.test_course_delivery_followup_h2cab import FollowupBase


@dataclass(frozen=True)
class _StubRow:
    item_key: str
    system_status: str


def _rows(status_by_key):
    return [_StubRow(k, v) for k, v in status_by_key.items()]


def _all(status):
    return {k: status for k in SCORE_WEIGHTS.keys()}


class ScoreWeightTests(TestCase):
    def test_major_rows_weight_15(self):
        for key in ("cf01", "cf02", "cf09", "cf10", "cf11"):
            self.assertEqual(SCORE_WEIGHTS[key], 15.0)

    def test_minor_rows_weight_2_5(self):
        for key in ("cf03", "cf04", "cf05", "cf06", "cf07", "cf08", "cf12", "cf13", "cf14", "cf15"):
            self.assertEqual(SCORE_WEIGHTS[key], 2.5)

    def test_cf16_excluded_from_weights(self):
        self.assertNotIn("cf16", SCORE_WEIGHTS)

    def test_weights_sum_to_100(self):
        self.assertEqual(round(sum(SCORE_WEIGHTS.values()), 1), 100.0)


class ScoreComputationTests(TestCase):
    def test_all_available_full_score(self):
        score = compute_course_file_score(_rows(_all(SYSTEM_AVAILABLE)))
        self.assertEqual(score.score, 100.0)

    def test_available_rows_receive_full_weight(self):
        rows = _rows({"cf01": SYSTEM_AVAILABLE})
        self.assertEqual(compute_course_file_score(rows).score, 15.0)

    def test_pending_rows_zero(self):
        score = compute_course_file_score(_rows(_all(SYSTEM_PENDING)))
        self.assertEqual(score.score, 0.0)

    def test_not_ok_rows_zero(self):
        rows = _rows({"cf01": SYSTEM_NOT_OK, "cf02": SYSTEM_AVAILABLE})
        self.assertEqual(compute_course_file_score(rows).score, 15.0)

    def test_cf08_na_gets_full_credit(self):
        rows = _rows({"cf08": SYSTEM_NOT_APPLICABLE})
        self.assertEqual(compute_course_file_score(rows).score, 2.5)

    def test_cf16_excluded_even_if_available(self):
        rows = _rows({"cf16": SYSTEM_AVAILABLE, "cf01": SYSTEM_AVAILABLE})
        self.assertEqual(compute_course_file_score(rows).score, 15.0)

    def test_coming_next_zero(self):
        rows = _rows({"cf03": SYSTEM_COMING_NEXT})
        self.assertEqual(compute_course_file_score(rows).score, 0.0)


class ResultBandTests(TestCase):
    def test_exceed_band(self):
        self.assertEqual(result_band(92.5), "Exceed Expectations")
        self.assertEqual(result_band(100.0), "Exceed Expectations")

    def test_meet_band(self):
        self.assertEqual(result_band(82.5), "Meet Expectations")
        self.assertEqual(result_band(90.0), "Meet Expectations")

    def test_below_band(self):
        self.assertEqual(result_band(82.4), "Below Expectations")
        self.assertEqual(result_band(0.0), "Below Expectations")

    def test_no_gap_between_80_and_82_5(self):
        # 81 must resolve to a band (Below), not fall into a gap.
        self.assertEqual(result_band(81.0), "Below Expectations")
        self.assertEqual(result_band(82.49), "Below Expectations")


class ScoreUiTests(FollowupBase):
    def setUp(self):
        self.client = Client()
        self.assertTrue(self.client.login(username="fu_coord", password="pass"))
        self.qa_url = reverse("course_workspace:semester_qa_compliance")

    def test_current_evidence_result_shown(self):
        resp = self.client.get(self.qa_url)
        self.assertContains(resp, "Current evidence result")

    def test_final_verification_helper_shown(self):
        resp = self.client.get(self.qa_url)
        self.assertContains(resp, "Final verification will be completed by QA")

    def test_result_band_label_shown(self):
        resp = self.client.get(self.qa_url)
        self.assertContains(resp, "Below Expectations")
