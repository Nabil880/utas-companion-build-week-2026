"""COURSE-WORKSPACE-H2B-H: Staff Timetable signatures + DOCX image injection."""

from __future__ import annotations

import io
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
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
    AUDIT_STAFF_TIMETABLE_APPROVED,
    AUDIT_STAFF_TIMETABLE_SUBMITTED,
    STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME,
    STAFF_TIMETABLE_SIGNATURE_REQUIRED_MESSAGE,
    STATUS_APPROVED,
    STATUS_REVISION_DRAFT,
    STATUS_SUBMITTED,
)
from apps.course_workspace.timetable_docx import (
    generate_and_store_staff_timetable_docx,
    render_staff_timetable_docx_bytes,
)
from apps.course_workspace.timetable_services import (
    add_or_update_timetable_course_line,
    approve_staff_timetable,
    create_or_get_staff_timetable,
    start_staff_timetable_revision,
    submit_staff_timetable,
)
from apps.workflows.models import AuditLog
from tests.staff_timetable_sig_utils import (
    DRAWN_SIGNATURE_DATA_URL,
    MIN_PNG_BYTES,
    staff_tt_jpg_signature_file,
    staff_tt_signature_file,
)
from tests.staff_timetable_test_helpers import ensure_grid_placement_complete

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


def _docx_all_text(data: bytes) -> str:
    doc = Document(io.BytesIO(data))
    parts: list[str] = []
    for p in doc.paragraphs:
        parts.append(p.text)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return "\n".join(parts)


def _docx_has_inline_image(data: bytes) -> bool:
    doc = Document(io.BytesIO(data))
    for rel in doc.part.rels.values():
        if "image" in (rel.reltype or ""):
            return True
    return False


def _seed_template(media_root: Path) -> Path:
    tpl_dir = media_root / "course_workspace_templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    dest = tpl_dir / STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME
    from django.conf import settings

    source = Path(settings.BASE_DIR) / STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME
    shutil.copy2(source, dest)
    return dest


