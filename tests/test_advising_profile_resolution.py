"""Tests for active AdvisingStudentProfile resolution and preflight behavior."""

from io import BytesIO, StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.advising_profile_resolution import resolve_active_advising_profile
from apps.advising.models import AdvisingStudentProfile, CurriculumPlan, CurriculumPlanCourse as CPC
from apps.artifacts.models import Artifact
from apps.catalog.models import Course

User = get_user_model()


def _pdf_bytes(lines: list[str]) -> bytes:
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer)
    y = 800
    for line in lines:
        pdf.drawString(72, y, line)
        y -= 18
    pdf.save()
    return buffer.getvalue()


class ResolveActiveProfileTests(TestCase):
    def setUp(self):
        role, _ = Role.objects.get_or_create(key="LECTURER_RESOLVE", defaults={"name": "Lecturer"})
        self.advisor_a = User.objects.create_user(username="res_a", email="a@test.invalid", password="x")
        self.advisor_b = User.objects.create_user(username="res_b", email="b@test.invalid", password="x")
        StaffProfile.objects.create(
            user=self.advisor_a,
            name="A",
            email=self.advisor_a.email,
            role=role,
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        StaffProfile.objects.create(
            user=self.advisor_b,
            name="B",
            email=self.advisor_b.email,
            role=role,
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        self.spec = "Resolution Test Spec"
        self.plan = CurriculumPlan.objects.create(
            specialization=self.spec,
            curriculum_version="2026",
            title="t",
            active=True,
        )

    def test_resolver_prefers_complete_profile_over_incomplete_duplicate(self):
        art = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor_a,
            file=ContentFile(_pdf_bytes(["Student No : X"]), name="t.pdf"),
            original_name="t.pdf",
        )
        complete = AdvisingStudentProfile.objects.create(
            advisor=self.advisor_a,
            student_id="DUP-SID-1",
            specialization=self.spec,
            academic_level="L1",
            latest_transcript_artifact=art,
        )
        AdvisingStudentProfile.objects.create(
            advisor=self.advisor_b,
            student_id="DUP-SID-1",
            specialization="",
            academic_level="",
            latest_transcript_artifact=None,
        )
        res = resolve_active_advising_profile(student_id="DUP-SID-1")
        self.assertEqual(res.status, "resolved")
        self.assertEqual(res.resolved.pk, complete.pk)
        self.assertEqual(len(res.ignored_invalid), 1)

    def test_ambiguous_when_two_valid_profiles_differ_in_specialization(self):
        other_spec = "Other Resolution Spec"
        CurriculumPlan.objects.create(specialization=other_spec, curriculum_version="2026", title="o", active=True)
        art_a = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor_a,
            file=ContentFile(_pdf_bytes(["a"]), name="a.pdf"),
            original_name="a.pdf",
        )
        art_b = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor_b,
            file=ContentFile(_pdf_bytes(["b"]), name="b.pdf"),
            original_name="b.pdf",
        )
        AdvisingStudentProfile.objects.create(
            advisor=self.advisor_a,
            student_id="AMB-1",
            specialization=self.spec,
            latest_transcript_artifact=art_a,
        )
        AdvisingStudentProfile.objects.create(
            advisor=self.advisor_b,
            student_id="AMB-1",
            specialization=other_spec,
            latest_transcript_artifact=art_b,
        )
        res = resolve_active_advising_profile(student_id="AMB-1")
        self.assertEqual(res.status, "ambiguous")
        self.assertIsNone(res.resolved)

    def test_specialization_parameter_disambiguates(self):
        other_spec = "Other Resolution Spec 2"
        CurriculumPlan.objects.create(specialization=other_spec, curriculum_version="2026", title="o", active=True)
        art_a = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor_a,
            file=ContentFile(_pdf_bytes(["a"]), name="a.pdf"),
            original_name="a.pdf",
        )
        art_b = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor_b,
            file=ContentFile(_pdf_bytes(["b"]), name="b.pdf"),
            original_name="b.pdf",
        )
        p1 = AdvisingStudentProfile.objects.create(
            advisor=self.advisor_a,
            student_id="AMB-2",
            specialization=self.spec,
            latest_transcript_artifact=art_a,
        )
        AdvisingStudentProfile.objects.create(
            advisor=self.advisor_b,
            student_id="AMB-2",
            specialization=other_spec,
            latest_transcript_artifact=art_b,
        )
        res = resolve_active_advising_profile(student_id="AMB-2", specialization=self.spec)
        self.assertEqual(res.status, "resolved")
        self.assertEqual(res.resolved.pk, p1.pk)


