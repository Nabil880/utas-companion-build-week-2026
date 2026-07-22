import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.cdp_builder.models import CDPDocument, CDPSignOff
from apps.workflows.models import Task, WorkflowInstance


User = get_user_model()

MIN_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
SIGNATURE_POST = {"signature_data": "data:image/png;base64," + MIN_PNG_B64}


class CdpSignoffFlowTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="cdpowner",
            email="cdpowner@example.com",
            password="owner-pass",
        )
        self.additional = User.objects.create_user(
            username="cdpadditional",
            email="cdpadditional@example.com",
            password="additional-pass",
        )
        self.pc = User.objects.create_user(
            username="cdppc",
            email="cdppc@example.com",
            password="pc-pass",
        )

    def test_request_signoff_still_works_after_normal_save_revision_changes(self):
        doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="EGCO2210",
            course_title="Computer Networks",
            semester="Spring",
            academic_year="2025-26",
            status="PREPARER_SIGNED",
            revision=2,
            data={
                "prepared_by": [
                    {
                        "staff_user_id": str(self.additional.id),
                        "staff_name": "Additional Signer",
                        "branch": "Muscat",
                    }
                ]
            },
        )
        CDPSignOff.objects.create(
            cdp_document=doc,
            signoff_key="PREPARED_BY_1",
            assigned_to=self.owner,
            status="SIGNED",
            signed_by=self.owner,
            revision_at_sign=1,
        )

        self.client.login(username="cdpowner", password="owner-pass")
        response = self.client.post(
            reverse("cdp_edit", args=[doc.id]),
            {
                "course_code": doc.course_code,
                "course_title": doc.course_title,
                "academic_year": doc.academic_year,
                "semester_term": "Spring",
                "faculty_json": json.dumps([]),
                "weekly_theory_json": json.dumps([]),
                "weekly_practical_json": json.dumps([]),
                "assessments_theory_json": json.dumps([]),
                "assessments_practical_json": json.dumps([]),
                "prepared_by_json": json.dumps(doc.data["prepared_by"]),
                "request_signoff": "1",
            },
        )

        self.assertEqual(response.status_code, 302)
        doc.refresh_from_db()
        self.assertEqual(doc.status, "IN_SIGNOFF")
        self.assertTrue(
            Task.objects.filter(
                workflow=doc.workflow,
                task_type="CDP_SIGNOFF_PREPARED_BY",
                assigned_to=self.additional,
                status="TODO",
            ).exists()
        )

    def test_pc_rejection_keeps_owner_signature_but_resets_additional_signers(self):
        workflow = WorkflowInstance.objects.create(
            workflow_type="CDP_APPROVAL",
            status="IN_PROGRESS",
            context={"course_code": "EGCO2210", "semester": "Spring"},
            created_by=self.owner,
        )
        doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="EGCO2210",
            course_title="Computer Networks",
            semester="Spring",
            academic_year="2025-26",
            status="SUBMITTED",
            workflow=workflow,
            data={},
        )
        owner_signoff = CDPSignOff.objects.create(
            cdp_document=doc,
            signoff_key="PREPARED_BY_1",
            assigned_to=self.owner,
            status="SIGNED",
            signed_by=self.owner,
        )
        additional_signoff = CDPSignOff.objects.create(
            cdp_document=doc,
            signoff_key="PREPARED_BY_2",
            assigned_to=self.additional,
            status="SIGNED",
            signed_by=self.additional,
        )
        approval_task = Task.objects.create(
            workflow=workflow,
            task_type="CDP_APPROVAL_SIGN",
            title="Approve CDP: EGCO2210",
            status="TODO",
            assigned_to=self.pc,
            payload={"cdp_document_id": doc.id, "signoff_key": "PROGRAM_COORDINATOR_APPROVAL"},
        )
        CDPSignOff.objects.create(
            cdp_document=doc,
            signoff_key="PROGRAM_COORDINATOR_APPROVAL",
            assigned_to=self.pc,
            status="PENDING",
            related_task=approval_task,
        )

        self.client.login(username="cdppc", password="pc-pass")
        response = self.client.post(
            reverse("task_detail", args=[approval_task.id]),
            {"reject": "1", "rejection_reasons": "Please revise section mapping."},
        )

        self.assertEqual(response.status_code, 302)
        doc.refresh_from_db()
        owner_signoff.refresh_from_db()
        additional_signoff.refresh_from_db()
        self.assertEqual(doc.status, "REJECTED")
        self.assertEqual(owner_signoff.status, "SIGNED")
        self.assertEqual(owner_signoff.signed_by, self.owner)
        self.assertEqual(additional_signoff.status, "PENDING")
        self.assertIsNone(additional_signoff.signed_by)


class CdpPcBranchDelegationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from apps.accounts.models import Role, StaffProfile
        from apps.accounts.utas_branches import UtasBranch
        from apps.catalog.models import Course

        cls.pc_role = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )[0]
        cls.deputy_role = Role.objects.get_or_create(
            key="DEPUTY_PC", defaults={"name": "Deputy Program Coordinator"}
        )[0]
        cls.lecturer_role = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )[0]

        cls.owner = User.objects.create_user(
            username="cdp_pcscope_owner",
            email="cdp.pcscope.owner@example.com",
            password="pass-pcscope",
        )
        cls.muscat_pc = User.objects.create_user(
            username="cdp_pcscope_muscat_pc",
            email="cdp.pcscope.muscat.pc@example.com",
            password="pass-pcscope",
        )
        cls.other_muscat_pc = User.objects.create_user(
            username="cdp_pcscope_other_pc",
            email="cdp.pcscope.other.pc@example.com",
            password="pass-pcscope",
        )
        cls.sohar_pc = User.objects.create_user(
            username="cdp_pcscope_sohar_pc",
            email="cdp.pcscope.sohar.pc@example.com",
            password="pass-pcscope",
        )
        cls.muscat_deputy = User.objects.create_user(
            username="cdp_pcscope_muscat_deputy",
            email="cdp.pcscope.muscat.deputy@example.com",
            password="pass-pcscope",
        )
        cls.sohar_deputy = User.objects.create_user(
            username="cdp_pcscope_sohar_deputy",
            email="cdp.pcscope.sohar.deputy@example.com",
            password="pass-pcscope",
        )
        cls.unassigned_deputy = User.objects.create_user(
            username="cdp_pcscope_unassigned_deputy",
            email="cdp.pcscope.unassigned.deputy@example.com",
            password="pass-pcscope",
        )

        spec = "Computer Engineering"
        unit = "EECE"
        for user, role, branch in (
            (cls.owner, cls.lecturer_role, UtasBranch.MUSCAT),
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
            code="CDPPC101",
            title="CDP PC Scope",
            unit=unit,
            specialization=spec,
            branch=UtasBranch.MUSCAT,
            active=True,
        )

    def _login(self, user):
        self.client.login(username=user.username, password="pass-pcscope")

    def _submitted_cdp_with_pc_task(self, *, assigned_pc=None):
        assigned_pc = assigned_pc or self.muscat_pc
        workflow = WorkflowInstance.objects.create(
            workflow_type="CDP_APPROVAL",
            status="IN_PROGRESS",
            context={"course_code": self.course.code},
            created_by=self.owner,
        )
        doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code=self.course.code,
            course_title=self.course.title,
            semester="2",
            academic_year="2025-26",
            branch="Muscat",
            status="SUBMITTED",
            workflow=workflow,
            data={"approved_by_user_id": str(assigned_pc.id)},
        )
        task = Task.objects.create(
            workflow=workflow,
            task_type="CDP_APPROVAL_SIGN",
            title=f"Approve CDP: {doc.course_code}",
            status="TODO",
            assigned_to=assigned_pc,
            payload={"cdp_document_id": doc.id, "signoff_key": "PROGRAM_COORDINATOR_APPROVAL"},
        )
        CDPSignOff.objects.create(
            cdp_document=doc,
            signoff_key="PROGRAM_COORDINATOR_APPROVAL",
            assigned_to=assigned_pc,
            status="PENDING",
            related_task=task,
        )
        return doc, task

    def _preparer_signed_doc(self):
        doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code=self.course.code,
            course_title=self.course.title,
            semester="2",
            academic_year="2025-26",
            branch="Muscat",
            status="PREPARER_SIGNED",
            data={},
        )
        CDPSignOff.objects.create(
            cdp_document=doc,
            signoff_key="PREPARED_BY_1",
            assigned_to=self.owner,
            status="SIGNED",
            signed_by=self.owner,
        )
        return doc

    def test_cdp_edit_pc_dropdown_excludes_cross_branch_pc(self):
        import re

        doc = self._preparer_signed_doc()
        self._login(self.owner)
        response = self.client.get(reverse("cdp_edit", args=[doc.id]))
        match = re.search(
            r'<select[^>]*id="approved_by_user_id"[^>]*>(.*?)</select>',
            response.content.decode(),
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        pc_options = match.group(1)
        self.assertIn(self.muscat_pc.username, pc_options)
        self.assertNotIn(self.sohar_pc.username, pc_options)

    def test_submit_rejects_cross_branch_pc_post(self):
        doc = self._preparer_signed_doc()
        self._login(self.owner)
        response = self.client.post(
            reverse("cdp_submit", args=[doc.id]),
            {"approved_by_user_id": self.sohar_pc.id},
        )
        self.assertEqual(response.status_code, 302)
        doc.refresh_from_db()
        self.assertEqual(doc.status, "PREPARER_SIGNED")

    def test_submit_rejects_non_pc_user_post(self):
        doc = self._preparer_signed_doc()
        self._login(self.owner)
        response = self.client.post(
            reverse("cdp_submit", args=[doc.id]),
            {"approved_by_user_id": self.unassigned_deputy.id},
        )
        self.assertEqual(response.status_code, 302)
        doc.refresh_from_db()
        self.assertEqual(doc.status, "PREPARER_SIGNED")

    def test_submit_accepts_same_branch_scoped_pc(self):
        doc = self._preparer_signed_doc()
        self._login(self.owner)
        response = self.client.post(
            reverse("cdp_submit", args=[doc.id]),
            {"approved_by_user_id": self.muscat_pc.id},
        )
        self.assertEqual(response.status_code, 302)
        doc.refresh_from_db()
        self.assertEqual(doc.status, "SUBMITTED")
        signoff = doc.signoffs.get(signoff_key="PROGRAM_COORDINATOR_APPROVAL")
        self.assertEqual(signoff.assigned_to_id, self.muscat_pc.id)
        task = Task.objects.get(workflow=doc.workflow, task_type="CDP_APPROVAL_SIGN")
        self.assertEqual(task.assigned_to_id, self.muscat_pc.id)

    def test_assigned_pc_sees_deputy_delegation_on_task_page(self):
        doc, task = self._submitted_cdp_with_pc_task()
        self._login(self.muscat_pc)
        response = self.client.get(reverse("task_detail", args=[task.id]))
        self.assertContains(response, "Delegate this Program Coordinator approval")
        self.assertContains(response, "Assign Deputy PC")

    def test_non_assigned_pc_cannot_delegate(self):
        doc, task = self._submitted_cdp_with_pc_task()
        self._login(self.other_muscat_pc)
        response = self.client.post(
            reverse("task_detail", args=[task.id]),
            {"action": "assign_deputy_pc", "deputy_pc_user": self.muscat_deputy.id},
        )
        self.assertEqual(response.status_code, 403)

    def test_assigned_pc_can_assign_same_branch_deputy_pc(self):
        doc, task = self._submitted_cdp_with_pc_task()
        self._login(self.muscat_pc)
        response = self.client.post(
            reverse("task_detail", args=[task.id]),
            {"action": "assign_deputy_pc", "deputy_pc_user": self.muscat_deputy.id},
        )
        self.assertEqual(response.status_code, 302)
        doc.refresh_from_db()
        task.refresh_from_db()
        signoff = doc.signoffs.get(signoff_key="PROGRAM_COORDINATOR_APPROVAL")
        self.assertEqual(signoff.assigned_to_id, self.muscat_deputy.id)
        self.assertEqual(task.assigned_to_id, self.muscat_deputy.id)

    def test_assigned_pc_cannot_assign_cross_branch_deputy_pc(self):
        doc, task = self._submitted_cdp_with_pc_task()
        self._login(self.muscat_pc)
        response = self.client.post(
            reverse("task_detail", args=[task.id]),
            {"action": "assign_deputy_pc", "deputy_pc_user": self.sohar_deputy.id},
        )
        self.assertEqual(response.status_code, 302)
        doc.refresh_from_db()
        self.assertEqual(
            doc.signoffs.get(signoff_key="PROGRAM_COORDINATOR_APPROVAL").assigned_to_id,
            self.muscat_pc.id,
        )

    def test_unassigned_deputy_pc_cannot_open_approval_task(self):
        doc, task = self._submitted_cdp_with_pc_task()
        self._login(self.unassigned_deputy)
        response = self.client.get(reverse("task_detail", args=[task.id]))
        self.assertNotContains(response, "Approve &amp; sign")
        self.assertContains(response, "assigned to someone else")

    def test_delegated_deputy_pc_can_open_approval_task(self):
        doc, task = self._submitted_cdp_with_pc_task()
        self._login(self.muscat_pc)
        self.client.post(
            reverse("task_detail", args=[task.id]),
            {"action": "assign_deputy_pc", "deputy_pc_user": self.muscat_deputy.id},
        )
        self.client.logout()
        self._login(self.muscat_deputy)
        response = self.client.get(reverse("task_detail", args=[task.id]))
        self.assertContains(response, "Approve &amp; sign")

    def test_delegation_writes_audit_log(self):
        from apps.workflows.models import AuditLog

        doc, task = self._submitted_cdp_with_pc_task()
        self._login(self.muscat_pc)
        self.client.post(
            reverse("task_detail", args=[task.id]),
            {"action": "assign_deputy_pc", "deputy_pc_user": self.muscat_deputy.id},
        )
        log = AuditLog.objects.filter(
            entity_type="CDPDocument",
            entity_id=str(doc.id),
            action="CDP_PC_APPROVER_REASSIGNED",
        ).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.after.get("selected_user_id"), self.muscat_deputy.id)
        self.assertEqual(log.after.get("selected_role"), "DEPUTY_PC")

    def test_assigned_pc_cannot_assign_lecturer_as_deputy_pc(self):
        doc, task = self._submitted_cdp_with_pc_task()
        self._login(self.muscat_pc)
        response = self.client.post(
            reverse("task_detail", args=[task.id]),
            {"action": "assign_deputy_pc", "deputy_pc_user": self.owner.id},
        )
        self.assertEqual(response.status_code, 302)
        doc.refresh_from_db()
        self.assertEqual(
            doc.signoffs.get(signoff_key="PROGRAM_COORDINATOR_APPROVAL").assigned_to_id,
            self.muscat_pc.id,
        )

    def test_other_pc_cannot_approve_after_deputy_pc_assignment(self):
        doc, task = self._submitted_cdp_with_pc_task()
        self._login(self.muscat_pc)
        self.client.post(
            reverse("task_detail", args=[task.id]),
            {"action": "assign_deputy_pc", "deputy_pc_user": self.muscat_deputy.id},
        )
        self.client.logout()
        self._login(self.other_muscat_pc)
        response = self.client.post(
            reverse("task_detail", args=[task.id]),
            SIGNATURE_POST,
        )
        self.assertEqual(response.status_code, 200)
        doc.refresh_from_db()
        signoff = doc.signoffs.get(signoff_key="PROGRAM_COORDINATOR_APPROVAL")
        self.assertEqual(signoff.status, "PENDING")
        self.assertIsNone(signoff.signed_by_id)

    def test_delegated_deputy_pc_can_complete_pc_approval(self):
        doc, task = self._submitted_cdp_with_pc_task()
        self._login(self.muscat_pc)
        self.client.post(
            reverse("task_detail", args=[task.id]),
            {"action": "assign_deputy_pc", "deputy_pc_user": self.muscat_deputy.id},
        )
        self.client.logout()
        self._login(self.muscat_deputy)
        response = self.client.post(
            reverse("task_detail", args=[task.id]),
            SIGNATURE_POST,
        )
        self.assertEqual(response.status_code, 302)
        doc.refresh_from_db()
        task.refresh_from_db()
        signoff = doc.signoffs.get(signoff_key="PROGRAM_COORDINATOR_APPROVAL")
        self.assertEqual(signoff.status, "SIGNED")
        self.assertEqual(signoff.signed_by_id, self.muscat_deputy.id)
        self.assertEqual(signoff.revision_at_sign, doc.revision)
        self.assertEqual(task.status, "DONE")
        self.assertEqual(doc.status, "APPROVED")


