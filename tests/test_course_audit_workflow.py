from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Committee, CommitteeMembership, Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.course_audit.models import CourseAuditRequest
from apps.course_audit.models import CourseAuditUpload
from apps.workflows.models import Task, WorkflowInstance

User = get_user_model()


def _fake_course_audit_upload_corpora(_req):
    ch = {
        "file": "handout.pdf",
        "unit": "page 1",
        "heading": "Test",
        "text": "Synthetic handout text for course audit workflow tests.",
        "captions": [],
        "category": "",
    }
    return ([ch], None, None, None)


class CourseAuditWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.pc_role = Role.objects.create(key="PROGRAM_COORDINATOR", name="Program Coordinator")
        cls.lecturer_role = Role.objects.create(key="LECTURER", name="Lecturer")
        cls.curriculum_committee, _ = Committee.objects.get_or_create(
            name="Curriculum Committee",
            scope_level="UNIT",
            branch="MUSCAT",
            unit="EECE",
            department="",
            defaults={"active": True},
        )

        cls.creator = User.objects.create_user(
            username="ca_creator",
            email="creator@example.com",
            password="pass-course-audit",
            first_name="Course",
            last_name="Coordinator",
        )
        cls.pc = User.objects.create_user(
            username="ca_pc",
            email="pc@example.com",
            password="pass-course-audit",
            first_name="Program",
            last_name="Coordinator",
        )
        cls.cc = User.objects.create_user(
            username="ca_cc",
            email="cc@example.com",
            password="pass-course-audit",
            first_name="Curriculum",
            last_name="Committee",
        )
        cls.other = User.objects.create_user(
            username="ca_other",
            email="other@example.com",
            password="pass-course-audit",
            first_name="Other",
            last_name="Staff",
        )

        StaffProfile.objects.create(
            user=cls.creator,
            name="Course Coordinator",
            email=cls.creator.email,
            role=cls.lecturer_role,
            branch="MUSCAT",
            unit="EECE",
            specialization="Computer Engineering",
        )
        StaffProfile.objects.create(
            user=cls.pc,
            name="Program Coordinator",
            email=cls.pc.email,
            role=cls.pc_role,
            branch="MUSCAT",
            unit="EECE",
            specialization="Computer Engineering",
        )
        StaffProfile.objects.create(
            user=cls.cc,
            name="Curriculum Committee",
            email=cls.cc.email,
            branch="MUSCAT",
            unit="EECE",
            specialization="Computer Engineering",
        )
        cls.cc_profile = StaffProfile.objects.get(user=cls.cc)
        CommitteeMembership.objects.create(
            committee=cls.curriculum_committee,
            staff_profile=cls.cc_profile,
            role="MEMBER",
        )
        cls.other_profile = StaffProfile.objects.create(
            user=cls.other,
            name="Other Staff",
            email=cls.other.email,
            branch="MUSCAT",
            unit="EECE",
            specialization="Computer Engineering",
        )

        cls.course = Course.objects.create(
            code="EGCO4555",
            title="Course Audit Workflow",
            unit="EECE",
            active=True,
        )
        cls.creator_cdp = CDPDocument.objects.create(
            owner=cls.creator,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            branch=UtasBranch.MUSCAT,
            data={"faculty": [{"name": "Course Coordinator", "email": cls.creator.email}]},
        )
        cls.other_cdp = CDPDocument.objects.create(
            owner=cls.other,
            course_code="EGCO4666",
            course_title="Someone Else Course",
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            branch=UtasBranch.MUSCAT,
            data={"faculty": [{"name": "Other Staff", "email": cls.other.email}]},
        )

    def _login(self, user):
        self.client.login(username=user.username, password="pass-course-audit")

    def _signature_file(self):
        return SimpleUploadedFile("sig.png", b"fake-signature-bytes-1234567890", content_type="image/png")

    def _handout_file(self):
        return SimpleUploadedFile("handout.pdf", b"%PDF-1.4 fake", content_type="application/pdf")

    def _make_request(self, *, status="AI_AUDITED"):
        workflow = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": self.course.code, "cdp_document_id": self.creator_cdp.id},
            created_by=self.creator,
        )
        return CourseAuditRequest.objects.create(
            workflow=workflow,
            course=self.course,
            cdp_document=self.creator_cdp,
            created_by=self.creator,
            status=status,
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
            audit_result_json={"overall_summary": "OK"},
        )

    def test_staff_with_profile_can_access_course_audit_module(self):
        self._login(self.creator)
        response = self.client.get(reverse("course_audit_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Course Audit")

    def test_create_page_shows_only_users_own_approved_cdps(self):
        self._login(self.creator)
        response = self.client.get(reverse("course_audit_create"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.creator_cdp.course_code)
        self.assertNotContains(response, self.other_cdp.course_code)
        self.assertNotContains(response, 'name="lecturer_id"', html=False)

    def test_creator_can_start_course_audit_from_own_approved_cdp(self):
        self._login(self.creator)
        response = self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.creator_cdp.pk},
        )
        self.assertEqual(response.status_code, 302)
        req = CourseAuditRequest.objects.get(created_by=self.creator)
        self.assertEqual(req.cdp_document_id, self.creator_cdp.id)
        self.assertEqual(req.course_id, self.course.id)
        self.assertEqual(req.status, "DRAFT")

    def test_creator_owner_pc_cc_workflow_completes(self):
        req = self._make_request(status="IN_PROGRESS")

        self._login(self.creator)
        upload = self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "upload_THEORY_CURRENT", "file": self._handout_file()},
        )
        self.assertEqual(upload.status_code, 302)

        set_cc = self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "set_cc_reviewer", "cc_user": self.cc.id},
        )
        self.assertEqual(set_cc.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.cc_assigned_to_id, self.cc.id)

        owner_sign = self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "owner_sign", "signature": self._signature_file()},
        )
        self.assertEqual(owner_sign.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, "OWNER_SIGNED")
        self.assertEqual(req.lecturer_signed_by_id, self.creator.id)

        send_pc = self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "send_pc", "pc_user": self.pc.id},
        )
        self.assertEqual(send_pc.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, "SENT_TO_PC")
        self.assertEqual(req.pc_assigned_to_id, self.pc.id)

        pc_task = Task.objects.get(workflow=req.workflow, task_type="COURSE_AUDIT_PC_REVIEW_SIGN")

        self.client.logout()
        self._login(self.pc)
        task_redirect = self.client.get(reverse("task_detail", args=[pc_task.id]))
        self.assertEqual(task_redirect.status_code, 302)
        self.assertIn(reverse("course_audit_from_task", kwargs={"task_id": pc_task.id}), task_redirect.url)

        from unittest.mock import patch

        from apps.course_audit.tasks import run_course_audit_ai_job

        minimal_ai = {
            "overall_summary": "OK",
            "pc_review": [
                {
                    "criterion": "coverage_vs_outcomes",
                    "rating": "meet",
                    "remarks": "ok",
                    "evidence": "handout",
                },
            ],
            "cc_review": [
                {
                    "criterion": "template_utilized",
                    "yes_no": "yes",
                    "remarks": "ok",
                    "evidence": "template",
                },
            ],
        }
        pipe_bundle = {
            "schema_version": "course_audit_direct_review_bundle_v1",
            "model_used": "gpt-test",
            "source_packet_summary": {},
        }

        def fake_direct(_ca_req, _user, *, correlation_id="", call_json=None):
            return minimal_ai, pipe_bundle, "gpt-test"

        class _AsyncResult:
            id = "workflow-test-celery"

        def _immediate(job_pk):
            run_course_audit_ai_job(int(job_pk))
            return _AsyncResult()

        with patch(
            "apps.course_audit.services.load_upload_corpora",
            side_effect=_fake_course_audit_upload_corpora,
        ), patch(
            "apps.course_audit.services.execute_course_audit_direct_pipeline",
            side_effect=fake_direct,
        ), patch(
            "apps.course_audit.views.run_course_audit_ai_job.delay",
            side_effect=_immediate,
        ):
            with self.settings(OPENAI_API_KEY="sk-test-workflow"):
                run_ai = self.client.post(reverse("course_audit_detail", args=[req.id]), {"action": "run_ai"})
            self.assertEqual(run_ai.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, "AI_AUDITED")
        self.assertTrue(bool(req.audit_result_json))

        save_pc = self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "pc_save_review", "pc_rating_0": "Meet", "pc_remarks_0": "edited", "pc_evidence_0": "e"},
        )
        self.assertEqual(save_pc.status_code, 302)

        pc_sign = self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "pc_sign", "signature": self._signature_file()},
        )
        self.assertEqual(pc_sign.status_code, 302)
        req.refresh_from_db()
        pc_task.refresh_from_db()
        self.assertEqual(req.status, "PC_SIGNED")
        self.assertEqual(req.pc_signed_by_id, self.pc.id)
        self.assertEqual(pc_task.status, "DONE")

        send_cc = self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "pc_send_cc"},
        )
        self.assertEqual(send_cc.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, "SENT_TO_CC")
        self.assertEqual(req.cc_assigned_to_id, self.cc.id)

        cc_task = Task.objects.get(workflow=req.workflow, task_type="COURSE_AUDIT_CC_REVIEW_SIGN")
        self.client.logout()
        self._login(self.cc)
        save_cc = self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "cc_save_review", "cc_yesno_0": "Yes", "cc_remarks_0": "r", "cc_evidence_0": "e"},
        )
        self.assertEqual(save_cc.status_code, 302)
        cc_sign = self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "cc_sign", "signature": self._signature_file()},
        )
        self.assertEqual(cc_sign.status_code, 302)
        req.refresh_from_db()
        cc_task.refresh_from_db()
        req.workflow.refresh_from_db()
        self.assertEqual(req.status, "COMPLETED")
        self.assertEqual(req.cc_signed_by_id, self.cc.id)
        self.assertEqual(cc_task.status, "DONE")
        self.assertEqual(req.workflow.status, "COMPLETED")

    def test_send_to_cc_shows_only_curriculum_committee_members(self):
        req = self._make_request(status="IN_PROGRESS")
        req.cc_assigned_to = self.cc
        req.pc_assigned_to = self.pc
        req.audit_result_json = {"overall_summary": "OK", "pc_review": [], "cc_review": []}
        req.pc_review_override_json = {}
        req.cc_review_override_json = {}
        req.status = "PC_SIGNED"
        req.save()
        self._login(self.creator)

        response = self.client.get(reverse("course_audit_detail", args=[req.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Curriculum Committee")
        self.assertNotContains(response, "Other Staff")

        self.assertNotContains(response, "Other Staff")

    def test_send_to_cc_uses_unit_level_curriculum_committee_only(self):
        other_unit_committee = Committee.objects.create(
            name="Curriculum Committee",
            scope_level="UNIT",
            branch="MUSCAT",
            unit="MCE",
            department="",
            active=True,
        )
        outsider_cc = User.objects.create_user(
            username="ca_other_cc",
            email="other-cc@example.com",
            password="pass-course-audit",
        )
        outsider_profile = StaffProfile.objects.create(
            user=outsider_cc,
            name="Other Unit CC",
            email=outsider_cc.email,
            branch="MUSCAT",
            unit="MCE",
        )
        CommitteeMembership.objects.create(
            committee=other_unit_committee,
            staff_profile=outsider_profile,
            role="MEMBER",
        )

        req = self._make_request(status="IN_PROGRESS")
        self._login(self.creator)
        response = self.client.get(reverse("course_audit_detail", args=[req.id]))

        self.assertContains(response, "Curriculum Committee")
        self.assertNotContains(response, "Other Unit CC")

    def test_send_to_cc_accepts_long_form_unit_committee_name(self):
        CommitteeMembership.objects.all().delete()
        self.curriculum_committee.unit = "Electrical & Electronics Engineering"
        self.curriculum_committee.save(update_fields=["unit"])
        CommitteeMembership.objects.create(
            committee=self.curriculum_committee,
            staff_profile=self.cc_profile,
            role="MEMBER",
        )

        req = self._make_request(status="IN_PROGRESS")
        self._login(self.creator)
        response = self.client.get(reverse("course_audit_detail", args=[req.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Curriculum Committee")
        self.assertContains(response, 'value="%s"' % self.cc.id, html=False)
        self.assertContains(response, "Curriculum Committee")

    def test_course_audit_list_shows_only_creator_and_assignees(self):
        req = self._make_request(status="IN_PROGRESS")

        self._login(self.creator)
        self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "upload_THEORY_CURRENT", "file": self._handout_file()},
        )
        self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "set_cc_reviewer", "cc_user": self.cc.id},
        )
        self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "owner_sign", "signature": self._signature_file()},
        )
        self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "send_pc", "pc_user": self.pc.id},
        )

        self.client.logout()
        self._login(self.pc)
        response = self.client.get(reverse("course_audit_list"))
        self.assertContains(response, self.course.code)

        self.client.logout()
        self._login(self.other)
        response = self.client.get(reverse("course_audit_list"))
        self.assertNotContains(response, self.course.code)


