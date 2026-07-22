"""Program Coordinator routing by course specialization."""

import base64

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.artifacts.models import Artifact
from apps.catalog.models import Course
from apps.exam_moderation.exam_moderation_pc_approval import reassign_exam_pc_review_to_deputy
from apps.exam_moderation.models import ExamModerationRequest
from apps.exam_moderation.pc_resolution import (
    resolve_program_coordinator_for_exam_moderation,
    sync_program_coordinator_for_request,
)
from apps.exam_moderation.step5_moderator import MODERATION_FORM_CHECKLIST_KEYS
from apps.exam_moderation.views import _tos_signing_bundle
from apps.workflows.models import AuditLog, Task, WorkflowInstance

User = get_user_model()

MIN_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
EECE_UNIT = "Electrical, Electronics & Computer Engineering"


class ExamModerationPcRoutingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc = Role.objects.create(key="PROGRAM_COORDINATOR", name="Program Coordinator")
        cls.role_lecturer = Role.objects.create(key="LECTURER", name="Lecturer")

        cls.pc_ce = User.objects.create_user(
            username="pc_ce", email="pc_ce@example.com", password="pc-pass"
        )
        cls.pc_ee = User.objects.create_user(
            username="pc_ee", email="pc_ee@example.com", password="pc-pass"
        )
        StaffProfile.objects.create(
            user=cls.pc_ce,
            name="Demo Moderation Staff",
            email=cls.pc_ce.email,
            role=cls.role_pc,
            unit=EECE_UNIT,
            specialization="Computer Engineering",
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.pc_ee,
            name="Demo Coordination Staff",
            email=cls.pc_ee.email,
            role=cls.role_pc,
            unit=EECE_UNIT,
            specialization="Electrical Engineering",
            branch=UtasBranch.MUSCAT,
        )

        cls.course = Course.objects.create(
            code="EGCO3120",
            title="Sample CE Course",
            unit=EECE_UNIT,
            specialization="Computer Engineering",
            active=True,
        )

    def test_resolve_pc_by_course_specialization_not_first_pk(self):
        pc = resolve_program_coordinator_for_exam_moderation(
            specialization="Computer Engineering",
            unit=EECE_UNIT,
            source_course=self.course,
        )
        self.assertEqual(pc, self.pc_ce)

    def test_sync_replaces_wrong_pc_on_request(self):
        owner = User.objects.create_user(
            username="em_pc_owner", email="em_pc_owner@example.com", password="pc-pass"
        )
        StaffProfile.objects.create(
            user=owner,
            name="Owner",
            email=owner.email,
            role=self.role_lecturer,
            unit=EECE_UNIT,
            specialization="Computer Engineering",
            branch=UtasBranch.MUSCAT,
        )
        req = ExamModerationRequest.objects.create(
            created_by=owner,
            owner=owner,
            program_coordinator=self.pc_ee,
            source_type="MANUAL",
            source_course=self.course,
            semester="2",
            academic_year="2025-26",
            unit=EECE_UNIT,
            course_code=self.course.code,
            course_title=self.course.title,
            specialization="Computer Engineering",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
        )
        self.assertTrue(sync_program_coordinator_for_request(req))
        req.refresh_from_db()
        self.assertEqual(req.program_coordinator_id, self.pc_ce.id)

    def test_moderator_sign_routes_to_specialization_pc(self):
        owner = User.objects.create_user(
            username="em_pc_mod_owner", email="em_pc_mod_owner@example.com", password="pc-pass"
        )
        moderator = User.objects.create_user(
            username="em_pc_mod", email="em_pc_mod@example.com", password="pc-pass"
        )
        StaffProfile.objects.create(
            user=owner,
            name="Owner",
            email=owner.email,
            role=self.role_lecturer,
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=moderator,
            name="Moderator",
            email=moderator.email,
            role=self.role_lecturer,
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
        )
        wf = WorkflowInstance.objects.create(
            workflow_type="EXAM_MODERATION",
            status="IN_PROGRESS",
            context={},
            created_by=owner,
        )
        req = ExamModerationRequest.objects.create(
            created_by=owner,
            owner=owner,
            program_coordinator=self.pc_ee,
            moderator=moderator,
            workflow=wf,
            source_type="MANUAL",
            source_course=self.course,
            semester="2",
            academic_year="2025-26",
            unit=EECE_UNIT,
            course_code=self.course.code,
            course_title=self.course.title,
            specialization="Computer Engineering",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATOR_ASSIGNED",
            section_numbers_text="1",
            date_of_examination="2026-06-01",
            tos_generated_ok=True,
        )
        from apps.artifacts.models import Artifact
        from django.core.files.base import ContentFile
        import base64

        prep = Artifact.objects.create(
            artifact_type="TOS_PREPARED_BY_SIGNATURE",
            workflow=None,
            uploaded_by=owner,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="prep.png"),
            original_name="prep.png",
        )
        req.tos_prepared_by_signature = prep
        req.save(update_fields=["tos_prepared_by_signature"])

        client = Client(enforce_csrf_checks=False)
        client.login(username="em_pc_mod", password="pc-pass")
        post = {
            "moderation_form_moderator_remarks": "Ready for PC.",
            "signature_data": "data:image/png;base64," + MIN_PNG_B64,
        }
        post.update({f"mf5_ck_{k}": "YES" for k in MODERATION_FORM_CHECKLIST_KEYS})
        r = client.post(reverse("exam_moderation_moderator_sign_package", args=[req.pk]), post)
        self.assertEqual(r.status_code, 302, msg=getattr(r, "content", b""))

        req.refresh_from_db()
        self.assertEqual(req.program_coordinator_id, self.pc_ce.id)
        task = Task.objects.get(
            workflow=wf,
            task_type="EXAM_MODERATION_PC_REVIEW",
        )
        self.assertEqual(task.assigned_to_id, self.pc_ce.id)


