"""Course Audit CA-3: CC reviewer scoping by delivery branch."""

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Committee, CommitteeMembership, Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.course_audit.models import CourseAuditRequest
from apps.course_audit.services import send_to_cc
from apps.course_audit.ui_helpers import cc_users_for_audit
from apps.workflows.models import Task, WorkflowInstance

User = get_user_model()


class CourseAuditCcBranchScopingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.lecturer_role = Role.objects.create(key="LECTURER_CA3", name="Lecturer")
        cls.pc_role = Role.objects.create(key="PROGRAM_COORDINATOR_CA3", name="Program Coordinator")

        cls.muscat_committee = Committee.objects.create(
            name="Curriculum Committee",
            scope_level="UNIT",
            branch="MUSCAT",
            unit="EECE",
            department="",
            active=True,
        )
        cls.sohar_committee = Committee.objects.create(
            name="Curriculum Committee",
            scope_level="UNIT",
            branch="SOHAR",
            unit="EECE",
            department="",
            active=True,
        )

        cls.creator = User.objects.create_user(
            username="ca3_creator",
            email="ca3.creator@example.com",
            password="pass-ca3",
            first_name="Creator",
            last_name="Sohar",
        )
        cls.muscat_cc = User.objects.create_user(
            username="ca3_muscat_cc",
            email="ca3.muscat.cc@example.com",
            password="pass-ca3",
            first_name="Muscat",
            last_name="CC",
        )
        cls.sohar_cc = User.objects.create_user(
            username="ca3_sohar_cc",
            email="ca3.sohar.cc@example.com",
            password="pass-ca3",
            first_name="Sohar",
            last_name="CC",
        )
        cls.pc = User.objects.create_user(
            username="ca3_pc",
            email="ca3.pc@example.com",
            password="pass-ca3",
            first_name="Program",
            last_name="Coordinator",
        )

        StaffProfile.objects.create(
            user=cls.creator,
            name="Creator Sohar",
            email=cls.creator.email,
            role=cls.lecturer_role,
            branch="Sohar",
            unit="EECE",
        )
        muscat_cc_profile = StaffProfile.objects.create(
            user=cls.muscat_cc,
            name="Muscat CC",
            email=cls.muscat_cc.email,
            branch="MUSCAT",
            unit="EECE",
        )
        sohar_cc_profile = StaffProfile.objects.create(
            user=cls.sohar_cc,
            name="Sohar CC",
            email=cls.sohar_cc.email,
            branch="SOHAR",
            unit="EECE",
        )
        StaffProfile.objects.create(
            user=cls.pc,
            name="Program Coordinator",
            email=cls.pc.email,
            role=cls.pc_role,
            branch="MUSCAT",
            unit="EECE",
        )
        CommitteeMembership.objects.create(
            committee=cls.muscat_committee,
            staff_profile=muscat_cc_profile,
            role="MEMBER",
        )
        CommitteeMembership.objects.create(
            committee=cls.sohar_committee,
            staff_profile=sohar_cc_profile,
            role="MEMBER",
        )

        cls.course = Course.objects.create(
            code="CA3EE100",
            title="CC Branch Scoping",
            unit="EECE",
            active=True,
        )
        cls.cdp_muscat = CDPDocument.objects.create(
            owner=cls.creator,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            branch=UtasBranch.MUSCAT,
            data={"faculty": [{"name": "Creator", "email": cls.creator.email}]},
        )
        cls.cdp_branchless = CDPDocument.objects.create(
            owner=cls.creator,
            course_code="CA3EE101",
            course_title="Branchless CDP",
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            branch="",
            data={"faculty": [{"name": "Creator", "email": cls.creator.email}]},
        )

    def _login(self, user):
        self.client.login(username=user.username, password="pass-ca3")

    def _make_request(
        self,
        *,
        branch="",
        cdp=None,
        status="IN_PROGRESS",
    ) -> CourseAuditRequest:
        cdp = cdp if cdp is not None else self.cdp_muscat
        workflow = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": self.course.code, "cdp_document_id": cdp.id},
            created_by=self.creator,
        )
        return CourseAuditRequest.objects.create(
            workflow=workflow,
            course=self.course,
            cdp_document=cdp,
            branch=branch,
            created_by=self.creator,
            status=status,
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
        )

    def test_request_branch_muscat_overrides_creator_sohar_profile(self):
        req = self._make_request(branch=UtasBranch.MUSCAT)
        users = list(cc_users_for_audit(req))
        self.assertEqual([u.pk for u in users], [self.muscat_cc.pk])
        self.assertNotIn(self.sohar_cc.pk, [u.pk for u in users])

    def test_branch_matching_is_case_insensitive_for_committee(self):
        req = self._make_request(branch=UtasBranch.MUSCAT)
        self.assertEqual(req.audit_delivery_branch_for_scoping(), "Muscat")
        users = list(cc_users_for_audit(req))
        self.assertEqual(users[0].pk, self.muscat_cc.pk)

    def test_cdp_branch_used_when_request_branch_blank(self):
        req = self._make_request(branch="", cdp=self.cdp_muscat)
        self.assertEqual(req.audit_delivery_branch_for_scoping(), "Muscat")
        users = list(cc_users_for_audit(req))
        self.assertEqual([u.pk for u in users], [self.muscat_cc.pk])

    def test_creator_profile_branch_fallback_when_no_delivery_branch(self):
        legacy_creator = User.objects.create_user(
            username="ca3_legacy_creator",
            email="ca3.legacy@example.com",
            password="pass-ca3",
        )
        StaffProfile.objects.create(
            user=legacy_creator,
            name="Legacy Creator",
            email=legacy_creator.email,
            role=self.lecturer_role,
            branch="MUSCAT",
            unit="EECE",
        )
        workflow = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": self.course.code},
            created_by=legacy_creator,
        )
        req = CourseAuditRequest.objects.create(
            workflow=workflow,
            course=self.course,
            cdp_document=self.cdp_branchless,
            branch="",
            created_by=legacy_creator,
            status="IN_PROGRESS",
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
        )
        self.assertEqual(req.audit_delivery_branch_for_scoping(), "MUSCAT")
        users = list(cc_users_for_audit(req))
        self.assertEqual([u.pk for u in users], [self.muscat_cc.pk])

    def test_empty_state_message_when_no_cc_reviewers_for_delivery_branch(self):
        CommitteeMembership.objects.filter(committee=self.muscat_committee).delete()
        req = self._make_request(branch=UtasBranch.MUSCAT)
        self._login(self.creator)
        response = self.client.get(reverse("course_audit_detail", args=[req.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "No Curriculum Committee reviewers are configured for this unit and delivery branch: Muscat.",
        )
        self.assertNotContains(response, 'name="cc_user"')

    def test_set_cc_reviewer_rejects_out_of_scope_cc(self):
        req = self._make_request(branch=UtasBranch.MUSCAT)
        self._login(self.creator)
        response = self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "set_cc_reviewer", "cc_user": self.sohar_cc.id},
        )
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertIsNone(req.cc_assigned_to_id)

    def test_send_to_cc_creates_cc_review_task_for_scoped_reviewer(self):
        req = self._make_request(branch=UtasBranch.MUSCAT, status="PC_SIGNED")
        req.cc_assigned_to = self.muscat_cc
        req.pc_assigned_to = self.pc
        req.save(update_fields=["cc_assigned_to", "pc_assigned_to", "status"])

        send_to_cc(req, self.pc, self.muscat_cc.id)
        req.refresh_from_db()
        self.assertEqual(req.status, "SENT_TO_CC")
        task = Task.objects.get(workflow=req.workflow, task_type="COURSE_AUDIT_CC_REVIEW_SIGN")
        self.assertEqual(task.assigned_to_id, self.muscat_cc.id)
        self.assertEqual(task.status, "TODO")

    def test_send_to_cc_rejects_out_of_scope_cc(self):
        req = self._make_request(branch=UtasBranch.MUSCAT, status="PC_SIGNED")
        with self.assertRaises(ValueError):
            send_to_cc(req, self.pc, self.sohar_cc.id)

    def test_detail_shows_only_muscat_cc_when_delivery_branch_muscat(self):
        req = self._make_request(branch=UtasBranch.MUSCAT)
        self._login(self.creator)
        response = self.client.get(reverse("course_audit_detail", args=[req.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="%s"' % self.muscat_cc.id, html=False)
        self.assertNotContains(response, "Sohar CC")
