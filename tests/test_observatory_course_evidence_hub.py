"""Phase CEH-1 — Course Evidence Hub."""

from __future__ import annotations

import io
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.cdp_data import default_cdp_data
from apps.cdp_builder.models import CDPAIReviewJob, CDPDocument
from apps.course_audit.models import CourseAuditRequest
from apps.exam_moderation.models import ExamModerationRequest
from apps.final_results.models import FinalResultsOffering
from apps.dashboard import audit_display
from apps.observatory.services.course_evidence_hub import (
    ComponentState,
    approved_cdps_queryset_for_scope,
    audit_payload_for_download,
    build_course_evidence_ai_summary,
    build_course_evidence_pack,
    build_course_evidence_zip,
    course_evidence_cdp_has_valid_term,
    list_course_evidence_groups,
    normalize_course_evidence_term,
    resolve_student_marks_report_template_path,
)
from tests.cdp_ai_v3_fixtures import approver_review_v3_ok, creator_review_v3_ok
from apps.catalog.leadership_course_scope import LeadershipScopeType, resolve_leadership_course_scope
from apps.workflows.models import AuditLog, WorkflowInstance

User = get_user_model()


def _role(key: str) -> Role:
    r, _ = Role.objects.get_or_create(key=key, defaults={"name": key})
    return r


class CourseEvidenceHubTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc = _role("PROGRAM_COORDINATOR")
        cls.role_hou = _role("HOU")
        cls.role_hod = _role("HOD")
        cls.role_avc = _role("AVC")
        cls.role_vc = _role("VC")

    def _course(self, code: str, *, department: str, unit: str, spec: str = ""):
        return Course.objects.create(
            code=code,
            title=f"Title {code}",
            branch=UtasBranch.MUSCAT,
            department=department,
            unit=unit,
            specialization=spec or "",
            active=True,
        )

    def _approved_cdp(
        self,
        owner: User,
        *,
        code: str,
        semester: str = "Fall",
        year: str = "2025-26",
        title: str | None = None,
    ) -> CDPDocument:
        data = default_cdp_data()
        return CDPDocument.objects.create(
            owner=owner,
            course_code=code,
            course_title=title or f"Title {code}",
            semester=semester,
            academic_year=year,
            status="APPROVED",
            revision=1,
            data=data,
        )

    def _pc_user(self, username: str, *, spec: str):
        u = User.objects.create_user(username, f"{username}@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name=username,
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="Computer Engineering",
            specialization=spec,
            role=self.role_pc,
        )
        return u

    def _hou_user(self, username: str):
        u = User.objects.create_user(username, f"{username}@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name=username,
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="Computer Engineering",
            role=self.role_hou,
        )
        return u

    def _hod_user(self, username: str):
        u = User.objects.create_user(username, f"{username}@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name=username,
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="",
            role=self.role_hod,
        )
        return u

    def _avc_user(self, username: str):
        u = User.objects.create_user(username, f"{username}@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name=username,
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="",
            unit="",
            role=self.role_avc,
        )
        return u

    def _exam_approved(self, owner, cdp, *, template_used_for: str):
        return ExamModerationRequest.objects.create(
            created_by=owner,
            owner=owner,
            source_type="MANUAL",
            semester=cdp.semester,
            academic_year=cdp.academic_year,
            unit="Computer Engineering",
            course_code=cdp.course_code,
            course_title=cdp.course_title,
            template_used_for=template_used_for,
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATION_APPROVED",
        )

    def _list_url(self):
        return reverse("observatory:course_evidence_list")

    def _detail_url(self, cdp_id: int):
        return reverse("observatory:course_evidence_detail", kwargs={"cdp_id": cdp_id})

    def _download_url(self, cdp_id: int):
        return reverse("observatory:course_evidence_download", kwargs={"cdp_id": cdp_id})

    def _packs_from_list_response(self, response) -> list[str]:
        html = response.content.decode()
        codes = []
        for marker in ('observatory-ceh-card__code">',):
            start = 0
            while True:
                idx = html.find(marker, start)
                if idx < 0:
                    break
                frag = html[idx + len(marker) : idx + len(marker) + 32]
                code = frag.split("<")[0].strip()
                if code and code not in codes:
                    codes.append(code)
                start = idx + len(marker)
        return codes