class ExamModerationPcBranchDelegationTests(TestCase):
    """ROLE-H2-1F: branch-scoped PC resolution and Deputy PC delegation."""

    @classmethod
    def setUpTestData(cls):
        cls.role_pc = Role.objects.create(key="PROGRAM_COORDINATOR", name="Program Coordinator")
        cls.role_deputy = Role.objects.create(key="DEPUTY_PC", name="Deputy Program Coordinator")
        cls.role_lecturer = Role.objects.create(key="LECTURER", name="Lecturer")

        cls.muscat_pc = User.objects.create_user(
            username="em_muscat_pc", email="em_muscat_pc@example.com", password="em-pc-pass"
        )
        cls.other_muscat_pc = User.objects.create_user(
            username="em_other_muscat_pc", email="em_other_muscat_pc@example.com", password="em-pc-pass"
        )
        cls.sohar_pc = User.objects.create_user(
            username="em_sohar_pc", email="em_sohar_pc@example.com", password="em-pc-pass"
        )
        cls.muscat_deputy = User.objects.create_user(
            username="em_muscat_deputy", email="em_muscat_deputy@example.com", password="em-pc-pass"
        )
        cls.sohar_deputy = User.objects.create_user(
            username="em_sohar_deputy", email="em_sohar_deputy@example.com", password="em-pc-pass"
        )
        cls.owner = User.objects.create_user(
            username="em_pc_owner2", email="em_pc_owner2@example.com", password="em-pc-pass"
        )
        cls.moderator = User.objects.create_user(
            username="em_pc_mod2", email="em_pc_mod2@example.com", password="em-pc-pass"
        )

        spec = "Computer Engineering"
        unit = EECE_UNIT
        for user, role, branch in (
            (cls.muscat_pc, cls.role_pc, UtasBranch.MUSCAT),
            (cls.other_muscat_pc, cls.role_pc, UtasBranch.MUSCAT),
            (cls.sohar_pc, cls.role_pc, UtasBranch.SOHAR),
            (cls.muscat_deputy, cls.role_deputy, UtasBranch.MUSCAT),
            (cls.sohar_deputy, cls.role_deputy, UtasBranch.SOHAR),
            (cls.owner, cls.role_lecturer, UtasBranch.MUSCAT),
            (cls.moderator, cls.role_lecturer, UtasBranch.MUSCAT),
        ):
            StaffProfile.objects.create(
                user=user,
                name=user.username,
                email=user.email,
                role=role,
                unit=unit,
                specialization=spec,
                branch=branch,
            )

        cls.course = Course.objects.create(
            code="EMPC3001",
            title="Branch PC Course",
            unit=unit,
            specialization=spec,
            branch=UtasBranch.MUSCAT,
            active=True,
        )

    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)

    def _login(self, user):
        self.client.login(username=user.username, password="em-pc-pass")

    def _pc_review_request(self, *, program_coordinator=None):
        pc = program_coordinator or self.muscat_pc
        wf = WorkflowInstance.objects.create(
            workflow_type="EXAM_MODERATION",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        bundle = {
            "course_code": self.course.code,
            "semester": "2",
            "template_used_for": "MID",
        }
        mod_sig = Artifact.objects.create(
            artifact_type="MODERATION_FORM_MODERATOR_SIGNATURE",
            workflow=None,
            uploaded_by=self.moderator,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="mod_sig.png"),
            original_name="mod_sig.png",
        )
        req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            program_coordinator=pc,
            moderator=self.moderator,
            workflow=wf,
            branch=UtasBranch.MUSCAT,
            source_type="MANUAL",
            source_course=self.course,
            semester="2",
            academic_year="2025-26",
            unit=EECE_UNIT,
            course_code=self.course.code,
            course_title=self.course.title,
            specialization="Computer Engineering",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="SUBMITTED_TO_PROGRAM_COORDINATOR",
            tos_generated_ok=True,
            tos_snapshot={"rows": [], "cognitiveSummary": {"totalMarks": 0}},
            moderation_form_moderator_signature=mod_sig,
            moderation_form_moderator_signed_at=timezone.now(),
        )
        prep = Artifact.objects.create(
            artifact_type="TOS_PREPARED_BY_SIGNATURE",
            workflow=None,
            uploaded_by=self.owner,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="prep.png"),
            original_name="prep.png",
        )
        mod_tos = Artifact.objects.create(
            artifact_type="TOS_MODERATED_BY_SIGNATURE",
            workflow=None,
            uploaded_by=self.moderator,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="mod_tos.png"),
            original_name="mod_tos.png",
            metadata={"tos_signing_bundle": _tos_signing_bundle(req)},
        )
        req.tos_prepared_by_signature = prep
        req.tos_moderated_by_signature = mod_tos
        req.save()
        Task.objects.create(
            workflow=wf,
            task_type="EXAM_MODERATION_PC_REVIEW",
            title=f"Exam Moderation Review · {req.course_code}",
            assigned_to=pc,
        )
        return req

    def test_resolve_pc_is_branch_safe_for_same_specialization(self):
        pc = resolve_program_coordinator_for_exam_moderation(
            specialization="Computer Engineering",
            unit=EECE_UNIT,
            source_course=self.course,
            branch=UtasBranch.MUSCAT,
        )
        self.assertEqual(pc, self.muscat_pc)
        self.assertNotEqual(pc, self.sohar_pc)

    def test_resolve_pc_on_request_does_not_pick_cross_branch_pc(self):
        req = ExamModerationRequest(
            branch=UtasBranch.MUSCAT,
            unit=EECE_UNIT,
            specialization="Computer Engineering",
            course_code=self.course.code,
            source_course=self.course,
            owner=self.owner,
            created_by=self.owner,
        )
        pc = resolve_program_coordinator_for_exam_moderation(req)
        self.assertEqual(pc, self.muscat_pc)

    def test_assigned_pc_sees_delegation_ui(self):
        req = self._pc_review_request()
        self._login(self.muscat_pc)
        response = self.client.get(reverse("exam_moderation_review", args=[req.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Delegate this Program Coordinator review")
        self.assertContains(response, "Assign Deputy PC")

    def test_non_assigned_pc_cannot_open_review(self):
        req = self._pc_review_request()
        self._login(self.other_muscat_pc)
        response = self.client.get(reverse("exam_moderation_review", args=[req.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("exam_moderation_list"))

    def test_assigned_pc_can_assign_same_branch_deputy_pc(self):
        req = self._pc_review_request()
        self._login(self.muscat_pc)
        response = self.client.post(
            reverse("exam_moderation_assign_deputy_pc", args=[req.pk]),
            {"deputy_pc_user": self.muscat_deputy.id},
        )
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.program_coordinator_id, self.muscat_deputy.id)
        task = Task.objects.get(workflow=req.workflow, task_type="EXAM_MODERATION_PC_REVIEW")
        self.assertEqual(task.assigned_to_id, self.muscat_deputy.id)

    def test_assigned_pc_cannot_assign_cross_branch_deputy_pc(self):
        req = self._pc_review_request()
        self._login(self.muscat_pc)
        self.client.post(
            reverse("exam_moderation_assign_deputy_pc", args=[req.pk]),
            {"deputy_pc_user": self.sohar_deputy.id},
        )
        req.refresh_from_db()
        self.assertEqual(req.program_coordinator_id, self.muscat_pc.id)

    def test_assigned_pc_cannot_assign_lecturer_as_deputy_pc(self):
        req = self._pc_review_request()
        self._login(self.muscat_pc)
        self.client.post(
            reverse("exam_moderation_assign_deputy_pc", args=[req.pk]),
            {"deputy_pc_user": self.owner.id},
        )
        req.refresh_from_db()
        self.assertEqual(req.program_coordinator_id, self.muscat_pc.id)

    def test_sync_does_not_overwrite_delegated_deputy_pc(self):
        req = self._pc_review_request()
        reassign_exam_pc_review_to_deputy(req, self.muscat_pc, self.muscat_deputy.id)
        req.refresh_from_db()
        self.assertFalse(sync_program_coordinator_for_request(req))
        req.refresh_from_db()
        self.assertEqual(req.program_coordinator_id, self.muscat_deputy.id)

    def test_delegated_deputy_pc_can_access_review(self):
        req = self._pc_review_request()
        reassign_exam_pc_review_to_deputy(req, self.muscat_pc, self.muscat_deputy.id)
        self._login(self.muscat_deputy)
        response = self.client.get(reverse("exam_moderation_review", args=[req.pk]))
        self.assertEqual(response.status_code, 200)

    def test_delegated_deputy_pc_can_sign_tos(self):
        req = self._pc_review_request()
        reassign_exam_pc_review_to_deputy(req, self.muscat_pc, self.muscat_deputy.id)
        self._login(self.muscat_deputy)
        response = self.client.post(
            reverse("exam_moderation_pc_sign_tos", args=[req.pk]),
            {"signature_data": "data:image/png;base64," + MIN_PNG_B64},
        )
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertIsNotNone(req.tos_approved_by_pc_signature_id)

    def test_delegated_deputy_pc_can_return_for_correction(self):
        req = self._pc_review_request()
        reassign_exam_pc_review_to_deputy(req, self.muscat_pc, self.muscat_deputy.id)
        self._login(self.muscat_deputy)
        response = self.client.post(
            reverse("exam_moderation_pc_return_for_correction", args=[req.pk]),
            {"pc_return_remarks": "Please revise the mapping matrix."},
        )
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, "RETURNED_FOR_REVISION")

    def test_original_pc_cannot_act_after_delegation(self):
        req = self._pc_review_request()
        reassign_exam_pc_review_to_deputy(req, self.muscat_pc, self.muscat_deputy.id)
        self._login(self.muscat_pc)
        response = self.client.post(
            reverse("exam_moderation_pc_sign_tos", args=[req.pk]),
            {"signature_data": "data:image/png;base64," + MIN_PNG_B64},
        )
        self.assertEqual(response.status_code, 403)

    def test_unassigned_deputy_pc_cannot_access_review(self):
        req = self._pc_review_request()
        self._login(self.sohar_deputy)
        response = self.client.get(reverse("exam_moderation_review", args=[req.pk]))
        self.assertEqual(response.status_code, 302)

    def test_assign_moderators_screen_unchanged_for_program_coordinator(self):
        self._login(self.muscat_pc)
        response = self.client.get(reverse("exam_moderation_assign_moderators"))
        self.assertEqual(response.status_code, 200)

    def test_delegation_writes_audit_log_with_safe_payload(self):
        req = self._pc_review_request()
        reassign_exam_pc_review_to_deputy(req, self.muscat_pc, self.muscat_deputy.id)
        log = AuditLog.objects.filter(
            action="EXAM_MODERATION_PC_APPROVER_REASSIGNED",
            entity_type="ExamModerationRequest",
            entity_id=req.id,
        ).latest("id")
        self.assertEqual(log.after["selected_role"], "DEPUTY_PC")
        self.assertEqual(log.after["selected_user_id"], self.muscat_deputy.id)
        self.assertEqual(log.after["previous_assignee_id"], self.muscat_pc.id)
        self.assertEqual(log.after["branch"], UtasBranch.MUSCAT)
        self.assertNotIn("key_fingerprint", log.after)
        self.assertNotIn("access_key", log.after)

    def test_deputy_badge_shown_after_delegation(self):
        req = self._pc_review_request()
        reassign_exam_pc_review_to_deputy(req, self.muscat_pc, self.muscat_deputy.id)
        self._login(self.muscat_deputy)
        response = self.client.get(reverse("exam_moderation_review", args=[req.pk]))
        self.assertContains(response, "Deputy Program Coordinator assigned")


class ExamModerationPcInitiatorDeputyRoutingTests(ExamModerationPcBranchDelegationTests):
    """PC-INIT-H1C: Deputy PC auto-resolution when scoped PC is exam moderation owner."""

    def _scope_request(self, *, owner=None):
        owner = owner or self.owner
        return ExamModerationRequest(
            branch=UtasBranch.MUSCAT,
            unit=EECE_UNIT,
            specialization="Computer Engineering",
            course_code=self.course.code,
            source_course=self.course,
            owner=owner,
            created_by=owner,
        )

    def test_normal_owner_still_resolves_scoped_program_coordinator(self):
        pc = resolve_program_coordinator_for_exam_moderation(
            self._scope_request(),
            initiator=self.owner,
        )
        self.assertEqual(pc, self.muscat_pc)

    def test_pc_owner_does_not_resolve_to_self(self):
        pc = resolve_program_coordinator_for_exam_moderation(
            self._scope_request(owner=self.muscat_pc),
            initiator=self.muscat_pc,
        )
        self.assertNotEqual(pc, self.muscat_pc)

    def test_pc_owner_auto_resolves_scoped_deputy(self):
        pc = resolve_program_coordinator_for_exam_moderation(
            self._scope_request(owner=self.muscat_pc),
            initiator=self.muscat_pc,
        )
        self.assertEqual(pc, self.muscat_deputy)

    def test_pc_owner_sync_replaces_self_assignment_with_deputy(self):
        req = ExamModerationRequest.objects.create(
            created_by=self.muscat_pc,
            owner=self.muscat_pc,
            program_coordinator=self.muscat_pc,
            source_type="MANUAL",
            source_course=self.course,
            branch=UtasBranch.MUSCAT,
            semester="2",
            academic_year="2025-26",
            unit=EECE_UNIT,
            course_code=self.course.code,
            course_title=self.course.title,
            specialization="Computer Engineering",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
        )
        self.assertTrue(sync_program_coordinator_for_request(req))
        req.refresh_from_db()
        self.assertEqual(req.program_coordinator_id, self.muscat_deputy.id)

    def test_pc_owner_cannot_access_pc_review_when_deputy_assigned(self):
        req = self._pc_review_request(program_coordinator=self.muscat_deputy)
        req.owner = self.muscat_pc
        req.created_by = self.muscat_pc
        req.save(update_fields=["owner", "created_by"])
        self._login(self.muscat_pc)
        response = self.client.get(reverse("exam_moderation_review", args=[req.pk]))
        self.assertEqual(response.status_code, 302)

    def test_deputy_assigned_at_pc_review_can_sign(self):
        req = self._pc_review_request(program_coordinator=self.muscat_deputy)
        self._login(self.muscat_deputy)
        response = self.client.post(
            reverse("exam_moderation_pc_sign_tos", args=[req.pk]),
            {"signature_data": "data:image/png;base64," + MIN_PNG_B64},
        )
        self.assertEqual(response.status_code, 302)

    def test_pc_owner_without_deputy_blocks_resolution(self):
        solo_pc = User.objects.create_user(
            username="em_pc_solo_owner",
            email="em.pc.solo.owner@example.com",
            password="em-pc-pass",
        )
        StaffProfile.objects.create(
            user=solo_pc,
            name=solo_pc.username,
            email=solo_pc.email,
            role=self.role_pc,
            unit=EECE_UNIT,
            specialization="Mechanical Engineering",
            branch=UtasBranch.MUSCAT,
        )
        solo_course = Course.objects.create(
            code="EMPCSOLO",
            title="Solo PC EM",
            unit=EECE_UNIT,
            specialization="Mechanical Engineering",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        scope = ExamModerationRequest(
            branch=UtasBranch.MUSCAT,
            unit=EECE_UNIT,
            specialization="Mechanical Engineering",
            course_code=solo_course.code,
            source_course=solo_course,
            owner=solo_pc,
            created_by=solo_pc,
        )
        pc = resolve_program_coordinator_for_exam_moderation(scope, initiator=solo_pc)
        self.assertIsNone(pc)
        from apps.exam_moderation.pc_resolution import (
            EM_NO_DEPUTY_PC_MESSAGE,
            exam_moderation_pc_resolution_blocked_message,
        )

        self.assertEqual(
            exam_moderation_pc_resolution_blocked_message(
                initiator=solo_pc,
                resolved=pc,
                req=scope,
            ),
            EM_NO_DEPUTY_PC_MESSAGE,
        )

    def test_pc_owner_resolution_excludes_cross_branch_deputy(self):
        wrong_branch_deputy = User.objects.create_user(
            username="em_wrong_branch_deputy",
            email="em.wrong.branch.deputy@example.com",
            password="em-pc-pass",
        )
        StaffProfile.objects.create(
            user=wrong_branch_deputy,
            name=wrong_branch_deputy.username,
            email=wrong_branch_deputy.email,
            role=self.role_deputy,
            unit=EECE_UNIT,
            specialization="Computer Engineering",
            branch=UtasBranch.SOHAR,
        )
        pc = resolve_program_coordinator_for_exam_moderation(
            self._scope_request(owner=self.muscat_pc),
            initiator=self.muscat_pc,
        )
        self.assertEqual(pc, self.muscat_deputy)
        self.assertNotEqual(pc, wrong_branch_deputy)

    def test_pc_owner_resolution_excludes_wrong_unit_deputy(self):
        wrong_unit_deputy = User.objects.create_user(
            username="em_wrong_unit_deputy",
            email="em.wrong.unit.deputy@example.com",
            password="em-pc-pass",
        )
        StaffProfile.objects.create(
            user=wrong_unit_deputy,
            name=wrong_unit_deputy.username,
            email=wrong_unit_deputy.email,
            role=self.role_deputy,
            unit="Other Unit",
            specialization="Computer Engineering",
            branch=UtasBranch.MUSCAT,
        )
        pc = resolve_program_coordinator_for_exam_moderation(
            self._scope_request(owner=self.muscat_pc),
            initiator=self.muscat_pc,
        )
        self.assertEqual(pc, self.muscat_deputy)
        self.assertNotEqual(pc, wrong_unit_deputy)

    def test_pc_owner_resolution_excludes_wrong_specialization_deputy(self):
        wrong_spec_deputy = User.objects.create_user(
            username="em_wrong_spec_deputy",
            email="em.wrong.spec.deputy@example.com",
            password="em-pc-pass",
        )
        StaffProfile.objects.create(
            user=wrong_spec_deputy,
            name=wrong_spec_deputy.username,
            email=wrong_spec_deputy.email,
            role=self.role_deputy,
            unit=EECE_UNIT,
            specialization="Software Engineering",
            branch=UtasBranch.MUSCAT,
        )
        pc = resolve_program_coordinator_for_exam_moderation(
            self._scope_request(owner=self.muscat_pc),
            initiator=self.muscat_pc,
        )
        self.assertEqual(pc, self.muscat_deputy)
        self.assertNotEqual(pc, wrong_spec_deputy)

    def test_pc_submitter_assigned_deputy_hides_delegation_ui(self):
        req = self._pc_review_request(program_coordinator=self.muscat_deputy)
        self._login(self.muscat_deputy)
        response = self.client.get(reverse("exam_moderation_review", args=[req.pk]))
        self.assertNotContains(response, "Assign Deputy PC")

    def test_create_audit_records_deputy_role_for_pc_owner(self):
        from apps.exam_moderation.pc_resolution import pc_resolution_audit_role

        self.assertEqual(pc_resolution_audit_role(self.muscat_deputy), "DEPUTY_PC")
        self.assertEqual(pc_resolution_audit_role(self.muscat_pc), "PROGRAM_COORDINATOR")

    def test_moderator_sign_sync_routes_pc_owner_request_to_deputy(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="EXAM_MODERATION",
            status="IN_PROGRESS",
            context={},
            created_by=self.muscat_pc,
        )
        req = ExamModerationRequest.objects.create(
            created_by=self.muscat_pc,
            owner=self.muscat_pc,
            program_coordinator=self.muscat_pc,
            moderator=self.moderator,
            workflow=wf,
            branch=UtasBranch.MUSCAT,
            source_type="MANUAL",
            source_course=self.course,
            semester="2",
            academic_year="2025-26",
            unit=EECE_UNIT,
            course_code=self.course.code,
            course_title=self.course.title,
            specialization="Computer Engineering",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATOR_ASSIGNED",
            section_numbers_text="1",
            date_of_examination="2026-06-01",
            tos_generated_ok=True,
        )
        prep = Artifact.objects.create(
            artifact_type="TOS_PREPARED_BY_SIGNATURE",
            workflow=None,
            uploaded_by=self.muscat_pc,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="prep.png"),
            original_name="prep.png",
        )
        req.tos_prepared_by_signature = prep
        req.save(update_fields=["tos_prepared_by_signature"])

        self._login(self.moderator)
        post = {
            "moderation_form_moderator_remarks": "Ready for PC.",
            "signature_data": "data:image/png;base64," + MIN_PNG_B64,
        }
        post.update({f"mf5_ck_{k}": "YES" for k in MODERATION_FORM_CHECKLIST_KEYS})
        response = self.client.post(reverse("exam_moderation_moderator_sign_package", args=[req.pk]), post)
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.program_coordinator_id, self.muscat_deputy.id)
        task = Task.objects.get(workflow=wf, task_type="EXAM_MODERATION_PC_REVIEW")
        self.assertEqual(task.assigned_to_id, self.muscat_deputy.id)
