"""COURSE-WORKSPACE-H2B-H: Stale official DOCX regeneration / versioning."""

from __future__ import annotations

import shutil
import tempfile
from datetime import timedelta
from pathlib import Path

from django.contrib.auth import get_user_model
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
from apps.course_workspace.timetable_constants import (
    AUDIT_STAFF_TIMETABLE_DOCX_GENERATED,
    DOCX_PRE_SIGNATURE_WARNING,
    DOCX_WILL_REFRESH_HELPER,
    STAFF_TIMETABLE_DOCX_GENERATOR_VERSION,
    STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME,
    STATUS_APPROVED,
)
from apps.course_workspace.timetable_docx import (
    generate_and_store_staff_timetable_docx,
    is_staff_timetable_docx_stale,
)
from apps.course_workspace.timetable_services import (
    add_or_update_timetable_course_line,
    approve_staff_timetable,
    create_or_get_staff_timetable,
    submit_staff_timetable,
)
from apps.workflows.models import AuditLog
from tests.staff_timetable_sig_utils import staff_tt_signature_file
from tests.staff_timetable_test_helpers import ensure_grid_placement_complete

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


class StaffTimetableH2BHStaleDocxTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_dir = tempfile.mkdtemp(prefix="h2bh_stale_")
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
                "semester_number": 802,
                "sort_order": 802,
                "is_active": True,
            },
        )
        AcademicTermSequence.objects.exclude(pk=cls.term.pk).update(
            start_date=None, end_date=None
        )
        cls.term.term_label = cls.term.term_label or "2026 Spring"
        cls.term.start_date = today - timedelta(days=14)
        cls.term.end_date = today + timedelta(days=60)
        cls.term.is_active = True
        cls.term.save(
            update_fields=["term_label", "start_date", "end_date", "is_active"]
        )

        cls.course = Course.objects.create(
            code="H2BHS100",
            title="Stale Docx Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=0,
            active=True,
        )

        def _user(username, role, name):
            u = User.objects.create_user(
                username=username, email=f"{username}@ex.com", password="pw"
            )
            StaffProfile.objects.create(
                user=u,
                name=name,
                email=f"{username}@ex.com",
                branch=UtasBranch.MUSCAT,
                unit=UNIT,
                department=DEPT,
                specialization=SPEC,
                role=role,
            )
            return u

        cls.owner = _user("h2bh_stale_owner", cls.role_lecturer, "Stale Owner")
        cls.pc = _user("h2bh_stale_pc", cls.role_pc, "Stale PC")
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
            staff_profile=cls.owner.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
            assigned_by=cls.pc,
            is_active=True,
        )

    def _client(self, user):
        c = Client()
        c.force_login(user)
        return c

    def _approved_with_docx(self):
        result = create_or_get_staff_timetable(self.owner, term=self.term)
        tt = result.timetable
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(
            self.owner, tt, signature_file=staff_tt_signature_file("s.png")
        )
        approve_staff_timetable(
            self.pc, tt, signature_file=staff_tt_signature_file("p.png")
        )
        generate_and_store_staff_timetable_docx(self.owner, tt)
        tt.refresh_from_db()
        return tt

    def test_39_blank_version_is_stale(self):
        tt = self._approved_with_docx()
        StaffSemesterTimetable.objects.filter(pk=tt.pk).update(
            generated_docx_version=""
        )
        tt.refresh_from_db()
        self.assertTrue(is_staff_timetable_docx_stale(tt))

    def test_40_mismatched_version_is_stale(self):
        tt = self._approved_with_docx()
        StaffSemesterTimetable.objects.filter(pk=tt.pk).update(
            generated_docx_version="old_generator"
        )
        tt.refresh_from_db()
        self.assertTrue(is_staff_timetable_docx_stale(tt))

    def test_41_current_version_not_stale(self):
        tt = self._approved_with_docx()
        self.assertEqual(tt.generated_docx_version, STAFF_TIMETABLE_DOCX_GENERATOR_VERSION)
        self.assertFalse(is_staff_timetable_docx_stale(tt))

    def test_42_signature_newer_than_generated_at_is_stale(self):
        tt = self._approved_with_docx()
        StaffSemesterTimetable.objects.filter(pk=tt.pk).update(
            generated_at=timezone.now() - timedelta(days=2),
            staff_signed_at=timezone.now() - timedelta(days=1),
            generated_docx_version=STAFF_TIMETABLE_DOCX_GENERATOR_VERSION,
        )
        tt.refresh_from_db()
        self.assertTrue(is_staff_timetable_docx_stale(tt))

    def test_43_45_official_download_regenerates_stale(self):
        tt = self._approved_with_docx()
        old_name = tt.generated_docx.name
        StaffSemesterTimetable.objects.filter(pk=tt.pk).update(
            generated_docx_version=""
        )
        AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED).delete()
        client = self._client(self.owner)
        resp = client.post(
            reverse("course_workspace:staff_timetable_official_docx", args=[tt.pk])
        )
        self.assertEqual(resp.status_code, 200)
        tt.refresh_from_db()
        self.assertEqual(
            tt.generated_docx_version, STAFF_TIMETABLE_DOCX_GENERATOR_VERSION
        )
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED).exists()
        )
        self.assertTrue(tt.generated_docx)

    def test_44_46_current_download_no_regenerate_audit(self):
        tt = self._approved_with_docx()
        AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED).delete()
        name_before = tt.generated_docx.name
        generated_at_before = tt.generated_at
        client = self._client(self.owner)
        resp = client.post(
            reverse("course_workspace:staff_timetable_official_docx", args=[tt.pk])
        )
        self.assertEqual(resp.status_code, 200)
        tt.refresh_from_db()
        self.assertEqual(tt.generated_docx.name, name_before)
        self.assertEqual(tt.generated_at, generated_at_before)
        self.assertFalse(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED).exists()
        )

    def test_47_detail_shows_refresh_helper_when_stale(self):
        tt = self._approved_with_docx()
        StaffSemesterTimetable.objects.filter(pk=tt.pk).update(
            generated_docx_version=""
        )
        client = self._client(self.owner)
        resp = client.get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertContains(resp, DOCX_WILL_REFRESH_HELPER)

    def test_48_old_approved_missing_signatures_warning(self):
        result = create_or_get_staff_timetable(self.owner, term=self.term)
        tt = result.timetable
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        ensure_grid_placement_complete(self.owner, tt)
        # Legacy approved without signatures
        StaffSemesterTimetable.objects.filter(pk=tt.pk).update(
            status=STATUS_APPROVED,
            reviewed_at=timezone.now(),
            staff_signature="",
            pc_signature="",
        )
        client = self._client(self.owner)
        resp = client.get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertContains(resp, DOCX_PRE_SIGNATURE_WARNING)