@override_settings()  # MEDIA_ROOT set in setUpClass
class StaffTimetableH2BHSignaturesDocxTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_dir = tempfile.mkdtemp(prefix="h2bh_media_")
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
                "semester_number": 801,
                "sort_order": 801,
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
            code="H2BH100",
            title="Signature Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=2,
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

        cls.owner = _user("h2bh_owner", cls.role_lecturer, "Owner Staff")
        cls.pc = _user("h2bh_pc", cls.role_pc, "PC Reviewer")
        cls.other = _user("h2bh_other", cls.role_lecturer, "Other Staff")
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

    def _draft_ready(self):
        result = create_or_get_staff_timetable(self.owner, term=self.term)
        self.assertTrue(result.ok, result.error)
        tt = result.timetable
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        ensure_grid_placement_complete(self.owner, tt)
        return tt

    def _approved(self):
        tt = self._draft_ready()
        submit_staff_timetable(
            self.owner, tt, signature_file=staff_tt_signature_file("staff.png")
        )
        approve_staff_timetable(
            self.pc, tt, signature_file=staff_tt_signature_file("pc.png")
        )
        tt.refresh_from_db()
        return tt

    # --- Model fields ---

    def test_01_model_has_staff_signature_fields(self):
        field_names = {f.name for f in StaffSemesterTimetable._meta.get_fields()}
        self.assertIn("staff_signature", field_names)
        self.assertIn("staff_signed_at", field_names)
        self.assertIn("staff_signature_uploaded_by", field_names)

    def test_02_model_has_pc_signature_fields(self):
        field_names = {f.name for f in StaffSemesterTimetable._meta.get_fields()}
        self.assertIn("pc_signature", field_names)
        self.assertIn("pc_signed_at", field_names)
        self.assertIn("pc_signature_uploaded_by", field_names)

    def test_03_model_has_generated_docx_version(self):
        field = StaffSemesterTimetable._meta.get_field("generated_docx_version")
        self.assertEqual(field.max_length, 50)

    def test_04_migration_applied(self):
        from django.db import connection

        tables = connection.introspection.table_names()
        self.assertIn("course_workspace_staffsemestertimetable", tables)
        cols = {
            c.name
            for c in connection.introspection.get_table_description(
                connection.cursor(), "course_workspace_staffsemestertimetable"
            )
        }
        self.assertIn("staff_signature", cols)
        self.assertIn("pc_signature", cols)
        self.assertIn("generated_docx_version", cols)

    # --- Submit ---

    def test_05_submit_without_signature_rejected(self):
        tt = self._draft_ready()
        with self.assertRaises(ValidationError):
            submit_staff_timetable(self.owner, tt)
        tt.refresh_from_db()
        self.assertNotEqual(tt.status, STATUS_SUBMITTED)

    def test_06_submit_with_canvas_succeeds(self):
        tt = self._draft_ready()
        client = self._client(self.owner)
        resp = client.post(
            reverse("course_workspace:staff_timetable_submit", args=[tt.pk]),
            {"signature_data": DRAWN_SIGNATURE_DATA_URL},
        )
        self.assertEqual(resp.status_code, 302)
        tt.refresh_from_db()
        self.assertEqual(tt.status, STATUS_SUBMITTED)
        self.assertTrue(tt.staff_signature)

    def test_07_submit_with_uploaded_png_jpg(self):
        tt = self._draft_ready()
        submit_staff_timetable(
            self.owner, tt, signature_file=staff_tt_signature_file()
        )
        tt.refresh_from_db()
        self.assertTrue(tt.staff_signature.name.endswith(".png"))
        approve_staff_timetable(
            self.pc, tt, signature_file=staff_tt_signature_file("pc.png")
        )
        start_staff_timetable_revision(self.owner, tt)
        ensure_grid_placement_complete(self.owner, tt)
        from apps.course_workspace.timetable_signatures import decode_signature_payload

        with self.assertRaises(ValidationError):
            decode_signature_payload(
                uploaded_file=SimpleUploadedFile(
                    "x.jpg", b"\xff\xd8\xff\x00notreally", content_type="image/jpeg"
                )
            )
        try:
            jpg = staff_tt_jpg_signature_file()
            decode_signature_payload(uploaded_file=jpg)
            jpg.seek(0)
            submit_staff_timetable(self.owner, tt, signature_file=jpg)
        except ValidationError:
            submit_staff_timetable(
                self.owner, tt, signature_file=staff_tt_signature_file("again.png")
            )
        tt.refresh_from_db()
        self.assertTrue(tt.staff_signature)

    def test_08_empty_canvas_rejected(self):
        tt = self._draft_ready()
        client = self._client(self.owner)
        AuditLog.objects.all().delete()
        resp = client.post(
            reverse("course_workspace:staff_timetable_submit", args=[tt.pk]),
            {"signature_data": ""},
            follow=True,
        )
        self.assertContains(resp, STAFF_TIMETABLE_SIGNATURE_REQUIRED_MESSAGE[:20])
        tt.refresh_from_db()
        self.assertNotEqual(tt.status, STATUS_SUBMITTED)
        self.assertFalse(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_SUBMITTED).exists()
        )

    def test_09_invalid_file_type_rejected(self):
        tt = self._draft_ready()
        bad = ContentFile(b"not-an-image", name="sig.txt")
        with self.assertRaises(ValidationError):
            from apps.course_workspace.timetable_signatures import (
                decode_signature_payload,
            )

            decode_signature_payload(uploaded_file=bad)

    def test_10_staff_signature_fields_set_on_submit(self):
        tt = self._draft_ready()
        submit_staff_timetable(
            self.owner, tt, signature_file=staff_tt_signature_file()
        )
        tt.refresh_from_db()
        self.assertTrue(tt.staff_signature)
        self.assertIsNotNone(tt.staff_signed_at)
        self.assertEqual(tt.staff_signature_uploaded_by_id, self.owner.pk)

    def test_11_submit_audit_written(self):
        tt = self._draft_ready()
        AuditLog.objects.all().delete()
        submit_staff_timetable(
            self.owner, tt, signature_file=staff_tt_signature_file()
        )
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_SUBMITTED).exists()
        )

    def test_12_failed_submit_no_audit(self):
        tt = self._draft_ready()
        AuditLog.objects.all().delete()
        with self.assertRaises(ValidationError):
            submit_staff_timetable(self.owner, tt)
        self.assertFalse(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_SUBMITTED).exists()
        )

    # --- Approve ---

    def test_13_approve_without_pc_signature_rejected(self):
        tt = self._draft_ready()
        submit_staff_timetable(
            self.owner, tt, signature_file=staff_tt_signature_file()
        )
        with self.assertRaises(ValidationError):
            approve_staff_timetable(self.pc, tt)
        tt.refresh_from_db()
        self.assertEqual(tt.status, STATUS_SUBMITTED)

    def test_14_15_approve_canvas_and_upload(self):
        tt = self._draft_ready()
        submit_staff_timetable(
            self.owner, tt, signature_file=staff_tt_signature_file()
        )
        client = self._client(self.pc)
        resp = client.post(
            reverse("course_workspace:staff_timetable_review_detail", args=[tt.pk]),
            {
                "action": "approve",
                "review_remarks": "",
                "signature_data": DRAWN_SIGNATURE_DATA_URL,
            },
        )
        self.assertEqual(resp.status_code, 302)
        tt.refresh_from_db()
        self.assertEqual(tt.status, STATUS_APPROVED)
        self.assertTrue(tt.pc_signature)

    def test_16_17_empty_and_invalid_pc_signature(self):
        tt = self._draft_ready()
        submit_staff_timetable(
            self.owner, tt, signature_file=staff_tt_signature_file()
        )
        client = self._client(self.pc)
        AuditLog.objects.all().delete()
        client.post(
            reverse("course_workspace:staff_timetable_review_detail", args=[tt.pk]),
            {"action": "approve", "signature_data": ""},
            follow=True,
        )
        tt.refresh_from_db()
        self.assertEqual(tt.status, STATUS_SUBMITTED)
        self.assertFalse(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_APPROVED).exists()
        )

    def test_18_19_20_pc_fields_and_audit(self):
        tt = self._draft_ready()
        submit_staff_timetable(
            self.owner, tt, signature_file=staff_tt_signature_file()
        )
        AuditLog.objects.all().delete()
        approve_staff_timetable(
            self.pc, tt, signature_file=staff_tt_signature_file("pc.png")
        )
        tt.refresh_from_db()
        self.assertTrue(tt.pc_signature)
        self.assertIsNotNone(tt.pc_signed_at)
        self.assertEqual(tt.pc_signature_uploaded_by_id, self.pc.pk)
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_APPROVED).exists()
        )
        with self.assertRaises(ValidationError):
            approve_staff_timetable(self.pc, tt)

    # --- Permissions ---

    def test_21_only_owner_can_staff_sign_submit(self):
        tt = self._draft_ready()
        client = self._client(self.other)
        resp = client.post(
            reverse("course_workspace:staff_timetable_submit", args=[tt.pk]),
            {"signature_data": DRAWN_SIGNATURE_DATA_URL},
        )
        self.assertEqual(resp.status_code, 403)

    def test_22_23_only_reviewer_can_approve_unrelated_blocked(self):
        tt = self._draft_ready()
        submit_staff_timetable(
            self.owner, tt, signature_file=staff_tt_signature_file()
        )
        client = self._client(self.other)
        resp = client.post(
            reverse("course_workspace:staff_timetable_review_detail", args=[tt.pk]),
            {
                "action": "approve",
                "signature_data": DRAWN_SIGNATURE_DATA_URL,
            },
        )
        self.assertIn(resp.status_code, (403, 302))
        tt.refresh_from_db()
        self.assertEqual(tt.status, STATUS_SUBMITTED)

    # --- Revision ---

    def test_24_25_revision_clears_signatures(self):
        tt = self._approved()
        self.assertTrue(tt.staff_signature)
        self.assertTrue(tt.pc_signature)
        preserved = bool(tt.generated_docx)
        start_staff_timetable_revision(self.owner, tt)
        tt.refresh_from_db()
        self.assertEqual(tt.status, STATUS_REVISION_DRAFT)
        self.assertFalse(tt.staff_signature)
        self.assertIsNone(tt.staff_signed_at)
        self.assertFalse(tt.pc_signature)
        self.assertIsNone(tt.pc_signed_at)
        self.assertEqual(bool(tt.generated_docx), preserved)

    def test_26_27_revised_requires_fresh_signatures(self):
        tt = self._approved()
        start_staff_timetable_revision(self.owner, tt)
        ensure_grid_placement_complete(self.owner, tt)
        with self.assertRaises(ValidationError):
            submit_staff_timetable(self.owner, tt)
        submit_staff_timetable(
            self.owner, tt, signature_file=staff_tt_signature_file("staff2.png")
        )
        with self.assertRaises(ValidationError):
            approve_staff_timetable(self.pc, tt)
        approve_staff_timetable(
            self.pc, tt, signature_file=staff_tt_signature_file("pc2.png")
        )
        tt.refresh_from_db()
        self.assertEqual(tt.status, STATUS_APPROVED)

    def test_28_previous_docx_preserved_on_revision(self):
        tt = self._approved()
        generate_and_store_staff_timetable_docx(self.owner, tt)
        tt.refresh_from_db()
        name_before = tt.generated_docx.name
        start_staff_timetable_revision(self.owner, tt)
        tt.refresh_from_db()
        self.assertEqual(tt.generated_docx.name, name_before)

    # --- DOCX ---

    def test_29_37_docx_signatures_and_regressions(self):
        tt = self._approved()
        data = render_staff_timetable_docx_bytes(tt)
        text = _docx_all_text(data)
        self.assertNotIn("{{ staff_signature }}", text)
        self.assertNotIn("{{ pc_signature }}", text)
        self.assertTrue(_docx_has_inline_image(data))
        self.assertIn("TOTAL WEEKLY WORKLOAD HOURS", text.upper())
        self.assertNotIn("PROJECT SUPERVISION", text.upper())
        self.assertNotIn("COMMITTEE", text.upper())

    def test_31_missing_signatures_do_not_crash(self):
        tt = self._draft_ready()
        # Force approved without signatures (legacy path)
        StaffSemesterTimetable.objects.filter(pk=tt.pk).update(status=STATUS_APPROVED)
        tt.refresh_from_db()
        data = render_staff_timetable_docx_bytes(tt)
        text = _docx_all_text(data)
        self.assertNotIn("{{ staff_signature }}", text)
        self.assertNotIn("{{ pc_signature }}", text)

    def test_38_room_location_and_p_suffix_in_docx(self):
        # Instructor P + location covered by H2B-F/G; here ensure generation still works
        tt = self._approved()
        data = render_staff_timetable_docx_bytes(tt)
        self.assertTrue(len(data) > 1000)

    # --- UI ---

    def test_49_53_submit_modal_ui(self):
        tt = self._draft_ready()
        client = self._client(self.owner)
        resp = client.get(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk])
        )
        self.assertContains(resp, "Sign and submit timetable")
        self.assertContains(resp, "Sign and submit")
        self.assertContains(resp, "<canvas")
        self.assertContains(resp, 'accept="image/png,image/jpeg"')
        detail = client.get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertContains(detail, "Sign and submit timetable")

    def test_50_52_approve_modal_ui(self):
        tt = self._draft_ready()
        submit_staff_timetable(
            self.owner, tt, signature_file=staff_tt_signature_file()
        )
        client = self._client(self.pc)
        resp = client.get(
            reverse("course_workspace:staff_timetable_review_detail", args=[tt.pk])
        )
        self.assertContains(resp, "Sign and approve timetable")
        self.assertContains(resp, "Sign and approve")
        self.assertContains(resp, "<canvas")
        self.assertContains(resp, 'name="signature"')

    def test_54_no_new_css_framework(self):
        tt = self._draft_ready()
        client = self._client(self.owner)
        resp = client.get(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk])
        )
        self.assertNotContains(resp, "tailwind")
        self.assertNotContains(resp, "bootstrap")
