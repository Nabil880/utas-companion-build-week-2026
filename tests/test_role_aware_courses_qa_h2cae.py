"""COURSE-WORKSPACE-H2C-A-E — role-aware My Courses / Courses QA / follow-up."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.cdp_builder.course_workspace_create import (
    academic_year_from_offering_term,
    semester_term_from_offering,
)
from apps.cdp_builder.models import CDPDocument
from apps.course_workspace.cdp_participant_sync import sync_course_staff_from_approved_cdp
from apps.course_workspace.course_delivery_followup_services import (
    MISSING_PRACTICAL_TOPICS_MESSAGE,
    build_cdp_topic_choices,
)
from apps.course_workspace.course_file_audit_readiness import (
    SOURCE_INSTRUCTOR_NA,
    apply_role_aware_readiness_overlays,
    summarize_course_file_audit_readiness,
)
from apps.course_workspace.course_file_score import compute_course_file_score
from apps.course_workspace.models import CourseStaffAssignment
from apps.course_workspace.qa_compliance_display import build_semester_qa_compliance_page
from apps.course_workspace.role_display import (
    ROLE_COORDINATOR,
    ROLE_INSTRUCTOR,
    ROLE_LECTURER,
    get_course_display_code_for_role,
)
from apps.course_workspace.services import assign_course_staff, create_or_get_course_offering

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


class RoleAwareCoursesQaH2CAETests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        today = timezone.localdate()
        cls.term, _ = AcademicTermSequence.objects.get_or_create(
            year=2026,
            term_code=AcademicTermSequence.TERM_SPRING,
            defaults={
                "term_label": "2026 Spring",
                "semester_number": 69,
                "sort_order": 69,
                "is_active": True,
            },
        )
        AcademicTermSequence.objects.exclude(pk=cls.term.pk).update(
            start_date=None, end_date=None
        )
        cls.term.start_date = today - timedelta(days=7)
        cls.term.end_date = today + timedelta(days=60)
        cls.term.is_active = True
        cls.term.save(update_fields=["start_date", "end_date", "is_active"])

        cls.course = Course.objects.create(
            code="H2CAE130",
            title="COMPUTER PROGRAMMING FOR ENGINEERING",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.superuser = User.objects.create_superuser(
            username="h2cae_qa_super", email="h2cae.qa.super@example.com", password="pass"
        )
        cls.coord = User.objects.create_user(
            username="h2cae_coord", email="coord.h2cae@example.com", password="pass"
        )
        cls.lecturer = User.objects.create_user(
            username="h2cae_lect", email="lect.h2cae@example.com", password="pass"
        )
        cls.instructor = User.objects.create_user(
            username="h2cae_inst", email="inst.h2cae@example.com", password="pass"
        )
        cls.unrelated = User.objects.create_user(
            username="h2cae_none", email="none.h2cae@example.com", password="pass"
        )
        cls.cross_branch = User.objects.create_user(
            username="h2cae_xbranch", email="xbranch.h2cae@example.com", password="pass"
        )
        for user, name, branch in (
            (cls.coord, "Coord", UtasBranch.MUSCAT),
            (cls.lecturer, "Lecturer", UtasBranch.MUSCAT),
            (cls.instructor, "Instructor", UtasBranch.MUSCAT),
            (cls.unrelated, "Unrelated", UtasBranch.MUSCAT),
            (cls.cross_branch, "Cross", UtasBranch.SALALAH),
        ):
            StaffProfile.objects.create(
                user=user,
                name=name,
                email=user.email,
                role=cls.role_lecturer,
                branch=branch,
                unit=UNIT,
                department=DEPT,
                specialization=SPEC,
            )

        cls.offering, _ = create_or_get_course_offering(
            actor=cls.superuser,
            course=cls.course,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        assign_course_staff(
            actor=cls.superuser,
            offering=cls.offering,
            staff_profile=cls.coord.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
        )

        cls.academic_year = academic_year_from_offering_term(cls.offering)
        cls.semester = semester_term_from_offering(cls.offering)

        cls.cdp = CDPDocument.objects.create(
            owner=cls.coord,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester=cls.semester or "Spring",
            academic_year=cls.academic_year,
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={
                "semester_term": cls.semester or "Spring",
                "faculty": [
                    {"name": "Coord", "email": "coord.h2cae@example.com"},
                    {"name": "Lecturer", "email": "lect.h2cae@example.com"},
                ],
                "prepared_by": [
                    {
                        "staff_name": "Instructor",
                        "email": "inst.h2cae@example.com",
                        "staff_user_id": str(cls.instructor.pk),
                    }
                ],
                "weekly_theory": [
                    {"week_no": "1", "topic": "Theory intro"},
                    {"week_no": "2", "topic": "Theory loops"},
                ],
                "weekly_practical": [
                    {"week_no": "1", "topic": "Lab setup"},
                    {"week_no": "2", "topic": "Lab loops"},
                ],
            },
        )
        sync_course_staff_from_approved_cdp(cls.cdp, actor=cls.superuser)

        cls.my_courses_url = reverse("course_workspace:my_courses")
        cls.qa_url = reverse("course_workspace:semester_qa_compliance")
        cls.followup_url = reverse(
            "course_workspace:course_delivery_followup", args=[cls.offering.pk]
        )

    # --- My Courses -------------------------------------------------------

    def test_coordinator_sees_code_and_pill(self):
        c = Client()
        c.force_login(self.coord)
        resp = c.get(self.my_courses_url)
        self.assertContains(resp, "H2CAE130 — COMPUTER PROGRAMMING FOR ENGINEERING")
        self.assertContains(resp, "Coordinator")
        self.assertNotContains(resp, "H2CAE130P")
        self.assertContains(resp, "Open Courses QA Compliance")

    def test_lecturer_sees_code_and_pill(self):
        c = Client()
        c.force_login(self.lecturer)
        resp = c.get(self.my_courses_url)
        self.assertContains(resp, "H2CAE130 — COMPUTER PROGRAMMING FOR ENGINEERING")
        self.assertContains(resp, "Lecturer")
        self.assertNotContains(resp, "No courses are currently assigned to you.")
        self.assertContains(resp, "Open Courses QA Compliance")

    def test_instructor_sees_p_suffix_and_pill(self):
        c = Client()
        c.force_login(self.instructor)
        resp = c.get(self.my_courses_url)
        self.assertContains(resp, "H2CAE130P — COMPUTER PROGRAMMING FOR ENGINEERING")
        self.assertContains(resp, "Instructor")
        self.assertNotContains(resp, "No courses are currently assigned to you.")
        self.assertContains(resp, "Open Courses QA Compliance")

    # --- Courses QA cards -------------------------------------------------

    def test_lecturer_and_instructor_on_qa_page(self):
        for user, code, role in (
            (self.coord, "H2CAE130", "Coordinator"),
            (self.lecturer, "H2CAE130", "Lecturer"),
            (self.instructor, "H2CAE130P", "Instructor"),
        ):
            c = Client()
            c.force_login(user)
            resp = c.get(self.qa_url)
            self.assertContains(resp, "Current semester courses")
            self.assertContains(resp, f"{code} — COMPUTER PROGRAMMING FOR ENGINEERING")
            self.assertContains(resp, role)

    def test_display_helper_rules(self):
        self.assertEqual(get_course_display_code_for_role("H2CAE130", ROLE_COORDINATOR), "H2CAE130")
        self.assertEqual(get_course_display_code_for_role("H2CAE130", ROLE_LECTURER), "H2CAE130")
        self.assertEqual(get_course_display_code_for_role("H2CAE130", ROLE_INSTRUCTOR), "H2CAE130P")

    # --- Follow-up topic source -------------------------------------------

    def test_theory_vs_practical_choices(self):
        theory = build_cdp_topic_choices(self.cdp, source="theory")
        practical = build_cdp_topic_choices(self.cdp, source="practical")
        theory_topics = {c["topic"] for c in theory}
        practical_topics = {c["topic"] for c in practical}
        self.assertIn("Theory intro", theory_topics)
        self.assertNotIn("Lab setup", theory_topics)
        self.assertIn("Lab setup", practical_topics)
        self.assertNotIn("Theory intro", practical_topics)

    def test_coord_lecturer_followup_uses_theory(self):
        for user in (self.coord, self.lecturer):
            c = Client()
            c.force_login(user)
            # Need timetable sections — follow-up may block; still check choices API path.
            from apps.course_workspace.models import (
                StaffSemesterTimetable,
                StaffTimetableCourseLine,
            )

            StaffSemesterTimetable.objects.filter(
                staff_profile=user.staff_profile, term=self.term
            ).delete()
            tt = StaffSemesterTimetable.objects.create(
                staff_profile=user.staff_profile,
                term=self.term,
                branch=UtasBranch.MUSCAT,
                unit=UNIT,
                specialization=SPEC,
                status="APPROVED",
                created_by=user,
            )
            StaffTimetableCourseLine.objects.create(
                timetable=tt,
                course_offering=self.offering,
                sections_raw="1",
                sections_normalized=[1],
                catalog_contact_hours=3,
                course_hours=3,
                sort_order=0,
            )
            resp = c.get(self.followup_url)
            self.assertContains(resp, "Theory intro")
            self.assertNotContains(resp, "Lab setup")

    def test_instructor_followup_uses_practical(self):
        from apps.course_workspace.models import (
            StaffSemesterTimetable,
            StaffTimetableCourseLine,
        )

        c = Client()
        c.force_login(self.instructor)
        tt = StaffSemesterTimetable.objects.create(
            staff_profile=self.instructor.staff_profile,
            term=self.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            specialization=SPEC,
            status="APPROVED",
            created_by=self.instructor,
        )
        StaffTimetableCourseLine.objects.create(
            timetable=tt,
            course_offering=self.offering,
            sections_raw="1",
            sections_normalized=[1],
            catalog_contact_hours=2,
            course_hours=2,
            sort_order=0,
        )
        resp = c.get(self.followup_url)
        self.assertContains(resp, "Lab setup")
        self.assertNotContains(resp, "Theory intro")
        self.assertContains(resp, "H2CAE130P")

    def test_missing_practical_message(self):
        self.cdp.data["weekly_practical"] = []
        self.cdp.save(update_fields=["data"])
        from apps.course_workspace.models import (
            StaffSemesterTimetable,
            StaffTimetableCourseLine,
        )

        c = Client()
        c.force_login(self.instructor)
        StaffSemesterTimetable.objects.filter(
            staff_profile=self.instructor.staff_profile, term=self.term
        ).delete()
        tt = StaffSemesterTimetable.objects.create(
            staff_profile=self.instructor.staff_profile,
            term=self.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            specialization=SPEC,
            status="APPROVED",
            created_by=self.instructor,
        )
        StaffTimetableCourseLine.objects.create(
            timetable=tt,
            course_offering=self.offering,
            sections_raw="1",
            sections_normalized=[1],
            catalog_contact_hours=2,
            course_hours=2,
            sort_order=0,
        )
        resp = c.get(self.followup_url)
        self.assertContains(resp, MISSING_PRACTICAL_TOPICS_MESSAGE)

    # --- Applicability / score --------------------------------------------

    def _evidence_map(self, user):
        page = build_semester_qa_compliance_page(user)
        self.assertEqual(len(page.course_cards), 1)
        return {r.code: r for r in page.course_cards[0].evidence_rows}

    def test_instructor_cf09_to_cf12_not_applicable(self):
        rows = self._evidence_map(self.instructor)
        for code in ("5", "6", "6.1"):  # cf09 / cf10 / cf11 official numbers — check by title keys
            pass
        # Use readiness overlay directly for item keys; also check page wording.
        readiness = summarize_course_file_audit_readiness(
            self.offering, audited_staff_profile=self.instructor.staff_profile
        )
        overlaid = apply_role_aware_readiness_overlays(readiness, ROLE_INSTRUCTOR)
        by_key = {r.item_key: r for r in overlaid}
        for key in ("cf09", "cf10", "cf11", "cf12"):
            self.assertEqual(by_key[key].display_status, "Not applicable")
            self.assertEqual(by_key[key].source_label, SOURCE_INSTRUCTOR_NA)
        page_rows = self._evidence_map(self.instructor)
        na_actions = [r for r in page_rows.values() if r.action_label == "Not applicable"]
        self.assertGreaterEqual(len(na_actions), 4)

    def test_lecturer_cf10_cf11_cf12_course_level_wording(self):
        page = build_semester_qa_compliance_page(self.lecturer)
        card = page.course_cards[0]
        by_title = {r.title: r for r in card.evidence_rows}
        # Find by action / source wording rather than fragile official numbers alone.
        course_level = [
            r for r in card.evidence_rows if r.action_label == "Handled at course level"
        ]
        self.assertEqual(len(course_level), 3)
        for r in course_level:
            self.assertIn("Course-level", r.hint)

    def test_coordinator_retains_normal_wording(self):
        page = build_semester_qa_compliance_page(self.coord)
        card = page.course_cards[0]
        self.assertFalse(
            any(r.action_label == "Handled at course level" for r in card.evidence_rows)
        )
        self.assertFalse(
            any(
                r.hint == SOURCE_INSTRUCTOR_NA
                for r in card.evidence_rows
                if "Not applicable for practical" in (r.hint or "")
            )
        )

    def test_instructor_score_not_penalized_for_na_rows(self):
        readiness = summarize_course_file_audit_readiness(
            self.offering, audited_staff_profile=self.instructor.staff_profile
        )
        overlaid = apply_role_aware_readiness_overlays(readiness, ROLE_INSTRUCTOR)
        score = compute_course_file_score(overlaid)
        # cf09(15)+cf10(15)+cf11(15)+cf12(2.5) = 47.5 full credit via N/A
        from apps.course_workspace.course_file_audit_constants import SCORE_WEIGHTS

        na_weight = sum(SCORE_WEIGHTS[k] for k in ("cf09", "cf10", "cf11", "cf12"))
        self.assertGreaterEqual(score.score, na_weight)
        page = build_semester_qa_compliance_page(self.instructor)
        self.assertEqual(page.course_cards[0].score_total_display, "100")
        self.assertTrue(page.course_cards[0].result_label)

    def test_lecturer_score_uses_course_level_status(self):
        readiness = summarize_course_file_audit_readiness(
            self.offering, audited_staff_profile=self.lecturer.staff_profile
        )
        overlaid = apply_role_aware_readiness_overlays(readiness, ROLE_LECTURER)
        for row in overlaid:
            if row.item_key in ("cf10", "cf11", "cf12"):
                self.assertIn("Course-level", row.source_label)
        score = compute_course_file_score(overlaid)
        self.assertEqual(score.total, 100.0)

    def test_coordinator_score_unchanged_path(self):
        readiness = summarize_course_file_audit_readiness(
            self.offering, audited_staff_profile=self.coord.staff_profile
        )
        overlaid = apply_role_aware_readiness_overlays(readiness, ROLE_COORDINATOR)
        self.assertEqual(
            compute_course_file_score(readiness).score,
            compute_course_file_score(overlaid).score,
        )

    # --- Permissions ------------------------------------------------------

    def test_synced_roles_can_access_qa(self):
        for user in (self.lecturer, self.instructor):
            c = Client()
            c.force_login(user)
            resp = c.get(self.qa_url)
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, "COMPUTER PROGRAMMING FOR ENGINEERING")

    def test_unrelated_and_cross_branch_cannot_see_course(self):
        for user in (self.unrelated, self.cross_branch):
            c = Client()
            c.force_login(user)
            resp = c.get(self.qa_url)
            self.assertEqual(resp.status_code, 200)
            self.assertNotContains(resp, "H2CAE130")
            resp2 = c.get(self.followup_url)
            self.assertIn(resp2.status_code, (302, 403))
            if resp2.status_code == 200:
                self.assertNotContains(resp2, "Theory intro")