class CourseAuditPcBranchDelegationTests(TestCase):
    """ROLE-H2-1C: branch-scoped PC selection and Deputy PC delegation."""

    @classmethod
    def setUpTestData(cls):
        cls.pc_role = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )[0]
        cls.deputy_role = Role.objects.get_or_create(
            key="DEPUTY_PC", defaults={"name": "Deputy Program Coordinator"}
        )[0]
        cls.lecturer_role = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )[0]

        cls.creator = User.objects.create_user(
            username="ca_pcscope_creator",
            email="ca.pcscope.creator@example.com",
            password="pass-pcscope",
        )
        cls.muscat_pc = User.objects.create_user(
            username="ca_pcscope_muscat_pc",
            email="ca.pcscope.muscat.pc@example.com",
            password="pass-pcscope",
        )
        cls.other_muscat_pc = User.objects.create_user(
            username="ca_pcscope_other_pc",
            email="ca.pcscope.other.pc@example.com",
            password="pass-pcscope",
        )
        cls.sohar_pc = User.objects.create_user(
            username="ca_pcscope_sohar_pc",
            email="ca.pcscope.sohar.pc@example.com",
            password="pass-pcscope",
        )
        cls.muscat_deputy = User.objects.create_user(
            username="ca_pcscope_muscat_deputy",
            email="ca.pcscope.muscat.deputy@example.com",
            password="pass-pcscope",
        )
        cls.sohar_deputy = User.objects.create_user(
            username="ca_pcscope_sohar_deputy",
            email="ca.pcscope.sohar.deputy@example.com",
            password="pass-pcscope",
        )
        cls.unassigned_deputy = User.objects.create_user(
            username="ca_pcscope_unassigned_deputy",
            email="ca.pcscope.unassigned.deputy@example.com",
            password="pass-pcscope",
        )

        spec = "Computer Engineering"
        unit = "EECE"
        for user, role, branch in (
            (cls.creator, cls.lecturer_role, UtasBranch.MUSCAT),
            (cls.muscat_pc, cls.pc_role, UtasBranch.MUSCAT),
            (cls.other_muscat_pc, cls.pc_role, UtasBranch.MUSCAT),
            (cls.sohar_pc, cls.pc_role, UtasBranch.SOHAR),
            (cls.muscat_deputy, cls.deputy_role, UtasBranch.MUSCAT),
            (cls.sohar_deputy, cls.deputy_role, UtasBranch.SOHAR),
            (cls.unassigned_deputy, cls.deputy_role, UtasBranch.MUSCAT),
        ):
            StaffProfile.objects.create(
                user=user,
                name=user.username,
                email=user.email,
                role=role,
                branch=branch,
                unit=unit,
                specialization=spec,
            )

        cls.course = Course.objects.create(
            code="CAPC101",
            title="PC Scope Course",
            unit=unit,
            specialization=spec,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.cdp = CDPDocument.objects.create(
            owner=cls.creator,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="2",
            academic_year="2025-26",
            status="APPROVED",
            branch=UtasBranch.MUSCAT,
            data={"faculty": [{"name": "Creator", "email": cls.creator.email}]},
        )

    def _login(self, user):
        self.client.login(username=user.username, password="pass-pcscope")

    def _signature_file(self):
        return SimpleUploadedFile("sig.png", b"fake-signature-bytes-1234567890", content_type="image/png")

    def _handout_file(self):
        return SimpleUploadedFile("handout.pdf", b"%PDF-1.4 fake", content_type="application/pdf")

    def _prepare_owner_signed_request(self):
        workflow = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": self.course.code},
            created_by=self.creator,
        )
        req = CourseAuditRequest.objects.create(
            workflow=workflow,
            course=self.course,
            cdp_document=self.cdp,
            branch=UtasBranch.MUSCAT,
            created_by=self.creator,
            status="OWNER_SIGNED",
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
            audit_result_json={"overall_summary": "OK", "pc_review": [], "cc_review": []},
        )
        from apps.artifacts.models import Artifact

        art = Artifact.objects.create(
            artifact_type="COURSE_AUDIT_UPLOAD",
            workflow=req.workflow,
            uploaded_by=self.creator,
            file=self._handout_file(),
            original_name="handout.pdf",
        )
        CourseAuditUpload.objects.create(
            request=req,
            bucket="THEORY_CURRENT",
            artifact=art,
            uploaded_by=self.creator,
        )
        sig_art = Artifact.objects.create(
            artifact_type="COURSE_AUDIT_OWNER_SIGNATURE",
            workflow=req.workflow,
            uploaded_by=self.creator,
            file=self._signature_file(),
            original_name="sig.png",
        )
        req.lecturer_signature_artifact = sig_art
        req.lecturer_signed_by = self.creator
        req.save(update_fields=["lecturer_signature_artifact", "lecturer_signed_by"])
        cc = User.objects.create_user(
            username="ca_pcscope_cc",
            email="ca.pcscope.cc@example.com",
            password="pass-pcscope",
        )
        cc_profile = StaffProfile.objects.create(
            user=cc,
            name="CC Member",
            email=cc.email,
            branch=UtasBranch.MUSCAT,
            unit="EECE",
        )
        committee = Committee.objects.get_or_create(
            name="Curriculum Committee",
            scope_level="UNIT",
            branch="MUSCAT",
            unit="EECE",
            department="",
            defaults={"active": True},
        )[0]
        CommitteeMembership.objects.create(
            committee=committee,
            staff_profile=cc_profile,
            role="MEMBER",
        )
        req.cc_assigned_to = cc
        req.save(update_fields=["cc_assigned_to"])
        return req

    def _send_to_pc(self, req, pc_user):
        self._login(self.creator)
        return self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "send_pc", "pc_user": pc_user.id},
        )

    def test_owner_pc_dropdown_excludes_cross_branch_pc(self):
        req = self._prepare_owner_signed_request()
        self._login(self.creator)
        response = self.client.get(reverse("course_audit_detail", args=[req.id]))
        self.assertContains(response, self.muscat_pc.username)
        self.assertNotContains(response, self.sohar_pc.username)

    def test_send_to_pc_rejects_cross_branch_pc_post(self):
        req = self._prepare_owner_signed_request()
        prev_status = req.status
        response = self._send_to_pc(req, self.sohar_pc)
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, prev_status)
        self.assertIsNone(req.pc_assigned_to_id)

    def test_send_to_pc_accepts_same_branch_scoped_pc(self):
        req = self._prepare_owner_signed_request()
        response = self._send_to_pc(req, self.muscat_pc)
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, "SENT_TO_PC")
        self.assertEqual(req.pc_assigned_to_id, self.muscat_pc.id)

    def test_assigned_pc_sees_deputy_delegation_control(self):
        req = self._prepare_owner_signed_request()
        self._send_to_pc(req, self.muscat_pc)
        self._login(self.muscat_pc)
        response = self.client.get(reverse("course_audit_detail", args=[req.id]))
        self.assertContains(response, "Delegate this Program Coordinator review")
        self.assertContains(response, "Assign Deputy PC")

    def test_non_assigned_pc_does_not_see_delegation_control(self):
        req = self._prepare_owner_signed_request()
        self._send_to_pc(req, self.muscat_pc)
        self._login(self.other_muscat_pc)
        response = self.client.get(reverse("course_audit_detail", args=[req.id]))
        self.assertEqual(response.status_code, 403)

    def test_assigned_pc_can_assign_same_branch_deputy_pc(self):
        req = self._prepare_owner_signed_request()
        self._send_to_pc(req, self.muscat_pc)
        self._login(self.muscat_pc)
        response = self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "assign_deputy_pc", "deputy_pc_user": self.muscat_deputy.id},
        )
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.pc_assigned_to_id, self.muscat_deputy.id)

    def test_assigned_pc_cannot_assign_cross_branch_deputy_pc(self):
        req = self._prepare_owner_signed_request()
        self._send_to_pc(req, self.muscat_pc)
        self._login(self.muscat_pc)
        response = self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "assign_deputy_pc", "deputy_pc_user": self.sohar_deputy.id},
        )
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.pc_assigned_to_id, self.muscat_pc.id)

    def test_assigned_pc_cannot_assign_lecturer_as_deputy_pc(self):
        req = self._prepare_owner_signed_request()
        self._send_to_pc(req, self.muscat_pc)
        self._login(self.muscat_pc)
        response = self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "assign_deputy_pc", "deputy_pc_user": self.creator.id},
        )
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.pc_assigned_to_id, self.muscat_pc.id)

    def test_delegated_deputy_pc_can_access_pc_stage(self):
        req = self._prepare_owner_signed_request()
        self._send_to_pc(req, self.muscat_pc)
        self._login(self.muscat_pc)
        self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "assign_deputy_pc", "deputy_pc_user": self.muscat_deputy.id},
        )
        self.client.logout()
        self._login(self.muscat_deputy)
        response = self.client.get(reverse("course_audit_detail", args=[req.id]))
        self.assertContains(response, "Program Coordinator signature")

    def test_unassigned_deputy_pc_cannot_access_pc_stage(self):
        req = self._prepare_owner_signed_request()
        self._send_to_pc(req, self.muscat_pc)
        self._login(self.unassigned_deputy)
        response = self.client.get(reverse("course_audit_detail", args=[req.id]))
        self.assertEqual(response.status_code, 403)

    def test_other_pc_cannot_act_after_deputy_pc_assigned(self):
        req = self._prepare_owner_signed_request()
        self._send_to_pc(req, self.muscat_pc)
        self._login(self.muscat_pc)
        self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "assign_deputy_pc", "deputy_pc_user": self.muscat_deputy.id},
        )
        self.client.logout()
        self._login(self.other_muscat_pc)
        response = self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "pc_save_review"},
        )
        self.assertEqual(response.status_code, 403)

    def test_open_pc_task_reassigned_to_deputy_pc(self):
        req = self._prepare_owner_signed_request()
        self._send_to_pc(req, self.muscat_pc)
        task = Task.objects.get(workflow=req.workflow, task_type="COURSE_AUDIT_PC_REVIEW_SIGN", status="TODO")
        self._login(self.muscat_pc)
        self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "assign_deputy_pc", "deputy_pc_user": self.muscat_deputy.id},
        )
        task.refresh_from_db()
        self.assertEqual(task.assigned_to_id, self.muscat_deputy.id)

    def test_deputy_pc_reassignment_writes_audit_log(self):
        from apps.workflows.models import AuditLog

        req = self._prepare_owner_signed_request()
        self._send_to_pc(req, self.muscat_pc)
        self._login(self.muscat_pc)
        self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "assign_deputy_pc", "deputy_pc_user": self.muscat_deputy.id},
        )
        log = AuditLog.objects.filter(
            entity_type="CourseAuditRequest",
            entity_id=req.id,
            action="COURSE_AUDIT_PC_APPROVER_REASSIGNED",
        ).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.after.get("selected_user_id"), self.muscat_deputy.id)
        self.assertEqual(log.after.get("selected_role"), "DEPUTY_PC")


