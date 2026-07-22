"""COURSE-WORKSPACE-H2B-E-C: Staff Timetable action button simplification."""

from __future__ import annotations

import io
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from docx import Document

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.course_workspace.models import (
    CourseOffering,
    CourseStaffAssignment,
    StaffSemesterTimetable,
)
from apps.course_workspace.timetable_constants import (
    AUDIT_STAFF_TIMETABLE_DOCX_GENERATED,
    DOCX_NOT_APPROVED_MESSAGE,
    DOCX_READY_HELPER,
    DOCX_WILL_GENERATE_HELPER,
    DOCX_WILL_REFRESH_HELPER,
    STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME,
    STATUS_APPROVED,
    STATUS_REVISION_DRAFT,
)
from apps.course_workspace.timetable_docx import (
    is_staff_timetable_docx_stale,
    staff_timetable_docx_status_helper,
)
from apps.course_workspace.timetable_services import (
    add_or_update_timetable_course_line,
    add_timetable_custom_grid_block,
    approve_staff_timetable,
    create_or_get_staff_timetable,
    start_staff_timetable_revision,
    submit_staff_timetable,
    update_staff_timetable_meta,
)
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


def _docx_text(data: bytes) -> str:
    doc = Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return "\n".join(parts)


@override_settings()
class StaffTimetableH2BECActionSimplificationTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_dir = tempfile.mkdtemp(prefix="h2bec_media_")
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
            code="H2BEC100",
            title="Action Simplify Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=0,
            active=True,
        )
        cls.owner = User.objects.create_user(
            username="h2bec_owner", email="h2bec.owner@example.com", password="pass"
        )
        cls.pc = User.objects.create_user(
            username="h2bec_pc", email="h2bec.pc@example.com", password="pass"
        )
        cls.owner_sp = StaffProfile.objects.create(
            user=cls.owner,
            name="H2BEC Owner",
            email=cls.owner.email,
            role=cls.role_lecturer,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.pc,
            name="H2BEC PC",
            email=cls.pc.email,
            role=cls.role_pc,
            unit=UNIT,
            specialization=SPEC,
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
        AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED).delete()

    def _client(self, user):
        c = Client()
        c.force_login(user)
        return c

    def _approved(self):
        result = create_or_get_staff_timetable(self.owner, self.term)
        tt = result.timetable
        add_or_update_timetable_course_line(
            self.owner, tt, self.offering, sections_raw="1"
        )
        update_staff_timetable_meta(
            self.owner,
            tt,
            project_hours=Decimal("1"),
            committee_hours=Decimal("0"),
            sunday_time_in_out="8:00 AM – 3:00 PM",
            monday_time_in_out="9:00 AM – 4:00 PM",
        )
        ensure_grid_placement_complete(self.owner, tt)
        add_timetable_custom_grid_block(
            self.owner,
            tt,
            day="THU",
            start_minutes=16 * 60,
            end_minutes=17 * 60,
            custom_label="Consultation",
        )
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        tt.refresh_from_db()
        return tt

    def test_qa_approved_view_only_no_docx_or_revise(self):
        tt = self._approved()
        resp = self._client(self.owner).get(
            reverse("course_workspace:semester_qa_compliance")
        )
        self.assertContains(resp, "View timetable")
        self.assertContains(
            resp, reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertNotContains(resp, "Revise timetable")
        self.assertNotContains(resp, "Download official timetable")
        self.assertNotContains(resp, "Regenerate official timetable")
        self.assertNotContains(resp, "Generate official timetable")
        self.assertNotContains(resp, "Download approved timetable")

    def test_qa_non_approved_shows_view_only(self):
        result = create_or_get_staff_timetable(self.owner, self.term)
        tt = result.timetable
        resp = self._client(self.owner).get(
            reverse("course_workspace:semester_qa_compliance")
        )
        self.assertContains(resp, "View timetable")
        self.assertContains(
            resp, reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertNotContains(resp, "Edit timetable")
        self.assertNotContains(resp, "Submit for approval")

    def test_approved_detail_shows_revise_and_official_docx(self):
        tt = self._approved()
        resp = self._client(self.owner).get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertContains(resp, "Revise timetable")
        self.assertContains(resp, "Download approved timetable")
        self.assertContains(resp, DOCX_WILL_GENERATE_HELPER)
        self.assertNotContains(resp, DOCX_READY_HELPER)
        self.assertNotContains(resp, "Official timetable generated")
        self.assertNotContains(resp, "Download official timetable")
        self.assertNotContains(resp, "Regenerate official timetable")
        self.assertNotContains(resp, "Generate official timetable")
        self.assertContains(resp, "Back to Courses QA Compliance")

    def test_revision_detail_shows_edit_not_official_docx(self):
        tt = self._approved()
        start_staff_timetable_revision(self.owner, tt)
        tt.refresh_from_db()
        self.assertEqual(tt.status, STATUS_REVISION_DRAFT)
        resp = self._client(self.owner).get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertContains(resp, "Edit timetable")
        self.assertContains(resp, "Open timetable grid")
        self.assertNotContains(resp, "Download approved timetable")
        self.assertNotContains(resp, "Generate official timetable")

    def test_official_docx_generates_when_missing(self):
        tt = self._approved()
        self.assertFalse(bool(tt.generated_docx))
        before = AuditLog.objects.filter(
            action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED
        ).count()
        resp = self._client(self.owner).post(
            reverse("course_workspace:staff_timetable_official_docx", args=[tt.pk])
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            resp["Content-Type"],
        )
        tt.refresh_from_db()
        self.assertTrue(bool(tt.generated_docx))
        self.assertEqual(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED).count(),
            before + 1,
        )
        text = _docx_text(b"".join(resp.streaming_content))
        self.assertIn("H2BEC100", text)
        self.assertIn("Consultation", text)
        self.assertIn("8:00 AM – 3:00 PM", text)

    def test_official_docx_current_download_no_new_audit(self):
        tt = self._approved()
        self._client(self.owner).post(
            reverse("course_workspace:staff_timetable_official_docx", args=[tt.pk])
        )
        tt.refresh_from_db()
        self.assertFalse(is_staff_timetable_docx_stale(tt))
        self.assertEqual(staff_timetable_docx_status_helper(tt), DOCX_READY_HELPER)
        before = AuditLog.objects.filter(
            action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED
        ).count()
        resp = self._client(self.owner).post(
            reverse("course_workspace:staff_timetable_official_docx", args=[tt.pk])
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED).count(),
            before,
        )

    def test_official_docx_stale_regenerates(self):
        tt = self._approved()
        self._client(self.owner).post(
            reverse("course_workspace:staff_timetable_official_docx", args=[tt.pk])
        )
        tt.refresh_from_db()
        old_at = tt.generated_at
        start_staff_timetable_revision(self.owner, tt)
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        tt.refresh_from_db()
        self.assertEqual(tt.status, STATUS_APPROVED)
        self.assertTrue(is_staff_timetable_docx_stale(tt))
        self.assertEqual(
            staff_timetable_docx_status_helper(tt), DOCX_WILL_REFRESH_HELPER
        )
        before = AuditLog.objects.filter(
            action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED
        ).count()
        resp = self._client(self.owner).post(
            reverse("course_workspace:staff_timetable_official_docx", args=[tt.pk])
        )
        self.assertEqual(resp.status_code, 200)
        tt.refresh_from_db()
        self.assertGreater(tt.generated_at, old_at)
        self.assertFalse(is_staff_timetable_docx_stale(tt))
        self.assertEqual(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED).count(),
            before + 1,
        )

    def test_non_approved_official_docx_blocked(self):
        result = create_or_get_staff_timetable(self.owner, self.term)
        tt = result.timetable
        resp = self._client(self.owner).post(
            reverse("course_workspace:staff_timetable_official_docx", args=[tt.pk]),
            follow=True,
        )
        self.assertContains(resp, DOCX_NOT_APPROVED_MESSAGE)
        self.assertFalse(bool(tt.generated_docx))
        self.assertEqual(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED).count(),
            0,
        )

    def test_plain_download_and_page_view_no_generate_audit(self):
        tt = self._approved()
        self._client(self.owner).post(
            reverse("course_workspace:staff_timetable_official_docx", args=[tt.pk])
        )
        before = AuditLog.objects.filter(
            action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED
        ).count()
        self._client(self.owner).get(
            reverse("course_workspace:staff_timetable_download_docx", args=[tt.pk])
        )
        self._client(self.owner).get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertEqual(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED).count(),
            before,
        )
        self.assertFalse(
            AuditLog.objects.filter(
                action__icontains="PAGE", entity_id=str(tt.pk)
            ).exists()
        )
