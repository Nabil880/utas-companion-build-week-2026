import base64
import io
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile, UserRole
from apps.advising.advisory_audit_advisors import (
    advisor_has_pt_advisees,
    eligible_advisor_candidates,
    is_pt_student_id,
)
from apps.advising.advisory_audit_checks import (
    _check_f_mapping_forms,
    _check_g_withdrawal,
    advisor_has_explicit_my_advisee_roster,
    build_checks_for_sample,
    build_header_checklist_context,
    current_audit_semester_for_user,
    header_checklist_display_items,
    has_mapping_form_evidence,
)
from apps.advising.advisory_audit_sample_checks import (
    apply_manual_sample_correction,
    normalize_g_check_display,
)
from apps.advising.advisory_audit_sampling import (
    eligible_students_for_advisor,
    is_ojt_only_student,
)
from apps.advising.advisory_audit_docx import (
    AdvisoryAuditTemplateError,
    build_advisory_audit_docx_bytes,
    build_advisory_audit_docx_context,
    build_advisory_audit_docx_images,
    ensure_advisory_audit_template_ready,
)
from apps.advising.advisory_audit_comments import (
    build_system_auditor_comments_for_advisor_row,
    resolve_final_auditor_comments,
)
from apps.advising.advisory_audit_presentation import (
    advisory_audit_run_status_summary,
    advisor_row_status_label,
)
from apps.advising.advisory_audit_services import (
    generate_advisory_audit_run,
    log_advisory_audit_exported_if_first,
    update_registrar_auditor_comments,
)
from apps.advising.projection_services import current_projection_context_for_user
from apps.advising.advisory_audit_signoff import (
    ARTIFACT_TYPE_ADVISOR_RETURN_EVIDENCE,
    ARTIFACT_TYPE_ADVISOR_SIGNATURE,
    ARTIFACT_TYPE_SIGNED_DOCX,
    TASK_TYPE_ADVISORY_AUDIT_ADVISOR_SIGN,
    advisor_may_return_row,
    advisor_may_sign_row,
    bulk_send_advisor_rows_to_advisors,
    record_advisor_signature_and_complete,
    resend_advisor_row_to_advisor,
    return_advisor_row_to_registrar,
    signature_file_from_request,
    task_is_active_for_advisor_row,
)
from apps.artifacts.models import Artifact
from apps.advising.models import (
    AdvisoryAuditAdvisorReturn,
    AdvisoryAuditAdvisorReturnUpload,
)
from apps.workflows.models import Task, WorkflowInstance
from apps.advising.models import (
    AdvisingAction,
    AdvisingStudentProfile,
    AdvisoryAuditAdvisorRow,
    AdvisoryAuditRun,
    AdvisoryAuditSampleRow,
    StudentCurrentRegistration,
)
from apps.accounts.role_policy import user_may_run_advisory_audit
from apps.workflows.models import AuditLog

User = get_user_model()

MIN_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
SIGNATURE_POST = {"action": "advisor_sign", "signature_data": f"data:image/png;base64,{MIN_PNG_B64}"}


class AdvisoryAuditAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_registrar, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_AA", defaults={"name": "Lecturer"})
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
        cls.role_vc, _ = Role.objects.get_or_create(key="VC", defaults={"name": "VC"})
        cls.role_avc, _ = Role.objects.get_or_create(key="AVC", defaults={"name": "AVC"})

        cls.registrar = User.objects.create_user(
            username="aa_registrar",
            email="aa_registrar@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.registrar,
            name="AA Registrar",
            email=cls.registrar.email,
            role=cls.role_registrar,
            unit="EECE",
            department="Engineering & Technology",
        )

        cls.advisor = User.objects.create_user(
            username="aa_advisor",
            email="aa_advisor@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="AA Advisor",
            email=cls.advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
            department="Engineering & Technology",
        )

        cls.hou = User.objects.create_user(username="aa_hou", email="aa_hou@example.com", password="pass")
        StaffProfile.objects.create(
            user=cls.hou,
            name="AA HoU",
            email=cls.hou.email,
            role=cls.role_hou,
            unit="EECE",
            department="Engineering & Technology",
        )

    def test_unit_registrar_access_allowed(self):
        self.assertTrue(user_may_run_advisory_audit(self.registrar))
        self.client.force_login(self.registrar)
        response = self.client.get(reverse("advising_advisory_audit"))
        self.assertEqual(response.status_code, 200)

    def test_normal_advisor_access_denied(self):
        self.assertFalse(user_may_run_advisory_audit(self.advisor))
        self.client.force_login(self.advisor)
        response = self.client.get(reverse("advising_advisory_audit"))
        self.assertEqual(response.status_code, 403)

    def test_unit_registrar_sees_advisory_audit_on_advising_list(self):
        self.client.force_login(self.registrar)
        response = self.client.get(reverse("advising_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Advisory Audit")
        self.assertContains(response, reverse("advising_advisory_audit"))
        self.assertContains(response, "Open Advisory Audit")

    def test_superuser_sees_advisory_audit_on_advising_list(self):
        superuser = User.objects.create_superuser(
            username="aa_super",
            email="aa_super@example.com",
            password="pass",
        )
        self.client.force_login(superuser)
        response = self.client.get(reverse("advising_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Open Advisory Audit")
        self.assertContains(response, reverse("advising_advisory_audit"))

    def test_normal_advisor_does_not_see_advisory_audit_on_advising_list(self):
        self.client.force_login(self.advisor)
        response = self.client.get(reverse("advising_list"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Open Advisory Audit")
        self.assertNotContains(response, reverse("advising_advisory_audit"))


class AdvisoryAuditAdvisorListTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_registrar, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_AA2", defaults={"name": "Lecturer"})
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
        cls.role_vc, _ = Role.objects.get_or_create(key="VC", defaults={"name": "VC"})
        cls.role_avc, _ = Role.objects.get_or_create(key="AVC", defaults={"name": "AVC"})

        cls.registrar = User.objects.create_user(username="aa_reg2", email="aa_reg2@example.com", password="pass")
        StaffProfile.objects.create(
            user=cls.registrar,
            name="Registrar",
            email=cls.registrar.email,
            role=cls.role_registrar,
            unit="EECE",
        )

        cls.lecturer = User.objects.create_user(username="aa_lect", email="aa_lect@example.com", password="pass")
        StaffProfile.objects.create(
            user=cls.lecturer,
            name="Lecturer",
            email=cls.lecturer.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        AdvisingStudentProfile.objects.create(
            advisor=cls.lecturer,
            student_id="12S1001",
            student_name="Standard Student",
            status_code="STD",
        )

        cls.hou = User.objects.create_user(username="aa_hou2", email="aa_hou2@example.com", password="pass")
        StaffProfile.objects.create(user=cls.hou, name="HoU", email=cls.hou.email, role=cls.role_hou, unit="EECE")
        AdvisingStudentProfile.objects.create(advisor=cls.hou, student_id="12S1002", student_name="HoU Advisee")

        cls.hod = User.objects.create_user(username="aa_hod", email="aa_hod@example.com", password="pass")
        StaffProfile.objects.create(user=cls.hod, name="HoD", email=cls.hod.email, role=cls.role_hod, unit="EECE")
        AdvisingStudentProfile.objects.create(advisor=cls.hod, student_id="12S1003", student_name="HoD Advisee")

        cls.vc = User.objects.create_user(username="aa_vc", email="aa_vc@example.com", password="pass")
        StaffProfile.objects.create(user=cls.vc, name="VC", email=cls.vc.email, role=cls.role_vc, unit="EECE")
        AdvisingStudentProfile.objects.create(advisor=cls.vc, student_id="12S1004", student_name="VC Advisee")

        cls.avc = User.objects.create_user(username="aa_avc", email="aa_avc@example.com", password="pass")
        StaffProfile.objects.create(user=cls.avc, name="AVC", email=cls.avc.email, role=cls.role_avc, unit="EECE")
        AdvisingStudentProfile.objects.create(advisor=cls.avc, student_id="12S1005", student_name="AVC Advisee")

        cls.pt_lecturer = User.objects.create_user(username="aa_ptlect", email="aa_ptlect@example.com", password="pass")
        StaffProfile.objects.create(
            user=cls.pt_lecturer,
            name="PT Lecturer",
            email=cls.pt_lecturer.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        AdvisingStudentProfile.objects.create(
            advisor=cls.pt_lecturer,
            student_id="PT90001",
            student_name="PT Student",
        )
        AdvisingStudentProfile.objects.create(
            advisor=cls.pt_lecturer,
            student_id="12S90002",
            student_name="Regular",
            status_code="STD",
        )

    def test_leadership_roles_excluded_from_candidates(self):
        candidates = eligible_advisor_candidates(scope_unit="EECE")
        lecturer_row = next(c for c in candidates if c.user_id == self.lecturer.pk)
        self.assertFalse(lecturer_row.excluded_reason)
        self.assertTrue(lecturer_row.is_selectable)
        for uid in (self.hou.pk, self.hod.pk, self.vc.pk, self.avc.pk):
            row = next(c for c in candidates if c.user_id == uid)
            self.assertTrue(row.excluded_reason)
            self.assertFalse(row.is_selectable)
        selectable = {c.user_id for c in candidates if c.is_selectable}
        self.assertNotIn(self.hou.pk, selectable)
        self.assertIn(self.lecturer.pk, selectable)

    def test_pt_advisee_detection_on_advisor(self):
        self.assertTrue(advisor_has_pt_advisees(self.pt_lecturer.pk))
        self.assertFalse(advisor_has_pt_advisees(self.lecturer.pk))

    def test_userrole_leadership_also_excludes_advisor(self):
        dual = User.objects.create_user(username="aa_dual", email="aa_dual@example.com", password="pass")
        StaffProfile.objects.create(
            user=dual,
            name="Dual",
            email=dual.email,
            role=self.role_lecturer,
            unit="EECE",
        )
        UserRole.objects.create(user=dual, role=self.role_hou)
        AdvisingStudentProfile.objects.create(advisor=dual, student_id="12S1099", student_name="Dual Advisee")
        candidates = eligible_advisor_candidates(scope_unit="EECE")
        dual_row = next(c for c in candidates if c.user_id == dual.pk)
        self.assertTrue(dual_row.excluded_reason)


class AdvisoryAuditMappingAndSamplingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_AA3", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(username="aa_map_adv", email="aa_map@example.com", password="pass")
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Map Advisor",
            email=cls.advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )

    def _profile(self, **kwargs):
        defaults = {
            "advisor": self.advisor,
            "student_name": "Test",
            "specialization": "Computer Engineering",
            "source_freshness_json": {
                "advisee_report_refreshed_at": "2026-01-01T00:00:00+00:00",
                "timetable_imported_at": "2026-01-02T00:00:00+00:00",
            },
            "total_advised_current_sem": 4,
        }
        defaults.update(kwargs)
        return AdvisingStudentProfile.objects.create(**defaults)

    def test_f_na_for_non_pt_normal_student(self):
        profile = self._profile(student_id="12S2001", status_code="STD")
        result = _check_f_mapping_forms(profile, advisor_has_pt_advisees=False)
        self.assertEqual(result["value"], "NA")

    def test_f_no_when_pt_without_mapping_evidence(self):
        profile = self._profile(student_id="PT20002")
        self.assertTrue(is_pt_student_id(profile.student_id))
        result = _check_f_mapping_forms(profile, advisor_has_pt_advisees=True)
        self.assertEqual(result["value"], "No")

    def test_f_yes_when_mapping_evidence_exists(self):
        profile = self._profile(student_id="PT20003")
        action = AdvisingAction.objects.create(
            student=profile,
            owner=self.advisor,
            created_by=self.advisor,
            action_type=AdvisingAction.TYPE_GENERAL,
            status=AdvisingAction.STATUS_OPEN,
            title="Mapping form filed",
            summary="",
        )
        self.assertTrue(has_mapping_form_evidence(profile))
        result = _check_f_mapping_forms(profile, advisor_has_pt_advisees=True)
        self.assertEqual(result["value"], "Yes")
        action.delete()

    def test_ojt_only_excluded_from_sampling(self):
        profile = self._profile(student_id="12S3001", status_code="OJT")
        StudentCurrentRegistration.objects.create(profile=profile, course_code="EGCO1000")
        self.assertTrue(is_ojt_only_student(profile))
        eligible = eligible_students_for_advisor(self.advisor.pk)
        self.assertNotIn(profile, eligible)

    def test_no_registration_excluded_from_sampling(self):
        profile = self._profile(student_id="12S3002", status_code="STD")
        eligible = eligible_students_for_advisor(self.advisor.pk)
        self.assertNotIn(profile, eligible)

    def test_registered_std_student_eligible(self):
        profile = self._profile(student_id="12S3003", status_code="STD")
        StudentCurrentRegistration.objects.create(profile=profile, course_code="EGCO1000")
        eligible = eligible_students_for_advisor(self.advisor.pk)
        self.assertIn(profile, eligible)


class AdvisoryAuditGenerationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_registrar, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_AA4", defaults={"name": "Lecturer"})
        cls.registrar = User.objects.create_user(username="aa_gen_reg", email="aa_gen@example.com", password="pass")
        StaffProfile.objects.create(
            user=cls.registrar,
            name="Gen Registrar",
            email=cls.registrar.email,
            role=cls.role_registrar,
            unit="EECE",
        )
        cls.advisor = User.objects.create_user(username="aa_gen_adv", email="aa_gen_adv@example.com", password="pass")
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Gen Advisor",
            email=cls.advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        profile = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="12S4001",
            student_name="Eligible",
            status_code="STD",
            source_freshness_json={"advisee_report_refreshed_at": "2026-01-01T00:00:00+00:00"},
        )
        StudentCurrentRegistration.objects.create(profile=profile, course_code="EGCO1100")

    def test_central_audit_log_on_generation(self):
        before = AuditLog.objects.filter(action="ADVISORY_AUDIT_GENERATED").count()
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        after = AuditLog.objects.filter(action="ADVISORY_AUDIT_GENERATED").count()
        self.assertEqual(after, before + 1)
        log = AuditLog.objects.filter(action="ADVISORY_AUDIT_GENERATED", entity_id=str(run.pk)).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.entity_type, "AdvisoryAuditRun")
        self.assertEqual(log.after.get("sample_count"), run.summary_json.get("sample_count"))


def _write_minimal_advisory_audit_template(path: Path) -> None:
    from docx import Document

    doc = Document()
    header_keys = [
        "academic_year",
        "semester",
        "unit",
        "advisor_name",
        "audit_date",
        "total_advisees",
        "audit_sample_count",
        "ojt_advisee_count",
        "probation_advisee_count",
        "mixing_level_advisee_count",
        "meeting_records_status",
        "auditor_comments",
        "auditee_name",
        "auditee_signature",
        "auditee_signature_date",
        "auditor_name",
        "auditor_signature",
        "auditor_signature_date",
        "list_yes",
        "list_no",
        "policy_yes",
        "policy_no",
        "probation_yes",
        "probation_no",
    ]
    for key in header_keys:
        doc.add_paragraph(f"{{{{ {key} }}}}")
    for n in range(1, 7):
        for suffix in (
            "student_id",
            "level",
            "transcript",
            "projection",
            "advised",
            "timetable",
            "return",
            "mapping",
            "withdrawal",
            "remarks",
        ):
            doc.add_paragraph(f"{{{{ s{n}_{suffix} }}}}")
        doc.add_paragraph(f"{{{{ s{n}_no }}}}")
    doc.save(str(path))


class AdvisoryAuditHeaderChecklistTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_AA_HDR", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(
            username="aa_hdr_adv",
            email="aa_hdr_adv@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Header Advisor",
            email=cls.advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        cls.registrar = User.objects.create_user(
            username="aa_hdr_reg",
            email="aa_hdr_reg@example.com",
            password="pass",
        )
        cls.role_registrar, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        StaffProfile.objects.create(
            user=cls.registrar,
            name="Header Registrar",
            email=cls.registrar.email,
            role=cls.role_registrar,
            unit="EECE",
        )

    def _advisor_row(self):
        run = AdvisoryAuditRun.objects.create(
            created_by=self.registrar,
            scope_unit="EECE",
            target_term_label="2026 Spring",
            target_term_code="2026SP",
            scope_json={"label": "EECE"},
            summary_json={},
        )
        return AdvisoryAuditAdvisorRow.objects.create(
            run=run,
            advisor=self.advisor,
            advisee_count=1,
            sample_size=1,
        )

    def test_list_fresh_when_explicit_roster_timestamps(self):
        AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id="12S7001",
            source_freshness_json={"advisee_report_refreshed_at": "2026-01-01T00:00:00+00:00"},
        )
        ctx = build_header_checklist_context(self._advisor_row())
        self.assertEqual(ctx["list_yes"], "✓")
        self.assertEqual(ctx["list_no"], "")

    def test_list_stale_without_explicit_roster_timestamps(self):
        AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id="12S7002",
            utas_email="student@example.com",
            total_advised_current_sem=3,
        )
        self.assertFalse(advisor_has_explicit_my_advisee_roster(self.advisor.pk))
        ctx = build_header_checklist_context(self._advisor_row())
        self.assertEqual(ctx["list_yes"], "")
        self.assertEqual(ctx["list_no"], "X")

    def test_policy_marked_yes_while_resources_available_in_companion(self):
        ctx = build_header_checklist_context(self._advisor_row())
        self.assertEqual(ctx["policy_yes"], "✓")
        self.assertEqual(ctx["policy_no"], "")

    def test_probation_blank_when_no_probation_advisees_in_pool(self):
        AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id="12S7003",
            is_on_probation=False,
        )
        ctx = build_header_checklist_context(self._advisor_row())
        self.assertEqual(ctx["probation_yes"], "")
        self.assertEqual(ctx["probation_no"], "")

    def test_probation_yes_with_legacy_undertaking_evidence(self):
        profile = AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id="12S7004",
            is_on_probation=True,
        )
        AdvisingAction.objects.create(
            student=profile,
            owner=self.advisor,
            created_by=self.advisor,
            action_type=AdvisingAction.TYPE_UNDERTAKING,
            status=AdvisingAction.STATUS_COMPLETED,
            title="Probation undertaking",
        )
        ctx = build_header_checklist_context(self._advisor_row())
        self.assertEqual(ctx["probation_yes"], "✓")
        self.assertEqual(ctx["probation_no"], "")

    def test_probation_yes_with_official_undertaking(self):
        profile = AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id="12S7004B",
            is_on_probation=True,
        )
        AdvisingAction.objects.create(
            student=profile,
            owner=self.advisor,
            created_by=self.advisor,
            action_type=AdvisingAction.TYPE_FORM_PROBATION_UNDERTAKING,
            status=AdvisingAction.STATUS_ADVISOR_SIGNED,
            structured_payload_json={"academic_year": "2026", "semester": "Spring"},
            advisor_signed_at=timezone.now(),
        )
        ctx = build_header_checklist_context(self._advisor_row())
        self.assertEqual(ctx["probation_yes"], "✓")
        self.assertEqual(ctx["probation_no"], "")

    def test_probation_no_when_probation_without_evidence(self):
        AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id="12S7005",
            is_on_probation=True,
            probation_label="On probation",
        )
        ctx = build_header_checklist_context(self._advisor_row())
        self.assertEqual(ctx["probation_yes"], "")
        self.assertEqual(ctx["probation_no"], "X")


def _clean_sample_checks_json():
    return {
        "A": {"value": "OK", "remark": "Transcript on file."},
        "B": {"value": "3", "remark": "Projection on file."},
        "C": {"value": "4", "remark": "My Advisee on file."},
        "D": {"value": "4", "remark": "Timetable on file."},
        "E": {"value": "Yes", "remark": "SPS return supported."},
        "F": {"value": "NA", "remark": "Mapping not required."},
        "G": {"value": "NA", "remark": "No withdrawal signal."},
    }


class AdvisoryAuditCommentsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_registrar, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_AA_CMT", defaults={"name": "Lecturer"})
        cls.registrar = User.objects.create_user(
            username="aa_cmt_reg",
            email="aa_cmt_reg@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.registrar,
            name="Comments Registrar",
            email=cls.registrar.email,
            role=cls.role_registrar,
            unit="EECE",
        )
        cls.advisor = User.objects.create_user(
            username="aa_cmt_adv",
            email="aa_cmt_adv@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Comments Advisor",
            email=cls.advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        gen_profile = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="12S8000",
            status_code="STD",
            source_freshness_json={"advisee_report_refreshed_at": "2026-01-01T00:00:00+00:00"},
        )
        StudentCurrentRegistration.objects.create(profile=gen_profile, course_code="EGCO1100")

    def _advisor_row_with_sample(self, *, checks_json, student_id="12S8001", roster_timestamps=True):
        run = AdvisoryAuditRun.objects.create(
            created_by=self.registrar,
            scope_unit="EECE",
            target_term_label="2026 Spring",
            summary_json={},
        )
        row = AdvisoryAuditAdvisorRow.objects.create(
            run=run,
            advisor=self.advisor,
            advisee_count=1,
            sample_size=1,
        )
        freshness = (
            {"advisee_report_refreshed_at": "2026-01-01T00:00:00+00:00"}
            if roster_timestamps
            else {}
        )
        AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id=student_id,
            source_freshness_json=freshness,
        )
        AdvisoryAuditSampleRow.objects.create(
            advisor_row=row,
            student_id=student_id,
            checks_json=checks_json,
        )
        return row

    def test_system_comments_from_failed_checks(self):
        stale_advisor = User.objects.create_user(
            username="aa_cmt_stale",
            email="aa_cmt_stale@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=stale_advisor,
            name="Stale Advisor",
            email=stale_advisor.email,
            role=self.role_lecturer,
            unit="EECE",
        )
        run = AdvisoryAuditRun.objects.create(
            created_by=self.registrar,
            scope_unit="EECE",
            target_term_label="2026 Spring",
            summary_json={},
        )
        row = AdvisoryAuditAdvisorRow.objects.create(
            run=run,
            advisor=stale_advisor,
            advisee_count=1,
            sample_size=1,
        )
        AdvisingStudentProfile.objects.create(
            advisor=stale_advisor,
            student_id="12S8099",
            source_freshness_json={},
        )
        AdvisoryAuditSampleRow.objects.create(
            advisor_row=row,
            student_id="12S8099",
            checks_json={
                "A": {"value": "OK", "remark": ""},
                "B": {"value": "3", "remark": ""},
                "C": {"value": "Missing", "remark": "My Advisee report freshness missing."},
                "D": {"value": "Missing", "remark": "Timetable import missing."},
                "E": {"value": "No", "remark": "SPS return not fully supported."},
                "F": {"value": "NA", "remark": ""},
                "G": {"value": "NA", "remark": ""},
            },
        )
        text = build_system_auditor_comments_for_advisor_row(row)
        self.assertIn("MyAdvisee list is missing or stale", text)
        self.assertIn("timetable evidence is incomplete", text)

    def test_clean_audit_system_comment(self):
        row = self._advisor_row_with_sample(checks_json=_clean_sample_checks_json())
        profile = AdvisingStudentProfile.objects.get(advisor=self.advisor, student_id="12S8001")
        AdvisingAction.objects.create(
            student=profile,
            owner=self.advisor,
            created_by=self.advisor,
            action_type=AdvisingAction.TYPE_FORM_ADVISING_SESSION,
            status=AdvisingAction.STATUS_ADVISOR_SIGNED,
            structured_payload_json={"academic_year": "2026", "semester": "Spring"},
            advisor_signed_at=timezone.now(),
        )
        text = build_system_auditor_comments_for_advisor_row(row)
        self.assertEqual(text, "No major issues detected in the generated sample.")

    def test_registrar_comments_override_final(self):
        row = self._advisor_row_with_sample(checks_json=_clean_sample_checks_json())
        row.system_auditor_comments = "System line."
        row.registrar_auditor_comments = ""
        row.final_auditor_comments = resolve_final_auditor_comments(
            system_text=row.system_auditor_comments,
            registrar_text="",
        )
        row.save()
        update_registrar_auditor_comments(
            advisor_row=row,
            actor=self.registrar,
            registrar_text="Registrar edited summary.",
        )
        row.refresh_from_db()
        self.assertEqual(row.registrar_auditor_comments, "Registrar edited summary.")
        self.assertEqual(row.final_auditor_comments, "Registrar edited summary.")

    def test_docx_uses_final_auditor_comments(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        update_registrar_auditor_comments(
            advisor_row=row,
            actor=self.registrar,
            registrar_text="Ready for advisor sign-off.",
        )
        row.refresh_from_db()
        ctx = build_advisory_audit_docx_context(row, auditor_user=self.registrar)
        self.assertEqual(ctx["auditor_comments"], "Ready for advisor sign-off.")

    def test_save_comments_does_not_regenerate_samples(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        sample = row.sample_rows.get()
        before_checks = dict(sample.checks_json or {})
        before_count = row.sample_rows.count()

        self.client.force_login(self.registrar)
        url = reverse(
            "advising_advisory_audit_save_comments",
            kwargs={"run_id": run.pk, "advisor_row_id": row.pk},
        )
        response = self.client.post(url, {"registrar_auditor_comments": "Saved without resample."})
        self.assertEqual(response.status_code, 302)

        sample.refresh_from_db()
        row.refresh_from_db()
        self.assertEqual(row.sample_rows.count(), before_count)
        self.assertEqual(sample.checks_json, before_checks)

    def test_unauthorized_user_cannot_save_comments(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        self.client.force_login(self.advisor)
        url = reverse(
            "advising_advisory_audit_save_comments",
            kwargs={"run_id": run.pk, "advisor_row_id": row.pk},
        )
        response = self.client.post(url, {"registrar_auditor_comments": "Should not save."})
        self.assertEqual(response.status_code, 403)

    def test_comments_update_creates_central_audit_log(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        before = AuditLog.objects.filter(action="ADVISORY_AUDIT_COMMENTS_UPDATED").count()
        update_registrar_auditor_comments(
            advisor_row=row,
            actor=self.registrar,
            registrar_text="Logged edit.",
        )
        after = AuditLog.objects.filter(action="ADVISORY_AUDIT_COMMENTS_UPDATED").count()
        self.assertEqual(after, before + 1)
        log = AuditLog.objects.filter(
            action="ADVISORY_AUDIT_COMMENTS_UPDATED",
            entity_id=str(run.pk),
            after__advisor_row_id=row.pk,
        ).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.after.get("registrar_auditor_comments"), "Logged edit.")


class AdvisoryAuditSignoffTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_registrar, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_AA_SND", defaults={"name": "Lecturer"})
        cls.registrar = User.objects.create_user(
            username="aa_snd_reg",
            email="aa_snd_reg@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.registrar,
            name="Send Registrar",
            email=cls.registrar.email,
            role=cls.role_registrar,
            unit="EECE",
        )
        cls.advisor = User.objects.create_user(
            username="aa_snd_adv",
            email="aa_snd_adv@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Send Advisor",
            email=cls.advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        cls.other_advisor = User.objects.create_user(
            username="aa_snd_other",
            email="aa_snd_other@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.other_advisor,
            name="Other Advisor",
            email=cls.other_advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        profile = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="12S9001",
            status_code="STD",
            source_freshness_json={"advisee_report_refreshed_at": "2026-01-01T00:00:00+00:00"},
        )
        StudentCurrentRegistration.objects.create(profile=profile, course_code="EGCO1100")

    def _generated_row(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        return run, row

    def test_bulk_send_creates_workflow_task_and_status(self):
        run, row = self._generated_row()
        self.assertIsNone(run.workflow_id)
        self.assertEqual(row.status, AdvisoryAuditAdvisorRow.STATUS_REVIEW_READY)

        result = bulk_send_advisor_rows_to_advisors(
            run=run,
            actor=self.registrar,
            advisor_row_ids=[row.pk],
        )
        self.assertEqual(result.sent_row_ids, [row.pk])

        run.refresh_from_db()
        row.refresh_from_db()
        self.assertIsNotNone(run.workflow_id)
        self.assertEqual(run.workflow.workflow_type, "ADVISORY_AUDIT")
        self.assertEqual(row.status, AdvisoryAuditAdvisorRow.STATUS_SENT_TO_ADVISOR)
        self.assertIsNotNone(row.related_task_id)
        self.assertEqual(row.related_task.assigned_to_id, self.advisor.pk)
        self.assertEqual(row.related_task.task_type, TASK_TYPE_ADVISORY_AUDIT_ADVISOR_SIGN)
        self.assertEqual(row.related_task.status, "TODO")
        self.assertEqual(row.sent_by_id, self.registrar.pk)
        self.assertIsNotNone(row.sent_to_advisor_at)

    def test_bulk_send_idempotent(self):
        run, row = self._generated_row()
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        result = bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        self.assertEqual(result.already_sent_row_ids, [row.pk])
        self.assertEqual(Task.objects.filter(task_type=TASK_TYPE_ADVISORY_AUDIT_ADVISOR_SIGN, assigned_to=self.advisor).count(), 1)

    def test_registrar_bulk_send_via_post(self):
        run, row = self._generated_row()
        self.client.force_login(self.registrar)
        url = reverse("advising_advisory_audit_run", kwargs={"run_id": run.pk})
        response = self.client.post(url, {"action": "send_to_advisors", "advisor_row_ids": [row.pk]})
        self.assertEqual(response.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.status, AdvisoryAuditAdvisorRow.STATUS_SENT_TO_ADVISOR)

    def test_advisor_from_task_and_review_allowed(self):
        run, row = self._generated_row()
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        row.refresh_from_db()
        task = row.related_task
        self.client.force_login(self.advisor)
        from_task = reverse("advising_advisory_audit_from_task", kwargs={"task_id": task.pk})
        response = self.client.get(from_task)
        self.assertEqual(response.status_code, 302)
        review = reverse("advising_advisory_audit_advisor_review", kwargs={"advisor_row_id": row.pk})
        self.assertEqual(response.url, review)
        response = self.client.get(review)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, row.final_auditor_comments)

    def test_wrong_advisor_denied(self):
        run, row = self._generated_row()
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        row.refresh_from_db()
        task = row.related_task
        self.client.force_login(self.other_advisor)
        self.assertEqual(
            self.client.get(reverse("advising_advisory_audit_from_task", kwargs={"task_id": task.pk})).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse("advising_advisory_audit_advisor_review", kwargs={"advisor_row_id": row.pk})
            ).status_code,
            403,
        )

    def test_advisor_cannot_access_registrar_run_page(self):
        run, _row = self._generated_row()
        self.client.force_login(self.advisor)
        response = self.client.get(reverse("advising_advisory_audit_run", kwargs={"run_id": run.pk}))
        self.assertEqual(response.status_code, 403)

    def test_comments_blocked_after_send(self):
        run, row = self._generated_row()
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        row.refresh_from_db()
        with self.assertRaises(ValueError):
            update_registrar_auditor_comments(
                advisor_row=row,
                actor=self.registrar,
                registrar_text="Too late",
            )
        self.client.force_login(self.registrar)
        url = reverse(
            "advising_advisory_audit_save_comments",
            kwargs={"run_id": run.pk, "advisor_row_id": row.pk},
        )
        response = self.client.post(url, {"registrar_auditor_comments": "Too late"})
        self.assertEqual(response.status_code, 302)
        row.refresh_from_db()
        self.assertNotEqual(row.registrar_auditor_comments, "Too late")

    def test_sent_to_advisor_audit_log_once(self):
        run, row = self._generated_row()
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        count = AuditLog.objects.filter(
            action="ADVISORY_AUDIT_SENT_TO_ADVISOR",
            entity_id=str(run.pk),
            after__advisor_row_id=row.pk,
        ).count()
        self.assertEqual(count, 1)

    def test_dashboard_links_advisory_audit_task(self):
        run, row = self._generated_row()
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        row.refresh_from_db()
        self.client.force_login(self.advisor)
        response = self.client.get(reverse("dashboard_home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            reverse("advising_advisory_audit_from_task", kwargs={"task_id": row.related_task_id}),
        )


class AdvisoryAuditDocxTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_registrar, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_AA5", defaults={"name": "Lecturer"})
        cls.registrar = User.objects.create_user(
            username="aa_docx_reg",
            email="aa_docx_reg@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.registrar,
            name="Docx Registrar",
            email=cls.registrar.email,
            role=cls.role_registrar,
            unit="EECE",
        )
        cls.advisor = User.objects.create_user(
            username="aa_docx_adv",
            email="aa_docx_adv@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Docx Advisor",
            email=cls.advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        docx_profile = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="12S6001",
            student_name="Docx Sample",
            status_code="STD",
            source_freshness_json={
                "advisee_report_refreshed_at": "2026-01-01T00:00:00+00:00",
                "timetable_imported_at": "2026-01-02T00:00:00+00:00",
            },
        )
        StudentCurrentRegistration.objects.create(profile=docx_profile, course_code="EGCO1100")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.template_path = Path(self._tmp.name) / "advisory_file_audit_form.docx"
        _write_minimal_advisory_audit_template(self.template_path)
        self._settings = override_settings(ADVISORY_AUDIT_DOCX_TEMPLATE_PATH=str(self.template_path))
        self._settings.enable()

    def tearDown(self):
        self._settings.disable()
        self._tmp.cleanup()

    def test_docx_context_builds_six_rows_with_blanks(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        ctx = build_advisory_audit_docx_context(row, auditor_user=self.registrar)
        self.assertTrue(ctx.get("unit"))
        self.assertTrue(ctx["s1_student_id"])
        self.assertEqual(ctx["s3_student_id"], "")
        self.assertEqual(ctx["s6_transcript"], "")
        self.assertIn("advisor_name", ctx)
        for key in (
            "list_yes",
            "list_no",
            "policy_yes",
            "policy_no",
            "probation_yes",
            "probation_no",
        ):
            self.assertIn(key, ctx)
        self.assertEqual(ctx["list_yes"], "✓")
        self.assertEqual(ctx["list_no"], "")
        self.assertEqual(ctx["policy_yes"], "✓")
        self.assertEqual(ctx["policy_no"], "")
        self.assertEqual(ctx["probation_yes"], "")
        self.assertEqual(ctx["probation_no"], "")
        self.assertTrue(row.final_auditor_comments)
        self.assertEqual(ctx["auditor_comments"], row.final_auditor_comments)

    def test_docx_export_leaves_no_unresolved_placeholders(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        content = build_advisory_audit_docx_bytes(row, auditor_user=self.registrar)
        from docx import Document
        from io import BytesIO

        doc = Document(BytesIO(content))
        text = "\n".join(p.text for p in doc.paragraphs)
        self.assertNotIn("{{", text)

    def test_missing_template_raises_gracefully(self):
        with override_settings(ADVISORY_AUDIT_DOCX_TEMPLATE_PATH=str(self.template_path) + ".missing"):
            with self.assertRaises(AdvisoryAuditTemplateError) as cm:
                ensure_advisory_audit_template_ready()
            self.assertIn("not available", cm.exception.user_message.lower())

    def test_export_denied_for_normal_advisor(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        self.client.force_login(self.advisor)
        url = reverse(
            "advising_advisory_audit_export_docx",
            kwargs={"run_id": run.pk, "advisor_row_id": row.pk},
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 403)

    def test_export_succeeds_for_registrar(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        self.client.force_login(self.registrar)
        url = reverse(
            "advising_advisory_audit_export_docx",
            kwargs={"run_id": run.pk, "advisor_row_id": row.pk},
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            response["Content-Type"],
        )
        self.assertTrue(len(response.content) > 1000)

    def test_export_missing_template_redirects_with_message(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        missing = str(Path(self._tmp.name) / "missing.docx")
        with override_settings(ADVISORY_AUDIT_DOCX_TEMPLATE_PATH=missing):
            self.client.force_login(self.registrar)
            url = reverse(
                "advising_advisory_audit_export_docx",
                kwargs={"run_id": run.pk, "advisor_row_id": row.pk},
            )
            response = self.client.get(url)
        self.assertEqual(response.status_code, 302)

    def test_preview_export_does_not_log_exported(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        before = AuditLog.objects.filter(action="ADVISORY_AUDIT_EXPORTED").count()
        build_advisory_audit_docx_bytes(row, auditor_user=self.registrar, signed=False)
        self.assertFalse(
            log_advisory_audit_exported_if_first(run=run, advisor_row=row, actor=self.registrar, signed=False)
        )
        self.client.force_login(self.registrar)
        url = reverse(
            "advising_advisory_audit_export_docx",
            kwargs={"run_id": run.pk, "advisor_row_id": row.pk},
        )
        self.client.get(url)
        self.assertEqual(AuditLog.objects.filter(action="ADVISORY_AUDIT_EXPORTED").count(), before)

    def test_signed_export_logged_once(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        self.assertFalse(
            log_advisory_audit_exported_if_first(run=run, advisor_row=row, actor=self.registrar, signed=False)
        )
        self.assertTrue(
            log_advisory_audit_exported_if_first(run=run, advisor_row=row, actor=self.registrar, signed=True)
        )
        self.assertFalse(
            log_advisory_audit_exported_if_first(run=run, advisor_row=row, actor=self.registrar, signed=True)
        )
        count = AuditLog.objects.filter(
            action="ADVISORY_AUDIT_EXPORTED",
            entity_type="AdvisoryAuditRun",
            entity_id=str(run.pk),
            after__advisor_row_id=row.pk,
            after__signed=True,
        ).count()
        self.assertEqual(count, 1)


class AdvisoryAuditAdvisorSignatureTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_registrar, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_AA_SIG", defaults={"name": "Lecturer"})
        cls.registrar = User.objects.create_user(
            username="aa_sig_reg",
            email="aa_sig_reg@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.registrar,
            name="Sig Registrar",
            email=cls.registrar.email,
            role=cls.role_registrar,
            unit="EECE",
        )
        cls.advisor = User.objects.create_user(
            username="aa_sig_adv",
            email="aa_sig_adv@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Sig Advisor",
            email=cls.advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        cls.other_advisor = User.objects.create_user(
            username="aa_sig_other",
            email="aa_sig_other@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.other_advisor,
            name="Other Sig Advisor",
            email=cls.other_advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        cls.stranger = User.objects.create_user(
            username="aa_sig_stranger",
            email="aa_sig_stranger@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.stranger,
            name="Stranger",
            email=cls.stranger.email,
            role=cls.role_lecturer,
            unit="OTHER",
        )
        profile = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="12S9101",
            status_code="STD",
            source_freshness_json={"advisee_report_refreshed_at": "2026-01-01T00:00:00+00:00"},
        )
        StudentCurrentRegistration.objects.create(profile=profile, course_code="EGCO1100")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.template_path = Path(self._tmp.name) / "advisory_file_audit_form.docx"
        _write_minimal_advisory_audit_template(self.template_path)
        self._settings = override_settings(ADVISORY_AUDIT_DOCX_TEMPLATE_PATH=str(self.template_path))
        self._settings.enable()

    def tearDown(self):
        self._settings.disable()
        self._tmp.cleanup()

    def _sent_row(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        row.refresh_from_db()
        return run, row

    def _sign_via_client(self, row):
        self.client.force_login(self.advisor)
        url = reverse("advising_advisory_audit_advisor_review", kwargs={"advisor_row_id": row.pk})
        return self.client.post(url, SIGNATURE_POST)

    def test_advisor_can_submit_signature_for_own_task(self):
        run, row = self._sent_row()
        response = self._sign_via_client(row)
        self.assertEqual(response.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.status, AdvisoryAuditAdvisorRow.STATUS_COMPLETED)
        self.assertIsNotNone(row.advisor_signature_artifact_id)
        self.assertEqual(row.advisor_signed_by_id, self.advisor.pk)

    def test_wrong_advisor_cannot_sign(self):
        run, row = self._sent_row()
        self.client.force_login(self.other_advisor)
        url = reverse("advising_advisory_audit_advisor_review", kwargs={"advisor_row_id": row.pk})
        response = self.client.post(url, SIGNATURE_POST)
        self.assertEqual(response.status_code, 403)
        row.refresh_from_db()
        self.assertEqual(row.status, AdvisoryAuditAdvisorRow.STATUS_SENT_TO_ADVISOR)

    def test_registrar_cannot_sign_for_advisor(self):
        run, row = self._sent_row()
        self.client.force_login(self.registrar)
        url = reverse("advising_advisory_audit_advisor_review", kwargs={"advisor_row_id": row.pk})
        response = self.client.post(url, SIGNATURE_POST)
        self.assertEqual(response.status_code, 403)

    def test_signature_and_signed_docx_artifacts_created(self):
        run, row = self._sent_row()
        self._sign_via_client(row)
        row.refresh_from_db()
        sig = Artifact.objects.filter(artifact_type=ARTIFACT_TYPE_ADVISOR_SIGNATURE).count()
        docx = Artifact.objects.filter(artifact_type=ARTIFACT_TYPE_SIGNED_DOCX).count()
        self.assertEqual(sig, 1)
        self.assertEqual(docx, 1)
        self.assertEqual(row.advisor_signature_artifact.artifact_type, ARTIFACT_TYPE_ADVISOR_SIGNATURE)
        self.assertEqual(row.signed_docx_artifact.artifact_type, ARTIFACT_TYPE_SIGNED_DOCX)

    def test_task_becomes_done_and_row_completed(self):
        run, row = self._sent_row()
        task_id = row.related_task_id
        self._sign_via_client(row)
        row.refresh_from_db()
        task = Task.objects.get(pk=task_id)
        self.assertEqual(task.status, "DONE")
        self.assertIsNotNone(task.completed_at)
        self.assertEqual(row.status, AdvisoryAuditAdvisorRow.STATUS_COMPLETED)

    def test_advisor_and_registrar_can_download_signed_form(self):
        run, row = self._sent_row()
        self._sign_via_client(row)
        row.refresh_from_db()
        dl = reverse(
            "advising_advisory_audit_download_signed_docx",
            kwargs={"run_id": run.pk, "advisor_row_id": row.pk},
        )
        self.client.force_login(self.advisor)
        r1 = self.client.get(dl)
        self.assertEqual(r1.status_code, 200)
        self.assertTrue(len(r1.content) > 100)
        self.client.force_login(self.registrar)
        r2 = self.client.get(dl)
        self.assertEqual(r2.status_code, 200)

    def test_unrelated_user_cannot_download_signed_form(self):
        run, row = self._sent_row()
        self._sign_via_client(row)
        dl = reverse(
            "advising_advisory_audit_download_signed_docx",
            kwargs={"run_id": run.pk, "advisor_row_id": row.pk},
        )
        self.client.force_login(self.stranger)
        self.assertEqual(self.client.get(dl).status_code, 403)

    def test_signing_twice_does_not_duplicate_artifacts(self):
        run, row = self._sent_row()
        self._sign_via_client(row)
        row.refresh_from_db()
        sig_id = row.advisor_signature_artifact_id
        docx_id = row.signed_docx_artifact_id
        self._sign_via_client(row)
        row.refresh_from_db()
        self.assertEqual(row.advisor_signature_artifact_id, sig_id)
        self.assertEqual(row.signed_docx_artifact_id, docx_id)
        self.assertEqual(Artifact.objects.filter(artifact_type=ARTIFACT_TYPE_ADVISOR_SIGNATURE).count(), 1)
        self.assertEqual(Artifact.objects.filter(artifact_type=ARTIFACT_TYPE_SIGNED_DOCX).count(), 1)

    def test_repeated_download_does_not_add_export_log(self):
        run, row = self._sent_row()
        self._sign_via_client(row)
        count = AuditLog.objects.filter(
            action="ADVISORY_AUDIT_EXPORTED",
            entity_id=str(run.pk),
            after__advisor_row_id=row.pk,
        ).count()
        self.assertEqual(count, 1)
        dl = reverse(
            "advising_advisory_audit_download_signed_docx",
            kwargs={"run_id": run.pk, "advisor_row_id": row.pk},
        )
        self.client.force_login(self.advisor)
        self.client.get(dl)
        self.client.get(dl)
        self.assertEqual(
            AuditLog.objects.filter(
                action="ADVISORY_AUDIT_EXPORTED",
                entity_id=str(run.pk),
                after__advisor_row_id=row.pk,
            ).count(),
            1,
        )

    def test_signed_docx_context_includes_auditee_fields(self):
        run, row = self._sent_row()
        sig_file = ContentFile(base64.b64decode(MIN_PNG_B64), name="signature.png")
        record_advisor_signature_and_complete(advisor_row=row, actor=self.advisor, signature_file=sig_file)
        row.refresh_from_db()
        ctx = build_advisory_audit_docx_context(row, auditor_user=self.registrar, signed=True)
        self.assertEqual(ctx["auditee_name"], "Sig Advisor")
        self.assertTrue(ctx["auditee_signature_date"])
        images = build_advisory_audit_docx_images(row, signed=True)
        self.assertIn("auditee_signature", images)
        self.assertTrue(len(images["auditee_signature"]) >= 32)

    @patch("apps.advising.advisory_audit_docx.fill_docx_template", return_value=b"signed-docx")
    def test_fill_docx_template_receives_auditee_signature_image(self, mock_fill):
        run, row = self._sent_row()
        sig_file = ContentFile(base64.b64decode(MIN_PNG_B64), name="signature.png")
        record_advisor_signature_and_complete(advisor_row=row, actor=self.advisor, signature_file=sig_file)
        mock_fill.assert_called()
        images = mock_fill.call_args.kwargs.get("images") or mock_fill.call_args[0][2]
        self.assertIn("auditee_signature", images)
        self.assertGreaterEqual(len(images["auditee_signature"]), 32)

    def test_signature_audit_logs_on_completion(self):
        run, row = self._sent_row()
        self._sign_via_client(row)
        self.assertTrue(
            AuditLog.objects.filter(
                action="ADVISORY_AUDIT_ADVISOR_SIGNED",
                entity_id=str(run.pk),
                after__advisor_row_id=row.pk,
            ).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="ADVISORY_AUDIT_COMPLETED",
                entity_id=str(run.pk),
                after__advisor_row_id=row.pk,
            ).exists()
        )
        exported = AuditLog.objects.filter(
            action="ADVISORY_AUDIT_EXPORTED",
            entity_id=str(run.pk),
            after__advisor_row_id=row.pk,
            after__signed=True,
        )
        self.assertEqual(exported.count(), 1)

    def test_advisor_review_shows_download_after_sign(self):
        run, row = self._sent_row()
        self._sign_via_client(row)
        self.client.force_login(self.advisor)
        response = self.client.get(
            reverse("advising_advisory_audit_advisor_review", kwargs={"advisor_row_id": row.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Download signed form")
        self.assertNotContains(response, "Sign and complete")

    def test_signature_file_from_request_decodes_base64(self):
        class Req:
            FILES = {}
            POST = {"signature_data": f"data:image/png;base64,{MIN_PNG_B64}"}

        f = signature_file_from_request(Req())
        self.assertIsNotNone(f)
        self.assertGreaterEqual(len(f.read()), 32)


class AdvisoryAuditBulkZipTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_registrar, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_AA_ZIP", defaults={"name": "Lecturer"})
        cls.registrar = User.objects.create_user(
            username="aa_zip_reg",
            email="aa_zip_reg@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.registrar,
            name="Zip Registrar",
            email=cls.registrar.email,
            role=cls.role_registrar,
            unit="EECE",
        )
        cls.other_registrar = User.objects.create_user(
            username="aa_zip_reg2",
            email="aa_zip_reg2@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.other_registrar,
            name="Other Zip Registrar",
            email=cls.other_registrar.email,
            role=cls.role_registrar,
            unit="EECE",
        )
        cls.advisor = User.objects.create_user(
            username="aa_zip_adv",
            email="aa_zip_adv@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Zip Advisor",
            email=cls.advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        cls.advisor_two = User.objects.create_user(
            username="aa_zip_adv2",
            email="aa_zip_adv2@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor_two,
            name="Zip Advisor Two",
            email=cls.advisor_two.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        for advisor, sid in ((cls.advisor, "12S9201"), (cls.advisor_two, "12S9202")):
            profile = AdvisingStudentProfile.objects.create(
                advisor=advisor,
                student_id=sid,
                status_code="STD",
                source_freshness_json={"advisee_report_refreshed_at": "2026-01-01T00:00:00+00:00"},
            )
            StudentCurrentRegistration.objects.create(profile=profile, course_code="EGCO1100")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.template_path = Path(self._tmp.name) / "advisory_file_audit_form.docx"
        _write_minimal_advisory_audit_template(self.template_path)
        self._settings = override_settings(ADVISORY_AUDIT_DOCX_TEMPLATE_PATH=str(self.template_path))
        self._settings.enable()

    def tearDown(self):
        self._settings.disable()
        self._tmp.cleanup()

    def _zip_url(self, run_id):
        return reverse("advising_advisory_audit_download_completed_zip", kwargs={"run_id": run_id})

    def _sign_row(self, run, row):
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        row.refresh_from_db()
        sig_file = ContentFile(base64.b64decode(MIN_PNG_B64), name="signature.png")
        record_advisor_signature_and_complete(advisor_row=row, actor=row.advisor, signature_file=sig_file)
        row.refresh_from_db()

    def test_registrar_can_bulk_export_completed_signed_forms(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk, self.advisor_two.pk],
        )
        row1 = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        self._sign_row(run, row1)
        self.client.force_login(self.registrar)
        response = self.client.get(self._zip_url(run.pk))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/zip")
        self.assertTrue(len(response.content) > 100)

    def test_zip_contains_only_completed_rows(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk, self.advisor_two.pk],
        )
        row1 = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        row2 = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor_two)
        self._sign_row(run, row1)
        self.client.force_login(self.registrar)
        response = self.client.get(self._zip_url(run.pk))
        zf = zipfile.ZipFile(io.BytesIO(response.content))
        names = zf.namelist()
        self.assertEqual(len(names), 1)
        self.assertTrue(names[0].endswith(".docx"))
        self.assertIn("Zip_Advisor", names[0])
        self.assertNotEqual(row2.status, AdvisoryAuditAdvisorRow.STATUS_COMPLETED)

    def test_incomplete_rows_skipped_in_audit_payload(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk, self.advisor_two.pk],
        )
        row1 = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        self._sign_row(run, row1)
        before = AuditLog.objects.filter(action="ADVISORY_AUDIT_BULK_EXPORTED").count()
        self.client.force_login(self.registrar)
        self.client.get(self._zip_url(run.pk))
        log = AuditLog.objects.filter(action="ADVISORY_AUDIT_BULK_EXPORTED", entity_id=str(run.pk)).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.after.get("completed_count"), 1)
        self.assertEqual(log.after.get("skipped_count"), 1)
        self.assertEqual(log.after.get("exported_advisor_row_ids"), [row1.pk])
        self.assertEqual(AuditLog.objects.filter(action="ADVISORY_AUDIT_BULK_EXPORTED").count(), before + 1)

    def test_empty_completed_set_returns_safe_response(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        self.client.force_login(self.registrar)
        response = self.client.get(self._zip_url(run.pk))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(AuditLog.objects.filter(action="ADVISORY_AUDIT_BULK_EXPORTED", entity_id=str(run.pk)).exists())

    def test_advisor_cannot_bulk_export(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        self._sign_row(run, row)
        self.client.force_login(self.advisor)
        self.assertEqual(self.client.get(self._zip_url(run.pk)).status_code, 403)

    def test_unrelated_registrar_cannot_bulk_export(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        self._sign_row(run, row)
        self.client.force_login(self.other_registrar)
        self.assertEqual(self.client.get(self._zip_url(run.pk)).status_code, 403)

    def test_bulk_export_audit_log_once_per_zip(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        self._sign_row(run, row)
        self.client.force_login(self.registrar)
        self.client.get(self._zip_url(run.pk))
        self.client.get(self._zip_url(run.pk))
        self.assertEqual(
            AuditLog.objects.filter(action="ADVISORY_AUDIT_BULK_EXPORTED", entity_id=str(run.pk)).count(),
            2,
        )

    def test_run_page_shows_completed_pending_total(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk, self.advisor_two.pk],
        )
        row1 = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        self._sign_row(run, row1)
        self.client.force_login(self.registrar)
        response = self.client.get(reverse("advising_advisory_audit_run", kwargs={"run_id": run.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Advisor form status")
        self.assertContains(response, "Download completed forms ZIP")

    def test_existing_signed_download_still_works(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        self._sign_row(run, row)
        self.client.force_login(self.advisor)
        url = reverse(
            "advising_advisory_audit_download_signed_docx",
            kwargs={"run_id": run.pk, "advisor_row_id": row.pk},
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("wordprocessingml", response["Content-Type"])

    def test_existing_preview_export_still_works(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        self.client.force_login(self.registrar)
        url = reverse(
            "advising_advisory_audit_export_docx",
            kwargs={"run_id": run.pk, "advisor_row_id": row.pk},
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("wordprocessingml", response["Content-Type"])


class AdvisoryAuditAdvisorReturnResendTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_registrar, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_AA_RET", defaults={"name": "Lecturer"})
        cls.registrar = User.objects.create_user(
            username="aa_ret_reg",
            email="aa_ret_reg@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.registrar,
            name="Return Registrar",
            email=cls.registrar.email,
            role=cls.role_registrar,
            unit="EECE",
        )
        cls.other_registrar = User.objects.create_user(
            username="aa_ret_reg2",
            email="aa_ret_reg2@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.other_registrar,
            name="Other Return Registrar",
            email=cls.other_registrar.email,
            role=cls.role_registrar,
            unit="EECE",
        )
        cls.advisor = User.objects.create_user(
            username="aa_ret_adv",
            email="aa_ret_adv@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Return Advisor",
            email=cls.advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        cls.other_advisor = User.objects.create_user(
            username="aa_ret_other",
            email="aa_ret_other@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.other_advisor,
            name="Other Advisor",
            email=cls.other_advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        profile = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="12S9301",
            status_code="STD",
            source_freshness_json={"advisee_report_refreshed_at": "2026-01-01T00:00:00+00:00"},
        )
        StudentCurrentRegistration.objects.create(profile=profile, course_code="EGCO1100")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.template_path = Path(self._tmp.name) / "advisory_file_audit_form.docx"
        _write_minimal_advisory_audit_template(self.template_path)
        self._settings = override_settings(ADVISORY_AUDIT_DOCX_TEMPLATE_PATH=str(self.template_path))
        self._settings.enable()

    def tearDown(self):
        self._settings.disable()
        self._tmp.cleanup()

    def _sent_row(self):
        run = generate_advisory_audit_run(actor=self.registrar, selected_advisor_ids=[self.advisor.pk])
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        row.refresh_from_db()
        return run, row

    def _review_url(self, row):
        return reverse("advising_advisory_audit_advisor_review", kwargs={"advisor_row_id": row.pk})

    RETURN_POST = {"action": "advisor_return", "return_remarks": "Missing mapping form for advisee 12S9301."}

    def test_advisor_can_return_with_mandatory_remarks(self):
        run, row = self._sent_row()
        self.client.force_login(self.advisor)
        response = self.client.post(self._review_url(row), self.RETURN_POST)
        self.assertEqual(response.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.status, AdvisoryAuditAdvisorRow.STATUS_RETURNED_BY_ADVISOR)
        self.assertEqual(AdvisoryAuditAdvisorReturn.objects.filter(advisor_row=row).count(), 1)

    def test_return_without_remarks_fails(self):
        run, row = self._sent_row()
        self.client.force_login(self.advisor)
        response = self.client.post(
            self._review_url(row),
            {"action": "advisor_return", "return_remarks": "   "},
        )
        self.assertEqual(response.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.status, AdvisoryAuditAdvisorRow.STATUS_SENT_TO_ADVISOR)

    def test_return_with_multiple_uploads_creates_artifacts(self):
        run, row = self._sent_row()
        f1 = SimpleUploadedFile("evidence1.pdf", b"%PDF-1.4 minimal", content_type="application/pdf")
        f2 = SimpleUploadedFile("evidence2.png", base64.b64decode(MIN_PNG_B64), content_type="image/png")
        self.client.force_login(self.advisor)
        self.client.post(
            self._review_url(row),
            {**self.RETURN_POST, "return_files": [f1, f2]},
        )
        row.refresh_from_db()
        return_event = AdvisoryAuditAdvisorReturn.objects.get(advisor_row=row)
        self.assertEqual(return_event.uploads.count(), 2)
        types = set(return_event.uploads.values_list("artifact__artifact_type", flat=True))
        self.assertEqual(types, {ARTIFACT_TYPE_ADVISOR_RETURN_EVIDENCE})

    def test_returned_task_becomes_rejected_and_not_in_my_tasks(self):
        run, row = self._sent_row()
        task_id = row.related_task_id
        self.client.force_login(self.advisor)
        self.client.post(self._review_url(row), self.RETURN_POST)
        task = Task.objects.get(pk=task_id)
        self.assertEqual(task.status, "REJECTED")
        self.assertIsNotNone(task.completed_at)
        self.client.force_login(self.advisor)
        response = self.client.get(reverse("dashboard_home"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, reverse("advising_advisory_audit_from_task", kwargs={"task_id": task_id}))

    def test_returned_row_comments_editable_by_registrar(self):
        run, row = self._sent_row()
        self.client.force_login(self.advisor)
        self.client.post(self._review_url(row), self.RETURN_POST)
        row.refresh_from_db()
        update_registrar_auditor_comments(
            advisor_row=row,
            actor=self.registrar,
            registrar_text="Corrected after advisor return.",
        )
        row.refresh_from_db()
        self.assertEqual(row.registrar_auditor_comments, "Corrected after advisor return.")

    def test_registrar_sees_return_remarks_and_download(self):
        run, row = self._sent_row()
        f1 = SimpleUploadedFile("proof.pdf", b"%PDF-1.4", content_type="application/pdf")
        self.client.force_login(self.advisor)
        self.client.post(self._review_url(row), {**self.RETURN_POST, "return_files": [f1]})
        row.refresh_from_db()
        upload = AdvisoryAuditAdvisorReturnUpload.objects.filter(
            return_event__advisor_row=row
        ).first()
        self.client.force_login(self.registrar)
        run_page = self.client.get(reverse("advising_advisory_audit_run", kwargs={"run_id": run.pk}))
        self.assertEqual(run_page.status_code, 200)
        self.assertContains(run_page, "Missing mapping form")
        self.assertContains(run_page, "Resend to advisor")
        dl = reverse(
            "advising_advisory_audit_download_return_upload",
            kwargs={"run_id": run.pk, "upload_id": upload.pk},
        )
        self.assertEqual(self.client.get(dl).status_code, 200)

    def test_registrar_can_resend_and_creates_new_task(self):
        run, row = self._sent_row()
        old_task_id = row.related_task_id
        self.client.force_login(self.advisor)
        self.client.post(self._review_url(row), self.RETURN_POST)
        row.refresh_from_db()
        self.client.force_login(self.registrar)
        response = self.client.post(
            reverse("advising_advisory_audit_run", kwargs={"run_id": run.pk}),
            {"action": "resend_to_advisor", "advisor_row_id": row.pk},
        )
        self.assertEqual(response.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.status, AdvisoryAuditAdvisorRow.STATUS_SENT_TO_ADVISOR)
        self.assertNotEqual(row.related_task_id, old_task_id)
        self.assertEqual(row.related_task.status, "TODO")
        self.assertEqual(Task.objects.filter(pk=old_task_id).first().status, "REJECTED")

    def test_old_task_cannot_sign_after_return(self):
        run, row = self._sent_row()
        old_task_id = row.related_task_id
        self.client.force_login(self.advisor)
        self.client.post(self._review_url(row), self.RETURN_POST)
        row.refresh_from_db()
        old_task = Task.objects.get(pk=old_task_id)
        self.assertFalse(advisor_may_sign_row(self.advisor, row))
        self.assertFalse(task_is_active_for_advisor_row(old_task, row))

    def test_advisor_can_sign_after_resend(self):
        run, row = self._sent_row()
        self.client.force_login(self.advisor)
        self.client.post(self._review_url(row), self.RETURN_POST)
        row.refresh_from_db()
        resend_advisor_row_to_advisor(run=run, row=row, actor=self.registrar)
        row.refresh_from_db()
        self.assertTrue(advisor_may_sign_row(self.advisor, row))
        sig_file = ContentFile(base64.b64decode(MIN_PNG_B64), name="signature.png")
        record_advisor_signature_and_complete(advisor_row=row, actor=self.advisor, signature_file=sig_file)
        row.refresh_from_db()
        self.assertEqual(row.status, AdvisoryAuditAdvisorRow.STATUS_COMPLETED)

    def test_duplicate_resend_prevented(self):
        run, row = self._sent_row()
        self.client.force_login(self.advisor)
        self.client.post(self._review_url(row), self.RETURN_POST)
        row.refresh_from_db()
        self.assertEqual(resend_advisor_row_to_advisor(run=run, row=row, actor=self.registrar), "sent")
        row.refresh_from_db()
        outcome = resend_advisor_row_to_advisor(run=run, row=row, actor=self.registrar)
        self.assertEqual(outcome, "already_sent")
        open_count = Task.objects.filter(
            task_type=TASK_TYPE_ADVISORY_AUDIT_ADVISOR_SIGN,
            assigned_to=self.advisor,
            status__in=("TODO", "DOING"),
        ).count()
        self.assertEqual(open_count, 1)

    def test_wrong_advisor_cannot_return(self):
        run, row = self._sent_row()
        self.client.force_login(self.other_advisor)
        response = self.client.post(self._review_url(row), self.RETURN_POST)
        self.assertEqual(response.status_code, 403)

    def test_registrar_cannot_return_on_behalf_of_advisor(self):
        run, row = self._sent_row()
        self.client.force_login(self.registrar)
        response = self.client.post(self._review_url(row), self.RETURN_POST)
        self.assertEqual(response.status_code, 403)

    def test_completed_row_cannot_be_returned(self):
        run, row = self._sent_row()
        sig_file = ContentFile(base64.b64decode(MIN_PNG_B64), name="signature.png")
        record_advisor_signature_and_complete(advisor_row=row, actor=self.advisor, signature_file=sig_file)
        row.refresh_from_db()
        self.client.force_login(self.advisor)
        response = self.client.post(self._review_url(row), self.RETURN_POST)
        self.assertEqual(response.status_code, 403)

    def test_return_and_resend_audit_logs(self):
        run, row = self._sent_row()
        old_task_id = row.related_task_id
        self.client.force_login(self.advisor)
        self.client.post(self._review_url(row), self.RETURN_POST)
        row.refresh_from_db()
        resend_advisor_row_to_advisor(run=run, row=row, actor=self.registrar)
        row.refresh_from_db()
        returned_log = AuditLog.objects.filter(
            action="ADVISORY_AUDIT_RETURNED_BY_ADVISOR",
            entity_id=str(run.pk),
            after__advisor_row_id=row.pk,
        ).first()
        self.assertIsNotNone(returned_log)
        self.assertEqual(returned_log.after.get("remarks"), self.RETURN_POST["return_remarks"])
        resent_log = AuditLog.objects.filter(
            action="ADVISORY_AUDIT_RESENT_TO_ADVISOR",
            entity_id=str(run.pk),
            after__advisor_row_id=row.pk,
        ).first()
        self.assertIsNotNone(resent_log)
        self.assertEqual(resent_log.after.get("supersedes_task_id"), old_task_id)
        self.assertEqual(resent_log.after.get("new_task_id"), row.related_task_id)

    def test_unrelated_registrar_cannot_download_return_evidence(self):
        run, row = self._sent_row()
        f1 = SimpleUploadedFile("proof.pdf", b"%PDF-1.4", content_type="application/pdf")
        self.client.force_login(self.advisor)
        self.client.post(self._review_url(row), {**self.RETURN_POST, "return_files": [f1]})
        upload = AdvisoryAuditAdvisorReturnUpload.objects.filter(
            return_event__advisor_row=row
        ).first()
        self.client.force_login(self.other_registrar)
        dl = reverse(
            "advising_advisory_audit_download_return_upload",
            kwargs={"run_id": run.pk, "upload_id": upload.pk},
        )
        self.assertEqual(self.client.get(dl).status_code, 403)


class AdvisoryAuditTrialHardeningTests(TestCase):
    """Phase 4A: run status summary and trial UI polish (no workflow logic changes)."""

    @classmethod
    def setUpTestData(cls):
        cls.role_registrar, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_AA_4A", defaults={"name": "Lecturer"})
        cls.registrar = User.objects.create_user(
            username="aa_4a_reg",
            email="aa_4a_reg@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.registrar,
            name="4A Registrar",
            email=cls.registrar.email,
            role=cls.role_registrar,
            unit="EECE",
        )
        cls.advisor = User.objects.create_user(
            username="aa_4a_adv",
            email="aa_4a_adv@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="4A Advisor",
            email=cls.advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        cls.advisor_two = User.objects.create_user(
            username="aa_4a_adv2",
            email="aa_4a_adv2@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor_two,
            name="4A Advisor Two",
            email=cls.advisor_two.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        for advisor, sid in ((cls.advisor, "12S9401"), (cls.advisor_two, "12S9402")):
            profile = AdvisingStudentProfile.objects.create(
                advisor=advisor,
                student_id=sid,
                status_code="STD",
                source_freshness_json={"advisee_report_refreshed_at": "2026-01-01T00:00:00+00:00"},
            )
            StudentCurrentRegistration.objects.create(profile=profile, course_code="EGCO1100")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.template_path = Path(self._tmp.name) / "advisory_file_audit_form.docx"
        _write_minimal_advisory_audit_template(self.template_path)
        self._settings = override_settings(ADVISORY_AUDIT_DOCX_TEMPLATE_PATH=str(self.template_path))
        self._settings.enable()

    def tearDown(self):
        self._settings.disable()
        self._tmp.cleanup()

    def test_advisor_row_status_labels(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk],
        )
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        self.assertEqual(
            advisor_row_status_label(row),
            "Ready for registrar review",
        )
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        row.refresh_from_db()
        self.assertIn("pending review", advisor_row_status_label(row))

    def test_status_summary_counts_review_sent_returned_completed(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk, self.advisor_two.pk],
        )
        summary = advisory_audit_run_status_summary(run)
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["review_ready"], 2)
        self.assertEqual(summary["sent_to_advisor"], 0)
        self.assertEqual(summary["returned_by_advisor"], 0)
        self.assertEqual(summary["completed"], 0)

        row1 = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row1.pk])
        summary = advisory_audit_run_status_summary(run)
        self.assertEqual(summary["review_ready"], 1)
        self.assertEqual(summary["sent_to_advisor"], 1)

        self.client.force_login(self.advisor)
        self.client.post(
            reverse("advising_advisory_audit_advisor_review", kwargs={"advisor_row_id": row1.pk}),
            {"action": "advisor_return", "return_remarks": "Needs correction."},
        )
        summary = advisory_audit_run_status_summary(run)
        self.assertEqual(summary["returned_by_advisor"], 1)
        self.assertEqual(summary["completed"], 0)
        self.assertEqual(summary["zip_pending"], 2)

    def test_returned_row_in_zip_pending_not_completed(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk],
        )
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        self.client.force_login(self.advisor)
        self.client.post(
            reverse("advising_advisory_audit_advisor_review", kwargs={"advisor_row_id": row.pk}),
            {"action": "advisor_return", "return_remarks": "Returned."},
        )
        summary = advisory_audit_run_status_summary(run)
        self.assertEqual(summary["returned_by_advisor"], 1)
        self.assertEqual(summary["completed"], 0)
        self.assertEqual(summary["zip_pending"], 1)

    def test_returned_review_page_hides_sign_controls(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk],
        )
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        self.client.force_login(self.advisor)
        self.client.post(
            reverse("advising_advisory_audit_advisor_review", kwargs={"advisor_row_id": row.pk}),
            {"action": "advisor_return", "return_remarks": "Returned."},
        )
        response = self.client.get(
            reverse("advising_advisory_audit_advisor_review", kwargs={"advisor_row_id": row.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Sign audit as is")
        self.assertContains(response, "returned this audit to the registrar")

    def test_run_page_shows_status_summary_and_zip_help(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk, self.advisor_two.pk],
        )
        row1 = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row1.pk])
        sig_file = ContentFile(base64.b64decode(MIN_PNG_B64), name="signature.png")
        record_advisor_signature_and_complete(advisor_row=row1, actor=self.advisor, signature_file=sig_file)
        self.client.force_login(self.registrar)
        response = self.client.get(reverse("advising_advisory_audit_run", kwargs={"run_id": run.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Advisor form status")
        self.assertContains(response, "Ready for registrar review")
        self.assertContains(response, "Completed / signed")
        self.assertContains(response, "completed signed forms only")
        self.assertContains(response, "Download completed forms ZIP")

    def test_empty_zip_redirect_message_unchanged(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk],
        )
        self.client.force_login(self.registrar)
        url = reverse("advising_advisory_audit_download_completed_zip", kwargs={"run_id": run.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        follow = self.client.get(reverse("advising_advisory_audit_run", kwargs={"run_id": run.pk}))
        self.assertContains(follow, "No completed signed forms are available for ZIP export")


class AdvisoryAuditWithdrawalCheckTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_AA_G", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(
            username="aa_g_adv",
            email="aa_g_adv@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="G Advisor",
            email=cls.advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )

    def _profile_with_transcript(self, lines: list[str], *, latest_semester: str = "2026 Spring"):
        text = "\n".join(lines)
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor,
            file=ContentFile(text.encode("utf-8"), name="transcript.txt"),
            original_name="transcript.txt",
            mime_type="text/plain",
        )
        return AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id="12S9501",
            student_name="G Test Student",
            status_code="STD",
            latest_transcript_artifact=artifact,
            transcript_summary_json={"latest_semester": latest_semester},
            current_semester_label=latest_semester,
        )

    def test_g_na_when_no_w_in_last_semester(self):
        profile = self._profile_with_transcript(
            [
                "Student No : 12S9501",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                "Semester : 2026 Spring",
                "EGCO2210 COMPUTER NETWORKS 3 B+ 3.3 P",
            ]
        )
        result = _check_g_withdrawal(profile)
        self.assertEqual(result["value"], "NA")
        self.assertIn("No withdrawal detected", result["remark"])
        self.assertNotIn("Limited", result["value"])
        self.assertNotIn("Not allowed", result["remark"])

    def test_g_review_when_w_in_last_semester(self):
        profile = self._profile_with_transcript(
            [
                "Student No : 12S9501",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                "Semester : 2026 Spring",
                "EGCO2210 COMPUTER NETWORKS 3 W 0.0 W",
            ]
        )
        result = _check_g_withdrawal(profile)
        self.assertEqual(result["value"], "Review")
        self.assertIn("Withdrawal detected in transcript", result["remark"])
        self.assertNotIn("Limited", result["remark"])
        self.assertNotIn("Not allowed", result["remark"])

    def test_g_review_when_transcript_unavailable(self):
        profile = AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id="12S9502",
            student_name="No Transcript",
            status_code="STD",
        )
        result = _check_g_withdrawal(profile)
        self.assertEqual(result["value"], "Review")
        self.assertIn("Unable to verify", result["remark"])

    def test_build_checks_for_sample_uses_updated_g(self):
        profile = self._profile_with_transcript(
            [
                "Student No : 12S9501",
                "Semester : 2026 Spring",
                "EGCO2210 COMPUTER NETWORKS 3 W 0.0 W",
            ]
        )
        payload = build_checks_for_sample(
            profile,
            advisor_has_pt_advisees=False,
            target_term="2026SP",
            scope_unit="EECE",
        )
        self.assertEqual(payload["checks"]["G"]["value"], "Review")

    def test_docx_context_uses_stored_g_check(self):
        profile = self._profile_with_transcript(
            [
                "Student No : 12S9501",
                "Semester : 2026 Spring",
                "EGCO2210 COMPUTER NETWORKS 3 W 0.0 W",
            ]
        )
        payload = build_checks_for_sample(
            profile,
            advisor_has_pt_advisees=False,
            target_term="2026SP",
            scope_unit="EECE",
        )
        advisor_row = AdvisoryAuditAdvisorRow.objects.create(
            run=AdvisoryAuditRun.objects.create(
                created_by=self.advisor,
                scope_unit="EECE",
                target_term_code="2026SP",
                target_term_label="2026 Spring",
            ),
            advisor=self.advisor,
            sample_size=1,
        )
        sample = AdvisoryAuditSampleRow.objects.create(
            advisor_row=advisor_row,
            profile=profile,
            student_id=profile.student_id,
            student_name=profile.student_name,
            checks_json=payload["checks"],
        )
        ctx = build_advisory_audit_docx_context(sample.advisor_row, auditor_user=self.advisor)
        self.assertEqual(ctx["s1_withdrawal"], "Review")


class AdvisoryAuditCollapsedSectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_registrar, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_AA_COL", defaults={"name": "Lecturer"})
        cls.registrar = User.objects.create_user(
            username="aa_col_reg",
            email="aa_col_reg@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.registrar,
            name="Collapse Registrar",
            email=cls.registrar.email,
            role=cls.role_registrar,
            unit="EECE",
        )
        cls.advisor = User.objects.create_user(
            username="aa_col_adv",
            email="aa_col_adv@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Collapse Advisor",
            email=cls.advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        profile = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="12S9601",
            status_code="STD",
            source_freshness_json={"advisee_report_refreshed_at": "2026-01-01T00:00:00+00:00"},
        )
        StudentCurrentRegistration.objects.create(profile=profile, course_code="EGCO1100")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.template_path = Path(self._tmp.name) / "advisory_file_audit_form.docx"
        _write_minimal_advisory_audit_template(self.template_path)
        self._settings = override_settings(ADVISORY_AUDIT_DOCX_TEMPLATE_PATH=str(self.template_path))
        self._settings.enable()

    def tearDown(self):
        self._settings.disable()
        self._tmp.cleanup()

    def test_returned_row_section_collapsed_by_default(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk],
        )
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        self.client.force_login(self.advisor)
        self.client.post(
            reverse("advising_advisory_audit_advisor_review", kwargs={"advisor_row_id": row.pk}),
            {"action": "advisor_return", "return_remarks": "Please review mapping evidence."},
        )
        self.client.force_login(self.registrar)
        response = self.client.get(reverse("advising_advisory_audit_run", kwargs={"run_id": run.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Returned by advisor — registrar action needed")
        self.assertContains(response, "advisory-audit-collapse--returned")
        self.assertNotContains(response, 'advisory-audit-collapse--returned" open')
        self.assertContains(response, "pill--action-needed")


class AdvisoryAuditPhase4BTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_registrar, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_AA_4B", defaults={"name": "Lecturer"})
        cls.registrar = User.objects.create_user(
            username="aa_4b_reg",
            email="aa_4b_reg@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.registrar,
            name="4B Registrar",
            email=cls.registrar.email,
            role=cls.role_registrar,
            unit="EECE",
        )
        cls.advisor = User.objects.create_user(
            username="aa_4b_adv",
            email="aa_4b_adv@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="4B Advisor",
            email=cls.advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        cls.other_advisor = User.objects.create_user(
            username="aa_4b_adv2",
            email="aa_4b_adv2@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.other_advisor,
            name="Other 4B",
            email=cls.other_advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        profile = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="12S9701",
            status_code="STD",
            source_freshness_json={"advisee_report_refreshed_at": "2026-01-01T00:00:00+00:00"},
        )
        StudentCurrentRegistration.objects.create(profile=profile, course_code="EGCO1100")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.template_path = Path(self._tmp.name) / "advisory_file_audit_form.docx"
        _write_minimal_advisory_audit_template(self.template_path)
        self._settings = override_settings(ADVISORY_AUDIT_DOCX_TEMPLATE_PATH=str(self.template_path))
        self._settings.enable()

    def tearDown(self):
        self._settings.disable()
        self._tmp.cleanup()

    def _run_and_row(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk],
        )
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        return run, row

    def test_header_checklist_on_registrar_run_page(self):
        run, row = self._run_and_row()
        self.client.force_login(self.registrar)
        response = self.client.get(reverse("advising_advisory_audit_run", kwargs={"run_id": run.pk}))
        self.assertContains(response, "Advisor file checklist")
        self.assertContains(response, "ARD-Guidelines")

    def test_header_checklist_items_match_docx_rules(self):
        _, row = self._run_and_row()
        ctx = build_header_checklist_context(row)
        self.assertEqual(ctx["policy_yes"], "✓")
        self.assertEqual(ctx["probation_yes"], "")
        self.assertEqual(ctx["probation_no"], "")
        items = header_checklist_display_items(row)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[1]["result"], "Yes")
        self.assertEqual(items[2]["result"], "—")

    def test_legacy_g_normalized_for_display(self):
        legacy = {
            "value": "Limited",
            "remark": "Withdrawal may be available per policy evaluation.",
        }
        out = normalize_g_check_display(legacy)
        self.assertEqual(out["value"], "Review")
        self.assertNotIn("Limited", out["value"])
        self.assertNotIn("Not allowed", out["remark"])

    def test_legacy_g_in_docx_context(self):
        run, row = self._run_and_row()
        sample = row.sample_rows.first()
        sample.checks_json = {
            "G": {
                "value": "No",
                "remark": "Withdrawal not indicated by current policy evaluation.",
            }
        }
        sample.save(update_fields=["checks_json"])
        ctx = build_advisory_audit_docx_context(row, auditor_user=self.registrar)
        self.assertEqual(ctx["s1_withdrawal"], "Review")
        self.assertNotIn("Limited", ctx["s1_withdrawal"])

    def test_registrar_can_edit_sample_review_ready(self):
        run, row = self._run_and_row()
        sample = row.sample_rows.first()
        url = reverse(
            "advising_advisory_audit_edit_sample",
            kwargs={"run_id": run.pk, "advisor_row_id": row.pk, "sample_id": sample.pk},
        )
        self.client.force_login(self.registrar)
        self.assertEqual(self.client.get(url).status_code, 200)
        response = self.client.post(
            url,
            {
                "A_value": "Review",
                "A_remark": "Registrar corrected transcript note.",
                "B_value": "2",
                "B_remark": "Adjusted projection count.",
                "C_value": "4",
                "C_remark": "My Advisee ok.",
                "D_value": "4",
                "D_remark": "Timetable ok.",
                "E_value": "Yes",
                "E_remark": "SPS ok.",
                "F_value": "NA",
                "F_remark": "Mapping NA.",
                "G_value": "NA",
                "G_remark": "No withdrawal.",
                "row_remarks": "Manual correction after advisor query.",
            },
        )
        self.assertEqual(response.status_code, 302)
        sample.refresh_from_db()
        self.assertEqual(sample.checks_json["A"]["value"], "Review")
        self.assertIn("system", sample.checks_json["A"])
        log = AuditLog.objects.filter(
            action="ADVISORY_AUDIT_SAMPLE_CORRECTED",
            entity_id=str(run.pk),
        ).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.after.get("student_id"), sample.student_id)

    def test_cannot_edit_sample_while_sent(self):
        run, row = self._run_and_row()
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        sample = row.sample_rows.first()
        url = reverse(
            "advising_advisory_audit_edit_sample",
            kwargs={"run_id": run.pk, "advisor_row_id": row.pk, "sample_id": sample.pk},
        )
        self.client.force_login(self.registrar)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_advisor_cannot_edit_sample(self):
        run, row = self._run_and_row()
        sample = row.sample_rows.first()
        url = reverse(
            "advising_advisory_audit_edit_sample",
            kwargs={"run_id": run.pk, "advisor_row_id": row.pk, "sample_id": sample.pk},
        )
        self.client.force_login(self.advisor)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_advisor_sees_corrected_values_after_resend(self):
        run, row = self._run_and_row()
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        sample = row.sample_rows.first()
        self.client.force_login(self.advisor)
        self.client.post(
            reverse("advising_advisory_audit_advisor_review", kwargs={"advisor_row_id": row.pk}),
            {"action": "advisor_return", "return_remarks": "Please fix transcript check."},
        )
        row.refresh_from_db()
        apply_manual_sample_correction(
            sample=sample,
            actor=self.registrar,
            check_fields={
                "A": {"value": "OK", "remark": "Corrected after return."},
                "B": {"value": "1", "remark": ""},
                "C": {"value": "4", "remark": ""},
                "D": {"value": "4", "remark": ""},
                "E": {"value": "Yes", "remark": ""},
                "F": {"value": "NA", "remark": ""},
                "G": {"value": "NA", "remark": ""},
            },
        )
        resend_advisor_row_to_advisor(run=run, row=row, actor=self.registrar)
        self.client.force_login(self.advisor)
        response = self.client.get(
            reverse("advising_advisory_audit_advisor_review", kwargs={"advisor_row_id": row.pk})
        )
        self.assertContains(response, "Corrected after return.")

    def test_returned_row_has_action_highlight_class(self):
        run, row = self._run_and_row()
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        self.client.force_login(self.advisor)
        self.client.post(
            reverse("advising_advisory_audit_advisor_review", kwargs={"advisor_row_id": row.pk}),
            {"action": "advisor_return", "return_remarks": "Returned."},
        )
        self.client.force_login(self.registrar)
        response = self.client.get(reverse("advising_advisory_audit_run", kwargs={"run_id": run.pk}))
        self.assertContains(response, "advisory-audit-collapse--returned")


class AdvisoryAuditPhase4CTests(TestCase):
    """Phase 4C: collapsed returned sections and audit-semester wording/source."""

    @classmethod
    def setUpTestData(cls):
        cls.role_registrar, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_AA_4C", defaults={"name": "Lecturer"})
        cls.registrar = User.objects.create_user(
            username="aa_4c_reg",
            email="aa_4c_reg@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.registrar,
            name="4C Registrar",
            email=cls.registrar.email,
            role=cls.role_registrar,
            unit="EECE",
        )
        cls.advisor = User.objects.create_user(
            username="aa_4c_adv",
            email="aa_4c_adv@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="4C Advisor",
            email=cls.advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )
        profile = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="12S9602",
            status_code="STD",
            source_freshness_json={"advisee_report_refreshed_at": "2026-01-01T00:00:00+00:00"},
        )
        StudentCurrentRegistration.objects.create(profile=profile, course_code="EGCO1100")

    def test_setup_page_uses_audit_semester_wording(self):
        self.client.force_login(self.registrar)
        response = self.client.get(reverse("advising_advisory_audit"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Audit semester")
        self.assertNotContains(response, "Projection target")
        self.assertNotContains(response, "Target term")

    def test_recent_runs_table_audit_semester_column(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk],
        )
        self.client.force_login(self.registrar)
        response = self.client.get(reverse("advising_advisory_audit"))
        self.assertContains(response, "Audit semester")
        self.assertNotContains(response, "<th>Target term</th>")
        self.assertContains(response, run.audit_semester_label or run.audit_semester_code)

    def test_run_detail_uses_audit_semester_wording(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk],
        )
        self.client.force_login(self.registrar)
        response = self.client.get(reverse("advising_advisory_audit_run", kwargs={"run_id": run.pk}))
        self.assertContains(response, "Audit semester")
        self.assertNotContains(response, "Target term")

    def test_advisor_review_uses_audit_semester_wording(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk],
        )
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        bulk_send_advisor_rows_to_advisors(run=run, actor=self.registrar, advisor_row_ids=[row.pk])
        self.client.force_login(self.advisor)
        response = self.client.get(
            reverse("advising_advisory_audit_advisor_review", kwargs={"advisor_row_id": row.pk})
        )
        self.assertContains(response, "Audit semester")
        self.assertNotContains(response, "Target term")

    def test_new_run_stores_current_audit_semester_not_projection_target(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk],
        )
        audit = current_audit_semester_for_user(self.registrar)
        projection = current_projection_context_for_user(self.registrar)
        self.assertEqual(run.target_term_label, audit["semester_label"])
        self.assertEqual(run.target_term_code, audit["semester_code"])
        self.assertTrue(audit["semester_label"])
        if projection.get("target_term_label"):
            self.assertNotEqual(run.target_term_label, projection["target_term_label"])

    def test_docx_semester_from_audit_semester_on_run(self):
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk],
        )
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        audit = current_audit_semester_for_user(self.registrar)
        ctx = build_advisory_audit_docx_context(row, auditor_user=self.registrar)
        label = audit["semester_label"]
        if "Spring" in label:
            self.assertEqual(ctx["semester"], "Spring")
        elif "Fall" in label:
            self.assertEqual(ctx["semester"], "Fall")
        elif "Summer" in label:
            self.assertEqual(ctx["semester"], "Summer")
        else:
            self.fail(f"Unexpected audit semester label: {label!r}")