class CdpPcOwnerApproveByTests(CdpPcBranchDelegationTests):
    """CDP-PC-OWNER-H1: Deputy PC in Approved By when scoped PC is submitter."""

    def _preparer_signed_doc_for_owner(self, owner):
        doc = CDPDocument.objects.create(
            owner=owner,
            course_code=self.course.code,
            course_title=self.course.title,
            semester="2",
            academic_year="2025-26",
            branch="Muscat",
            status="PREPARER_SIGNED",
            data={},
        )
        CDPSignOff.objects.create(
            cdp_document=doc,
            signoff_key="PREPARED_BY_1",
            assigned_to=owner,
            status="SIGNED",
            signed_by=owner,
        )
        return doc

    def _approved_by_options(self, doc, user):
        import re

        self._login(user)
        response = self.client.get(reverse("cdp_edit", args=[doc.id]))
        match = re.search(
            r'<select[^>]*id="approved_by_user_id"[^>]*>(.*?)</select>',
            response.content.decode(),
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        return match.group(1)

    def test_pc_owner_does_not_see_self_in_approved_by(self):
        doc = self._preparer_signed_doc_for_owner(self.muscat_pc)
        options = self._approved_by_options(doc, self.muscat_pc)
        self.assertNotIn(self.muscat_pc.username, options)
        self.assertIn(self.muscat_deputy.username, options)

    def test_pc_owner_does_not_see_other_program_coordinators(self):
        doc = self._preparer_signed_doc_for_owner(self.muscat_pc)
        options = self._approved_by_options(doc, self.muscat_pc)
        self.assertNotIn(self.other_muscat_pc.username, options)

    def test_pc_owner_shows_deputy_helper_text(self):
        doc = self._preparer_signed_doc_for_owner(self.muscat_pc)
        self._login(self.muscat_pc)
        response = self.client.get(reverse("cdp_edit", args=[doc.id]))
        self.assertContains(response, "Because you are the Program Coordinator for this CDP")

    def test_pc_owner_can_submit_with_scoped_deputy(self):
        from apps.workflows.models import AuditLog

        doc = self._preparer_signed_doc_for_owner(self.muscat_pc)
        self._login(self.muscat_pc)
        response = self.client.post(
            reverse("cdp_submit", args=[doc.id]),
            {"approved_by_user_id": self.muscat_deputy.id},
        )
        self.assertEqual(response.status_code, 302)
        doc.refresh_from_db()
        self.assertEqual(doc.status, "SUBMITTED")
        signoff = doc.signoffs.get(signoff_key="PROGRAM_COORDINATOR_APPROVAL")
        self.assertEqual(signoff.assigned_to_id, self.muscat_deputy.id)
        task = Task.objects.get(workflow=doc.workflow, task_type="CDP_APPROVAL_SIGN")
        self.assertEqual(task.assigned_to_id, self.muscat_deputy.id)
        log = AuditLog.objects.filter(
            entity_type="CDPDocument",
            entity_id=str(doc.id),
            action="CDP_SUBMITTED",
        ).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.after.get("selected_role"), "DEPUTY_PC")

    def test_pc_owner_cannot_post_self(self):
        doc = self._preparer_signed_doc_for_owner(self.muscat_pc)
        self._login(self.muscat_pc)
        self.client.post(
            reverse("cdp_submit", args=[doc.id]),
            {"approved_by_user_id": self.muscat_pc.id},
        )
        doc.refresh_from_db()
        self.assertEqual(doc.status, "PREPARER_SIGNED")

    def test_pc_owner_cannot_post_other_program_coordinator(self):
        doc = self._preparer_signed_doc_for_owner(self.muscat_pc)
        self._login(self.muscat_pc)
        self.client.post(
            reverse("cdp_submit", args=[doc.id]),
            {"approved_by_user_id": self.other_muscat_pc.id},
        )
        doc.refresh_from_db()
        self.assertEqual(doc.status, "PREPARER_SIGNED")

    def test_pc_owner_cannot_post_cross_branch_deputy(self):
        doc = self._preparer_signed_doc_for_owner(self.muscat_pc)
        self._login(self.muscat_pc)
        self.client.post(
            reverse("cdp_submit", args=[doc.id]),
            {"approved_by_user_id": self.sohar_deputy.id},
        )
        doc.refresh_from_db()
        self.assertEqual(doc.status, "PREPARER_SIGNED")

    def test_pc_owner_cannot_post_wrong_unit_deputy(self):
        from apps.accounts.models import StaffProfile
        from apps.accounts.utas_branches import UtasBranch

        wrong_unit_deputy = User.objects.create_user(
            username="cdp_pc_wrong_unit_deputy",
            email="cdp.pc.wrong.unit.deputy@example.com",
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
        doc = self._preparer_signed_doc_for_owner(self.muscat_pc)
        self._login(self.muscat_pc)
        self.client.post(
            reverse("cdp_submit", args=[doc.id]),
            {"approved_by_user_id": wrong_unit_deputy.id},
        )
        doc.refresh_from_db()
        self.assertEqual(doc.status, "PREPARER_SIGNED")

    def test_pc_owner_cannot_post_wrong_specialization_deputy(self):
        from apps.accounts.models import StaffProfile
        from apps.accounts.utas_branches import UtasBranch

        wrong_spec_deputy = User.objects.create_user(
            username="cdp_pc_wrong_spec_deputy",
            email="cdp.pc.wrong.spec.deputy@example.com",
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
        doc = self._preparer_signed_doc_for_owner(self.muscat_pc)
        self._login(self.muscat_pc)
        self.client.post(
            reverse("cdp_submit", args=[doc.id]),
            {"approved_by_user_id": wrong_spec_deputy.id},
        )
        doc.refresh_from_db()
        self.assertEqual(doc.status, "PREPARER_SIGNED")

    def test_pc_owner_without_deputy_blocks_submit_with_setup_message(self):
        from apps.accounts.models import StaffProfile
        from apps.accounts.utas_branches import UtasBranch
        from apps.catalog.models import Course

        solo_pc = User.objects.create_user(
            username="cdp_pc_solo_owner",
            email="cdp.pc.solo.owner@example.com",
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
            code="CDPPCSOLO",
            title="Solo PC CDP",
            unit="EECE",
            specialization="Mechanical Engineering",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        doc = CDPDocument.objects.create(
            owner=solo_pc,
            course_code=solo_course.code,
            course_title=solo_course.title,
            semester="2",
            academic_year="2025-26",
            branch="Muscat",
            status="PREPARER_SIGNED",
            data={},
        )
        CDPSignOff.objects.create(
            cdp_document=doc,
            signoff_key="PREPARED_BY_1",
            assigned_to=solo_pc,
            status="SIGNED",
            signed_by=solo_pc,
        )
        self._login(solo_pc)
        response = self.client.get(reverse("cdp_edit", args=[doc.id]))
        self.assertContains(response, "No Deputy Program Coordinator is available")
        response = self.client.post(reverse("cdp_submit", args=[doc.id]), {})
        doc.refresh_from_db()
        self.assertEqual(doc.status, "PREPARER_SIGNED")

    def test_deputy_assigned_at_submit_can_open_and_approve_task(self):
        doc = self._preparer_signed_doc_for_owner(self.muscat_pc)
        self._login(self.muscat_pc)
        self.client.post(
            reverse("cdp_submit", args=[doc.id]),
            {"approved_by_user_id": self.muscat_deputy.id},
        )
        doc.refresh_from_db()
        task = Task.objects.get(workflow=doc.workflow, task_type="CDP_APPROVAL_SIGN")
        self.client.logout()
        self._login(self.muscat_deputy)
        response = self.client.get(reverse("task_detail", args=[task.id]))
        self.assertContains(response, "Approve &amp; sign")
        response = self.client.post(reverse("task_detail", args=[task.id]), SIGNATURE_POST)
        self.assertEqual(response.status_code, 302)
        doc.refresh_from_db()
        signoff = doc.signoffs.get(signoff_key="PROGRAM_COORDINATOR_APPROVAL")
        self.assertEqual(signoff.status, "SIGNED")
        self.assertEqual(signoff.signed_by_id, self.muscat_deputy.id)
        self.assertEqual(doc.status, "APPROVED")

    def test_lecturer_submitter_still_sees_program_coordinator_candidates(self):
        doc = self._preparer_signed_doc()
        options = self._approved_by_options(doc, self.owner)
        self.assertIn(self.muscat_pc.username, options)
        self.assertNotIn(self.muscat_deputy.username, options)
