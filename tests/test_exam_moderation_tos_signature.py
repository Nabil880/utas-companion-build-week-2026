"""
Exam moderation Step 4: creator branch (StaffProfile), ToS prepared-by signature, submit gating.
"""

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.artifacts.models import Artifact
from apps.exam_moderation.forms import ExamModerationEditorForm
from apps.exam_moderation.models import (
    ExamModerationCLO,
    ExamModerationMappingRow,
    ExamModerationRequest,
)
from apps.exam_moderation.services import (
    CloInput,
    MappingRowInput,
    build_tos_preview,
    calculate_course_outcomes,
)
from apps.exam_moderation.views import _tos_signing_bundle

User = get_user_model()

# 1x1 PNG (valid image bytes)
MIN_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _tiny_png_file():
    return SimpleUploadedFile("exam.pdf", b"%PDF-1.4 minimal exam paper", content_type="application/pdf")


class TosSigningBundleUnitTests(TestCase):
    def test_bundle_changes_when_course_code_changes(self):
        u = User.objects.create_user(username="bun1", email="bun1@example.com", password="pw-test-bun")
        req = ExamModerationRequest.objects.create(
            created_by=u,
            owner=u,
            source_type="MANUAL",
            semester="S1",
            academic_year="2025-26",
            unit="UnitAlpha",
            course_code="AAA100",
            course_title="T",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="DRAFT",
            tos_snapshot={"rows": [], "cognitiveSummary": {}},
        )
        b1 = _tos_signing_bundle(req)
        req.course_code = "BBB200"
        b2 = _tos_signing_bundle(req)
        self.assertNotEqual(b1, b2)


class ExamModerationTosBranchAndSignatureTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="tos_owner",
            email="tos_owner@example.com",
            password="pw-tos-owner",
        )
        StaffProfile.objects.create(
            user=self.owner,
            name="Owner Name",
            email=self.owner.email,
            branch=UtasBranch.SOHAR,
        )
        self.client = Client(enforce_csrf_checks=False)
        self.moderator = User.objects.create_user(
            username="tos_mod",
            email="tos_mod@example.com",
            password="pw-tos-mod",
        )
        StaffProfile.objects.create(
            user=self.moderator,
            name="Moderator",
            email=self.moderator.email,
            branch=UtasBranch.SOHAR,
        )

    def _create_draft_request_with_tos(self):
        req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            moderator=self.moderator,
            source_type="MANUAL",
            semester="S1",
            academic_year="2025-26",
            unit="NOT_BRANCH_THIS_IS_UNIT",
            course_code="SIG101",
            course_title="Signals",
            nature_of_course="Theory with Lab",
            level="Bachelor of Engineering",
            specialization="CE",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="DRAFT",
            course_outcomes_complete=True,
            mapping_matrix_complete=True,
            tos_generated_ok=True,
        )
        ExamModerationCLO.objects.create(
            request=req,
            clo_no="1",
            clo_text="Outcome 1",
            contact_hours=30.0,
            included_for="MID",
            sort_order=0,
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
        clos = list(req.clos.all())
        updated_clos = [
            CloInput(
                clo_no=c.clo_no,
                clo_text=c.clo_text,
                contact_hours=c.contact_hours,
                included_for=c.included_for,
            )
            for c in clos
        ]
        calculations, _tot = calculate_course_outcomes(
            template_used_for=req.template_used_for,
            mid_marks_total=req.mid_sem_exam_marks,
            final_marks_total=req.final_exam_marks,
            clos=updated_clos,
        )
        for clo_obj, calc in zip(clos, calculations):
            clo_obj.mid_weightage_exact = calc.mid_weightage_exact
            clo_obj.mid_marks_exact = calc.mid_marks_exact
            clo_obj.mid_marks_display = calc.mid_marks_display
            clo_obj.final_weightage_exact = calc.final_weightage_exact
            clo_obj.final_marks_exact = calc.final_marks_exact
            clo_obj.final_marks_display = calc.final_marks_display
            clo_obj.save()
        mapping_inputs = [
            MappingRowInput(
                question_type=r.question_type,
                section_label=r.section_label,
                question_no=r.question_no,
                clo_no=r.clo_no,
                cognitive_level=r.cognitive_level,
                marks=float(r.marks),
            )
            for r in req.mapping_rows.all()
        ]
        req.tos_snapshot = build_tos_preview(
            template_used_for=req.template_used_for,
            level=req.level or "",
            clos=clos,
            rows=mapping_inputs,
            mid_marks_total=req.mid_sem_exam_marks,
            final_marks_total=req.final_exam_marks,
        )
        req.save(update_fields=["tos_snapshot"])
        return req

    def _edit_post_data(self, req, **field_overrides):
        """POST body for exam_moderation_edit (minimal valid save)."""
        req.refresh_from_db()
        c = req.clos.first()
        m = req.mapping_rows.first()
        data = {
            "semester": field_overrides.get("semester", req.semester),
            "academic_year": field_overrides.get("academic_year", req.academic_year),
            "unit": field_overrides.get("unit", req.unit),
            "course_code": field_overrides.get("course_code", req.course_code),
            "course_title": field_overrides.get("course_title", req.course_title),
            "nature_of_course": field_overrides.get("nature_of_course", req.nature_of_course),
            "level": field_overrides.get("level", req.level),
            "specialization": field_overrides.get("specialization", req.specialization),
            "template_used_for": field_overrides.get("template_used_for", req.template_used_for),
            "mid_sem_exam_marks": field_overrides.get("mid_sem_exam_marks", req.mid_sem_exam_marks),
            "final_exam_marks": field_overrides.get("final_exam_marks", req.final_exam_marks),
            "clos-0-clo_no": c.clo_no,
            "clos-0-clo_text": c.clo_text,
            "clos-0-contact_hours": str(c.contact_hours),
            "clos-0-included_for": c.included_for,
            "mm-mcq-0-question_no": m.question_no,
            "mm-mcq-0-clo_no": m.clo_no,
            "mm-mcq-0-cognitive_level": m.cognitive_level,
            "mm-mcq-0-marks": str(m.marks),
            "section_numbers_text": field_overrides.get(
                "section_numbers_text", (req.section_numbers_text or "")
            ),
            "date_of_examination": field_overrides.get(
                "date_of_examination",
                req.date_of_examination.isoformat() if req.date_of_examination else "",
            ),
        }
        for i in range(1, 10):
            data[f"clos-{i}-clo_no"] = ""
            data[f"clos-{i}-clo_text"] = ""
            data[f"clos-{i}-contact_hours"] = ""
            data[f"clos-{i}-included_for"] = "MID_AND_FINAL"
        for group in ("short", "long"):
            data[f"mm-{group}-0-question_no"] = ""
            data[f"mm-{group}-0-clo_no"] = ""
            data[f"mm-{group}-0-cognitive_level"] = ""
            data[f"mm-{group}-0-marks"] = ""
        return data

    def _post_edit_save(self, req, **field_overrides):
        data = self._edit_post_data(req, **field_overrides)
        return self.client.post(reverse("exam_moderation_edit", args=[req.pk]), data)

    def test_step4_branch_uses_staff_profile_not_unit(self):
        req = self._create_draft_request_with_tos()
        self.client.login(username="tos_owner", password="pw-tos-owner")
        r = self.client.get(
            reverse("exam_moderation_edit", args=[req.pk]) + "?generate_tos=1#step4-tos"
        )
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn("Branch:", html)
        self.assertIn("Sohar", html)
        branch_segment = html.split("Branch:")[1].split("TABLE OF SPECIFICATIONS")[0]
        self.assertIn("Sohar", branch_segment)
        self.assertNotIn("NOT_BRANCH_THIS_IS_UNIT", branch_segment)

    def test_sign_tos_stores_signature_and_step4_shows_image(self):
        req = self._create_draft_request_with_tos()
        self.client.login(username="tos_owner", password="pw-tos-owner")
        import base64

        png_raw = base64.b64decode(MIN_PNG_B64)
        self.assertGreater(len(png_raw), 32)
        r = self.client.post(
            reverse("exam_moderation_sign_tos", args=[req.pk]),
            {"signature_data": "data:image/png;base64," + MIN_PNG_B64},
        )
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertIsNotNone(req.tos_prepared_by_signature_id)
        r2 = self.client.get(
            reverse("exam_moderation_edit", args=[req.pk]) + "?generate_tos=1#step4-tos"
        )
        self.assertEqual(r2.status_code, 200)
        self.assertIn('alt="Prepared by signature"', r2.content.decode())

    def test_submit_to_moderator_blocked_when_unsigned(self):
        req = self._create_draft_request_with_tos()
        art = Artifact.objects.create(
            artifact_type="EXAM_PAPER",
            workflow=None,
            uploaded_by=self.owner,
            file=_tiny_png_file(),
            original_name="exam.pdf",
        )
        req.exam_paper_artifact = art
        req.save(update_fields=["exam_paper_artifact"])
        self.client.login(username="tos_owner", password="pw-tos-owner")
        data = {}
        c = req.clos.first()
        m = req.mapping_rows.first()
        data.update(
            {
                "semester": req.semester,
                "academic_year": req.academic_year,
                "unit": req.unit,
                "course_code": req.course_code,
                "course_title": req.course_title,
                "nature_of_course": req.nature_of_course,
                "level": req.level,
                "specialization": req.specialization,
                "template_used_for": req.template_used_for,
                "mid_sem_exam_marks": req.mid_sem_exam_marks,
                "final_exam_marks": req.final_exam_marks,
                "clos-0-clo_no": c.clo_no,
                "clos-0-clo_text": c.clo_text,
                "clos-0-contact_hours": str(c.contact_hours),
                "clos-0-included_for": c.included_for,
                "mm-mcq-0-question_no": m.question_no,
                "mm-mcq-0-clo_no": m.clo_no,
                "mm-mcq-0-cognitive_level": m.cognitive_level,
                "mm-mcq-0-marks": str(m.marks),
                "submit_to_moderator": "1",
            }
        )
        for i in range(1, 10):
            data[f"clos-{i}-clo_no"] = ""
            data[f"clos-{i}-clo_text"] = ""
            data[f"clos-{i}-contact_hours"] = ""
            data[f"clos-{i}-included_for"] = "MID_AND_FINAL"
        for group in ("short", "long"):
            data[f"mm-{group}-0-question_no"] = ""
            data[f"mm-{group}-0-clo_no"] = ""
            data[f"mm-{group}-0-cognitive_level"] = ""
            data[f"mm-{group}-0-marks"] = ""

        r = self.client.post(reverse("exam_moderation_edit", args=[req.pk]), data)
        self.assertEqual(r.status_code, 200)
        self.assertIn("Sign the ToS form first.", r.content.decode())
        req.refresh_from_db()
        self.assertEqual(req.status, "DRAFT")

    def test_submit_to_moderator_succeeds_when_signed(self):
        req = self._create_draft_request_with_tos()
        import base64

        sig = Artifact.objects.create(
            artifact_type="TOS_PREPARED_BY_SIGNATURE",
            workflow=None,
            uploaded_by=self.owner,
            file=SimpleUploadedFile("sig.png", base64.b64decode(MIN_PNG_B64), content_type="image/png"),
            original_name="sig.png",
        )
        req.tos_prepared_by_signature = sig
        art = Artifact.objects.create(
            artifact_type="EXAM_PAPER",
            workflow=None,
            uploaded_by=self.owner,
            file=_tiny_png_file(),
            original_name="exam.pdf",
        )
        req.exam_paper_artifact = art
        req.save(update_fields=["tos_prepared_by_signature", "exam_paper_artifact"])
        self.client.login(username="tos_owner", password="pw-tos-owner")
        data = {}
        c = req.clos.first()
        m = req.mapping_rows.first()
        data.update(
            {
                "semester": req.semester,
                "academic_year": req.academic_year,
                "unit": req.unit,
                "course_code": req.course_code,
                "course_title": req.course_title,
                "nature_of_course": req.nature_of_course,
                "level": req.level,
                "specialization": req.specialization,
                "template_used_for": req.template_used_for,
                "mid_sem_exam_marks": req.mid_sem_exam_marks,
                "final_exam_marks": req.final_exam_marks,
                "clos-0-clo_no": c.clo_no,
                "clos-0-clo_text": c.clo_text,
                "clos-0-contact_hours": str(c.contact_hours),
                "clos-0-included_for": c.included_for,
                "mm-mcq-0-question_no": m.question_no,
                "mm-mcq-0-clo_no": m.clo_no,
                "mm-mcq-0-cognitive_level": m.cognitive_level,
                "mm-mcq-0-marks": str(m.marks),
                "section_numbers_text": "1",
                "date_of_examination": "2026-06-15",
                "submit_to_moderator": "1",
            }
        )
        for i in range(1, 10):
            data[f"clos-{i}-clo_no"] = ""
            data[f"clos-{i}-clo_text"] = ""
            data[f"clos-{i}-contact_hours"] = ""
            data[f"clos-{i}-included_for"] = "MID_AND_FINAL"
        for group in ("short", "long"):
            data[f"mm-{group}-0-question_no"] = ""
            data[f"mm-{group}-0-clo_no"] = ""
            data[f"mm-{group}-0-cognitive_level"] = ""
            data[f"mm-{group}-0-marks"] = ""

        r = self.client.post(reverse("exam_moderation_edit", args=[req.pk]), data)
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, "MODERATOR_ASSIGNED")

    def test_submit_to_moderator_blocked_without_step5_section_and_exam_date(self):
        req = self._create_draft_request_with_tos()
        import base64

        sig = Artifact.objects.create(
            artifact_type="TOS_PREPARED_BY_SIGNATURE",
            workflow=None,
            uploaded_by=self.owner,
            file=SimpleUploadedFile("sig.png", base64.b64decode(MIN_PNG_B64), content_type="image/png"),
            original_name="sig.png",
        )
        req.tos_prepared_by_signature = sig
        art = Artifact.objects.create(
            artifact_type="EXAM_PAPER",
            workflow=None,
            uploaded_by=self.owner,
            file=_tiny_png_file(),
            original_name="exam.pdf",
        )
        req.exam_paper_artifact = art
        req.save(update_fields=["tos_prepared_by_signature", "exam_paper_artifact"])
        self.client.login(username="tos_owner", password="pw-tos-owner")
        data = {}
        c = req.clos.first()
        m = req.mapping_rows.first()
        data.update(
            {
                "semester": req.semester,
                "academic_year": req.academic_year,
                "unit": req.unit,
                "course_code": req.course_code,
                "course_title": req.course_title,
                "nature_of_course": req.nature_of_course,
                "level": req.level,
                "specialization": req.specialization,
                "template_used_for": req.template_used_for,
                "mid_sem_exam_marks": req.mid_sem_exam_marks,
                "final_exam_marks": req.final_exam_marks,
                "clos-0-clo_no": c.clo_no,
                "clos-0-clo_text": c.clo_text,
                "clos-0-contact_hours": str(c.contact_hours),
                "clos-0-included_for": c.included_for,
                "mm-mcq-0-question_no": m.question_no,
                "mm-mcq-0-clo_no": m.clo_no,
                "mm-mcq-0-cognitive_level": m.cognitive_level,
                "mm-mcq-0-marks": str(m.marks),
                "section_numbers_text": "",
                "date_of_examination": "",
                "submit_to_moderator": "1",
            }
        )
        for i in range(1, 10):
            data[f"clos-{i}-clo_no"] = ""
            data[f"clos-{i}-clo_text"] = ""
            data[f"clos-{i}-contact_hours"] = ""
            data[f"clos-{i}-included_for"] = "MID_AND_FINAL"
        for group in ("short", "long"):
            data[f"mm-{group}-0-question_no"] = ""
            data[f"mm-{group}-0-clo_no"] = ""
            data[f"mm-{group}-0-cognitive_level"] = ""
            data[f"mm-{group}-0-marks"] = ""

        r = self.client.post(reverse("exam_moderation_edit", args=[req.pk]), data)
        self.assertEqual(r.status_code, 200)
        self.assertIn("Cannot submit yet.", r.content.decode())
        req.refresh_from_db()
        self.assertEqual(req.status, "DRAFT")

    def test_signature_cleared_when_tos_driving_data_changes_after_signing(self):
        req = self._create_draft_request_with_tos()
        import base64

        self.client.login(username="tos_owner", password="pw-tos-owner")
        self.client.post(
            reverse("exam_moderation_sign_tos", args=[req.pk]),
            {"signature_data": "data:image/png;base64," + MIN_PNG_B64},
        )
        req.refresh_from_db()
        self.assertIsNotNone(req.tos_prepared_by_signature_id)
        post_data = self._edit_post_data(req, semester="S2")
        form = ExamModerationEditorForm(post_data, instance=req)
        self.assertTrue(form.is_valid(), form.errors)
        r = self.client.post(reverse("exam_moderation_edit", args=[req.pk]), post_data)
        self.assertEqual(r.status_code, 200)
        req.refresh_from_db()
        self.assertEqual(req.semester, "S2")
        self.assertIsNone(req.tos_prepared_by_signature_id)

    def test_step4_still_renders_after_generate_tos(self):
        req = self._create_draft_request_with_tos()
        self.client.login(username="tos_owner", password="pw-tos-owner")
        r = self.client.get(
            reverse("exam_moderation_edit", args=[req.pk]) + "?generate_tos=1#step4-tos"
        )
        self.assertEqual(r.status_code, 200)
        self.assertIn("Step 4", r.content.decode())
        self.assertIn("TABLE OF SPECIFICATIONS", r.content.decode())