class CourseEvidenceHubScopeTests(CourseEvidenceHubTestBase):
    def test_pc_sees_only_specialization_approved_cdps(self):
        self._course("CEH-PC-1", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        self._course("CEH-PC-2", department="Engineering", unit="Computer Engineering", spec="Cyber Security")
        owner = User.objects.create_user("ceh_own", "ceh_own@t.invalid", "pass")
        self._approved_cdp(owner, code="CEH-PC-1")
        self._approved_cdp(owner, code="CEH-PC-2")
        pc = self._pc_user("ceh_pc", spec="Computer Engineering")
        client = Client()
        client.force_login(pc)
        r = client.get(self._list_url())
        self.assertEqual(r.status_code, 200)
        codes = self._packs_from_list_response(r)
        self.assertIn("CEH-PC-1", codes)
        self.assertNotIn("CEH-PC-2", codes)

    def test_pc_does_not_see_other_specialization(self):
        self._course("CEH-PCX", department="Engineering", unit="Computer Engineering", spec="Cyber Security")
        owner = User.objects.create_user("ceh_own2", "ceh_own2@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH-PCX")
        pc = self._pc_user("ceh_pc2", spec="Computer Engineering")
        client = Client()
        client.force_login(pc)
        self.assertEqual(client.get(self._detail_url(cdp.pk)).status_code, 404)

    def test_hou_sees_unit_specializations(self):
        self._course("CEH-HU-1", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        self._course("CEH-HU-2", department="Engineering", unit="Computer Engineering", spec="Systems Track")
        owner = User.objects.create_user("ceh_hu_own", "ceh_hu_own@t.invalid", "pass")
        self._approved_cdp(owner, code="CEH-HU-1")
        self._approved_cdp(owner, code="CEH-HU-2")
        hou = self._hou_user("ceh_hou")
        client = Client()
        client.force_login(hou)
        codes = self._packs_from_list_response(client.get(self._list_url()))
        self.assertIn("CEH-HU-1", codes)
        self.assertIn("CEH-HU-2", codes)

    def test_hod_sees_department_units(self):
        self._course("CEH-HD-1", department="Engineering", unit="Computer Engineering", spec="")
        self._course("CEH-HD-2", department="Engineering", unit="Mechanical Engineering", spec="")
        owner = User.objects.create_user("ceh_hd_own", "ceh_hd_own@t.invalid", "pass")
        self._approved_cdp(owner, code="CEH-HD-1")
        self._approved_cdp(owner, code="CEH-HD-2")
        hod = self._hod_user("ceh_hod")
        client = Client()
        client.force_login(hod)
        codes = self._packs_from_list_response(client.get(self._list_url()))
        self.assertIn("CEH-HD-1", codes)
        self.assertIn("CEH-HD-2", codes)

    def test_superuser_sees_global_approved_cdps(self):
        self._course("CEH-SU-1", department="Engineering", unit="U1", spec="")
        self._course("CEH-SU-2", department="Science", unit="U2", spec="")
        owner = User.objects.create_user("ceh_su_own", "ceh_su_own@t.invalid", "pass")
        self._approved_cdp(owner, code="CEH-SU-1")
        self._approved_cdp(owner, code="CEH-SU-2")
        su = User.objects.create_superuser("ceh_su", "ceh_su@t.invalid", "x")
        client = Client()
        client.force_login(su)
        codes = self._packs_from_list_response(client.get(self._list_url()))
        self.assertIn("CEH-SU-1", codes)
        self.assertIn("CEH-SU-2", codes)


class CourseEvidenceHubPackTests(CourseEvidenceHubTestBase):
    def test_duplicate_approved_cdps_listed_separately(self):
        self._course("CEH-DUP", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        o1 = User.objects.create_user("ceh_d1", "ceh_d1@t.invalid", "pass")
        o2 = User.objects.create_user("ceh_d2", "ceh_d2@t.invalid", "pass")
        self._approved_cdp(o1, code="CEH-DUP", semester="Fall")
        self._approved_cdp(o2, code="CEH-DUP", semester="Spring")
        pc = self._pc_user("ceh_dup_pc", spec="Computer Engineering")
        scope = resolve_leadership_course_scope(pc)
        qs = approved_cdps_queryset_for_scope(scope)
        self.assertEqual(qs.count(), 2)

    def test_grouped_by_academic_year_and_semester(self):
        self._course("CEH-GRP", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh_grp", "ceh_grp@t.invalid", "pass")
        self._approved_cdp(owner, code="CEH-GRP", semester="Fall", year="2024-25")
        self._approved_cdp(owner, code="CEH-GRP", semester="Spring", year="2025-26")
        pc = self._pc_user("ceh_grp_pc", spec="Computer Engineering")
        groups = list_course_evidence_groups(resolve_leadership_course_scope(pc))
        keys = {(g.academic_year, g.semester) for g in groups}
        self.assertIn(("2024-25", "Fall"), keys)
        self.assertIn(("2025-26", "Spring"), keys)


class CourseEvidenceHubScoringTests(CourseEvidenceHubTestBase):
    def setUp(self):
        self.owner = User.objects.create_user("ceh_score", "ceh_score@t.invalid", "pass")
        self.pc_user = User.objects.create_user("ceh_score_pc", "ceh_score_pc@t.invalid", "pass")
        self.course = self._course(
            "CEH-SCORE",
            department="Engineering",
            unit="Computer Engineering",
            spec="Computer Engineering",
        )
        self.cdp = self._approved_cdp(self.owner, code="CEH-SCORE")

    def test_score_25_with_approved_cdp_only(self):
        pack = build_course_evidence_pack(self.cdp)
        self.assertEqual(pack.assurance_score, 25)

    def test_score_increases_with_linked_workflows(self):
        ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            source_type="MANUAL",
            semester=self.cdp.semester,
            academic_year=self.cdp.academic_year,
            unit="Computer Engineering",
            course_code=self.cdp.course_code,
            course_title=self.cdp.course_title,
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATION_APPROVED",
        )
        pack = build_course_evidence_pack(self.cdp)
        self.assertEqual(pack.assurance_score, 50)

        wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        CourseAuditRequest.objects.create(
            workflow=wf,
            course=self.course,
            cdp_document=self.cdp,
            created_by=self.owner,
            status="COMPLETED",
            audit_result_json={"overall_summary": "Done", "severity": "low", "pc_review": [], "cc_review": []},
        )
        pack = build_course_evidence_pack(self.cdp)
        self.assertEqual(pack.assurance_score, 75)

        fwf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        FinalResultsOffering.objects.create(
            course=self.course,
            semester=self.cdp.semester,
            academic_year=self.cdp.academic_year,
            workflow=fwf,
            created_by=self.owner,
            approval_status=FinalResultsOffering.APPROVAL_APPROVED,
        )
        pack = build_course_evidence_pack(self.cdp)
        self.assertEqual(pack.assurance_score, 100)

    def test_soft_deleted_course_audit_does_not_count(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        audit = CourseAuditRequest.objects.create(
            workflow=wf,
            course=self.course,
            cdp_document=self.cdp,
            created_by=self.owner,
            status="COMPLETED",
            audit_result_json={"overall_summary": "x"},
        )
        audit.is_deleted = True
        audit.save(update_fields=["is_deleted"])
        pack = build_course_evidence_pack(self.cdp)
        audit_comp = next(c for c in pack.components if c.key == "course_audit")
        self.assertEqual(audit_comp.state, ComponentState.NOT_FOUND)
        self.assertEqual(pack.assurance_score, 25)


class CourseEvidenceHubDetailTests(CourseEvidenceHubTestBase):
    def test_detail_shows_cdp_and_course_audit_ai_summaries(self):
        self._course("CEH-AI", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh_ai", "ceh_ai@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH-AI")
        CDPAIReviewJob.objects.create(
            cdp_document=cdp,
            requested_by=owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.COMPLETED,
            output_json={
                "schema_version": "cdp_ai_creator_review_v3",
                "quick_summary": "Creator summary line.",
                "improvement_priority": "medium",
                "improvement_findings": [{"area": "clo_coverage", "issue": "CLO gap noted"}],
            },
        )
        course = Course.objects.get(code="CEH-AI")
        wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={},
            created_by=owner,
        )
        CourseAuditRequest.objects.create(
            workflow=wf,
            course=course,
            cdp_document=cdp,
            created_by=owner,
            status="AI_AUDITED",
            audit_result_json={
                "overall_summary": "Audit AI summary.",
                "severity": "high",
                "pc_review": [{"criterion": "coverage_vs_outcomes", "rating": "below"}],
                "cc_review": [],
            },
        )
        su = User.objects.create_superuser("ceh_ai_su", "ceh_ai_su@t.invalid", "x")
        client = Client()
        client.force_login(su)
        r = client.get(self._detail_url(cdp.pk))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn("AI Evidence Summary", html)
        self.assertIn("CDP AI Review", html)
        self.assertIn("Course Audit AI Review", html)
        self.assertIn("Available", html)
        self.assertIn("Creator summary line.", html)
        self.assertIn("Audit AI summary.", html)
        self.assertIn("coverage vs outcomes", html.lower())
        self.assertNotIn("pipeline_outputs_json", html)
        self.assertNotIn("admin_diagnostic_json", html)
        self.assertNotIn("output_json", html)
        self.assertNotIn("audit_result_json", html)

    def test_no_raw_json_on_list_cards(self):
        self._course("CEH-NOJSON", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh_nj", "ceh_nj@t.invalid", "pass")
        self._approved_cdp(owner, code="CEH-NOJSON")
        su = User.objects.create_superuser("ceh_nj_su", "ceh_nj_su@t.invalid", "x")
        client = Client()
        client.force_login(su)
        html = client.get(self._list_url()).content.decode()
        self.assertNotIn("pipeline_outputs_json", html)
        self.assertNotIn("audit_result_json", html)
        self.assertNotIn("output_json", html)


class CourseEvidenceHubDownloadTests(CourseEvidenceHubTestBase):
    @mock.patch("apps.observatory.services.course_evidence_hub.build_cdp_docx", return_value=b"CDP-DOCX")
    @mock.patch(
        "apps.observatory.services.course_evidence_hub.generate_tos_docx_bytes",
        return_value=b"TOS",
    )
    @mock.patch(
        "apps.observatory.services.course_evidence_hub.generate_moderation_form_docx_bytes",
        return_value=b"MOD",
    )
    def test_download_zip_with_manifest_and_partial_missing(
        self,
        _mod,
        _tos,
        _cdp,
    ):
        self._course("CEH-ZIP", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh_zip", "ceh_zip@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH-ZIP")
        ExamModerationRequest.objects.create(
            created_by=owner,
            owner=owner,
            source_type="MANUAL",
            semester=cdp.semester,
            academic_year=cdp.academic_year,
            unit="Computer Engineering",
            course_code=cdp.course_code,
            course_title=cdp.course_title,
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATION_APPROVED",
        )
        su = User.objects.create_superuser("ceh_zip_su", "ceh_zip_su@t.invalid", "x")
        client = Client()
        client.force_login(su)
        r = client.get(self._download_url(cdp.pk))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/zip")
        zf = zipfile.ZipFile(io.BytesIO(r.content))
        names = zf.namelist()
        self.assertIn("MANIFEST.txt", names)
        self.assertIn("01_CDP/approved_cdp.docx", names)
        self.assertIn("02_Exam_Moderation/MID_Table_of_Specifications.docx", names)
        self.assertIn("02_Exam_Moderation/MID_Moderation_Form.docx", names)
        manifest = zf.read("MANIFEST.txt").decode()
        self.assertIn("CEH-ZIP", manifest)
        self.assertIn("Assurance Completion Score:", manifest)
        self.assertIn("Missing or unavailable", manifest)

    def test_out_of_scope_download_404(self):
        self._course("CEH-OUT", department="Engineering", unit="Computer Engineering", spec="Cyber Security")
        owner = User.objects.create_user("ceh_out", "ceh_out@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH-OUT")
        pc = self._pc_user("ceh_out_pc", spec="Computer Engineering")
        client = Client()
        client.force_login(pc)
        self.assertEqual(client.get(self._download_url(cdp.pk)).status_code, 404)

    @mock.patch("apps.observatory.services.course_evidence_hub.build_cdp_docx", return_value=b"CDP")
    def test_download_creates_audit_log(self, _cdp):
        self._course("CEH-AUD", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh_aud", "ceh_aud@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH-AUD")
        su = User.objects.create_superuser("ceh_aud_su", "ceh_aud_su@t.invalid", "x")
        client = Client()
        client.force_login(su)
        client.get(self._download_url(cdp.pk))
        row = AuditLog.objects.filter(action="COURSE_EVIDENCE_PACK_DOWNLOADED").order_by("-id").first()
        self.assertIsNotNone(row)
        self.assertEqual(row.entity_type, "CDPDocument")
        self.assertEqual(row.after.get("cdp_document_id"), cdp.pk)
        self.assertIn("included_documents", row.after)
        self.assertIn("missing_documents", row.after)
        self.assertIn("included_count", row.after)
        self.assertIn("missing_count", row.after)
        self.assertEqual(row.after["included_count"], len(row.after["included_documents"]))


class CourseEvidenceHubCEH11Tests(CourseEvidenceHubTestBase):
    """CEH-1.1 export hardening and edge cases."""

    def test_two_approved_exam_moderations_produce_four_zip_files(self):
        self._course("CEH-2EX", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh_2ex", "ceh_2ex@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH-2EX")
        self._exam_approved(owner, cdp, template_used_for="MID")
        self._exam_approved(owner, cdp, template_used_for="FINAL")
        pack = build_course_evidence_pack(cdp)
        su = User.objects.create_superuser("ceh_2ex_su", "ceh_2ex_su@t.invalid", "x")
        scope = resolve_leadership_course_scope(su)

        with mock.patch("apps.observatory.services.course_evidence_hub.build_cdp_docx", return_value=b"CDP"):
            with mock.patch(
                "apps.observatory.services.course_evidence_hub.generate_tos_docx_bytes",
                return_value=b"TOS",
            ):
                with mock.patch(
                    "apps.observatory.services.course_evidence_hub.generate_moderation_form_docx_bytes",
                    return_value=b"MOD",
                ):
                    zip_bytes, manifest = build_course_evidence_zip(pack, user=su, scope=scope)

        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
        names = zf.namelist()
        self.assertIn("02_Exam_Moderation/MID_Table_of_Specifications.docx", names)
        self.assertIn("02_Exam_Moderation/MID_Moderation_Form.docx", names)
        self.assertIn("02_Exam_Moderation/FINAL_Table_of_Specifications.docx", names)
        self.assertIn("02_Exam_Moderation/FINAL_Moderation_Form.docx", names)
        self.assertEqual(len([n for n in names if n.startswith("02_Exam_Moderation/")]), 4)
        exam_comp = next(c for c in pack.components if c.key == "exam_moderation")
        self.assertEqual(exam_comp.state, ComponentState.DONE)

    @mock.patch("apps.observatory.services.course_evidence_hub.build_cdp_docx", return_value=b"CDP")
    @mock.patch(
        "apps.observatory.services.course_evidence_hub.generate_student_marks_report_docx_bytes",
        return_value=b"FINAL-DOCX",
    )
    def test_final_report_included_when_generator_available(self, _final, _cdp):
        self._course("CEH-FIN", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh_fin", "ceh_fin@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH-FIN")
        course = Course.objects.get(code="CEH-FIN")
        fwf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=owner,
        )
        FinalResultsOffering.objects.create(
            course=course,
            semester=cdp.semester,
            academic_year=cdp.academic_year,
            workflow=fwf,
            created_by=owner,
            approval_status=FinalResultsOffering.APPROVAL_APPROVED,
        )
        su = User.objects.create_superuser("ceh_fin_su", "ceh_fin_su@t.invalid", "x")
        pack = build_course_evidence_pack(cdp)
        zip_bytes, _ = build_course_evidence_zip(
            pack, user=su, scope=resolve_leadership_course_scope(su)
        )
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
        self.assertIn("04_Final_Grade_Analysis/student_marks_report.docx", zf.namelist())
        self.assertEqual(zf.read("04_Final_Grade_Analysis/student_marks_report.docx"), b"FINAL-DOCX")

    @mock.patch("apps.observatory.services.course_evidence_hub.build_cdp_docx", return_value=b"CDP")
    @mock.patch(
        "apps.observatory.services.course_evidence_hub.generate_student_marks_report_docx_bytes",
        side_effect=FileNotFoundError("template missing"),
    )
    def test_zip_succeeds_when_final_report_unavailable(self, _final, _cdp):
        self._course("CEH-FINM", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh_finm", "ceh_finm@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH-FINM")
        course = Course.objects.get(code="CEH-FINM")
        fwf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=owner,
        )
        FinalResultsOffering.objects.create(
            course=course,
            semester=cdp.semester,
            academic_year=cdp.academic_year,
            workflow=fwf,
            created_by=owner,
            approval_status=FinalResultsOffering.APPROVAL_APPROVED,
        )
        su = User.objects.create_superuser("ceh_finm_su", "ceh_finm_su@t.invalid", "x")
        pack = build_course_evidence_pack(cdp)
        zip_bytes, manifest = build_course_evidence_zip(
            pack, user=su, scope=resolve_leadership_course_scope(su)
        )
        self.assertTrue(zip_bytes)
        self.assertTrue(any("student_marks_report.docx" in m for m in manifest.missing))
        manifest_text = zipfile.ZipFile(io.BytesIO(zip_bytes)).read("MANIFEST.txt").decode()
        self.assertIn("template missing", manifest_text)

    def test_ai_audited_course_audit_shows_in_progress_not_done(self):
        self._course("CEH-AIP", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh_aip", "ceh_aip@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH-AIP")
        course = Course.objects.get(code="CEH-AIP")
        wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={},
            created_by=owner,
        )
        CourseAuditRequest.objects.create(
            workflow=wf,
            course=course,
            cdp_document=cdp,
            created_by=owner,
            status="AI_AUDITED",
            audit_result_json={"overall_summary": "Pending", "severity": "low"},
        )
        pack = build_course_evidence_pack(cdp)
        audit_comp = next(c for c in pack.components if c.key == "course_audit")
        self.assertEqual(audit_comp.state, ComponentState.IN_PROGRESS)
        self.assertEqual(pack.assurance_score, 25)

        su = User.objects.create_superuser("ceh_aip_su", "ceh_aip_su@t.invalid", "x")
        client = Client()
        client.force_login(su)
        html = client.get(self._detail_url(cdp.pk)).content.decode()
        self.assertIn("In progress", html)
        self.assertIn("AI Audited", html)

    @mock.patch("apps.observatory.services.course_evidence_hub.build_cdp_docx", return_value=b"CDP")
    def test_manifest_lists_score_and_workflow_summary(self, _cdp):
        self._course("CEH-MAN", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh_man", "ceh_man@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH-MAN")
        su = User.objects.create_superuser("ceh_man_su", "ceh_man_su@t.invalid", "x")
        pack = build_course_evidence_pack(cdp)
        zip_bytes, manifest = build_course_evidence_zip(
            pack, user=su, scope=resolve_leadership_course_scope(su)
        )
        self.assertEqual(manifest.assurance_completion_score, pack.assurance_score)
        manifest_text = zipfile.ZipFile(io.BytesIO(zip_bytes)).read("MANIFEST.txt").decode()
        self.assertIn(f"Assurance Completion Score: {pack.assurance_score}%", manifest_text)
        self.assertIn("Workflow summary", manifest_text)
        self.assertIn("CDP: done", manifest_text)
        self.assertNotIn("output_json", manifest_text)

    @mock.patch("apps.observatory.services.course_evidence_hub.build_cdp_docx", return_value=b"CDP")
    def test_audit_payload_has_counts_no_sensitive_content(self, _cdp):
        self._course("CEH-AP", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh_ap", "ceh_ap@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH-AP")
        su = User.objects.create_superuser("ceh_ap_su", "ceh_ap_su@t.invalid", "x")
        pack = build_course_evidence_pack(cdp)
        scope = resolve_leadership_course_scope(su)
        _, manifest = build_course_evidence_zip(pack, user=su, scope=scope)
        payload = audit_payload_for_download(pack, manifest, scope=scope, user_id=su.pk)
        self.assertEqual(payload["included_count"], len(manifest.included))
        self.assertEqual(payload["missing_count"], len(manifest.missing))
        self.assertNotIn("marks", str(payload).lower())
        label = audit_display._activity_label("COURSE_EVIDENCE_PACK_DOWNLOADED")
        self.assertIn("Evidence Pack", label)

    def test_resolve_template_prefers_plain_docx_over_double_extension(self):
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp)
            fr_dir = media / "final_results"
            fr_dir.mkdir(parents=True)
            plain = fr_dir / "merged_report.docx"
            plain.write_bytes(b"plain")
            legacy = fr_dir / "merged_report.docx.docx"
            legacy.write_bytes(b"legacy")
            with override_settings(MEDIA_ROOT=str(media)):
                resolved = resolve_student_marks_report_template_path()
            self.assertEqual(resolved, plain)


class CourseEvidenceHubPermissionURLTests(CourseEvidenceHubTestBase):
    def test_pc_cannot_download_foreign_specialization(self):
        self._course("CEH-PERM", department="Engineering", unit="Computer Engineering", spec="Cyber Security")
        owner = User.objects.create_user("ceh_perm_o", "ceh_perm_o@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH-PERM")
        pc = self._pc_user("ceh_perm_pc", spec="Computer Engineering")
        client = Client()
        client.force_login(pc)
        self.assertEqual(client.get(self._download_url(cdp.pk)).status_code, 404)

    def test_hou_can_download_child_specialization_pack(self):
        self._course("CEH-HDL", department="Engineering", unit="Computer Engineering", spec="Systems Track")
        owner = User.objects.create_user("ceh_hdl_o", "ceh_hdl_o@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH-HDL")
        hou = self._hou_user("ceh_hdl_hou")
        client = Client()
        client.force_login(hou)
        with mock.patch("apps.observatory.services.course_evidence_hub.build_cdp_docx", return_value=b"CDP"):
            r = client.get(self._download_url(cdp.pk))
        self.assertEqual(r.status_code, 200)

    def test_hod_can_download_department_pack(self):
        self._course("CEH-HODL", department="Engineering", unit="Mechanical Engineering", spec="")
        owner = User.objects.create_user("ceh_hodl_o", "ceh_hodl_o@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH-HODL")
        hod = self._hod_user("ceh_hodl_hod")
        client = Client()
        client.force_login(hod)
        with mock.patch("apps.observatory.services.course_evidence_hub.build_cdp_docx", return_value=b"CDP"):
            r = client.get(self._download_url(cdp.pk))
        self.assertEqual(r.status_code, 200)

    def test_avc_can_access_branch_pack(self):
        self._course("CEH-AVC", department="Engineering", unit="Computer Engineering", spec="")
        owner = User.objects.create_user("ceh_avc_o", "ceh_avc_o@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH-AVC")
        avc = self._avc_user("ceh_avc_u")
        client = Client()
        client.force_login(avc)
        self.assertEqual(client.get(self._detail_url(cdp.pk)).status_code, 200)
        with mock.patch("apps.observatory.services.course_evidence_hub.build_cdp_docx", return_value=b"CDP"):
            self.assertEqual(client.get(self._download_url(cdp.pk)).status_code, 200)

    def test_pc_can_access_own_specialization_list_detail_download(self):
        self._course("CEH-PCOK", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh_pcok_o", "ceh_pcok_o@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH-PCOK")
        pc = self._pc_user("ceh_pcok_pc", spec="Computer Engineering")
        client = Client()
        client.force_login(pc)
        self.assertEqual(client.get(self._list_url()).status_code, 200)
        self.assertEqual(client.get(self._detail_url(cdp.pk)).status_code, 200)
        with mock.patch("apps.observatory.services.course_evidence_hub.build_cdp_docx", return_value=b"CDP"):
            self.assertEqual(client.get(self._download_url(cdp.pk)).status_code, 200)


class CourseEvidenceHubCEH2ATermFilterTests(CourseEvidenceHubTestBase):
    """CEH-2A: hide approved CDPs with invalid / date-like semester values."""

    def _heading_pack_count(self, html: str) -> int | None:
        import re

        m = re.search(r"(\d+)\s+pack", html)
        return int(m.group(1)) if m else None

    def test_valid_terms_appear_with_normalized_group_headings(self):
        self._course("CEH2A-V", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        self._course("CEH2A-V2", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh2a_v", "ceh2a_v@t.invalid", "pass")
        self._approved_cdp(owner, code="CEH2A-V", semester="Fall", year="2025-26")
        self._approved_cdp(owner, code="CEH2A-V2", semester="Spring", year="2025-26")
        pc = self._pc_user("ceh2a_pc", spec="Computer Engineering")
        client = Client()
        client.force_login(pc)
        html = client.get(self._list_url()).content.decode()
        self.assertIn("2025-26 · Fall", html)
        self.assertIn("2025-26 · Spring", html)
        self.assertIn("CEH2A-V", html)
        self.assertIn("CEH2A-V2", html)

    def test_date_like_semesters_hidden_from_list(self):
        self._course("CEH2A-OK", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        self._course("CEH2A-BAD1", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        self._course("CEH2A-BAD2", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh2a_d", "ceh2a_d@t.invalid", "pass")
        self._approved_cdp(owner, code="CEH2A-OK", semester="Fall", year="2025-26")
        bad1 = self._approved_cdp(owner, code="CEH2A-BAD1", semester="05 Apr 2026", year="2025-26")
        bad2 = self._approved_cdp(owner, code="CEH2A-BAD2", semester="08 Mar 2026", year="2025-26")
        pc = self._pc_user("ceh2a_d_pc", spec="Computer Engineering")
        client = Client()
        client.force_login(pc)
        html = client.get(self._list_url()).content.decode()
        self.assertIn("CEH2A-OK", html)
        self.assertNotIn("CEH2A-BAD1", html)
        self.assertNotIn("CEH2A-BAD2", html)
        self.assertNotIn("05 Apr 2026", html)
        self.assertNotIn("08 Mar 2026", html)
        self.assertFalse(course_evidence_cdp_has_valid_term(bad1))
        self.assertFalse(course_evidence_cdp_has_valid_term(bad2))

    def test_heading_count_excludes_invalid_term_packs(self):
        for code in ("CEH2A-C1", "CEH2A-C2", "CEH2A-C3", "CEH2A-C4"):
            self._course(code, department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh2a_c", "ceh2a_c@t.invalid", "pass")
        self._approved_cdp(owner, code="CEH2A-C1", semester="Fall", year="2025-26")
        self._approved_cdp(owner, code="CEH2A-C2", semester="Spring", year="2025-26")
        self._approved_cdp(owner, code="CEH2A-C3", semester="28 Mar 2026", year="2025-26")
        self._approved_cdp(owner, code="CEH2A-C4", semester="30 Mar 2026", year="2025-26")
        pc = self._pc_user("ceh2a_c_pc", spec="Computer Engineering")
        client = Client()
        client.force_login(pc)
        html = client.get(self._list_url()).content.decode()
        self.assertEqual(self._heading_pack_count(html), 2)

    def test_invalid_term_detail_and_download_return_404(self):
        self._course("CEH2A-X", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh2a_x", "ceh2a_x@t.invalid", "pass")
        bad = self._approved_cdp(owner, code="CEH2A-X", semester="09 Mar 2026", year="2025-26")
        self.assertFalse(course_evidence_cdp_has_valid_term(bad))
        su = User.objects.create_superuser("ceh2a_x_su", "ceh2a_x_su@t.invalid", "x")
        client = Client()
        client.force_login(su)
        self.assertEqual(client.get(self._detail_url(bad.pk)).status_code, 404)
        self.assertEqual(client.get(self._download_url(bad.pk)).status_code, 404)

    def test_duplicate_valid_cdps_both_visible(self):
        self._course("CEH2A-DUP", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        o1 = User.objects.create_user("ceh2a_dup1", "ceh2a_dup1@t.invalid", "pass")
        o2 = User.objects.create_user("ceh2a_dup2", "ceh2a_dup2@t.invalid", "pass")
        self._approved_cdp(o1, code="CEH2A-DUP", semester="Fall", year="2025-26")
        self._approved_cdp(o2, code="CEH2A-DUP", semester="Spring", year="2025-26")
        pc = self._pc_user("ceh2a_dup_pc", spec="Computer Engineering")
        scope = resolve_leadership_course_scope(pc)
        self.assertEqual(len(approved_cdps_queryset_for_scope(scope)), 2)
        groups = list_course_evidence_groups(scope)
        self.assertEqual(sum(len(g.packs) for g in groups), 2)

    def test_scoring_unchanged_for_valid_pack(self):
        self._course("CEH2A-SCR", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh2a_scr", "ceh2a_scr@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH2A-SCR", semester="Fall", year="2025-26")
        self._exam_approved(owner, cdp, template_used_for="MID")
        pack = build_course_evidence_pack(cdp)
        self.assertEqual(pack.assurance_score, 50)
        term = normalize_course_evidence_term(cdp)
        self.assertIsNotNone(term)
        self.assertEqual(term.semester, "Fall")
        self.assertEqual(term.academic_year, "2025-26")

    def test_s1_normalizes_to_fall_in_display(self):
        self._course("CEH2A-S1", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh2a_s1", "ceh2a_s1@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH2A-S1", semester="S1", year="2025-26")
        pack = build_course_evidence_pack(cdp)
        self.assertEqual(pack.semester, "Fall")
        self.assertEqual(pack.academic_year, "2025-26")


class CourseEvidenceHubCEH2BTests(CourseEvidenceHubTestBase):
    """Phase CEH-2B — always-visible AI Evidence Summary on detail."""

    def _su_detail_html(self, cdp: CDPDocument) -> str:
        su = User.objects.create_superuser(
            f"ceh2b_{cdp.pk}",
            f"ceh2b_{cdp.pk}@t.invalid",
            "x",
        )
        client = Client()
        client.force_login(su)
        r = client.get(self._detail_url(cdp.pk))
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def test_detail_always_shows_ai_evidence_summary_section(self):
        self._course("CEH2B-BASE", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh2b_base", "ceh2b_base@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH2B-BASE")
        html = self._su_detail_html(cdp)
        self.assertIn("AI Evidence Summary", html)
        self.assertIn("Latest available AI reviews connected to this course evidence pack.", html)
        self.assertIn("CDP AI Review", html)
        self.assertIn("Course Audit AI Review", html)
        self.assertIn("Not available", html)

    def test_cdp_card_explicit_when_no_completed_ai_job(self):
        self._course("CEH2B-NOCDP", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh2b_nc", "ceh2b_nc@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH2B-NOCDP")
        html = self._su_detail_html(cdp)
        self.assertIn("No completed CDP AI review is available for this approved CDP yet.", html)

    def test_course_audit_card_explicit_when_draft_without_ai(self):
        self._course("CEH2B-DRAFT", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh2b_dr", "ceh2b_dr@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH2B-DRAFT")
        course = Course.objects.get(code="CEH2B-DRAFT")
        wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={},
            created_by=owner,
        )
        CourseAuditRequest.objects.create(
            workflow=wf,
            course=course,
            cdp_document=cdp,
            created_by=owner,
            status="DRAFT",
        )
        html = self._su_detail_html(cdp)
        self.assertIn("No completed Course Audit AI review is available yet.", html)
        self.assertIn("Current Course Audit status: Draft", html)

    def test_cdp_creator_v3_quick_summary_on_card(self):
        self._course("CEH2B-CR", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh2b_cr", "ceh2b_cr@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH2B-CR")
        CDPAIReviewJob.objects.create(
            cdp_document=cdp,
            requested_by=owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.COMPLETED,
            output_json=creator_review_v3_ok(),
        )
        html = self._su_detail_html(cdp)
        self.assertIn("Week 2 theory over-claims CLO2 without assessment evidence.", html)
        summary = build_course_evidence_ai_summary(cdp)
        self.assertTrue(summary.cdp_card.available)
        self.assertEqual(summary.cdp_card.status, "Available")

    def test_cdp_approver_v3_recommendation_on_card(self):
        self._course("CEH2B-AP", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh2b_ap", "ceh2b_ap@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH2B-AP")
        CDPAIReviewJob.objects.create(
            cdp_document=cdp,
            requested_by=owner,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            status=CDPAIReviewJob.Status.COMPLETED,
            output_json=approver_review_v3_ok(),
        )
        html = self._su_detail_html(cdp)
        self.assertIn("Minor documentation edits only.", html)
        self.assertIn("low", html.lower())

    def test_course_audit_ai_overall_summary_on_card(self):
        self._course("CEH2B-CA", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh2b_ca", "ceh2b_ca@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH2B-CA")
        course = Course.objects.get(code="CEH2B-CA")
        wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={},
            created_by=owner,
        )
        CourseAuditRequest.objects.create(
            workflow=wf,
            course=course,
            cdp_document=cdp,
            created_by=owner,
            status="AI_AUDITED",
            audit_result_json={"overall_summary": "Course audit AI headline.", "severity": "medium"},
        )
        html = self._su_detail_html(cdp)
        self.assertIn("Course audit AI headline.", html)
        summary = build_course_evidence_ai_summary(cdp)
        self.assertTrue(summary.course_audit_card.available)

    def test_detail_never_exposes_raw_ai_json_fields(self):
        self._course("CEH2B-RAW", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh2b_raw", "ceh2b_raw@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH2B-RAW")
        CDPAIReviewJob.objects.create(
            cdp_document=cdp,
            requested_by=owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.COMPLETED,
            output_json={
                **creator_review_v3_ok(),
                "pipeline_outputs_json": {"secret": True},
                "admin_diagnostic_json": {"diag": True},
            },
        )
        course = Course.objects.get(code="CEH2B-RAW")
        wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={},
            created_by=owner,
        )
        CourseAuditRequest.objects.create(
            workflow=wf,
            course=course,
            cdp_document=cdp,
            created_by=owner,
            status="AI_AUDITED",
            audit_result_json={
                "overall_summary": "Visible summary only.",
                "pipeline_outputs_json": {"hidden": True},
                "admin_diagnostic_json": {"hidden": True},
            },
        )
        html = self._su_detail_html(cdp)
        self.assertIn("Visible summary only.", html)
        for forbidden in (
            "pipeline_outputs_json",
            "admin_diagnostic_json",
            "output_json",
            "audit_result_json",
            "cdp_ai_creator_review_v3",
            "schema_version",
        ):
            self.assertNotIn(forbidden, html)

    def test_out_of_scope_detail_still_404(self):
        self._course("CEH2B-OUT", department="Engineering", unit="Computer Engineering", spec="Cyber Security")
        owner = User.objects.create_user("ceh2b_out", "ceh2b_out@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH2B-OUT")
        pc = self._pc_user("ceh2b_out_pc", spec="Computer Engineering")
        client = Client()
        client.force_login(pc)
        self.assertEqual(client.get(self._detail_url(cdp.pk)).status_code, 404)

    def test_expanded_ai_section_includes_full_review_not_truncated(self):
        self._course("CEH2B-FULL", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh2b_full", "ceh2b_full@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH2B-FULL")
        long_tail = "ENDMARKER_UNIQUE_FULL_REVIEW_TAIL_XYZ"
        long_body = "A" * 400 + long_tail
        CDPAIReviewJob.objects.create(
            cdp_document=cdp,
            requested_by=owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.COMPLETED,
            output_json=creator_review_v3_ok(),
            full_review_text=long_body,
        )
        summary = build_course_evidence_ai_summary(cdp)
        self.assertTrue(summary.cdp_card.detail_blocks)
        self.assertIn(long_tail, summary.cdp_card.detail_blocks[0].body)
        self.assertNotIn("…", summary.cdp_card.detail_blocks[0].body)
        html = self._su_detail_html(cdp)
        self.assertIn("click to expand full reviews", html)
        self.assertIn(long_tail, html)

    def test_cdp_ai_card_finds_completed_job_on_same_term_sibling_cdp(self):
        """AI often runs on Submitted CDP row; CEH pack may be a different approved row."""
        self._course("CEH2B-SIB", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh2b_sib", "ceh2b_sib@t.invalid", "pass")
        submitted = CDPDocument.objects.create(
            owner=owner,
            course_code="CEH2B-SIB",
            course_title="Sibling CDP",
            semester="Spring",
            academic_year="2025-26",
            status="SUBMITTED",
            revision=1,
            data=default_cdp_data(),
        )
        approved = self._approved_cdp(owner, code="CEH2B-SIB", semester="Spring", year="2025-26")
        CDPAIReviewJob.objects.create(
            cdp_document=submitted,
            requested_by=owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.COMPLETED,
            output_json=creator_review_v3_ok(),
            full_review_text="Stored on submitted row.",
        )
        html = self._su_detail_html(approved)
        self.assertIn("Stored on submitted row.", html)
        self.assertIn("Creator review (same course", html)
        summary = build_course_evidence_ai_summary(approved)
        self.assertTrue(summary.cdp_card.available)
        self.assertIn("Stored on submitted row.", summary.cdp_card.detail_blocks[0].body)

    def test_assurance_score_unchanged_with_ai_summary(self):
        self._course("CEH2B-SCR", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        owner = User.objects.create_user("ceh2b_scr", "ceh2b_scr@t.invalid", "pass")
        cdp = self._approved_cdp(owner, code="CEH2B-SCR")
        self._exam_approved(owner, cdp, template_used_for="MID")
        pack = build_course_evidence_pack(cdp)
        self.assertEqual(pack.assurance_score, 50)
        html = self._su_detail_html(cdp)
        self.assertIn("50%", html)
        self.assertIn("AI Evidence Summary", html)
