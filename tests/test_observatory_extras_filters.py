"""Unit tests for Observatory template filters (presentation helpers)."""

from __future__ import annotations

from django.test import SimpleTestCase

from apps.observatory.templatetags.observatory_extras import (
    observatory_ai_as_list,
    observatory_confidence_class,
    observatory_risk_class,
)


class ObservatoryExtrasFiltersTests(SimpleTestCase):
    def test_ai_as_list_string(self):
        self.assertEqual(observatory_ai_as_list("  a  "), ["a"])

    def test_ai_as_list_empty_string(self):
        self.assertEqual(observatory_ai_as_list("   "), [])

    def test_ai_as_list_list(self):
        self.assertEqual(observatory_ai_as_list(["x", "", " y "]), ["x", "y"])

    def test_ai_as_list_none(self):
        self.assertEqual(observatory_ai_as_list(None), [])

    def test_risk_class_moderate(self):
        self.assertIn("observatory-risk--medium", observatory_risk_class("moderate"))

    def test_risk_class_high(self):
        self.assertIn("observatory-risk--high", observatory_risk_class("HIGH"))

    def test_confidence_class_low(self):
        self.assertIn("observatory-confidence--low", observatory_confidence_class("low"))
