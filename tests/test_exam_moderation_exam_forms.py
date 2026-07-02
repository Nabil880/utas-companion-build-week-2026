"""Tests for exam forms export workflow."""

import io
import zipfile
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.exam_moderation.exam_forms_docx import (
    build_exam_forms_text_context,
    exam_forms_template_dir,
    templates_available,
)
from apps.exam_moderation.exam_forms_services import (
    confirm_exam_forms_attendance,
    default_manual_fields,
    generate_exam_forms_zip,
    get_or_create_exam_forms_export,
    parse_classabsentlist_upload,
)
from apps.exam_moderation.exam_forms_staff import invigilator_staff_choices, invigilator_staff_queryset
from apps.exam_moderation.forms import ExamFormsManualFieldsForm
from apps.exam_moderation.models import ExamModerationExamFormsExport, ExamModerationRequest
from apps.final_results.absent_percentage_pdf import parse_class_absent_percentage_pdf

User = get_user_model()

HAS_TEMPLATES = templates_available()


def _build_class_absent_list_pdf(
    *,
    course_code: str = "EGCO3120",
    course_title: str = "Sample Course",
    student_rows: list[tuple[str, str, str]] | None = None,
) -> bytes:
    rows = student_rows or [("12345678", "Student One", "0")]
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    text = c.beginText(40, 750)
    text.textLine(f"Course Code: {course_code}")
    text.textLine(f"Course Title: {course_title}")
    text.textLine(f"Lecturer: Dr. Example")
    text.textLine(f"Section: 1")
    text.textLine("")
    for sid, name, pct in rows:
        text.textLine(f"{sid} {name} {pct}%")
    c.drawText(text)
    c.save()
    return buf.getvalue()


class ExamFormsServicesTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="em_ef_owner",
            email="em_ef_owner@example.com",
            password="pw-ef",
        )
        StaffProfile.objects.create(
            user=self.owner,
            name="Lecturer",
            email=self.owner.email,
            branch=UtasBranch.MUSCAT,
        )
        self.req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            source_type="MANUAL",
            semester="2",
            academic_year="2025-26",
            unit="EECE",
            course_code="EGCO3120",
            course_title="Sample Course",
            level="Bachelor",
            specialization="Computer Engineering",
            template_used_for="FINAL",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATION_APPROVED",
            section_numbers_text="1",
        )

    def test_default_manual_fields_use_moderation_context(self):
        export = get_or_create_exam_forms_export(self.req, user=self.owner)
        manual = default_manual_fields(self.req, export)
        self.assertEqual(manual["course_code"], "EGCO3120")
        self.assertEqual(manual["exam_type"], "Final Exam")
        self.assertIn("Computer Engineering", manual["level_specialization"])

    def test_confirm_attendance_includes_all_extracted_students(self):
        export = get_or_create_exam_forms_export(self.req, user=self.owner)
        export.students_json = [
            {"student_number": "S1", "student_name": "A", "section_number": "1", "attending": True},
            {"student_number": "S2", "student_name": "B", "section_number": "1", "attending": True},
        ]
        export.status = ExamModerationExamFormsExport.STATUS_ROSTER_PARSED
        export.save()
        confirm_exam_forms_attendance(export)
        export.refresh_from_db()
        self.assertEqual(export.status, ExamModerationExamFormsExport.STATUS_ATTENDANCE_CONFIRMED)
        self.assertEqual(export.manual_fields_json.get("absent_student_count"), "0")
        self.assertTrue(all(row["attending"] for row in export.students_json))
        self.assertEqual(len(export.students_json), 2)

    def test_export_context_includes_all_confirmed_students(self):
        export = get_or_create_exam_forms_export(self.req, user=self.owner)
        export.students_json = [
            {"student_number": "12345678", "student_name": "Student One", "section_number": "1", "attending": True},
            {"student_number": "87654321", "student_name": "Student Two", "section_number": "1", "attending": True},
        ]
        export.status = ExamModerationExamFormsExport.STATUS_ATTENDANCE_CONFIRMED
        export.save()
        ctx = build_exam_forms_text_context(self.req, export)
        self.assertEqual(ctx["total_students"], "2")
        self.assertEqual(ctx["student_01_no"], "12345678")
        self.assertEqual(ctx["student_02_no"], "87654321")
        self.assertEqual(ctx["footer_report_code"], "EXM")
        self.assertIn("footer_document_code", ctx)
        self.assertIn("EGCO3120", ctx["footer_document_code"])


class ExamFormsPageTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)
        self.owner = User.objects.create_user(
            username="em_ef_page",
            email="em_ef_page@example.com",
            password="pw-ef",
        )
        StaffProfile.objects.create(
            user=self.owner,
            name="Lecturer",
            email=self.owner.email,
            branch=UtasBranch.MUSCAT,
        )
        self.req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            source_type="MANUAL",
            semester="2",
            academic_year="2025-26",
            unit="EECE",
            course_code="EGCO3120",
            course_title="Sample Course",
            template_used_for="FINAL",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATION_APPROVED",
        )

    def test_page_requires_approved_moderation(self):
        self.req.status = "DRAFT"
        self.req.save(update_fields=["status"])
        self.client.login(username="em_ef_page", password="pw-ef")
        r = self.client.get(reverse("exam_moderation_exam_forms", args=[self.req.pk]))
        self.assertEqual(r.status_code, 403)

    def test_page_loads_for_owner_when_approved(self):
        self.client.login(username="em_ef_page", password="pw-ef")
        r = self.client.get(reverse("exam_moderation_exam_forms", args=[self.req.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Exam forms export")
        self.assertContains(r, "Upload Class Absent List PDF")

    def test_step_one_label_and_helper_text(self):
        self.client.login(username="em_ef_page", password="pw-ef")
        r = self.client.get(reverse("exam_moderation_exam_forms", args=[self.req.pk]))
        self.assertContains(r, "Step 1 — Upload Class Absent List PDF")
        self.assertContains(r, "extract student numbers, student names, and sections")
        self.assertContains(r, "review the student list before generating the exam forms")

    def test_old_cga_wording_absent(self):
        self.client.login(username="em_ef_page", password="pw-ef")
        r = self.client.get(reverse("exam_moderation_exam_forms", args=[self.req.pk]))
        self.assertNotContains(r, "Course Grade Analysis")
        self.assertNotContains(r, "ClassAbsentList")
        self.assertNotContains(r, "Class Absent Percentage")
        content = r.content.decode("utf-8").lower()
        self.assertNotIn("parsed", content)

    def test_upload_and_confirm_student_list_still_works(self):
        self.client.login(username="em_ef_page", password="pw-ef")
        pdf_bytes = _build_class_absent_list_pdf()
        upload = self.client.post(
            reverse("exam_moderation_exam_forms", args=[self.req.pk]),
            {
                "action": "upload_pdf",
                "pdf_file": SimpleUploadedFile("class_absent.pdf", pdf_bytes, content_type="application/pdf"),
            },
        )
        self.assertEqual(upload.status_code, 302)
        export = ExamModerationExamFormsExport.objects.get(moderation_request=self.req)
        self.assertEqual(export.status, ExamModerationExamFormsExport.STATUS_ROSTER_PARSED)
        self.assertEqual(len(export.students_json), 1)

        confirm = self.client.post(
            reverse("exam_moderation_exam_forms", args=[self.req.pk]),
            {"action": "confirm_attendance"},
        )
        self.assertEqual(confirm.status_code, 302)
        export.refresh_from_db()
        self.assertEqual(export.status, ExamModerationExamFormsExport.STATUS_ATTENDANCE_CONFIRMED)
        self.assertTrue(export.students_json[0]["attending"])

        page = self.client.get(reverse("exam_moderation_exam_forms", args=[self.req.pk]))
        self.assertContains(page, "Review extracted students")
        self.assertContains(page, "Confirm student list")
        self.assertNotContains(page, 'name="attending_student"')
        self.assertNotContains(page, ">Attending<")

    def test_confirm_without_attending_post_values_includes_all_students(self):
        self.client.login(username="em_ef_page", password="pw-ef")
        pdf_bytes = _build_class_absent_list_pdf(
            student_rows=[
                ("12345678", "Student One", "0"),
                ("87654321", "Student Two", "5"),
            ],
        )
        self.client.post(
            reverse("exam_moderation_exam_forms", args=[self.req.pk]),
            {
                "action": "upload_pdf",
                "pdf_file": SimpleUploadedFile("class_absent.pdf", pdf_bytes, content_type="application/pdf"),
            },
        )
        confirm = self.client.post(
            reverse("exam_moderation_exam_forms", args=[self.req.pk]),
            {"action": "confirm_attendance"},
        )
        self.assertEqual(confirm.status_code, 302)
        export = ExamModerationExamFormsExport.objects.get(moderation_request=self.req)
        export.refresh_from_db()
        self.assertEqual(export.status, ExamModerationExamFormsExport.STATUS_ATTENDANCE_CONFIRMED)
        self.assertEqual(len(export.students_json), 2)
        self.assertTrue(all(row["attending"] for row in export.students_json))
        self.assertEqual(export.manual_fields_json.get("absent_student_count"), "0")


@skipUnless(HAS_TEMPLATES, "Exam form templates not installed in media/")
class ExamFormsZipGenerationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="em_ef_zip",
            email="em_ef_zip@example.com",
            password="pw-ef",
        )
        self.req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            source_type="MANUAL",
            semester="2",
            academic_year="2025-26",
            unit="EECE",
            course_code="EGCO3120",
            course_title="Sample Course",
            template_used_for="FINAL",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATION_APPROVED",
        )
        export = get_or_create_exam_forms_export(self.req, user=self.owner)
        export.students_json = [
            {"student_number": "12345678", "student_name": "Student One", "section_number": "1", "attending": True},
            {"student_number": "87654321", "student_name": "Student Two", "section_number": "1", "attending": True},
        ]
        export.status = ExamModerationExamFormsExport.STATUS_ATTENDANCE_CONFIRMED
        export.manual_fields_json = {
            **default_manual_fields(self.req, export),
            "exam_hall": "H101",
            "exam_date": "2026-06-30",
            "exam_time": "09:00",
            "exam_duration": "2 hours",
        }
        export.save()
        self.export = export

    def test_zip_contains_three_form_types(self):
        data = generate_exam_forms_zip(self.export)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = zf.namelist()
        self.assertTrue(any(n.startswith("ExamEnvelopeCover-") for n in names))
        self.assertTrue(any(n.startswith("ExamAttendanceList-") for n in names))
        self.assertTrue(any(n.startswith("ExamDoorList-") for n in names))
        ctx = build_exam_forms_text_context(self.req, self.export)
        self.assertEqual(ctx["total_students"], "2")


def _download_manual_post_base(**overrides):
    data = {
        "action": "download",
        "exam_hall": "H101",
        "exam_date": "2026-06-30",
        "exam_time": "09:00",
        "exam_duration": "2 hours",
        "department": "Department of Engineering",
        "unit": "EECE",
        "exam_type": "Final Exam",
        "semester": "2",
        "academic_year": "2025-26",
        "level_specialization": "Bachelor / Computer Engineering",
        "course_code": "EGCO3120",
        "course_name": "Sample Course",
        "section_number": "1",
        "lecturer_name": "Lecturer",
        "lecturer_mobile": "",
        "exam_coordinator_1_name": "",
        "exam_coordinator_1_phone": "",
        "exam_coordinator_2_name": "",
        "exam_coordinator_2_phone": "",
        "college_emergency_phone": "",
        "clinic_phone": "",
        "invigilator_1_staff_id": "",
        "invigilator_2_staff_id": "",
    }
    data.update(overrides)
    return data


class ExamFormsInvigilatorDropdownTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)
        self.owner = User.objects.create_user(
            username="em_inv_owner",
            email="em_inv_owner@example.com",
            password="pw-inv",
        )
        StaffProfile.objects.create(
            user=self.owner,
            name="Course Owner",
            email=self.owner.email,
            branch=UtasBranch.MUSCAT,
        )
        self.invigilator_muscat = User.objects.create_user(
            username="em_inv_mct",
            email="em_inv_mct@example.com",
            password="pw-inv",
        )
        StaffProfile.objects.create(
            user=self.invigilator_muscat,
            name="Muscat Invigilator",
            email=self.invigilator_muscat.email,
            branch=UtasBranch.MUSCAT,
            designation="Invigilator",
        )
        self.invigilator_sohar = User.objects.create_user(
            username="em_inv_soh",
            email="em_inv_soh@example.com",
            password="pw-inv",
        )
        StaffProfile.objects.create(
            user=self.invigilator_sohar,
            name="Sohar Invigilator",
            email=self.invigilator_sohar.email,
            branch=UtasBranch.SOHAR,
            designation="Invigilator",
        )
        self.req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            source_type="MANUAL",
            semester="2",
            academic_year="2025-26",
            unit="EECE",
            course_code="EGCO3120",
            course_title="Sample Course",
            template_used_for="FINAL",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATION_APPROVED",
        )
        export = get_or_create_exam_forms_export(self.req, user=self.owner)
        export.students_json = [
            {"student_number": "12345678", "student_name": "Student One", "section_number": "1", "attending": True},
        ]
        export.status = ExamModerationExamFormsExport.STATUS_ATTENDANCE_CONFIRMED
        export.save()
        self.export = export
        self.url = reverse("exam_moderation_exam_forms", args=[self.req.pk])

    def test_invigilator_staff_queryset_is_branch_scoped(self):
        ids = set(invigilator_staff_queryset(self.req).values_list("user_id", flat=True))
        self.assertIn(self.invigilator_muscat.id, ids)
        self.assertNotIn(self.invigilator_sohar.id, ids)

    def test_invigilator_fields_render_as_searchable_selects(self):
        self.client.login(username="em_inv_owner", password="pw-inv")
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "form__searchable-select")
        self.assertContains(r, "First invigilator")
        self.assertContains(r, "Second invigilator")
        self.assertContains(r, "Muscat Invigilator")
        self.assertNotContains(r, "Sohar Invigilator")
        self.assertContains(r, 'name="lecturer_name"')
        self.assertNotContains(r, 'name="invigilator_1_name"')
        self.assertNotContains(r, 'name="invigilator_2_name"')

    def test_cross_branch_staff_id_rejected_on_download(self):
        self.client.login(username="em_inv_owner", password="pw-inv")
        post_data = _download_manual_post_base(
            invigilator_1_staff_id=str(self.invigilator_sohar.id),
        )
        r = self.client.post(self.url, post_data)
        self.assertEqual(r.status_code, 302)
        self.export.refresh_from_db()
        self.assertEqual(self.export.manual_fields_json.get("invigilator_1_name"), "")

    def test_valid_invigilator_selection_stored_as_display_name(self):
        choices = invigilator_staff_choices(self.req)
        form = ExamFormsManualFieldsForm(
            _download_manual_post_base(
                invigilator_1_staff_id=str(self.invigilator_muscat.id),
                invigilator_2_staff_id=str(self.invigilator_muscat.id),
            ),
            invigilator_staff_choices=choices,
            initial=self.export.manual_fields_json or {},
        )
        self.assertTrue(form.is_valid(), form.errors)
        manual = form.cleaned_manual_dict()
        self.assertEqual(manual["invigilator_1_name"], "Muscat Invigilator")
        self.assertEqual(manual["invigilator_2_name"], "Muscat Invigilator")

    @skipUnless(HAS_TEMPLATES, "Exam form templates not installed in media/")
    def test_download_post_persists_invigilator_names(self):
        self.client.login(username="em_inv_owner", password="pw-inv")
        post_data = _download_manual_post_base(
            invigilator_1_staff_id=str(self.invigilator_muscat.id),
        )
        r = self.client.post(self.url, post_data)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/zip")
        self.export.refresh_from_db()
        self.assertEqual(self.export.manual_fields_json.get("invigilator_1_name"), "Muscat Invigilator")

    def test_export_context_receives_invigilator_display_names(self):
        choices = invigilator_staff_choices(self.req)
        form = ExamFormsManualFieldsForm(
            _download_manual_post_base(
                invigilator_1_staff_id=str(self.invigilator_muscat.id),
            ),
            invigilator_staff_choices=choices,
            initial=self.export.manual_fields_json or {},
        )
        self.assertTrue(form.is_valid(), form.errors)
        manual = form.cleaned_manual_dict()
        self.assertEqual(manual["invigilator_1_name"], "Muscat Invigilator")
        self.export.manual_fields_json = {
            **(self.export.manual_fields_json or {}),
            **manual,
        }
        self.export.save(update_fields=["manual_fields_json", "updated_at"])
        ctx = build_exam_forms_text_context(self.req, self.export)
        self.assertEqual(ctx["invigilator_1_name"], "Muscat Invigilator")

    def test_form_rejects_cross_branch_staff_id(self):
        choices = invigilator_staff_choices(self.req)
        form = ExamFormsManualFieldsForm(
            _download_manual_post_base(
                invigilator_1_staff_id=str(self.invigilator_sohar.id),
            ),
            invigilator_staff_choices=choices,
            initial=self.export.manual_fields_json or {},
        )
        self.assertFalse(form.is_valid())
        self.assertIn("invigilator_1_staff_id", form.errors)

    def test_legacy_invigilator_name_preserved_when_not_resubmitted(self):
        self.export.manual_fields_json = {
            **(self.export.manual_fields_json or {}),
            "invigilator_1_name": "Legacy Free Text Name",
        }
        self.export.save(update_fields=["manual_fields_json", "updated_at"])
        choices = invigilator_staff_choices(self.req)
        form = ExamFormsManualFieldsForm(
            _download_manual_post_base(),
            invigilator_staff_choices=choices,
            initial=self.export.manual_fields_json,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_manual_dict()["invigilator_1_name"], "Legacy Free Text Name")


