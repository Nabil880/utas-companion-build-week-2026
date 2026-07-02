"""FYP C2.5 — institutional current/next term options and UPC cycle creation."""

from datetime import date
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence
from apps.final_year_projects import cycle_services
from apps.final_year_projects.term_resolution import (
    TERM_NEXT_NOT_CONFIGURED_MSG,
    TERM_OPTION_UNAVAILABLE_MSG,
    institutional_current_term_code_year,
    resolve_current_academic_term_row,
    resolve_fyp_cycle_term_options,
    resolve_next_academic_term_row,
)
from apps.final_year_projects.models import FYPUnitCycle

EECE_UNIT = "Electrical, Electronics & Computer Engineering"
FALL_2025_SEMESTER_NUMBER = 68
SPRING_2025_SEMESTER_NUMBER = 66
SPRING_2026_SEMESTER_NUMBER = 69
SUMMER_2026_SEMESTER_NUMBER = 70
FALL_2026_SEMESTER_NUMBER = 71
SPRING_2027_SEMESTER_NUMBER = 72


def _staff(user, *, unit, spec, branch, role):
    StaffProfile.objects.create(
        user=user,
        name=user.username,
        email=user.email,
        unit=unit,
        specialization=spec,
        branch=branch,
        role=role,
    )


class FYPInstitutionalTermResolverC25Tests(TestCase):
    def test_february_2025_current_spring_2025_semester_66(self):
        code, year = institutional_current_term_code_year(date(2025, 2, 10))
        self.assertEqual(code, AcademicTermSequence.TERM_SPRING)
        self.assertEqual(year, 2025)
        opt = resolve_fyp_cycle_term_options(today=date(2025, 2, 10))["current"]
        self.assertEqual(opt.term_label, "2025 Spring")
        self.assertEqual(opt.semester_number, SPRING_2025_SEMESTER_NUMBER)

    def test_march_2026_current_spring_2026_semester_69(self):
        opt = resolve_fyp_cycle_term_options(today=date(2026, 3, 15))["current"]
        self.assertEqual(opt.term_label, "2026 Spring")
        self.assertEqual(opt.semester_number, SPRING_2026_SEMESTER_NUMBER)
        self.assertEqual(opt.display_name, "FYP Spring 2026")

    def test_next_after_spring_2026_is_fall_2026_skipping_summer(self):
        options = resolve_fyp_cycle_term_options(today=date(2026, 3, 15))
        self.assertEqual(options["current"].semester_number, SPRING_2026_SEMESTER_NUMBER)
        nxt = options["next"]
        self.assertTrue(nxt.available)
        self.assertEqual(nxt.term_label, "2026 Fall")
        self.assertEqual(nxt.semester_number, FALL_2026_SEMESTER_NUMBER)
        self.assertEqual(nxt.display_name, "FYP Fall 2026")
        summer = AcademicTermSequence.objects.get(semester_number=SUMMER_2026_SEMESTER_NUMBER)
        self.assertEqual(summer.term_code, AcademicTermSequence.TERM_SUMMER)

    def test_next_after_fall_2026_is_spring_2027(self):
        options = resolve_fyp_cycle_term_options(today=date(2026, 10, 1))
        self.assertEqual(options["current"].semester_number, FALL_2026_SEMESTER_NUMBER)
        nxt = options["next"]
        self.assertTrue(nxt.available)
        self.assertEqual(nxt.term_label, "2027 Spring")
        self.assertEqual(nxt.semester_number, SPRING_2027_SEMESTER_NUMBER)

    def test_next_after_fall_2025_is_spring_2026(self):
        options = resolve_fyp_cycle_term_options(today=date(2025, 10, 1))
        self.assertEqual(options["current"].semester_number, FALL_2025_SEMESTER_NUMBER)
        nxt = options["next"]
        self.assertTrue(nxt.available)
        self.assertEqual(nxt.term_label, "2026 Spring")
        self.assertEqual(nxt.semester_number, SPRING_2026_SEMESTER_NUMBER)

    def test_august_transition_current_spring_next_fall_same_year(self):
        options = resolve_fyp_cycle_term_options(today=date(2026, 8, 15))
        self.assertEqual(options["current"].term_label, "2026 Spring")
        self.assertEqual(options["current"].semester_number, SPRING_2026_SEMESTER_NUMBER)
        self.assertEqual(options["next"].term_label, "2026 Fall")
        self.assertEqual(options["next"].semester_number, FALL_2026_SEMESTER_NUMBER)

    def test_fyp_options_never_show_summer(self):
        for today in (
            date(2025, 3, 1),
            date(2025, 10, 1),
            date(2026, 3, 15),
            date(2026, 8, 10),
            date(2026, 10, 1),
        ):
            options = resolve_fyp_cycle_term_options(today=today)
            for slot in ("current", "next"):
                opt = options[slot]
                if opt.available:
                    self.assertIn(
                        opt.term_code,
                        (AcademicTermSequence.TERM_SPRING, AcademicTermSequence.TERM_FALL),
                    )

    def test_next_semester_number_always_greater_than_current_when_available(self):
        for today in (date(2025, 3, 1), date(2025, 10, 1), date(2026, 3, 15), date(2026, 8, 10)):
            options = resolve_fyp_cycle_term_options(today=today)
            if options["current"].available and options["next"].available:
                self.assertGreater(
                    options["next"].semester_number,
                    options["current"].semester_number,
                )

    def test_missing_spring_2026_disables_current_option(self):
        row = AcademicTermSequence.objects.get(semester_number=SPRING_2026_SEMESTER_NUMBER)
        row.is_active = False
        row.save(update_fields=["is_active"])
        try:
            opt = resolve_fyp_cycle_term_options(today=date(2026, 3, 15))["current"]
            self.assertFalse(opt.available)
            self.assertEqual(opt.unavailable_message, TERM_OPTION_UNAVAILABLE_MSG)
        finally:
            row.is_active = True
            row.save(update_fields=["is_active"])

    def test_missing_fall_2026_disables_next_option(self):
        row = AcademicTermSequence.objects.get(semester_number=FALL_2026_SEMESTER_NUMBER)
        row.is_active = False
        row.save(update_fields=["is_active"])
        try:
            nxt = resolve_fyp_cycle_term_options(today=date(2026, 3, 15))["next"]
            self.assertFalse(nxt.available)
            self.assertEqual(nxt.unavailable_message, TERM_NEXT_NOT_CONFIGURED_MSG)
        finally:
            row.is_active = True
            row.save(update_fields=["is_active"])

    def test_resolve_next_skips_summer_row(self):
        current = AcademicTermSequence.objects.get(semester_number=SPRING_2026_SEMESTER_NUMBER)
        nxt = resolve_next_academic_term_row(current)
        self.assertEqual(nxt.semester_number, FALL_2026_SEMESTER_NUMBER)

    def test_configured_semester_number_overrides_month_rule(self):
        with override_settings(FYP_CURRENT_SEMESTER_NUMBER=FALL_2025_SEMESTER_NUMBER):
            row, source = resolve_current_academic_term_row(today=date(2026, 3, 15))
        self.assertEqual(source, "semester_number")
        self.assertEqual(row.term_label, "2025 Fall")
        self.assertEqual(row.semester_number, FALL_2025_SEMESTER_NUMBER)


