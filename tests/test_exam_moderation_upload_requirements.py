import base64

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from apps.catalog.models import Course
from apps.exam_moderation.forms import (
    ExamPaperUploadForm,
    ExamPaperVersion2UploadForm,
    SupportingDocumentsUploadForm,
)
from apps.exam_moderation.models import (
    ExamModerationCLO,
    ExamModerationMappingRow,
    ExamModerationRequest,
)
from apps.exam_moderation.paper_access import has_exam_paper_v2, has_key_answers
from apps.exam_moderation.services import MappingRowInput, build_tos_preview
from apps.artifacts.models import Artifact

User = get_user_model()
MIN_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class ExamModerationUploadRequirementsTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="emur_owner",
            email="emur_owner@example.com",
            password="emur-pass",
        )
        self.moderator = User.objects.create_user(
            username="emur_mod",
            email="emur_mod@example.com",
            password="emur-pass",
        )
        self.pc = User.objects.create_user(
            username="emur_pc",
            email="emur_pc@example.com",
            password="emur-pass",
        )
        self.superuser = User.objects.create_superuser(
            username="emur_su",
            email="emur_su@example.com",
            password="emur-pass",
        )
        self.course = Course.objects.create(
            code="EMUR1001",
            title="Upload Rules Course",
            unit="EECE",
            specialization="Computer Engineering",
            active=True,
        )
        self.client.login(username="emur_owner", password="emur-pass")

    def _pdf(self, name="doc.pdf", body=b"%PDF-1.4 sample"):
        return SimpleUploadedFile(name, body, content_type="application/pdf")

    def _base_payload(self, req: ExamModerationRequest, students=18):
        return {
            "semester": req.semester,
            "academic_year": req.academic_year,
            "unit": req.unit,
            "course_code": req.course_code,
            "course_title": req.course_title,
            "nature_of_course": req.nature_of_course or "Theory with Lab",
            "level": req.level or "Bachelor",
            "specialization": req.specialization or "Computer Engineering",
            "template_used_for": req.template_used_for,
            "number_of_students_enrolled": students,
            "mid_sem_exam_marks": req.mid_sem_exam_marks,
            "final_exam_marks": req.final_exam_marks,
            "date_of_examination": "2026-05-01",
            "section_numbers_text": "1,2",
            "clos-0-clo_no": "1",
            "clos-0-clo_text": "CLO 1",
            "clos-0-contact_hours": "1",
            "clos-0-included_for": "MID_AND_FINAL",
            "mm-mcq-0-question_no": "1",
            "mm-mcq-0-clo_no": "CLO1",
            "mm-mcq-0-cognitive_level": "REMEMBER",
            "mm-mcq-0-marks": "20",
        }

    def _make_ready_draft(self, students=18, status="DRAFT"):
        req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            program_coordinator=self.pc,
            moderator=self.moderator,
            source_type="COURSE_DB",
            source_course=self.course,
            semester="2",
            academic_year="2026-27",
            unit="EECE",
            course_code=self.course.code,
            course_title=self.course.title,
            nature_of_course="Theory with Lab",
            level="Bachelor",
            specialization="Computer Engineering",
            template_used_for="MID",
            number_of_students_enrolled=students,
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status=status,
            date_of_examination="2026-05-01",
            section_numbers_text="1,2",
            course_outcomes_complete=True,
            mapping_matrix_complete=True,
            tos_generated_ok=True,
        )
        clo = ExamModerationCLO.objects.create(
            request=req,
            clo_no="1",
            clo_text="CLO 1",
            contact_hours=1,
            included_for="MID_AND_FINAL",
            sort_order=0,
            mid_weightage_exact=1.0,
            mid_marks_exact=20.0,
            mid_marks_display=20,
        )
        ExamModerationMappingRow.objects.create(
            request=req,
            sort_order=0,
            question_type="MCQ_TF_MATCHING",
            section_label="Section A",
            question_no="1",
            clo_no="CLO1",
            cognitive_level="REMEMBER",
            marks=20,
        )
        req.tos_snapshot = build_tos_preview(
            template_used_for="MID",
            level=req.level,
            clos=[clo],
            rows=[
                MappingRowInput(
                    question_type="MCQ_TF_MATCHING",
                    section_label="Section A",
                    question_no="1",
                    clo_no="CLO1",
                    cognitive_level="REMEMBER",
                    marks=20,
                )
            ],
            mid_marks_total=20,
            final_marks_total=40,
        )
        req.save(update_fields=["tos_snapshot"])
        sig = Artifact.objects.create(
            artifact_type="TOS_PREPARED_BY_SIGNATURE",
            workflow=None,
            uploaded_by=self.owner,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="sig.png"),
            original_name="sig.png",
        )
        req.tos_prepared_by_signature = sig
        req.save(update_fields=["tos_prepared_by_signature"])
        return req

    def test_model_fields_exist(self):
        fields = {f.name for f in ExamModerationRequest._meta.get_fields()}
        self.assertIn("number_of_students_enrolled", fields)
        self.assertIn("exam_paper_version_2_artifact", fields)

    def test_pdf_only_validation_rejects_non_pdf_keyanswers_v1_v2(self):
        bad = SimpleUploadedFile("bad.txt", b"not-pdf", content_type="text/plain")
        self.assertFalse(
            SupportingDocumentsUploadForm(files={"supporting_file": bad}).is_valid()
        )
        bad2 = SimpleUploadedFile("bad.txt", b"not-pdf", content_type="text/plain")
        self.assertFalse(ExamPaperUploadForm(files={"file": bad2}).is_valid())
        bad3 = SimpleUploadedFile("bad.txt", b"not-pdf", content_type="text/plain")
        self.assertFalse(
            ExamPaperVersion2UploadForm(files={"version_2_file": bad3}).is_valid()
        )

    def test_create_page_shows_number_of_enrolled_students(self):
        self.client.login(username="emur_su", password="emur-pass")
        r = self.client.get(reverse("exam_moderation_new"))
        self.assertContains(r, "Number of enrolled students")

    def test_create_stores_number_of_enrolled_students(self):
        self.client.login(username="emur_su", password="emur-pass")
        r = self.client.post(
            reverse("exam_moderation_new"),
            {
                "source_type": "COURSE_DB",
                "source_course": self.course.id,
                "number_of_students_enrolled": 26,
            },
        )
        self.assertEqual(r.status_code, 302)
        req = ExamModerationRequest.objects.latest("id")
        self.assertEqual(req.number_of_students_enrolled, 26)

    def test_edit_page_labels_and_key_answers_wording(self):
        req = self._make_ready_draft(students=18)
        r = self.client.get(reverse("exam_moderation_edit", args=[req.id]))
        self.assertContains(r, "Key answers")
        self.assertContains(r, "Upload / replace key answers / marking scheme (PDF only):")
        self.assertContains(r, "Exam paper — Version 1")
        self.assertNotContains(r, "Supporting documents")

    def test_edit_page_version_2_visibility(self):
        req_low = self._make_ready_draft(students=18)
        r_low = self.client.get(reverse("exam_moderation_edit", args=[req_low.id]))
        self.assertNotContains(r_low, "Exam paper — Version 2")

        req_high = self._make_ready_draft(students=25)
        r_high = self.client.get(reverse("exam_moderation_edit", args=[req_high.id]))
        self.assertContains(r_high, "Exam paper — Version 2")

    def test_edit_page_missing_enrolled_count_note(self):
        req = self._make_ready_draft(students=18)
        req.number_of_students_enrolled = None
        req.save(update_fields=["number_of_students_enrolled"])
        r = self.client.get(reverse("exam_moderation_edit", args=[req.id]))
        self.assertContains(
            r,
            "Save the Number of enrolled students first. Submission requirements for exam paper versions are determined from that value.",
        )

    def _upload_and_encrypt(self, req, payload):
        upload_payload = dict(payload)
        upload_payload.pop("submit_to_moderator", None)
        upload_payload.pop("resubmit_to_moderator", None)
        upload_payload["upload_and_encrypt"] = "1"
        return self.client.post(reverse("exam_moderation_edit", args=[req.id]), upload_payload)

    def _submit_ready_draft(self, req, payload):
        """Upload and encrypt secure files, then submit to moderator."""
        self._upload_and_encrypt(req, payload)
        submit_payload = dict(payload)
        submit_payload.pop("submit_to_moderator", None)
        for field in ("supporting_file", "file", "version_2_file", "upload_and_encrypt"):
            submit_payload.pop(field, None)
        submit_payload["submit_to_moderator"] = "1"
        return self.client.post(reverse("exam_moderation_edit", args=[req.id]), submit_payload)

    def test_submit_to_moderator_fails_when_key_answers_missing(self):
        req = self._make_ready_draft(students=18)
        payload = self._base_payload(req, students=18)
        upload_payload = dict(payload)
        upload_payload["file"] = self._pdf("v1.pdf")
        self.client.post(reverse("exam_moderation_edit", args=[req.id]), upload_payload)
        submit_payload = dict(payload)
        submit_payload["submit_to_moderator"] = "1"
        r = self.client.post(reverse("exam_moderation_edit", args=[req.id]), submit_payload)
        self.assertContains(
            r,
            "Please upload the key answers / marking scheme PDF before submitting to the moderator.",
        )

    def test_submit_to_moderator_fails_when_enrolled_missing(self):
        req = self._make_ready_draft(students=18)
        payload = self._base_payload(req, students="")
        payload["submit_to_moderator"] = "1"
        r = self.client.post(reverse("exam_moderation_edit", args=[req.id]), payload)
        self.assertContains(
            r,
            "Please enter and save the number of enrolled students before submitting to the moderator.",
        )

    def test_submit_to_moderator_fails_when_version1_missing(self):
        req = self._make_ready_draft(students=18)
        payload = self._base_payload(req, students=18)
        upload_payload = dict(payload)
        upload_payload["supporting_file"] = self._pdf("key.pdf")
        self.client.post(reverse("exam_moderation_edit", args=[req.id]), upload_payload)
        submit_payload = dict(payload)
        submit_payload["submit_to_moderator"] = "1"
        r = self.client.post(reverse("exam_moderation_edit", args=[req.id]), submit_payload)
        self.assertContains(
            r,
            "Please upload the exam paper PDF before submitting to the moderator.",
        )

    def test_submit_to_moderator_fails_without_package_key_when_secure_files_uploaded(self):
        req = self._make_ready_draft(students=18)
        payload = self._base_payload(req, students=18)
        upload_payload = dict(payload)
        upload_payload["supporting_file"] = self._pdf("key.pdf")
        upload_payload["file"] = self._pdf("v1.pdf")
        self.client.post(reverse("exam_moderation_edit", args=[req.id]), upload_payload)
        submit_payload = dict(payload)
        submit_payload["submit_to_moderator"] = "1"
        r = self.client.post(reverse("exam_moderation_edit", args=[req.id]), submit_payload)
        self.assertContains(
            r,
            "Upload and encrypt the exam files first before submitting to the moderator.",
        )
        req.refresh_from_db()
        self.assertEqual(req.status, "DRAFT")

    def test_submit_to_moderator_succeeds_for_20_or_less_with_keyanswers_and_v1(self):
        req = self._make_ready_draft(students=20)
        payload = self._base_payload(req, students=20)
        payload["submit_to_moderator"] = "1"
        payload["supporting_file"] = self._pdf("key.pdf")
        payload["file"] = self._pdf("v1.pdf")
        r = self._submit_ready_draft(req, payload)
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, "MODERATOR_ASSIGNED")

    def test_submit_to_moderator_succeeds_for_over_20_with_both_versions(self):
        req = self._make_ready_draft(students=28)
        payload = self._base_payload(req, students=28)
        payload["submit_to_moderator"] = "1"
        payload["supporting_file"] = self._pdf("key.pdf")
        payload["file"] = self._pdf("v1.pdf")
        payload["version_2_file"] = self._pdf("v2.pdf")
        r = self._submit_ready_draft(req, payload)
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, "MODERATOR_ASSIGNED")
        self.assertTrue(has_exam_paper_v2(req))

    def test_consolidated_upload_message_for_multiple_files(self):
        from django.contrib.messages import get_messages

        req = self._make_ready_draft(students=28)
        payload = self._base_payload(req, students=28)
        payload["supporting_file"] = self._pdf("key.pdf")
        payload["file"] = self._pdf("v1.pdf")
        payload["version_2_file"] = self._pdf("v2.pdf")
        r = self.client.post(reverse("exam_moderation_edit", args=[req.id]), payload)
        self.assertEqual(r.status_code, 200)
        msgs = [str(m) for m in get_messages(r.wsgi_request)]
        self.assertTrue(any("3 documents uploaded and encrypted" in m for m in msgs))
        self.assertFalse(any(m.startswith("Document uploaded and encrypted") for m in msgs))

    def test_submit_to_moderator_fails_for_over_20_when_version2_missing(self):
        req = self._make_ready_draft(students=21)
        payload = self._base_payload(req, students=21)
        upload_payload = dict(payload)
        upload_payload["supporting_file"] = self._pdf("key.pdf")
        upload_payload["file"] = self._pdf("v1.pdf")
        self.client.post(reverse("exam_moderation_edit", args=[req.id]), upload_payload)
        submit_payload = dict(payload)
        submit_payload["submit_to_moderator"] = "1"
        r = self.client.post(reverse("exam_moderation_edit", args=[req.id]), submit_payload)
        self.assertContains(
            r,
            "Because the enrolled student count is above 20, please upload both exam paper Version 1 and Version 2 before submitting to the moderator.",
        )

    def test_resubmit_to_moderator_applies_same_checks(self):
        req = self._make_ready_draft(students=24, status="RETURNED_FOR_REVISION")
        payload = self._base_payload(req, students=24)
        upload_payload = dict(payload)
        upload_payload["supporting_file"] = self._pdf("key.pdf")
        upload_payload["file"] = self._pdf("v1.pdf")
        self.client.post(reverse("exam_moderation_edit", args=[req.id]), upload_payload)
        submit_payload = dict(payload)
        submit_payload["resubmit_to_moderator"] = "1"
        r = self.client.post(reverse("exam_moderation_edit", args=[req.id]), submit_payload)
        self.assertContains(
            r,
            "Because the enrolled student count is above 20, please upload both exam paper Version 1 and Version 2 before submitting to the moderator.",
        )

    def test_save_draft_still_works_without_uploads(self):
        req = self._make_ready_draft(students=18)
        payload = self._base_payload(req, students=30)
        r = self.client.post(reverse("exam_moderation_edit", args=[req.id]), payload)
        self.assertEqual(r.status_code, 200)
        req.refresh_from_db()
        self.assertEqual(req.status, "DRAFT")
        self.assertEqual(req.number_of_students_enrolled, 30)

    def test_submit_with_new_uploads_blocked(self):
        req = self._make_ready_draft(students=18)
        payload = self._base_payload(req, students=18)
        payload["submit_to_moderator"] = "1"
        payload["supporting_file"] = self._pdf("key.pdf")
        payload["file"] = self._pdf("v1.pdf")
        r = self.client.post(reverse("exam_moderation_edit", args=[req.id]), payload)
        self.assertContains(
            r,
            "Upload and encrypt the exam files first before submitting to the moderator.",
        )

    def test_resubmit_succeeds_without_key_acknowledgement(self):
        req = self._make_ready_draft(students=18, status="RETURNED_FOR_REVISION")
        payload = self._base_payload(req, students=18)
        payload["supporting_file"] = self._pdf("key.pdf")
        payload["file"] = self._pdf("v1.pdf")
        self._upload_and_encrypt(req, payload)
        submit_payload = dict(payload)
        for field in ("supporting_file", "file", "version_2_file", "upload_and_encrypt"):
            submit_payload.pop(field, None)
        submit_payload["resubmit_to_moderator"] = "1"
        r = self.client.post(reverse("exam_moderation_edit", args=[req.id]), submit_payload)
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, "MODERATOR_ASSIGNED")

    def test_upload_and_encrypt_renders_copy_button_after_key_generation(self):
        req = self._make_ready_draft(students=18)
        payload = self._base_payload(req, students=18)
        payload["supporting_file"] = self._pdf("key.pdf")
        payload["file"] = self._pdf("v1.pdf")
        self._upload_and_encrypt(req, payload)
        r = self.client.get(reverse("exam_moderation_edit", args=[req.id]))
        self.assertContains(r, "Copy key")
        self.assertNotContains(r, "I have copied the secure package key")