class CourseAuditPcInitiatorDeputyRoutingTests(CourseAuditPcBranchDelegationTests):
    """PC-INIT-H1B: Deputy PC routing when scoped PC is Course Audit owner."""

    def _prepare_owner_signed_request(self, *, created_by=None):
        owner = created_by or self.creator
        workflow = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": self.course.code},
            created_by=owner,
        )
        req = CourseAuditRequest.objects.create(
            workflow=workflow,
            course=self.course,
            cdp_document=self.cdp,
            branch=UtasBranch.MUSCAT,
            created_by=owner,
            status="OWNER_SIGNED",
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
            audit_result_json={"overall_summary": "OK", "pc_review": [], "cc_review": []},
        )
        from apps.artifacts.models import Artifact

        art = Artifact.objects.create(
            artifact_type="COURSE_AUDIT_UPLOAD",
            workflow=req.workflow,
            uploaded_by=owner,
            file=self._handout_file(),
            original_name="handout.pdf",
        )
        CourseAuditUpload.objects.create(
            request=req,
            bucket="THEORY_CURRENT",
            artifact=art,
            uploaded_by=owner,
        )
        sig_art = Artifact.objects.create(
            artifact_type="COURSE_AUDIT_OWNER_SIGNATURE",
            workflow=req.workflow,
            uploaded_by=owner,
            file=self._signature_file(),
            original_name="sig.png",
        )
        req.lecturer_signature_artifact = sig_art
        req.lecturer_signed_by = owner
        req.save(update_fields=["lecturer_signature_artifact", "lecturer_signed_by"])
        cc = User.objects.create_user(
            username=f"ca_pcscope_cc_{owner.username}",
            email=f"ca.pcscope.cc.{owner.username}@example.com",
            password="pass-pcscope",
        )
        cc_profile = StaffProfile.objects.create(
            user=cc,
            name="CC Member",
            email=cc.email,
            branch=UtasBranch.MUSCAT,
            unit="EECE",
        )
        committee = Committee.objects.get_or_create(
            name="Curriculum Committee",
            scope_level="UNIT",
            branch="MUSCAT",
            unit="EECE",
            department="",
            defaults={"active": True},
        )[0]
        CommitteeMembership.objects.create(
            committee=committee,
            staff_profile=cc_profile,
            role="MEMBER",
        )
        req.cc_assigned_to = cc
        req.save(update_fields=["cc_assigned_to"])
        return req

    def _send_to_pc(self, req, pc_user, *, login_user=None):
        self._login(login_user or req.created_by)
        return self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "send_pc", "pc_user": pc_user.id},
        )

    def _pc_options(self, req, user):
        import re

        self._login(user)
        response = self.client.get(reverse("course_audit_detail", args=[req.id]))
        match = re.search(
            r'<select[^>]*id="id-pc-user"[^>]*>(.*?)</select>',
            response.content.decode(),
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        return match.group(1)

    def test_normal_owner_still_sees_scoped_pc_candidates(self):
        req = self._prepare_owner_signed_request()
        options = self._pc_options(req, self.creator)
        self.assertIn(self.muscat_pc.username, options)
        self.assertNotIn(self.sohar_pc.username, options)

    def test_pc_owner_does_not_see_self_in_send_to_pc(self):
        req = self._prepare_owner_signed_request(created_by=self.muscat_pc)
        options = self._pc_options(req, self.muscat_pc)
        self.assertNotIn(self.muscat_pc.username, options)
        self.assertIn(self.muscat_deputy.username, options)

    def test_pc_owner_does_not_see_other_program_coordinators(self):
        req = self._prepare_owner_signed_request(created_by=self.muscat_pc)
        options = self._pc_options(req, self.muscat_pc)
        self.assertNotIn(self.other_muscat_pc.username, options)

    def test_pc_owner_shows_deputy_helper_text(self):
        req = self._prepare_owner_signed_request(created_by=self.muscat_pc)
        self._login(self.muscat_pc)
        response = self.client.get(reverse("course_audit_detail", args=[req.id]))
        self.assertContains(response, "Because you are the Program Coordinator for this course audit")

    def test_pc_owner_can_send_to_scoped_deputy(self):
        req = self._prepare_owner_signed_request(created_by=self.muscat_pc)
        response = self._send_to_pc(req, self.muscat_deputy)
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, "SENT_TO_PC")
        self.assertEqual(req.pc_assigned_to_id, self.muscat_deputy.id)

    def test_send_to_pc_task_assigned_to_deputy(self):
        req = self._prepare_owner_signed_request(created_by=self.muscat_pc)
        self._send_to_pc(req, self.muscat_deputy)
        task = Task.objects.get(
            workflow=req.workflow,
            task_type="COURSE_AUDIT_PC_REVIEW_SIGN",
            status="TODO",
        )
        self.assertEqual(task.assigned_to_id, self.muscat_deputy.id)

    def test_assigned_deputy_can_access_pc_stage(self):
        req = self._prepare_owner_signed_request(created_by=self.muscat_pc)
        self._send_to_pc(req, self.muscat_deputy)
        self._login(self.muscat_deputy)
        response = self.client.get(reverse("course_audit_detail", args=[req.id]))
        self.assertContains(response, "Program Coordinator signature")

    def test_pc_owner_cannot_post_self(self):
        req = self._prepare_owner_signed_request(created_by=self.muscat_pc)
        prev_status = req.status
        self._send_to_pc(req, self.muscat_pc)
        req.refresh_from_db()
        self.assertEqual(req.status, prev_status)
        self.assertIsNone(req.pc_assigned_to_id)

    def test_pc_owner_cannot_post_other_program_coordinator(self):
        req = self._prepare_owner_signed_request(created_by=self.muscat_pc)
        prev_status = req.status
        self._send_to_pc(req, self.other_muscat_pc)
        req.refresh_from_db()
        self.assertEqual(req.status, prev_status)
        self.assertIsNone(req.pc_assigned_to_id)

    def test_pc_owner_cannot_post_cross_branch_deputy(self):
        req = self._prepare_owner_signed_request(created_by=self.muscat_pc)
        prev_status = req.status
        self._send_to_pc(req, self.sohar_deputy)
        req.refresh_from_db()
        self.assertEqual(req.status, prev_status)
        self.assertIsNone(req.pc_assigned_to_id)

    def test_pc_owner_cannot_post_wrong_unit_deputy(self):
        wrong_unit_deputy = User.objects.create_user(
            username="ca_pc_wrong_unit_deputy",
            email="ca.pc.wrong.unit.deputy@example.com",
            password="pass-pcscope",
        )
        StaffProfile.objects.create(
            user=wrong_unit_deputy,
            name=wrong_unit_deputy.username,
            email=wrong_unit_deputy.email,
            role=self.deputy_role,
            branch=UtasBranch.MUSCAT,
            unit="Other Unit",
            specialization="Computer Engineering",
        )
        req = self._prepare_owner_signed_request(created_by=self.muscat_pc)
        prev_status = req.status
        self._send_to_pc(req, wrong_unit_deputy)
        req.refresh_from_db()
        self.assertEqual(req.status, prev_status)
        self.assertIsNone(req.pc_assigned_to_id)

    def test_pc_owner_cannot_post_wrong_specialization_deputy(self):
        wrong_spec_deputy = User.objects.create_user(
            username="ca_pc_wrong_spec_deputy",
            email="ca.pc.wrong.spec.deputy@example.com",
            password="pass-pcscope",
        )
        StaffProfile.objects.create(
            user=wrong_spec_deputy,
            name=wrong_spec_deputy.username,
            email=wrong_spec_deputy.email,
            role=self.deputy_role,
            branch=UtasBranch.MUSCAT,
            unit="EECE",
            specialization="Software Engineering",
        )
        req = self._prepare_owner_signed_request(created_by=self.muscat_pc)
        prev_status = req.status
        self._send_to_pc(req, wrong_spec_deputy)
        req.refresh_from_db()
        self.assertEqual(req.status, prev_status)
        self.assertIsNone(req.pc_assigned_to_id)

    def test_pc_owner_without_deputy_blocks_send_with_setup_message(self):
        solo_pc = User.objects.create_user(
            username="ca_pc_solo_owner",
            email="ca.pc.solo.owner@example.com",
            password="pass-pcscope",
        )
        StaffProfile.objects.create(
            user=solo_pc,
            name=solo_pc.username,
            email=solo_pc.email,
            role=self.pc_role,
            branch=UtasBranch.MUSCAT,
            unit="EECE",
            specialization="Mechanical Engineering",
        )
        solo_course = Course.objects.create(
            code="CAPCSOLO",
            title="Solo PC Course Audit",
            unit="EECE",
            specialization="Mechanical Engineering",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        solo_cdp = CDPDocument.objects.create(
            owner=solo_pc,
            course_code=solo_course.code,
            course_title=solo_course.title,
            semester="2",
            academic_year="2025-26",
            status="APPROVED",
            branch=UtasBranch.MUSCAT,
            data={"faculty": [{"name": "Solo PC", "email": solo_pc.email}]},
        )
        workflow = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": solo_course.code},
            created_by=solo_pc,
        )
        req = CourseAuditRequest.objects.create(
            workflow=workflow,
            course=solo_course,
            cdp_document=solo_cdp,
            branch=UtasBranch.MUSCAT,
            created_by=solo_pc,
            status="OWNER_SIGNED",
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
            audit_result_json={"overall_summary": "OK", "pc_review": [], "cc_review": []},
        )
        from apps.artifacts.models import Artifact

        art = Artifact.objects.create(
            artifact_type="COURSE_AUDIT_UPLOAD",
            workflow=req.workflow,
            uploaded_by=solo_pc,
            file=self._handout_file(),
            original_name="handout.pdf",
        )
        CourseAuditUpload.objects.create(
            request=req,
            bucket="THEORY_CURRENT",
            artifact=art,
            uploaded_by=solo_pc,
        )
        sig_art = Artifact.objects.create(
            artifact_type="COURSE_AUDIT_OWNER_SIGNATURE",
            workflow=req.workflow,
            uploaded_by=solo_pc,
            file=self._signature_file(),
            original_name="sig.png",
        )
        req.lecturer_signature_artifact = sig_art
        req.lecturer_signed_by = solo_pc
        req.save(update_fields=["lecturer_signature_artifact", "lecturer_signed_by"])
        cc = User.objects.create_user(
            username="ca_pcscope_cc_solo",
            email="ca.pcscope.cc.solo@example.com",
            password="pass-pcscope",
        )
        cc_profile = StaffProfile.objects.create(
            user=cc,
            name="CC Solo",
            email=cc.email,
            branch=UtasBranch.MUSCAT,
            unit="EECE",
        )
        committee = Committee.objects.get_or_create(
            name="Curriculum Committee",
            scope_level="UNIT",
            branch="MUSCAT",
            unit="EECE",
            department="",
            defaults={"active": True},
        )[0]
        CommitteeMembership.objects.create(
            committee=committee,
            staff_profile=cc_profile,
            role="MEMBER",
        )
        req.cc_assigned_to = cc
        req.save(update_fields=["cc_assigned_to"])

        self._login(solo_pc)
        response = self.client.get(reverse("course_audit_detail", args=[req.id]))
        self.assertContains(response, "No Deputy Program Coordinator is available for this specialization")
        self._send_to_pc(req, self.muscat_deputy)
        req.refresh_from_db()
        self.assertEqual(req.status, "OWNER_SIGNED")
        self.assertIsNone(req.pc_assigned_to_id)

    def test_send_to_pc_audit_records_deputy_role(self):
        from apps.workflows.models import AuditLog

        req = self._prepare_owner_signed_request(created_by=self.muscat_pc)
        self._send_to_pc(req, self.muscat_deputy)
        log = AuditLog.objects.filter(
            entity_type="CourseAuditRequest",
            entity_id=req.id,
            action="COURSE_AUDIT_SENT_PC",
        ).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.after.get("selected_user_id"), self.muscat_deputy.id)
        self.assertEqual(log.after.get("selected_role"), "DEPUTY_PC")
        self.assertEqual(log.after.get("pc_assigned_to_id"), self.muscat_deputy.id)

    def test_pc_submitter_assigned_deputy_hides_delegation_ui(self):
        req = self._prepare_owner_signed_request(created_by=self.muscat_pc)
        self._send_to_pc(req, self.muscat_deputy)
        self._login(self.muscat_deputy)
        response = self.client.get(reverse("course_audit_detail", args=[req.id]))
        self.assertNotContains(response, "Assign Deputy PC")