class FYPCycleCreateChooseUIC25Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.upc = User.objects.create_user("c25_upc", "c25_upc@test.edu", "pass")
        cls.su = User.objects.create_superuser("c25_su", "c25_su@test.edu", "pass")
        _staff(
            cls.upc,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_upc,
        )

    def test_upc_sees_corrected_spring_69_fall_71_cards(self):
        with patch(
            "apps.final_year_projects.term_resolution.timezone.localdate",
            return_value=date(2026, 3, 15),
        ):
            c = Client()
            c.force_login(self.upc)
            r = c.get(reverse("final_year_projects:cycle_create"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Current semester")
        self.assertContains(r, "Next semester")
        self.assertContains(r, "FYP Spring 2026")
        self.assertContains(r, "Semester 69")
        self.assertContains(r, "FYP Fall 2026")
        self.assertContains(r, "Semester 71")
        self.assertNotContains(r, "Summer")

    def test_unavailable_term_disables_create(self):
        row = AcademicTermSequence.objects.get(semester_number=SPRING_2026_SEMESTER_NUMBER)
        row.is_active = False
        row.save(update_fields=["is_active"])
        try:
            with patch(
                "apps.final_year_projects.term_resolution.timezone.localdate",
                return_value=date(2026, 3, 15),
            ):
                c = Client()
                c.force_login(self.upc)
                r = c.get(reverse("final_year_projects:cycle_create"))
            self.assertContains(r, TERM_OPTION_UNAVAILABLE_MSG)
            self.assertContains(r, "disabled")
        finally:
            row.is_active = True
            row.save(update_fields=["is_active"])


class FYPCycleCreateFromOptionC25Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.upc = User.objects.create_user("c25_cr_upc", "c25_cr_upc@test.edu", "pass")
        _staff(
            cls.upc,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_upc,
        )

    def test_upc_creates_current_semester_cycle(self):
        with patch(
            "apps.final_year_projects.term_resolution.timezone.localdate",
            return_value=date(2026, 3, 15),
        ):
            c = Client()
            c.force_login(self.upc)
            r = c.post(reverse("final_year_projects:cycle_create"), {"choice": "current"})
        self.assertEqual(r.status_code, 302)
        cycle = FYPUnitCycle.objects.get(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2025-26",
            semester="S2",
        )
        self.assertEqual(cycle.display_name, "FYP Spring 2026")

    def test_upc_creates_next_semester_cycle(self):
        with patch(
            "apps.final_year_projects.term_resolution.timezone.localdate",
            return_value=date(2025, 10, 15),
        ):
            c = Client()
            c.force_login(self.upc)
            r = c.post(reverse("final_year_projects:cycle_create"), {"choice": "next"})
        self.assertEqual(r.status_code, 302)
        cycle = FYPUnitCycle.objects.get(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            academic_year="2025-26",
            semester="S2",
        )
        self.assertEqual(cycle.display_name, "FYP Spring 2026")
