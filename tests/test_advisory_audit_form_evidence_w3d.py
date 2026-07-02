from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.advising.advisory_audit_checks import (
    _check_f_mapping_forms,
    _check_g_withdrawal,
    build_header_checklist_context,
)
from apps.advising.advisory_audit_comments import build_system_auditor_comments_for_advisor_row
from apps.advising.advisory_audit_docx import build_advisory_audit_docx_context
from apps.advising.advisory_audit_form_evidence import (
    action_matches_audit_term,
    find_advising_session_evidence,
    find_level_mixing_undertaking_evidence,
    probation_evidence_summary_for_advisor_row,
    summarize_advising_session_evidence_for_samples,
)
from apps.advising.advisory_audit_sampling import student_has_mixing_status
from apps.advising.advisory_audit_services import generate_advisory_audit_run
from apps.advising.policy_registry import DEFAULT_POLICY_PACK_CODE
from apps.advising.policy_services import get_active_policy_version
from apps.advising.models import (
    AdvisingAction,
    AdvisingStudentProfile,
    AdvisoryAuditAdvisorRow,
    AdvisoryAuditRun,
    AdvisoryAuditSampleRow,
    StudentCurrentRegistration,
    StudentRuleEvaluationItem,
    StudentRuleEvaluationRun,
)

User = get_user_model()


def _term_payload(*, year="2026", semester="Spring", form_date="2026-03-01"):
    return {
        "academic_year": year,
        "semester": semester,
        "form_date": form_date,
    }


def _official_action(
    *,
    profile,
    owner,
    action_type,
    status,
    payload=None,
    advisor_signed_at=None,
):
    now = advisor_signed_at or timezone.now()
    return AdvisingAction.objects.create(
        student=profile,
        owner=owner,
        created_by=owner,
        action_type=action_type,
        status=status,
        structured_payload_json=payload or _term_payload(),
        advisor_signed_at=now,
        student_signed_at=now if status == AdvisingAction.STATUS_COMPLETED else None,
    )


