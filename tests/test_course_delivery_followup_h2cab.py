"""COURSE-WORKSPACE-H2C-A-B — Courses QA rename + Course Delivery Follow-up (cf03)."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.cdp_builder.models import CDPDocument
from apps.course_workspace.course_delivery_followup_constants import (
    AUDIT_FOLLOWUP_SUBMITTED,
    AUDIT_FOLLOWUP_UPDATED,
    AUDIT_FOLLOWUP_WEEK1_SET,
)
from apps.course_workspace.course_delivery_followup_services import (
    FollowupError,
    build_cdp_topic_choices,
    create_or_get_followup,
    derive_sections_for_staff,
    get_followup_for_staff,
    save_followup_entries,
    set_week1_start_date,
    submit_followup,
    user_can_edit_followup,
    user_can_set_week1,
)
from apps.course_workspace.course_file_audit_readiness import (
    summarize_course_file_audit_readiness,
)
from apps.course_workspace.models import (
    CourseDeliveryFollowupEntry,
    CourseStaffAssignment,
    StaffSemesterTimetable,
    StaffTimetableCourseLine,
)
from apps.course_workspace.services import assign_course_staff, create_or_get_course_offering
from apps.workflows.models import AuditLog

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


class FollowupBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(
            key="HOU", defaults={"name": "Head of Unit"}
        )
        today = timezone.localdate()
        cls.term, _ = AcademicTermSequence.objects.get_or_create(
            term_label="2026 Spring",
            defaults={
                "year": 2026,
                "term_code": AcademicTermSequence.TERM_SPRING,
                "semester_number": 69,
                "sort_order": 69,
                "is_active": True,
            },
        )
        AcademicTermSequence.objects.exclude(pk=cls.term.pk).update(
            start_date=None, end_date=None
        )
        cls.term.start_date = today - timedelta(days=14)
        cls.term.end_date = today + timedelta(days=60)
        cls.term.is_active = True
        cls.term.save(update_fields=["start_date", "end_date", "is_active"])

        cls.course = Course.objects.create(
            code="H2CAB100",
            title="Follow-up Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )

        cls.superuser = User.objects.create_superuser(
            username="fu_super", email="fu.super@example.com", password="pass"
        )
        cls.coord = User.objects.create_user(
            username="fu_coord", email="fu.coord@example.com", password="pass"
        )
        cls.unrelated = User.objects.create_user(
            username="fu_none", email="fu.none@example.com", password="pass"
        )
        cls.cross_branch = User.objects.create_user(
            username="fu_xbranch", email="fu.xbranch@example.com", password="pass"
        )
        cls.pc = User.objects.create_user(
            username="fu_pc", email="fu.pc@example.com", password="pass"
        )
        cls.pc_other_branch = User.objects.create_user(
            username="fu_pc_ob", email="fu.pc.ob@example.com", password="pass"
        )
        cls.pc_other_unit = User.objects.create_user(
            username="fu_pc_ou", email="fu.pc.ou@example.com", password="pass"
        )

        for user, name, role, branch, unit in (
            (cls.coord, "Coord", cls.role_lecturer, UtasBranch.MUSCAT, UNIT),
            (cls.unrelated, "Unrelated", cls.role_lecturer, UtasBranch.MUSCAT, UNIT),
            (cls.cross_branch, "Cross", cls.role_lecturer, UtasBranch.SALALAH, UNIT),
            (cls.pc, "PC", cls.role_pc, UtasBranch.MUSCAT, UNIT),
            (cls.pc_other_branch, "PC OB", cls.role_pc, UtasBranch.SALALAH, UNIT),
            (cls.pc_other_unit, "PC OU", cls.role_pc, UtasBranch.MUSCAT, "Other Unit"),
        ):
            StaffProfile.objects.create(
                user=user,
                name=name,
                email=user.email,
                role=role,
                branch=branch,
                unit=unit,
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

        from apps.cdp_builder.course_workspace_create import (
            academic_year_from_offering_term,
            semester_term_from_offering,
        )

        cls.academic_year = academic_year_from_offering_term(cls.offering)
        cls.semester = semester_term_from_offering(cls.offering)

    # --- fixtures helpers -------------------------------------------------

    def _weekly_theory(self, prefix="Topic"):
        return [
            {"week_no": str(w), "topic": f"{prefix} week {w}"} for w in range(1, 17)
        ]

    def _make_cdp(self, *, status="APPROVED", weekly=None):
        return CDPDocument.objects.create(
            owner=self.coord,
            course_code=self.course.code,
            course_title=self.course.title,
            semester=self.semester or "Spring",
            academic_year=self.academic_year,
            branch=UtasBranch.MUSCAT,
            status=status,
            data={
                "semester_term": self.semester or "Spring",
                "weekly_theory": weekly if weekly is not None else self._weekly_theory(),
            },
        )

    def _make_timetable_with_sections(self, sections=(1, 2), status="APPROVED"):
        tt = StaffSemesterTimetable.objects.create(
            staff_profile=self.coord.staff_profile,
            term=self.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            specialization=SPEC,
            status=status,
            created_by=self.coord,
        )
        StaffTimetableCourseLine.objects.create(
            timetable=tt,
            course_offering=self.offering,
            sections_raw=", ".join(str(s) for s in sections),
            sections_normalized=list(sections),
            catalog_contact_hours=3,
            course_hours=3,
            sort_order=0,
        )
        return tt

    def _full_ready(self, sections=(1,)):
        """Approved CDP + timetable sections + follow-up created for the coordinator."""
        self._make_cdp()
        self._make_timetable_with_sections(sections=sections)
        followup, _ = create_or_get_followup(
            self.superuser, self.offering, self.coord.staff_profile
        )
        return followup

    def _select_one_topic_each(self, followup):
        choices = build_cdp_topic_choices(
            CDPDocument.objects.filter(course_code=self.course.code, status="APPROVED").first()
        )
        key = choices[0]["key"]
        updates = {e.pk: {"topic_keys": [key], "delay_reason": ""} for e in followup.entries.all()}
        return updates

    def _row(self, offering, key, audited=None):
        rows = summarize_course_file_audit_readiness(
            offering, audited_staff_profile=audited or self.coord.staff_profile
        )
        return next(r for r in rows if r.item_key == key)


class RenameAndActionColumnTests(FollowupBase):
    def setUp(self):
        self.client = Client()
        self.assertTrue(self.client.login(username="fu_coord", password="pass"))
        self.qa_url = reverse("course_workspace:semester_qa_compliance")
        self.my_courses_url = reverse("course_workspace:my_courses")

    def test_my_courses_shows_open_courses_qa(self):
        resp = self.client.get(self.my_courses_url)
        self.assertContains(resp, "Open Courses QA Compliance")

    def test_qa_page_title_renamed(self):
        resp = self.client.get(self.qa_url)
        self.assertContains(resp, "Courses QA Compliance")

    def test_back_button_renamed(self):
        tt = self._make_timetable_with_sections()
        resp = self.client.get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertContains(resp, "Back to Courses QA Compliance")

    def test_evidence_table_has_action_column(self):
        resp = self.client.get(self.qa_url)
        self.assertContains(resp, ">Action<")

    def test_cf16_item8_hidden(self):
        # H2C-A-D: item 8 / cf16 is hidden from the staff-facing Courses QA table.
        resp = self.client.get(self.qa_url)
        self.assertNotContains(
            resp, "Satisfactory Organization &amp; Presentation of Course File"
        )

    def test_cf16_overall_check_action_hidden(self):
        # H2C-A-D: cf16 removed staff-facing, so its "Overall check" action is gone.
        resp = self.client.get(self.qa_url)
        self.assertNotContains(resp, "Overall check")

    def test_system_rows_show_system_evidence(self):
        resp = self.client.get(self.qa_url)
        self.assertContains(resp, "System evidence")

    def test_cf03_requires_approved_cdp_without_cdp(self):
        resp = self.client.get(self.qa_url)
        self.assertContains(resp, "Requires approved CDP")

    def test_cf03_open_followup_when_cdp_exists(self):
        self._make_cdp()
        resp = self.client.get(self.qa_url)
        self.assertContains(resp, "Open follow-up")

    def test_attendance_rows_show_self_assessment(self):
        # H2C-A-D: former manual "Coming next" attendance rows are now staff
        # self-assessment; cf16 (the last "Coming next" row) is hidden.
        resp = self.client.get(self.qa_url)
        self.assertNotContains(resp, "Coming next")
        self.assertContains(resp, "Attendance Record")


class Week1SetupTests(FollowupBase):
    def test_pc_same_branch_unit_can_set(self):
        self.assertTrue(user_can_set_week1(self.pc, self.offering))
        schedule = set_week1_start_date(
            self.pc, self.offering, timezone.localdate()
        )
        self.assertEqual(schedule.week1_start_date, timezone.localdate())

    def test_normal_staff_cannot_set(self):
        self.assertFalse(user_can_set_week1(self.coord, self.offering))
        with self.assertRaises(FollowupError):
            set_week1_start_date(self.coord, self.offering, timezone.localdate())

    def test_cross_branch_pc_cannot_set(self):
        self.assertFalse(user_can_set_week1(self.pc_other_branch, self.offering))
        with self.assertRaises(FollowupError):
            set_week1_start_date(
                self.pc_other_branch, self.offering, timezone.localdate()
            )

    def test_other_unit_pc_cannot_set(self):
        self.assertFalse(user_can_set_week1(self.pc_other_unit, self.offering))

    def test_set_week1_writes_audit(self):
        before = AuditLog.objects.filter(action=AUDIT_FOLLOWUP_WEEK1_SET).count()
        set_week1_start_date(self.pc, self.offering, timezone.localdate())
        after = AuditLog.objects.filter(action=AUDIT_FOLLOWUP_WEEK1_SET).count()
        self.assertEqual(after, before + 1)

    def test_setup_view_post_sets_week1(self):
        client = Client()
        self.assertTrue(client.login(username="fu_pc", password="pass"))
        url = reverse(
            "course_workspace:course_delivery_followup_setup", args=[self.offering.pk]
        )
        resp = client.post(url, {"week1_start_date": timezone.localdate().isoformat()})
        self.assertEqual(resp.status_code, 302)
        from apps.course_workspace.models import CourseDeliveryFollowupSchedule

        self.assertTrue(
            CourseDeliveryFollowupSchedule.objects.filter(
                course_offering=self.offering
            ).exists()
        )


class SectionDerivationTests(FollowupBase):
    def test_sections_from_timetable_lines(self):
        self._make_cdp()
        self._make_timetable_with_sections(sections=(1, 2))
        followup, _ = create_or_get_followup(
            self.superuser, self.offering, self.coord.staff_profile
        )
        nums = sorted(s.section_number for s in followup.sections.all())
        self.assertEqual(nums, [1, 2])

    def test_no_sections_shows_complete_timetable_first(self):
        self._make_cdp()  # approved CDP but no timetable
        client = Client()
        self.assertTrue(client.login(username="fu_coord", password="pass"))
        url = reverse(
            "course_workspace:course_delivery_followup", args=[self.offering.pk]
        )
        resp = client.get(url)
        self.assertContains(resp, "Complete the Staff Timetable first.")

    def test_sections_not_invented(self):
        self._make_cdp()
        sections, _label = derive_sections_for_staff(
            self.offering, self.coord.staff_profile
        )
        self.assertEqual(sections, [])
        with self.assertRaises(FollowupError):
            create_or_get_followup(
                self.superuser, self.offering, self.coord.staff_profile
            )


class CdpTopicTests(FollowupBase):
    def test_followup_requires_approved_cdp(self):
        self._make_timetable_with_sections()
        with self.assertRaises(FollowupError):
            create_or_get_followup(
                self.superuser, self.offering, self.coord.staff_profile
            )

    def test_week2_planned_combines_cdp_weeks_1_2(self):
        followup = self._full_ready()
        entry = followup.entries.get(week_no=2)
        self.assertIn("week 1", entry.planned_topics)
        self.assertIn("week 2", entry.planned_topics)
        self.assertNotIn("week 3", entry.planned_topics)

    def test_week4_planned_combines_cdp_weeks_3_4(self):
        followup = self._full_ready()
        entry = followup.entries.get(week_no=4)
        self.assertIn("week 3", entry.planned_topics)
        self.assertIn("week 4", entry.planned_topics)
        self.assertNotIn("week 2", entry.planned_topics)

    def test_exactly_eight_entries_per_section(self):
        followup = self._full_ready(sections=(1, 2))
        for section in followup.sections.all():
            self.assertEqual(section.entries.count(), 8)

    def test_planned_snapshot_stable_when_cdp_changes(self):
        followup = self._full_ready()
        entry = followup.entries.get(week_no=2)
        original = entry.planned_topics
        cdp = CDPDocument.objects.get(course_code=self.course.code, status="APPROVED")
        cdp.data["weekly_theory"] = self._weekly_theory(prefix="CHANGED")
        cdp.save(update_fields=["data"])
        create_or_get_followup(self.superuser, self.offering, self.coord.staff_profile)
        entry.refresh_from_db()
        self.assertEqual(entry.planned_topics, original)

    def test_actual_choices_full_distribution(self):
        self._full_ready()
        cdp = CDPDocument.objects.get(course_code=self.course.code, status="APPROVED")
        choices = build_cdp_topic_choices(cdp)
        weeks = {c["week_no"] for c in choices}
        self.assertEqual(len(choices), 16)
        self.assertIn(1, weeks)
        self.assertIn(16, weeks)

    def test_actual_topics_stored_as_snapshot(self):
        followup = self._full_ready()
        updates = self._select_one_topic_each(followup)
        save_followup_entries(self.coord, followup, updates)
        entry = followup.entries.first()
        self.assertTrue(entry.actual_topic_keys)
        self.assertTrue(entry.actual_topics_delivered)

    def test_actual_topics_not_free_text(self):
        followup = self._full_ready()
        entry = followup.entries.first()
        save_followup_entries(
            self.coord,
            followup,
            {entry.pk: {"topic_keys": ["bogus-key"], "delay_reason": ""}},
        )
        entry.refresh_from_db()
        self.assertEqual(entry.actual_topic_keys, [])


class FollowupEditTests(FollowupBase):
    def test_assigned_staff_can_open(self):
        self._full_ready()
        client = Client()
        self.assertTrue(client.login(username="fu_coord", password="pass"))
        url = reverse(
            "course_workspace:course_delivery_followup", args=[self.offering.pk]
        )
        resp = client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Course Delivery Follow-up")

    def test_assigned_staff_can_save_selected_topics(self):
        followup = self._full_ready()
        updates = self._select_one_topic_each(followup)
        save_followup_entries(self.coord, followup, updates)
        self.assertTrue(
            all(e.actual_topic_keys for e in followup.entries.all())
        )

    def test_save_writes_audit(self):
        followup = self._full_ready()
        before = AuditLog.objects.filter(action=AUDIT_FOLLOWUP_UPDATED).count()
        save_followup_entries(self.coord, followup, self._select_one_topic_each(followup))
        after = AuditLog.objects.filter(action=AUDIT_FOLLOWUP_UPDATED).count()
        self.assertEqual(after, before + 1)

    def test_unrelated_staff_cannot_edit(self):
        followup = self._full_ready()
        self.assertFalse(user_can_edit_followup(self.unrelated, followup))
        with self.assertRaises(FollowupError):
            save_followup_entries(
                self.unrelated, followup, self._select_one_topic_each(followup)
            )

    def test_cross_branch_staff_cannot_edit(self):
        followup = self._full_ready()
        self.assertFalse(user_can_edit_followup(self.cross_branch, followup))


class SubmitAndReadinessTests(FollowupBase):
    def test_submit_blocked_when_missing_actual_topic(self):
        followup = self._full_ready()
        with self.assertRaises(FollowupError):
            submit_followup(self.coord, followup)

    def test_submit_succeeds_when_all_selected(self):
        followup = self._full_ready()
        save_followup_entries(self.coord, followup, self._select_one_topic_each(followup))
        submit_followup(self.coord, followup)
        followup.refresh_from_db()
        self.assertEqual(followup.status, "SUBMITTED")
        self.assertTrue(
            all(
                e.status == CourseDeliveryFollowupEntry.Status.SUBMITTED
                for e in followup.entries.all()
            )
        )

    def test_submit_writes_audit(self):
        followup = self._full_ready()
        save_followup_entries(self.coord, followup, self._select_one_topic_each(followup))
        before = AuditLog.objects.filter(action=AUDIT_FOLLOWUP_SUBMITTED).count()
        submit_followup(self.coord, followup)
        after = AuditLog.objects.filter(action=AUDIT_FOLLOWUP_SUBMITTED).count()
        self.assertEqual(after, before + 1)

    def test_cf03_pending_before_submit(self):
        self._full_ready()
        row = self._row(self.offering, "cf03")
        self.assertEqual(row.display_status, "Pending")

    def test_cf03_available_after_submit(self):
        followup = self._full_ready()
        save_followup_entries(self.coord, followup, self._select_one_topic_each(followup))
        submit_followup(self.coord, followup)
        row = self._row(self.offering, "cf03")
        self.assertEqual(row.display_status, "Available")


class Cf16Tests(FollowupBase):
    def test_cf16_visible_and_conservative(self):
        row = self._row(self.offering, "cf16")
        self.assertEqual(row.display_status, "Coming next")
        self.assertIn("Overall Course File evidence completion", row.source_label)

    def test_cf16_not_available_when_cf03_submitted(self):
        followup = self._full_ready()
        save_followup_entries(self.coord, followup, self._select_one_topic_each(followup))
        submit_followup(self.coord, followup)
        cf03 = self._row(self.offering, "cf03")
        cf16 = self._row(self.offering, "cf16")
        self.assertEqual(cf03.display_status, "Available")
        self.assertNotEqual(cf16.display_status, "Available")


class DashboardTaskTests(FollowupBase):
    def setUp(self):
        self.home_url = reverse("dashboard_home")

    def test_pc_sees_set_week1_task(self):
        self._make_cdp()  # approved CDP, no schedule
        client = Client()
        self.assertTrue(client.login(username="fu_pc", password="pass"))
        resp = client.get(self.home_url)
        self.assertContains(resp, "Set course delivery follow-up start date")

    def test_staff_sees_due_task(self):
        self._make_cdp()
        self._make_timetable_with_sections(sections=(1,))
        set_week1_start_date(
            self.pc, self.offering, timezone.localdate() - timedelta(days=40)
        )
        client = Client()
        self.assertTrue(client.login(username="fu_coord", password="pass"))
        resp = client.get(self.home_url)
        self.assertContains(resp, "Update course delivery follow-up")

    def test_submitted_followup_hides_due_task(self):
        followup = self._full_ready(sections=(1,))
        set_week1_start_date(
            self.pc, self.offering, timezone.localdate() - timedelta(days=40)
        )
        save_followup_entries(self.coord, followup, self._select_one_topic_each(followup))
        submit_followup(self.coord, followup)
        client = Client()
        self.assertTrue(client.login(username="fu_coord", password="pass"))
        resp = client.get(self.home_url)
        self.assertNotContains(resp, "Update course delivery follow-up")

    def test_dashboard_home_renders(self):
        client = Client()
        self.assertTrue(client.login(username="fu_coord", password="pass"))
        resp = client.get(self.home_url)
        self.assertEqual(resp.status_code, 200)
