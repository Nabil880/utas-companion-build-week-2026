"""COURSE-WORKSPACE-H2B-E-B: Approved Staff Timetable revision flow."""

from __future__ import annotations

import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.course_workspace.models import (
    CourseOffering,
    CourseStaffAssignment,
    StaffSemesterTimetable,
)
from apps.course_workspace.qa_compliance_display import build_staff_timetable_card_state
from apps.course_workspace.timetable_constants import (
    AUDIT_STAFF_TIMETABLE_REVISION_STARTED,
    DOCX_UNDER_REVISION_MESSAGE,
    REVISION_HELPER_MESSAGE,
    REVISION_IN_PROGRESS_HELPER,
    STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME,
    STATUS_APPROVED,
    STATUS_ARCHIVED,
    STATUS_DRAFT,
    STATUS_REVISION_DRAFT,
    STATUS_SUBMITTED,
)
from apps.course_workspace.timetable_docx import (
    assess_docx_generation_eligibility,
    generate_and_store_staff_timetable_docx,
)
from apps.course_workspace.timetable_services import (
    add_or_update_timetable_course_line,
    add_timetable_custom_grid_block,
    approve_staff_timetable,
    create_or_get_staff_timetable,
    return_staff_timetable,
    start_staff_timetable_revision,
    submit_staff_timetable,
    update_staff_timetable_meta,
    user_can_edit_staff_timetable,
    user_can_start_staff_timetable_revision,
)
from apps.dashboard.views import _merge_dashboard_my_tasks
from apps.workflows.models import AuditLog
from tests.staff_timetable_test_helpers import ensure_grid_placement_complete
from tests.staff_timetable_sig_utils import staff_tt_signature_file

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


def _seed_template(media_root: Path) -> Path:
    tpl_dir = media_root / "course_workspace_templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    dest = tpl_dir / STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME
    from django.conf import settings

    source = Path(settings.BASE_DIR) / STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME
    shutil.copy2(source, dest)
    return dest