class AdvisoryAuditFormEvidenceW3DTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_registrar, _ = Role.objects.get_or_create(key="REGISTRAR_W3D", defaults={"name": "Registrar"})
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER_W3D", defaults={"name": "Lecturer"})
        cls.registrar = User.objects.create_user(
            username="w3d_registrar",
            email="w3d_registrar@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.registrar,
            name="W3D Registrar",
            email=cls.registrar.email,
            role=cls.role_registrar,
            unit="EECE",
        )
        cls.advisor = User.objects.create_user(
            username="w3d_advisor",
            email="w3d_advisor@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="W3D Advisor",
            email=cls.advisor.email,
            role=cls.role_lecturer,
            unit="EECE",
        )

    def _run(self, *, label="2026 Spring", code="2026SP"):
        return AdvisoryAuditRun.objects.create(
            created_by=self.registrar,
            scope_unit="EECE",
            target_term_label=label,
            target_term_code=code,
            summary_json={},
        )

    def _advisor_row(self, run=None):
        return AdvisoryAuditAdvisorRow.objects.create(
            run=run or self._run(),
            advisor=self.advisor,
            advisee_count=1,
            sample_size=1,
        )

    def _profile(self, **kwargs):
        defaults = {
            "advisor": self.advisor,
            "student_id": "12W3D001",
            "student_name": "W3D Student",
            "status_code": "STD",
            "source_freshness_json": {
                "advisee_report_refreshed_at": "2026-01-01T00:00:00+00:00",
            },
        }
        defaults.update(kwargs)
        profile = AdvisingStudentProfile.objects.create(**defaults)
        StudentCurrentRegistration.objects.create(profile=profile, course_code="EGCO1100")
        return profile

    def _sample(self, advisor_row, profile, *, checks_json=None):
        return AdvisoryAuditSampleRow.objects.create(
            advisor_row=advisor_row,
            profile=profile,
            student_id=profile.student_id,
            student_name=profile.student_name,
            checks_json=checks_json or {},
        )

    def _attach_level_mixing(self, profile):
        policy_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        run = StudentRuleEvaluationRun.objects.create(
            student=profile,
            policy_version=policy_version,
            snapshot_fingerprint="w3d-level-mixing",
            overall_status=StudentRuleEvaluationRun.OVERALL_CLEAR,
            simulation_mode=False,
        )
        StudentRuleEvaluationItem.objects.create(
            run=run,
            rule_code="level_mixing",
            rule_label="Level mixing",
            category="mixing",
            status=StudentRuleEvaluationItem.STATUS_PASS,
            allowed=True,
            data_used={"level_mixing_status": "ALLOWED"},
        )

    def test_advisor_signed_session_counts_as_meeting_evidence(self):
        run = self._run()
        row = self._advisor_row(run)
        profile = self._profile()
        self._sample(row, profile)
        _official_action(
            profile=profile,
            owner=self.advisor,
            action_type=AdvisingAction.TYPE_FORM_ADVISING_SESSION,
            status=AdvisingAction.STATUS_ADVISOR_SIGNED,
        )
        status = summarize_advising_session_evidence_for_samples(row)
        self.assertEqual(status, "Advisor-signed advising session found for sampled advisee(s).")
        self.assertIsNotNone(find_advising_session_evidence(profile, run))

    def test_completed_session_produces_student_signed_wording(self):
        run = self._run()
        row = self._advisor_row(run)
        profile = self._profile(student_id="12W3D002")
        self._sample(row, profile)
        _official_action(
            profile=profile,
            owner=self.advisor,
            action_type=AdvisingAction.TYPE_FORM_ADVISING_SESSION,
            status=AdvisingAction.STATUS_COMPLETED,
        )
        status = summarize_advising_session_evidence_for_samples(row)
        self.assertEqual(status, "Student-signed advising session found for sampled advisee(s).")

    def test_no_advising_session_produces_missing_meeting_status(self):
        run = self._run()
        row = self._advisor_row(run)
        profile = self._profile(student_id="12W3D003")
        self._sample(row, profile)
        status = summarize_advising_session_evidence_for_samples(row)
        self.assertEqual(
            status,
            "Advising session records missing or not found for sampled advisee(s).",
        )

    def test_term_filter_excludes_prior_term_official_actions(self):
        run = self._run(label="2026 Spring", code="2026SP")
        profile = self._profile(student_id="12W3D004")
        action = _official_action(
            profile=profile,
            owner=self.advisor,
            action_type=AdvisingAction.TYPE_FORM_ADVISING_SESSION,
            status=AdvisingAction.STATUS_COMPLETED,
            payload=_term_payload(year="2025", semester="Fall", form_date="2025-10-01"),
        )
        self.assertFalse(action_matches_audit_term(action, run))
        self.assertIsNone(find_advising_session_evidence(profile, run))

    def test_probation_pool_empty_gives_blank_probation_marks(self):
        self._profile(student_id="12W3D005", is_on_probation=False)
        row = self._advisor_row()
        summary = probation_evidence_summary_for_advisor_row(row)
        self.assertEqual(summary["probation_yes"], "")
        self.assertEqual(summary["probation_no"], "")
        ctx = build_header_checklist_context(row)
        self.assertEqual(ctx["probation_yes"], "")
        self.assertEqual(ctx["probation_no"], "")

    def test_probation_advisee_with_official_undertaking_gives_probation_yes(self):
        run = self._run()
        row = self._advisor_row(run)
        profile = self._profile(student_id="12W3D006", is_on_probation=True)
        _official_action(
            profile=profile,
            owner=self.advisor,
            action_type=AdvisingAction.TYPE_FORM_PROBATION_UNDERTAKING,
            status=AdvisingAction.STATUS_ADVISOR_SIGNED,
        )
        ctx = build_header_checklist_context(row)
        self.assertEqual(ctx["probation_yes"], "✓")
        self.assertEqual(ctx["probation_no"], "")

    def test_probation_advisee_without_undertaking_gives_probation_no(self):
        run = self._run()
        row = self._advisor_row(run)
        self._profile(student_id="12W3D007", is_on_probation=True, probation_label="On probation")
        ctx = build_header_checklist_context(row)
        self.assertEqual(ctx["probation_yes"], "")
        self.assertEqual(ctx["probation_no"], "X")

    def test_draft_and_cancelled_official_actions_do_not_count(self):
        run = self._run()
        profile = self._profile(student_id="12W3D008")
        AdvisingAction.objects.create(
            student=profile,
            owner=self.advisor,
            created_by=self.advisor,
            action_type=AdvisingAction.TYPE_FORM_ADVISING_SESSION,
            status=AdvisingAction.STATUS_DRAFT,
            structured_payload_json=_term_payload(),
        )
        cancelled = AdvisingAction.objects.create(
            student=profile,
            owner=self.advisor,
            created_by=self.advisor,
            action_type=AdvisingAction.TYPE_FORM_ADVISING_SESSION,
            status=AdvisingAction.STATUS_CANCELLED,
            structured_payload_json=_term_payload(),
            advisor_signed_at=timezone.now(),
        )
        self.assertIsNone(find_advising_session_evidence(profile, run))
        self.assertFalse(action_matches_audit_term(cancelled, run) and cancelled.status in {
            AdvisingAction.STATUS_ADVISOR_SIGNED,
            AdvisingAction.STATUS_COMPLETED,
        })

    def test_level_mixing_student_with_undertaking_no_missing_mixing_comment(self):
        run = self._run()
        row = self._advisor_row(run)
        profile = self._profile(student_id="12W3D009")
        self._attach_level_mixing(profile)
        self._sample(row, profile)
        _official_action(
            profile=profile,
            owner=self.advisor,
            action_type=AdvisingAction.TYPE_FORM_LEVEL_MIXING_UNDERTAKING,
            status=AdvisingAction.STATUS_ADVISOR_SIGNED,
        )
        self.assertTrue(student_has_mixing_status(profile))
        text = build_system_auditor_comments_for_advisor_row(row)
        self.assertNotIn("Mixing higher-level courses undertaking missing", text)

    def test_level_mixing_student_without_undertaking_triggers_missing_comment(self):
        run = self._run()
        row = self._advisor_row(run)
        profile = self._profile(student_id="12W3D010")
        self._attach_level_mixing(profile)
        self._sample(row, profile)
        text = build_system_auditor_comments_for_advisor_row(row)
        self.assertIn(
            "Mixing higher-level courses undertaking missing for selected mixing advisee(s)",
            text,
        )

    def test_f_mapping_unchanged_when_mixing_undertaking_exists(self):
        run = self._run()
        profile = self._profile(student_id="12W3D011", status_code="STD")
        self._attach_level_mixing(profile)
        _official_action(
            profile=profile,
            owner=self.advisor,
            action_type=AdvisingAction.TYPE_FORM_LEVEL_MIXING_UNDERTAKING,
            status=AdvisingAction.STATUS_COMPLETED,
        )
        self.assertIsNotNone(find_level_mixing_undertaking_evidence(profile, run))
        result = _check_f_mapping_forms(profile, advisor_has_pt_advisees=False)
        self.assertEqual(result["value"], "NA")

    def test_g_withdrawal_unchanged(self):
        profile = self._profile(student_id="12W3D012")
        result = _check_g_withdrawal(profile)
        self.assertIn(result["value"], {"NA", "Review"})

    def test_docx_context_includes_meeting_records_status(self):
        run = self._run()
        row = self._advisor_row(run)
        profile = self._profile(student_id="12W3D013")
        self._sample(row, profile)
        _official_action(
            profile=profile,
            owner=self.advisor,
            action_type=AdvisingAction.TYPE_FORM_ADVISING_SESSION,
            status=AdvisingAction.STATUS_COMPLETED,
        )
        ctx = build_advisory_audit_docx_context(row, auditor_user=self.registrar)
        self.assertIn("meeting_records_status", ctx)
        self.assertEqual(
            ctx["meeting_records_status"],
            "Student-signed advising session found for sampled advisee(s).",
        )

    def test_existing_advisory_audit_generation_still_works(self):
        profile = self._profile(student_id="12W3D014")
        run = generate_advisory_audit_run(
            actor=self.registrar,
            selected_advisor_ids=[self.advisor.pk],
        )
        row = AdvisoryAuditAdvisorRow.objects.get(run=run, advisor=self.advisor)
        self.assertGreaterEqual(row.sample_rows.count(), 1)
        sample = row.sample_rows.first()
        self.assertEqual(sample.student_id, profile.student_id)
        ctx = build_advisory_audit_docx_context(row, auditor_user=self.registrar)
        self.assertTrue(ctx.get("advisor_name"))
        self.assertIn("meeting_records_status", ctx)
