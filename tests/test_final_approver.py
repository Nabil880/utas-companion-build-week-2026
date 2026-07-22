"""SPEC-SELF-APPROVAL-H1A: shared final approver helper tests."""

from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.accounts.final_approver import (
    TARGET_FINAL_APPROVER_LABEL,
    final_approver_candidates_for_record,
    get_workflow_submitter,
    record_requires_alternate_final_approver,
    submitter_is_hou_for_record,
    validate_final_approver_selection,
)
from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.final_results.models import FinalResultsOffering
from apps.workflows.models import WorkflowInstance

User = get_user_model()

DEPT = "Engineering & Technology"
SPEC = "Computer Engineering"
UNIT = "Electrical, Electronics & Computer Engineering"
EECE = "EECE"


class FinalApproverFixtures(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hou, _ = Role.objects.get_or_create(
            key="HOU", defaults={"name": "Head of Unit"}
        )
        cls.role_hod, _ = Role.objects.get_or_create(
            key="HOD", defaults={"name": "Head of Department"}
        )
        cls.role_admin, _ = Role.objects.get_or_create(
            key="ADMIN", defaults={"name": "Admin"}
        )
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_deputy, _ = Role.objects.get_or_create(
            key="DEPUTY_PC", defaults={"name": "Deputy Program Coordinator"}
        )
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.hou_submitter = User.objects.create_user(
            username="fa_hou_submitter",
            email="fa.hou.submitter@example.com",
            password="pass-hou",
        )
        cls.hod_candidate = User.objects.create_user(
            username="fa_hod_candidate",
            email="fa.hod.candidate@example.com",
            password="pass-hod",
        )
        cls.pc_candidate = User.objects.create_user(
            username="fa_pc_candidate",
            email="fa.pc.candidate@example.com",
            password="pass-pc",
        )
        cls.lecturer_submitter = User.objects.create_user(
            username="fa_lecturer",
            email="fa.lecturer@example.com",
            password="pass-lec",
        )
        cls.sohar_staff = User.objects.create_user(
            username="fa_sohar_staff",
            email="fa.sohar.staff@example.com",
            password="pass-sohar",
        )
        cls.wrong_unit_staff = User.objects.create_user(
            username="fa_wrong_unit",
            email="fa.wrong.unit@example.com",
            password="pass-wrong",
        )
        cls.inactive_staff = User.objects.create_user(
            username="fa_inactive",
            email="fa.inactive@example.com",
            password="pass-inactive",
            is_active=False,
        )
        cls.no_profile_user = User.objects.create_user(
            username="fa_no_profile",
            email="fa.noprofile@example.com",
            password="pass-noprofile",
        )
        cls.cdp_owner = User.objects.create_user(
            username="fa_cdp_owner",
            email="fa.cdp.owner@example.com",
            password="pass-owner",
        )
        cls.offering_creator = User.objects.create_user(
            username="fa_offering_creator",
            email="fa.offering.creator@example.com",
            password="pass-creator",
        )

        StaffProfile.objects.create(
            user=cls.hou_submitter,
            name="Muscat HoU Submitter",
            email=cls.hou_submitter.email,
            role=cls.role_hou,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
        )
        StaffProfile.objects.create(
            user=cls.hod_candidate,
            name="Muscat HoD Candidate",
            email=cls.hod_candidate.email,
            role=cls.role_hod,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
        )
        StaffProfile.objects.create(
            user=cls.pc_candidate,
            name="Muscat PC Candidate",
            email=cls.pc_candidate.email,
            role=cls.role_pc,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.lecturer_submitter,
            name="Muscat Lecturer",
            email=cls.lecturer_submitter.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.sohar_staff,
            name="Sohar Staff",
            email=cls.sohar_staff.email,
            role=cls.role_lecturer,
            branch=UtasBranch.SOHAR,
            unit=UNIT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.wrong_unit_staff,
            name="Muscat Other Unit",
            email=cls.wrong_unit_staff.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit="Other Unit",
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.inactive_staff,
            name="Inactive Staff",
            email=cls.inactive_staff.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
        )
        StaffProfile.objects.create(
            user=cls.cdp_owner,
            name="CDP Owner Coordinator",
            email=cls.cdp_owner.email,
            role=cls.role_hou,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
        )
        StaffProfile.objects.create(
            user=cls.offering_creator,
            name="Offering Creator",
            email=cls.offering_creator.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
        )

        cls.course = Course.objects.create(
            code="FA101M",
            title="Final Approver Test Course",
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.cdp = CDPDocument.objects.create(
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="2",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            owner=cls.cdp_owner,
            data={},
        )

    def _record(self, **overrides):
        base = {
            "course": self.course,
            "branch": UtasBranch.MUSCAT,
            "unit": UNIT,
            "specialization": SPEC,
            "created_by": self.lecturer_submitter,
        }
        base.update(overrides)
        return SimpleNamespace(**base)

    def _offering(self, **kwargs):
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={"course_code": self.course.code},
            created_by=kwargs.get("created_by", self.offering_creator),
        )
        return FinalResultsOffering.objects.create(
            course=self.course,
            semester="2",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            workflow=wf,
            created_by=kwargs.get("created_by", self.offering_creator),
            source_cdp=kwargs.get("source_cdp"),
        )


class RecordRequiresAlternateTests(FinalApproverFixtures):
    def test_hou_submitter_requires_alternate(self):
        record = self._record()
        self.assertTrue(
            record_requires_alternate_final_approver(record, self.hou_submitter)
        )
        self.assertTrue(submitter_is_hou_for_record(self.hou_submitter, record))

    def test_lecturer_submitter_does_not_require_alternate(self):
        record = self._record()
        self.assertFalse(
            record_requires_alternate_final_approver(record, self.lecturer_submitter)
        )


class CandidateQueryTests(FinalApproverFixtures):
    def test_candidates_include_same_branch_unit_staff(self):
        record = self._record()
        ids = set(
            final_approver_candidates_for_record(record, self.hou_submitter).values_list(
                "pk", flat=True
            )
        )
        self.assertIn(self.hod_candidate.pk, ids)
        self.assertIn(self.pc_candidate.pk, ids)
        self.assertIn(self.lecturer_submitter.pk, ids)

    def test_candidates_exclude_submitter(self):
        record = self._record()
        ids = list(
            final_approver_candidates_for_record(record, self.hou_submitter).values_list(
                "pk", flat=True
            )
        )
        self.assertNotIn(self.hou_submitter.pk, ids)

    def test_candidates_exclude_cross_branch(self):
        record = self._record()
        ids = list(
            final_approver_candidates_for_record(record, self.hou_submitter).values_list(
                "pk", flat=True
            )
        )
        self.assertNotIn(self.sohar_staff.pk, ids)

    def test_candidates_exclude_wrong_unit(self):
        record = self._record()
        ids = list(
            final_approver_candidates_for_record(record, self.hou_submitter).values_list(
                "pk", flat=True
            )
        )
        self.assertNotIn(self.wrong_unit_staff.pk, ids)

    def test_candidates_exclude_inactive(self):
        record = self._record()
        ids = list(
            final_approver_candidates_for_record(record, self.hou_submitter).values_list(
                "pk", flat=True
            )
        )
        self.assertNotIn(self.inactive_staff.pk, ids)

    def test_candidates_exclude_no_staff_profile(self):
        record = self._record()
        ids = list(
            final_approver_candidates_for_record(record, self.hou_submitter).values_list(
                "pk", flat=True
            )
        )
        self.assertNotIn(self.no_profile_user.pk, ids)

    def test_candidates_exclude_pc_user_id(self):
        record = self._record()
        ids = list(
            final_approver_candidates_for_record(
                record,
                self.hou_submitter,
                exclude_pc_user_id=self.pc_candidate.pk,
            ).values_list("pk", flat=True)
        )
        self.assertNotIn(self.pc_candidate.pk, ids)
        self.assertIn(self.hod_candidate.pk, ids)

    def test_candidate_ordering_by_role_seniority_then_name(self):
        record = self._record()
        admin_user = User.objects.create_user(
            username="fa_admin_candidate",
            email="fa.admin.candidate@example.com",
            password="pass-admin",
        )
        StaffProfile.objects.create(
            user=admin_user,
            name="Muscat Admin Candidate",
            email=admin_user.email,
            role=self.role_admin,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
        )
        ordered_ids = list(
            final_approver_candidates_for_record(record, self.hou_submitter).values_list(
                "pk", flat=True
            )
        )
        self.assertLess(
            ordered_ids.index(self.hod_candidate.pk),
            ordered_ids.index(self.pc_candidate.pk),
        )
        self.assertLess(
            ordered_ids.index(admin_user.pk),
            ordered_ids.index(self.pc_candidate.pk),
        )
        self.assertLess(
            ordered_ids.index(self.pc_candidate.pk),
            ordered_ids.index(self.lecturer_submitter.pk),
        )


class ValidateSelectionTests(FinalApproverFixtures):
    def test_accepts_valid_candidate(self):
        record = self._record()
        user = validate_final_approver_selection(
            record,
            self.hou_submitter,
            self.hod_candidate.pk,
        )
        self.assertEqual(user.pk, self.hod_candidate.pk)

    def test_rejects_submitter(self):
        record = self._record()
        with self.assertRaises(ValidationError) as ctx:
            validate_final_approver_selection(
                record,
                self.hou_submitter,
                self.hou_submitter.pk,
            )
        self.assertIn(TARGET_FINAL_APPROVER_LABEL, str(ctx.exception))

    def test_rejects_pc_assignee(self):
        record = self._record()
        with self.assertRaises(ValidationError) as ctx:
            validate_final_approver_selection(
                record,
                self.hou_submitter,
                self.pc_candidate.pk,
                pc_user_id=self.pc_candidate.pk,
            )
        self.assertIn("Program Coordinator", str(ctx.exception))

    def test_rejects_cross_branch(self):
        record = self._record()
        with self.assertRaises(ValidationError) as ctx:
            validate_final_approver_selection(
                record,
                self.hou_submitter,
                self.sohar_staff.pk,
            )
        self.assertIn("branch", str(ctx.exception).lower())

    def test_rejects_wrong_unit(self):
        record = self._record()
        with self.assertRaises(ValidationError) as ctx:
            validate_final_approver_selection(
                record,
                self.hou_submitter,
                self.wrong_unit_staff.pk,
            )
        self.assertIn("unit", str(ctx.exception).lower())

    def test_rejects_inactive_user(self):
        record = self._record()
        with self.assertRaises(ValidationError) as ctx:
            validate_final_approver_selection(
                record,
                self.hou_submitter,
                self.inactive_staff.pk,
            )
        self.assertIn("active", str(ctx.exception).lower())


class SubmitterResolutionTests(FinalApproverFixtures):
    def test_resolves_owner(self):
        record = SimpleNamespace(owner=self.lecturer_submitter)
        self.assertEqual(get_workflow_submitter(record), self.lecturer_submitter)

    def test_resolves_created_by(self):
        record = SimpleNamespace(created_by=self.lecturer_submitter)
        self.assertEqual(get_workflow_submitter(record), self.lecturer_submitter)

    def test_handles_missing_submitter(self):
        self.assertIsNone(get_workflow_submitter(None))
        self.assertIsNone(get_workflow_submitter(SimpleNamespace()))

    def test_offering_uses_course_coordinator_from_source_cdp(self):
        offering = self._offering(source_cdp=self.cdp, created_by=self.offering_creator)
        self.assertEqual(get_workflow_submitter(offering), self.cdp_owner)

    def test_offering_without_source_cdp_uses_created_by(self):
        offering = self._offering(source_cdp=None, created_by=self.offering_creator)
        self.assertEqual(get_workflow_submitter(offering), self.offering_creator)