class PreflightStudentIdTests(TestCase):
    def setUp(self):
        role, _ = Role.objects.get_or_create(key="LECTURER_PF", defaults={"name": "Lecturer"})
        self.advisor_a = User.objects.create_user(username="pf_a", email="pf_a@test.invalid", password="x")
        self.advisor_b = User.objects.create_user(username="pf_b", email="pf_b@test.invalid", password="x")
        for u in (self.advisor_a, self.advisor_b):
            StaffProfile.objects.create(
                user=u,
                name=u.username,
                email=u.email,
                role=role,
                branch="MUSCAT",
                unit="EECE",
                department="Engineering & Technology",
            )
        self.spec = "Preflight Dup Spec"
        CurriculumPlan.objects.create(specialization=self.spec, curriculum_version="2026", title="t", active=True)
        co = Course.objects.create(
            code="EGCO9001",
            title="Placeholder",
            credit_hours=3,
            specialization=self.spec,
            unit="EECE",
        )
        self.plan = CurriculumPlan.objects.filter(specialization=self.spec).first()
        CPC.objects.create(
            plan=self.plan,
            course=co,
            level_bucket=CPC.LEVEL_BUCKET_DSY,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name=CPC.COURSE_TYPE_NAME_DEPARTMENT,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
            prerequisite_code="",
            corequisite_code="NONE",
            active=True,
            available_for_next_projection_cycle=True,
            display_order=1,
        )

    def test_preflight_student_id_resolves_single_active_profile_stdout(self):
        art = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor_a,
            file=ContentFile(_pdf_bytes(["Student No : PF1"]), name="pf1.pdf"),
            original_name="pf1.pdf",
        )
        AdvisingStudentProfile.objects.create(
            advisor=self.advisor_a,
            student_id="PF-ST-1",
            specialization=self.spec,
            academic_level="Diploma Second Year",
            level="Diploma Second Year",
            latest_transcript_artifact=art,
        )
        AdvisingStudentProfile.objects.create(
            advisor=self.advisor_b,
            student_id="PF-ST-1",
            specialization="",
            latest_transcript_artifact=None,
        )
        out = StringIO()
        err = StringIO()
        with self.assertRaises(SystemExit) as cm:
            call_command(
                "advising_projection_preflight",
                student_id="PF-ST-1",
                stdout=out,
                stderr=err,
            )
        self.assertEqual(cm.exception.code, 0)
        text = out.getvalue()
        self.assertIn("ACTIVE resolved profile", text)
        self.assertIn("ignored incomplete", text)

    @patch("apps.advising.management.commands.advising_projection_preflight.audit_projection_invariants")
    @patch("apps.advising.management.commands.advising_projection_preflight.run_projection_engine_v2_dry")
    @patch("apps.advising.management.commands.advising_projection_preflight.audit_student_input_confidence")
    def test_preflight_itad_watchlist_warning_not_fatal_unless_fail_on_warning(
        self, mock_audit_conf, mock_dry, mock_inv
    ):
        mock_dry.return_value = {
            "predicted_courses": [],
            "blocked_courses": [],
            "deferred_courses": [],
            "candidate_summary": {},
        }
        mock_inv.return_value = None

        from apps.advising.advising_preflight_audit import (
            audit_student_input_confidence as real_audit,
        )

        def _audit(student, plan, result):
            st = real_audit(student, plan, result)
            result.issues[:] = [
                i
                for i in result.issues
                if i.check_type
                not in {"transcript_parser_count_mismatch", "transcript_profile_stale_or_parse_incomplete"}
            ]
            return st

        mock_audit_conf.side_effect = _audit

        art = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor_a,
            file=ContentFile(_pdf_bytes(["Student No : ITAD1"]), name="itad.pdf"),
            original_name="itad.pdf",
        )
        AdvisingStudentProfile.objects.create(
            advisor=self.advisor_a,
            student_id="ITAD-ST",
            specialization=self.spec,
            academic_level="Diploma Second Year",
            level="Diploma Second Year",
            latest_transcript_artifact=art,
            transcript_summary_json={},
        )
        lines = [
            "Student No : ITAD-ST Department : Engineering",
            f"Student Name : X Specialization : {self.spec}",
            "Semester : 2025 Fall",
            "ITAD1100 LEGACY COURSE 3 A 4.0 P",
            "EGCO9001 PLACEHOLDER 3 A 4.0 P",
        ]
        art.file.save("itad.pdf", ContentFile(_pdf_bytes(lines)))

        out = StringIO()
        with self.assertRaises(SystemExit) as cm:
            call_command(
                "advising_projection_preflight",
                student_id="ITAD-ST",
                stdout=out,
            )
        self.assertEqual(cm.exception.code, 0)

        out2 = StringIO()
        with self.assertRaises(SystemExit) as cm2:
            call_command(
                "advising_projection_preflight",
                student_id="ITAD-ST",
                fail_on_warning=True,
                stdout=out2,
            )
        self.assertEqual(cm2.exception.code, 1)

    def test_preflight_student_id_ambiguous_exits_nonzero(self):
        """Two valid profiles with different specializations fail until --specialization disambiguates."""
        other_spec = "Preflight Ambiguous Spec"
        CurriculumPlan.objects.create(specialization=other_spec, curriculum_version="2026", title="t", active=True)
        art_a = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor_a,
            file=ContentFile(_pdf_bytes(["x"]), name="xa.pdf"),
            original_name="xa.pdf",
        )
        art_b = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor_b,
            file=ContentFile(_pdf_bytes(["y"]), name="xb.pdf"),
            original_name="xb.pdf",
        )
        AdvisingStudentProfile.objects.create(
            advisor=self.advisor_a,
            student_id="AMB-PF-1",
            specialization=self.spec,
            academic_level="L1",
            latest_transcript_artifact=art_a,
        )
        AdvisingStudentProfile.objects.create(
            advisor=self.advisor_b,
            student_id="AMB-PF-1",
            specialization=other_spec,
            academic_level="L1",
            latest_transcript_artifact=art_b,
        )
        with self.assertRaises(SystemExit) as cm:
            call_command("advising_projection_preflight", student_id="AMB-PF-1", stdout=StringIO())
        self.assertEqual(cm.exception.code, 1)