@override_settings()
class StaffTimetableH2BEBRevisionTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_dir = tempfile.mkdtemp(prefix="h2beb_media_")
        _seed_template(Path(cls._media_dir))
        cls._override = override_settings(MEDIA_ROOT=cls._media_dir)
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        shutil.rmtree(cls._media_dir, ignore_errors=True)
        super().tearDownClass()

    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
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
        cls.term.start_date = today - timedelta(days=14)
        cls.term.end_date = today + timedelta(days=60)
        cls.term.is_active = True
        cls.term.save(update_fields=["start_date", "end_date", "is_active"])

        cls.course = Course.objects.create(
            code="H2BEB100",
            title="Revision Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=3,
            active=True,
        )

        cls.owner = User.objects.create_user(
            username="h2beb_owner", email="h2beb.owner@example.com", password="pass"
        )
        cls.pc = User.objects.create_user(
            username="h2beb_pc", email="h2beb.pc@example.com", password="pass"
        )
        cls.stranger = User.objects.create_user(
            username="h2beb_stranger",
            email="h2beb.stranger@example.com",
            password="pass",
        )

        cls.owner_sp = StaffProfile.objects.create(
            user=cls.owner,
            name="H2BEB Owner",
            email=cls.owner.email,
            role=cls.role_lecturer,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.pc,
            name="H2BEB PC Reviewer",
            email=cls.pc.email,
            role=cls.role_pc,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.stranger,
            name="H2BEB Stranger",
            email=cls.stranger.email,
            role=cls.role_lecturer,
            unit=UNIT,
            specialization="Mechanical Engineering",
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )

        cls.offering = CourseOffering.objects.create(
            course=cls.course,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            status=CourseOffering.Status.ACTIVE,
            created_by=cls.pc,
        )
        CourseStaffAssignment.objects.create(
            offering=cls.offering,
            staff_profile=cls.owner_sp,
            role=CourseStaffAssignment.Role.COORDINATOR,
            assigned_by=cls.pc,
            is_active=True,
        )

    def setUp(self):
        StaffSemesterTimetable.objects.filter(staff_profile=self.owner_sp).delete()

    def _approved_timetable(self, *, with_docx: bool = False):
        result = create_or_get_staff_timetable(self.owner, self.term)
        self.assertTrue(result.ok)
        tt = result.timetable
        add_or_update_timetable_course_line(
            self.owner, tt, self.offering, sections_raw="1"
        )
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        tt.refresh_from_db()
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        tt.refresh_from_db()
        self.assertEqual(tt.status, STATUS_APPROVED)
        if with_docx:
            gen = generate_and_store_staff_timetable_docx(self.owner, tt)
            self.assertTrue(gen.ok, gen.error)
            tt.refresh_from_db()
            self.assertTrue(bool(tt.generated_docx))
        return tt

    def _client(self, user):
        c = Client()
        c.force_login(user)
        return c

    def test_approved_detail_shows_revise_for_owner(self):
        tt = self._approved_timetable()
        resp = self._client(self.owner).get(
            reverse("course_workspace:staff_timetable_detail", kwargs={"pk": tt.pk})
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Revise timetable")
        self.assertNotContains(resp, REVISION_HELPER_MESSAGE)

    def test_non_approved_does_not_show_revise(self):
        result = create_or_get_staff_timetable(self.owner, self.term)
        tt = result.timetable
        resp = self._client(self.owner).get(
            reverse("course_workspace:staff_timetable_detail", kwargs={"pk": tt.pk})
        )
        self.assertNotContains(resp, "Revise timetable")
        self.assertFalse(user_can_start_staff_timetable_revision(self.owner, tt))

    def test_owner_can_start_revision(self):
        tt = self._approved_timetable(with_docx=True)
        old_name = tt.generated_docx.name
        resp = self._client(self.owner).post(
            reverse("course_workspace:staff_timetable_revise", kwargs={"pk": tt.pk}),
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        tt.refresh_from_db()
        self.assertEqual(tt.status, STATUS_REVISION_DRAFT)
        self.assertTrue(user_can_edit_staff_timetable(self.owner, tt))
        self.assertEqual(tt.generated_docx.name, old_name)
        self.assertTrue(
            AuditLog.objects.filter(
                action=AUDIT_STAFF_TIMETABLE_REVISION_STARTED,
                entity_id=str(tt.pk),
            ).exists()
        )
        page_view_count = AuditLog.objects.filter(
            action__icontains="PAGE",
            entity_id=str(tt.pk),
        ).count()
        self.assertEqual(page_view_count, 0)

    def test_unrelated_staff_cannot_start_revision(self):
        tt = self._approved_timetable()
        resp = self._client(self.stranger).post(
            reverse("course_workspace:staff_timetable_revise", kwargs={"pk": tt.pk})
        )
        self.assertEqual(resp.status_code, 403)
        tt.refresh_from_db()
        self.assertEqual(tt.status, STATUS_APPROVED)

    def test_reviewer_cannot_start_revision_unless_owner(self):
        tt = self._approved_timetable()
        resp = self._client(self.pc).post(
            reverse("course_workspace:staff_timetable_revise", kwargs={"pk": tt.pk})
        )
        self.assertEqual(resp.status_code, 403)
        tt.refresh_from_db()
        self.assertEqual(tt.status, STATUS_APPROVED)

    def test_archived_cannot_be_revised_by_owner(self):
        tt = self._approved_timetable()
        tt.status = STATUS_ARCHIVED
        tt.archived_at = timezone.now()
        tt.save(update_fields=["status", "archived_at", "updated_at"])
        self.assertFalse(user_can_start_staff_timetable_revision(self.owner, tt))
        resp = self._client(self.owner).post(
            reverse("course_workspace:staff_timetable_revise", kwargs={"pk": tt.pk})
        )
        self.assertEqual(resp.status_code, 403)

    def test_revision_can_edit_sections_hours_time_and_grid(self):
        tt = self._approved_timetable()
        start_staff_timetable_revision(self.owner, tt)
        tt.refresh_from_db()
        add_or_update_timetable_course_line(
            self.owner, tt, self.offering, sections_raw="1,2"
        )
        update_staff_timetable_meta(
            self.owner,
            tt,
            project_hours=Decimal("2.00"),
            committee_hours=Decimal("1.50"),
            sunday_time_in_out="8:00 AM – 3:00 PM",
            monday_time_in_out="9:00 AM – 4:00 PM",
        )
        tt.grid_blocks.all().delete()
        ensure_grid_placement_complete(self.owner, tt)
        add_timetable_custom_grid_block(
            self.owner,
            tt,
            day="WED",
            start_minutes=16 * 60,
            end_minutes=17 * 60,
            custom_label="Office hour",
        )
        tt.refresh_from_db()
        line = tt.course_lines.get()
        self.assertEqual(line.sections_normalized, [1, 2])
        self.assertEqual(tt.project_hours, Decimal("2.00"))
        self.assertEqual(tt.committee_hours, Decimal("1.50"))
        self.assertEqual(tt.sunday_time_in_out, "8:00 AM – 3:00 PM")
        self.assertTrue(tt.grid_blocks.filter(custom_label="Office hour").exists())

    def test_submit_gating_still_applies_after_revision(self):
        tt = self._approved_timetable()
        start_staff_timetable_revision(self.owner, tt)
        tt.refresh_from_db()
        add_or_update_timetable_course_line(
            self.owner, tt, self.offering, sections_raw="1,2"
        )
        # Only section 1 placed — incomplete
        with self.assertRaises(ValidationError):
            submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        tt.grid_blocks.all().delete()
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        tt.refresh_from_db()
        self.assertEqual(tt.status, STATUS_SUBMITTED)

    def test_docx_preserved_and_generation_blocked_under_revision(self):
        tt = self._approved_timetable(with_docx=True)
        old_name = tt.generated_docx.name
        start_staff_timetable_revision(self.owner, tt)
        tt.refresh_from_db()
        self.assertEqual(tt.generated_docx.name, old_name)
        elig = assess_docx_generation_eligibility(self.owner, tt)
        self.assertFalse(elig.ok)
        self.assertEqual(elig.error, DOCX_UNDER_REVISION_MESSAGE)
        gen = generate_and_store_staff_timetable_docx(self.owner, tt)
        self.assertFalse(gen.ok)
        resp = self._client(self.owner).get(
            reverse(
                "course_workspace:staff_timetable_download_docx", kwargs={"pk": tt.pk}
            )
        )
        self.assertEqual(resp.status_code, 200)
        detail = self._client(self.owner).get(
            reverse("course_workspace:staff_timetable_detail", kwargs={"pk": tt.pk})
        )
        self.assertContains(detail, DOCX_UNDER_REVISION_MESSAGE)
        self.assertContains(detail, "Edit timetable")
        self.assertNotContains(detail, "Download approved timetable")
        self.assertNotContains(detail, "Download last approved timetable DOCX")
        self.assertNotContains(detail, "Generate official timetable")
        self.assertNotContains(detail, "Regenerate official timetable")

    def test_reapproval_allows_docx_regenerate_with_updated_data(self):
        tt = self._approved_timetable(with_docx=True)
        start_staff_timetable_revision(self.owner, tt)
        tt.refresh_from_db()
        update_staff_timetable_meta(
            self.owner,
            tt,
            project_hours=Decimal("4.00"),
            committee_hours=Decimal("0"),
            sunday_time_in_out="8:00 AM – 3:00 PM",
        )
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        tt.refresh_from_db()
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        tt.refresh_from_db()
        self.assertEqual(tt.status, STATUS_APPROVED)
        elig = assess_docx_generation_eligibility(self.owner, tt)
        self.assertTrue(elig.ok)
        gen = generate_and_store_staff_timetable_docx(self.owner, tt)
        self.assertTrue(gen.ok, gen.error)
        tt.refresh_from_db()
        self.assertTrue(bool(tt.generated_docx))
        from apps.course_workspace.timetable_docx import build_staff_timetable_docx_context

        ctx = build_staff_timetable_docx_context(tt)
        self.assertEqual(ctx.get("project_hours"), "")
        self.assertEqual(ctx.get("sunday_time_in_out"), "8:00 AM – 3:00 PM")

    def test_revision_submit_creates_and_clears_my_tasks(self):
        tt = self._approved_timetable()
        start_staff_timetable_revision(self.owner, tt)
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        tt.refresh_from_db()
        items = [
            i
            for i in _merge_dashboard_my_tasks(self.pc)
            if i.get("type") == "staff_timetable_review"
            and i["timetable"].pk == tt.pk
        ]
        self.assertEqual(len(items), 1)
        html = self._client(self.pc).get(reverse("dashboard_home")).content.decode()
        self.assertIn("Review staff timetable", html)

        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        self.assertEqual(
            [
                i
                for i in _merge_dashboard_my_tasks(self.pc)
                if i.get("type") == "staff_timetable_review"
                and i["timetable"].pk == tt.pk
            ],
            [],
        )

        # Return path after another revision submit
        start_staff_timetable_revision(self.owner, tt)
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        tt.refresh_from_db()
        return_staff_timetable(self.pc, tt, remarks="Please fix hours")
        self.assertEqual(
            [
                i
                for i in _merge_dashboard_my_tasks(self.pc)
                if i.get("type") == "staff_timetable_review"
                and i["timetable"].pk == tt.pk
            ],
            [],
        )

    def test_semester_qa_card_revision_states(self):
        tt = self._approved_timetable(with_docx=True)
        card = build_staff_timetable_card_state(self.owner, self.term)
        self.assertTrue(card.can_revise)
        self.assertEqual(card.status_label, "Approved")
        self.assertEqual(card.revision_helper, "")
        self.assertEqual(card.helper, "")

        start_staff_timetable_revision(self.owner, tt)
        card = build_staff_timetable_card_state(self.owner, self.term)
        self.assertEqual(card.status_label, "Draft revision")
        self.assertTrue(card.can_edit)
        self.assertTrue(card.can_submit)
        self.assertFalse(card.can_revise)
        self.assertEqual(card.helper, REVISION_IN_PROGRESS_HELPER)
        self.assertTrue(card.has_generated_docx)
        self.assertEqual(
            card.download_docx_label, "Download last approved timetable DOCX"
        )
        self.assertEqual(card.docx_helper, DOCX_UNDER_REVISION_MESSAGE)

        qa = self._client(self.owner).get(
            reverse("course_workspace:semester_qa_compliance")
        )
        self.assertContains(qa, "Draft revision")
        self.assertContains(qa, REVISION_IN_PROGRESS_HELPER)
        self.assertContains(qa, "View timetable")
        self.assertNotContains(qa, "Download last approved timetable DOCX")
        self.assertNotContains(qa, "Edit timetable")
        self.assertNotContains(qa, "Revise timetable")

        # After re-approval, QA still View-only; Revise is on detail
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        qa2 = self._client(self.owner).get(
            reverse("course_workspace:semester_qa_compliance")
        )
        self.assertContains(qa2, "View timetable")
        self.assertContains(qa2, "Approved")
        self.assertNotContains(qa2, "Revise timetable")
        detail = self._client(self.owner).get(
            reverse("course_workspace:staff_timetable_detail", kwargs={"pk": tt.pk})
        )
        self.assertContains(detail, "Revise timetable")
        self.assertContains(detail, "Download approved timetable")

    def test_service_start_revision_from_non_approved_fails(self):
        result = create_or_get_staff_timetable(self.owner, self.term)
        tt = result.timetable
        with self.assertRaises(Exception):
            start_staff_timetable_revision(self.owner, tt)
        self.assertEqual(tt.status, STATUS_DRAFT)