CONTACT_UNIT = "Computer Engineering"
CONTACT_BRANCH = UtasBranch.MUSCAT
CONTACT_DEPT = "Engineering & Technology"
OTHER_BRANCH = UtasBranch.SOHAR
OTHER_UNIT = "Mathematics Unit"


class ExamFormsContactSettingContextTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.superuser = User.objects.create_superuser(
            username="em_ef_contact_su",
            email="em_ef_contact_su@example.com",
            password="pw-ef",
        )
        cls.owner = User.objects.create_user(
            username="em_ef_contact_owner",
            email="em_ef_contact_owner@example.com",
            password="pw-ef",
        )
        StaffProfile.objects.create(
            user=cls.owner,
            name="Lecturer",
            email=cls.owner.email,
            branch=CONTACT_BRANCH,
            unit=CONTACT_UNIT,
            department=CONTACT_DEPT,
        )

    def _make_request(self, **overrides):
        data = {
            "created_by": self.owner,
            "owner": self.owner,
            "source_type": "MANUAL",
            "semester": "2",
            "academic_year": "2025-26",
            "unit": "EECE",
            "branch": CONTACT_BRANCH,
            "course_code": "EGCO3120",
            "course_title": "Sample Course",
            "template_used_for": "FINAL",
            "mid_sem_exam_marks": 20,
            "final_exam_marks": 40,
            "status": "MODERATION_APPROVED",
            "section_numbers_text": "1",
        }
        data.update(overrides)
        return ExamModerationRequest.objects.create(**data)

    def _ready_export(self, req, **manual_overrides):
        export = get_or_create_exam_forms_export(req, user=self.owner)
        export.students_json = [
            {"student_number": "12345678", "student_name": "Student One", "section_number": "1", "attending": True},
        ]
        export.status = ExamModerationExamFormsExport.STATUS_ATTENDANCE_CONFIRMED
        manual = {**default_manual_fields(req, export), **manual_overrides}
        export.manual_fields_json = manual
        export.save()
        return export

    def _create_contact_setting(self, **overrides):
        from apps.exams_invigilation.contact_settings import create_or_update_exam_contact_setting
        from apps.exams_invigilation.models import ExamInvigilationContactSetting

        data = {
            "user": self.superuser,
            "branch": CONTACT_BRANCH,
            "unit": CONTACT_UNIT,
            "department": CONTACT_DEPT,
            "contact_type": ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
            "display_label": "Clinic contact number",
            "phone_number": "+968 1111 1111",
        }
        data.update(overrides)
        return create_or_update_exam_contact_setting(**data)

    def test_active_clinic_setting_fills_clinic_phone_when_manual_blank(self):
        self._create_contact_setting(
            contact_type="CLINIC",
            phone_number="+968 2222 3333",
        )
        req = self._make_request()
        export = self._ready_export(req, clinic_phone="")
        ctx = build_exam_forms_text_context(req, export)
        self.assertEqual(ctx["clinic_phone"], "+968 2222 3333")
        self.assertEqual(ctx["clinic_contact_number"], "+968 2222 3333")

    def test_manual_clinic_phone_overrides_active_setting(self):
        self._create_contact_setting(
            contact_type="CLINIC",
            phone_number="+968 2222 3333",
        )
        req = self._make_request()
        export = self._ready_export(req, clinic_phone="+968 9999 0000")
        ctx = build_exam_forms_text_context(req, export)
        self.assertEqual(ctx["clinic_phone"], "+968 9999 0000")
        self.assertEqual(ctx["clinic_contact_number"], "+968 9999 0000")

    def test_active_emergency_setting_fills_college_emergency_when_manual_blank(self):
        from apps.exams_invigilation.models import ExamInvigilationContactSetting

        self._create_contact_setting(
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_EMERGENCY,
            display_label="Emergency contact number",
            phone_number="9999",
        )
        req = self._make_request()
        export = self._ready_export(req, college_emergency_phone="")
        ctx = build_exam_forms_text_context(req, export)
        self.assertEqual(ctx["college_emergency_phone"], "9999")
        self.assertEqual(ctx["emergency_contact_number"], "9999")

    def test_manual_emergency_phone_overrides_active_setting(self):
        from apps.exams_invigilation.models import ExamInvigilationContactSetting

        self._create_contact_setting(
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_EMERGENCY,
            display_label="Emergency contact number",
            phone_number="9999",
        )
        req = self._make_request()
        export = self._ready_export(req, college_emergency_phone="8888")
        ctx = build_exam_forms_text_context(req, export)
        self.assertEqual(ctx["college_emergency_phone"], "8888")

    def test_cross_branch_contact_setting_is_not_used(self):
        from apps.exams_invigilation.models import ExamInvigilationContactSetting

        self._create_contact_setting(
            branch=OTHER_BRANCH,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
            phone_number="+968 0000 0000",
        )
        req = self._make_request(branch=CONTACT_BRANCH)
        export = self._ready_export(req, clinic_phone="")
        ctx = build_exam_forms_text_context(req, export)
        self.assertEqual(ctx["clinic_phone"], "")

    def test_wrong_unit_contact_setting_is_not_used(self):
        from apps.exams_invigilation.models import ExamInvigilationContactSetting

        self._create_contact_setting(
            unit=OTHER_UNIT,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
            phone_number="+968 0000 0000",
        )
        req = self._make_request()
        export = self._ready_export(req, clinic_phone="")
        ctx = build_exam_forms_text_context(req, export)
        self.assertEqual(ctx["clinic_phone"], "")

    def test_inactive_contact_setting_is_not_used(self):
        from apps.exams_invigilation.contact_settings import archive_exam_contact_setting
        from apps.exams_invigilation.models import ExamInvigilationContactSetting

        setting = self._create_contact_setting(
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
            phone_number="+968 2222 3333",
        )
        archive_exam_contact_setting(setting, self.superuser)
        req = self._make_request()
        export = self._ready_export(req, clinic_phone="")
        ctx = build_exam_forms_text_context(req, export)
        self.assertEqual(ctx["clinic_phone"], "")

    def test_manual_only_behavior_when_no_setting_exists(self):
        req = self._make_request()
        export = self._ready_export(req, clinic_phone="", college_emergency_phone="")
        ctx = build_exam_forms_text_context(req, export)
        self.assertEqual(ctx["clinic_phone"], "")
        self.assertEqual(ctx["college_emergency_phone"], "")
        self.assertEqual(ctx["exam_coordinator_1_phone"], "")

    def test_future_placeholder_keys_present_in_exam_forms_context(self):
        from apps.exams_invigilation.models import ExamInvigilationContactSetting

        self._create_contact_setting(
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
            phone_number="+968 2222 3333",
        )
        self._create_contact_setting(
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_EMERGENCY,
            display_label="Emergency contact number",
            phone_number="9999",
        )
        self._create_contact_setting(
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_EXAM_OFFICE,
            display_label="Exam office contact number",
            phone_number="7777",
        )
        req = self._make_request()
        export = self._ready_export(req)
        ctx = build_exam_forms_text_context(req, export)
        for key in (
            "clinic_contact_number",
            "emergency_contact_number",
            "exam_office_contact_number",
            "clinic_contact_label",
            "emergency_contact_label",
            "exam_office_contact_label",
            "contact_setting_branch",
            "contact_setting_unit",
            "contact_setting_department",
        ):
            self.assertIn(key, ctx)
        self.assertEqual(ctx["exam_office_contact_number"], "7777")
        self.assertEqual(ctx["contact_setting_branch"], CONTACT_BRANCH)

    @skipUnless(HAS_TEMPLATES, "Exam form templates not installed")
    def test_zip_export_still_generates_with_contact_settings(self):
        from apps.exams_invigilation.models import ExamInvigilationContactSetting

        self._create_contact_setting(
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
            phone_number="+968 2222 3333",
        )
        req = self._make_request()
        export = self._ready_export(
            req,
            exam_hall="H101",
            exam_date="2026-06-30",
            exam_time="09:00",
            exam_duration="2 hours",
        )
        data = generate_exam_forms_zip(export)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = zf.namelist()
        self.assertTrue(any(n.startswith("ExamEnvelopeCover-") for n in names))
        self.assertTrue(any(n.startswith("ExamAttendanceList-") for n in names))
        self.assertTrue(any(n.startswith("ExamDoorList-") for n in names))

    def test_blank_department_setting_used_when_department_specific_missing(self):
        from apps.exams_invigilation.models import ExamInvigilationContactSetting

        self._create_contact_setting(
            department="",
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
            phone_number="+968 4444 4444",
        )
        req = self._make_request()
        export = self._ready_export(req, clinic_phone="", department=CONTACT_DEPT)
        ctx = build_exam_forms_text_context(req, export)
        self.assertEqual(ctx["clinic_phone"], "+968 4444 4444")

