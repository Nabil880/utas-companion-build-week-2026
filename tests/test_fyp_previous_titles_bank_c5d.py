"""FYP Phase C5D — previous completed FYP projects bank, lookback, and browse access."""

from datetime import date, timedelta
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence
from apps.final_year_projects import ai_review_services as ai_services
from apps.final_year_projects import title_bank_services as bank_services
from apps.final_year_projects.models import (
    FYPHoUProposalDecision,
    FYPPreviousTitle,
    FYPPreviousTitleSourceType,
    FYPProposalAIReviewStatus,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPProposal,
    FYPProposalStudent,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.term_resolution import (
    get_recent_fyp_semester_window,
    resolve_academic_term_row_for_fyp_term,
)
from apps.workflows.models import AuditLog

FALL_2025_SEMESTER_NUMBER = 68
SPRING_2026_SEMESTER_NUMBER = 69
FALL_2026_SEMESTER_NUMBER = 71
SPRING_2027_SEMESTER_NUMBER = 72
EECE_UNIT = "C5D FYP Unit"


def _staff(user, *, unit, spec, branch, role):
    StaffProfile.objects.create(
        user=user,
        name=user.username.replace("_", " ").title(),
        email=user.email,
        unit=unit,
        specialization=spec,
        branch=branch,
        role=role,
    )


def _align_cycle_and_template(cycle, template, *, semester: str, academic_year: str, display_name: str):
    cycle.semester = semester
    cycle.academic_year = academic_year
    cycle.display_name = display_name
    cycle.save(update_fields=["semester", "academic_year", "display_name", "updated_at"])
    template.semester = semester
    template.academic_year = academic_year
    template.save(update_fields=["semester", "academic_year", "updated_at"])


def _manual_bank_entry(**kwargs) -> FYPPreviousTitle:
    title = kwargs.pop("title")
    defaults = {
        "normalized_title": bank_services.normalize_project_title(title),
        "specialization": "Computer Engineering",
        "level": ProjectCoordinatorLevel.BTECH_B,
        "unit": EECE_UNIT,
        "branch": UtasBranch.MUSCAT,
        "academic_year": "2025-26",
        "semester": "S2",
        "semester_number": SPRING_2026_SEMESTER_NUMBER,
        "student_count": 2,
        "source_type": FYPPreviousTitleSourceType.MANUAL,
    }
    defaults.update(kwargs)
    return FYPPreviousTitle.objects.create(title=title, **defaults)


_C5D_FLAGS = dict(
    FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
    FYP_ENABLE_PANEL_REVIEW=False,
    FYP_ENABLE_AI_PROPOSAL_REVIEW=True,
    FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW=True,
    FYP_ENABLE_STUDENT_ASSIGNMENT=True,
    FYP_ENABLE_HOU_APPROVAL=True,
    FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION=False,
    FYP_ENABLE_ADVANCED_WORKFLOW=False,
    FYP_AI_REVIEW_PROVIDER="mock",
    FYP_CURRENT_SEMESTER_NUMBER=FALL_2026_SEMESTER_NUMBER,
)


@override_settings(**_C5D_FLAGS)
class FYPPreviousTitlesBankC5DTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
        cls.role_avc, _ = Role.objects.get_or_create(key="AVC", defaults={"name": "Assistant VC"})
        cls.role_vc, _ = Role.objects.get_or_create(key="VC", defaults={"name": "VC"})
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.pc = User.objects.create_user("c5d_pc", "c5d_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c5d_upc", "c5d_upc@test.edu", "pass")
        cls.hou = User.objects.create_user("c5d_hou", "c5d_hou@test.edu", "pass")
        cls.hod = User.objects.create_user("c5d_hod", "c5d_hod@test.edu", "pass")
        cls.avc = User.objects.create_user("c5d_avc", "c5d_avc@test.edu", "pass")
        cls.vc = User.objects.create_user("c5d_vc", "c5d_vc@test.edu", "pass")
        cls.sup = User.objects.create_user("c5d_sup", "c5d_sup@test.edu", "pass")
        cls.coord = User.objects.create_user("c5d_coord", "c5d_coord@test.edu", "pass")
        cls.pc_sohar = User.objects.create_user("c5d_pc_s", "c5d_pc_s@test.edu", "pass")
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.hou, cls.role_hou),
            (cls.hod, cls.role_hod),
            (cls.avc, cls.role_avc),
            (cls.vc, cls.role_vc),
            (cls.sup, cls.role_lec),
            (cls.coord, cls.role_lec),
        ):
            _staff(u, unit=EECE_UNIT, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=role)
        _staff(
            cls.pc_sohar,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=cls.role_pc,
        )
        cls.tpl = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        cls.cycle = cls.tpl.unit_cycle
        _align_cycle_and_template(
            cls.cycle,
            cls.tpl,
            semester="S1",
            academic_year="2026-27",
            display_name="FYP Fall 2026",
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            user=cls.coord,
        )
        cls.assign = FYPSupervisorAssignment.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
            required_proposal_count=1,
        )
        cls.proposal = FYPProposal.objects.create(
            assignment=cls.assign,
            slot=1,
            title="Renewable Energy Monitoring Platform",
            description="Monitor renewable energy sources with IoT sensors.",
            objectives="Build monitoring dashboard for solar and wind data.",
            status=FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
        )

    def _mark_completed(self, proposal, *, status=FYPProposal.STATUS_PANEL_APPROVED):
        proposal.status = status
        proposal.selected_for_hou = True
        proposal.save()
        if not proposal.students.exists():
            FYPProposalStudent.objects.create(
                proposal=proposal,
                student_id=f"STU-{proposal.pk}",
                student_name="Student One",
            )
        self.tpl.hou_package_state = FYPTemplate.HOU_PACKAGE_APPROVED
        self.tpl.hou_approved_at = timezone.now()
        self.tpl.save()
        now = timezone.now()
        FYPHoUProposalDecision.objects.update_or_create(
            proposal=proposal,
            template=self.tpl,
            package_round=self.tpl.hou_package_round or 1,
            defaults={
                "decision": FYPHoUProposalDecision.DECISION_APPROVED,
                "remarks": "",
                "decided_by": self.hou,
                "decided_at": now,
            },
        )

    def test_normalize_project_title_strips_noise(self):
        self.assertEqual(
            bank_services.normalize_project_title("  IoT-Based Smart Attendance!!! "),
            "iot based smart attendance",
        )
        self.assertEqual(bank_services.normalize_project_title(""), "")

    def test_lookback_window_skips_summer_and_counts_four(self):
        fall_2026 = AcademicTermSequence.objects.get(semester_number=FALL_2026_SEMESTER_NUMBER)
        window = get_recent_fyp_semester_window(fall_2026, count=4)
        labels = [row.term_label for row in window]
        self.assertEqual(
            labels,
            ["2026 Spring", "2025 Fall", "2025 Spring", "2024 Fall"],
        )
        self.assertTrue(all(row.term_code != AcademicTermSequence.TERM_SUMMER for row in window))

    def test_panel_approved_completed_proposal_enters_bank(self):
        self._mark_completed(self.proposal, status=FYPProposal.STATUS_PANEL_APPROVED)
        counts = bank_services.sync_previous_titles_from_approved_proposals(all_history=True)
        self.assertEqual(counts["created"], 1)
        entry = FYPPreviousTitle.objects.get(source_proposal=self.proposal)
        self.assertEqual(entry.student_count, 1)
        self.assertEqual(entry.semester_number, FALL_2026_SEMESTER_NUMBER)

    def test_coordinator_approved_completed_proposal_enters_bank(self):
        self._mark_completed(self.proposal, status=FYPProposal.STATUS_COORDINATOR_APPROVED)
        counts = bank_services.sync_previous_titles_from_approved_proposals(all_history=True)
        self.assertEqual(counts["created"], 1)

    def test_hou_approved_without_students_does_not_enter_bank(self):
        self.proposal.status = FYPProposal.STATUS_PANEL_APPROVED
        self.proposal.selected_for_hou = True
        self.proposal.save()
        self.tpl.hou_package_state = FYPTemplate.HOU_PACKAGE_APPROVED
        self.tpl.hou_approved_at = timezone.now()
        self.tpl.save()
        FYPHoUProposalDecision.objects.create(
            proposal=self.proposal,
            template=self.tpl,
            package_round=1,
            decision=FYPHoUProposalDecision.DECISION_APPROVED,
            decided_by=self.hou,
            decided_at=timezone.now(),
        )
        counts = bank_services.sync_previous_titles_from_approved_proposals(all_history=True)
        self.assertEqual(counts["created"], 0)
        self.assertGreaterEqual(counts["excluded_no_students"], 1)

    def test_selected_without_students_does_not_enter_bank(self):
        self.proposal.status = FYPProposal.STATUS_PANEL_APPROVED
        self.proposal.selected_for_hou = True
        self.proposal.save()
        self.tpl.hou_package_state = FYPTemplate.HOU_PACKAGE_APPROVED
        self.tpl.hou_approved_at = timezone.now()
        self.tpl.save()
        counts = bank_services.sync_previous_titles_from_approved_proposals(all_history=True)
        self.assertEqual(counts["created"], 0)

    def test_coordinator_approved_without_hou_package_does_not_enter_bank(self):
        self.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        self.proposal.selected_for_hou = True
        self.proposal.save()
        FYPProposalStudent.objects.create(
            proposal=self.proposal, student_id="NOHOU", student_name="Student"
        )
        counts = bank_services.sync_previous_titles_from_approved_proposals(all_history=True)
        self.assertEqual(counts["created"], 0)
        self.assertGreaterEqual(counts["excluded_not_hou_approved"], 1)

    def test_ineligible_statuses_excluded(self):
        self.tpl.hou_package_state = FYPTemplate.HOU_PACKAGE_APPROVED
        self.tpl.hou_approved_at = timezone.now()
        self.tpl.save()
        for idx, status in enumerate(
            (
                FYPProposal.STATUS_DRAFT,
                FYPProposal.STATUS_PANEL_REJECTED,
                FYPProposal.STATUS_COORDINATOR_REJECTED,
                FYPProposal.STATUS_REVISION_REQUESTED,
                FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
            ),
            start=2,
        ):
            proposal = FYPProposal.objects.create(
                assignment=self.assign,
                slot=idx,
                title=f"Excluded {status}",
                status=status,
                selected_for_hou=True,
            )
            FYPProposalStudent.objects.create(
                proposal=proposal,
                student_id=f"X{idx}",
                student_name="Student",
            )
        counts = bank_services.sync_previous_titles_from_approved_proposals(all_history=True)
        self.assertEqual(counts["created"], 0)

    def test_blank_title_excluded(self):
        self.proposal.title = "   "
        self._mark_completed(self.proposal)
        counts = bank_services.sync_previous_titles_from_approved_proposals(all_history=True)
        self.assertEqual(counts["created"], 0)

    def test_summer_term_excluded_from_bank(self):
        _align_cycle_and_template(
            self.cycle,
            self.tpl,
            semester="Summer",
            academic_year="2026-27",
            display_name="Summer 2026-27",
        )
        self._mark_completed(self.proposal)
        counts = bank_services.sync_previous_titles_from_approved_proposals(all_history=True)
        self.assertEqual(counts["created"], 0)
        self.assertGreaterEqual(counts["excluded_summer"], 1)

    def test_sync_is_idempotent(self):
        self._mark_completed(self.proposal)
        first = bank_services.sync_previous_titles_from_approved_proposals(all_history=True)
        second = bank_services.sync_previous_titles_from_approved_proposals(all_history=True)
        self.assertEqual(first["created"], 1)
        self.assertEqual(second["created"], 0)
        self.assertEqual(FYPPreviousTitle.objects.filter(source_proposal=self.proposal).count(), 1)

    def test_updated_proposal_updates_bank_entry(self):
        self._mark_completed(self.proposal)
        bank_services.sync_previous_titles_from_approved_proposals(all_history=True)
        self.proposal.title = "Updated Renewable Energy Monitoring Platform"
        self.proposal.description = "Revised abstract content."
        self.proposal.save()
        counts = bank_services.sync_previous_titles_from_approved_proposals(all_history=True)
        entry = FYPPreviousTitle.objects.get(source_proposal=self.proposal)
        self.assertEqual(counts["updated"], 1)
        self.assertEqual(entry.title, "Updated Renewable Energy Monitoring Platform")

    def test_duplicate_active_source_proposal_prevented(self):
        self._mark_completed(self.proposal)
        bank_services.sync_previous_titles_from_approved_proposals(all_history=True)
        payload = bank_services.build_title_bank_entry_from_proposal(self.proposal)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                FYPPreviousTitle.objects.create(**payload)

    def test_default_sync_excludes_current_term_without_all_history(self):
        self._mark_completed(self.proposal)
        counts = bank_services.sync_previous_titles_from_approved_proposals(
            all_history=False,
            lookback=4,
        )
        self.assertEqual(counts["created"], 0)
        self.assertGreaterEqual(counts["excluded_outside_lookback"], 1)

    def test_all_history_sync_includes_current_term(self):
        self._mark_completed(self.proposal)
        counts = bank_services.sync_previous_titles_from_approved_proposals(all_history=True)
        self.assertEqual(counts["created"], 1)

    def test_similarity_uses_last_four_fyp_semesters_and_excludes_current(self):
        _manual_bank_entry(
            title="IoT-Based Smart Attendance System",
            semester_number=SPRING_2026_SEMESTER_NUMBER,
            academic_year="2025-26",
            semester="S2",
        )
        current_cycle_entry = _manual_bank_entry(
            title="Current Cycle Attendance Clone",
            semester_number=FALL_2026_SEMESTER_NUMBER,
            academic_year="2026-27",
            semester="S1",
        )
        old_entry = _manual_bank_entry(
            title="Ancient Unrelated Archive",
            semester_number=1,
            academic_year="2010-11",
            semester="S1",
        )
        query = FYPProposal.objects.create(
            assignment=self.assign,
            slot=2,
            title="Smart IoT Attendance Monitoring System",
            description="Monitor student attendance with IoT sensors.",
            objectives="Build attendance monitoring dashboard.",
            status=FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
        )
        matches = bank_services.find_similar_previous_titles(query, limit=5)
        matched_titles = {row["title"] for row in matches}
        self.assertIn("IoT-Based Smart Attendance System", matched_titles)
        self.assertNotIn(current_cycle_entry.title, matched_titles)
        self.assertNotIn(old_entry.title, matched_titles)

    def test_unrelated_title_returns_no_match(self):
        _manual_bank_entry(title="Blockchain Supply Chain Analytics")
        query = FYPProposal.objects.create(
            assignment=self.assign,
            slot=2,
            title="Renewable Energy Microgrid Controller",
            description="Control microgrid power distribution.",
            objectives="Optimize renewable microgrid output.",
            status=FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
        )
        matches = bank_services.find_similar_previous_titles(query, limit=5)
        self.assertEqual(matches, [])
        summary = bank_services.build_similarity_summary_for_proposal(query, matches)
        self.assertIn("bank was checked", summary.lower())
        self.assertIn("no close matches", summary.lower())

    def test_similarity_uses_advisory_wording(self):
        summary = bank_services.build_similarity_summary_for_proposal(
            self.proposal,
            [
                {
                    "title": "Prior Title",
                    "similarity_label": "Moderate similarity",
                    "similarity_score": 0.5,
                    "specialization": "Computer Engineering",
                    "level": "B.Tech.B",
                    "semester_label": "S1",
                    "supervisor_name": "",
                    "reason_snippet": "Similar title terms: renewable, energy",
                }
            ],
        )
        lowered = summary.lower()
        self.assertIn("potentially similar", lowered)
        self.assertIn("review for originality", lowered)
        self.assertNotIn("plagiar", lowered)

    def test_mock_ai_review_uses_completed_projects_bank(self):
        _manual_bank_entry(title="Renewable Energy Monitoring Platform")
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal,
            requested_by=self.coord,
        )
        self.assertIn("potentially similar", review.similarity_summary.lower())
        self.assertIn("review for originality", review.similarity_summary.lower())

    def test_ai_review_similarity_summary_excludes_student_data(self):
        FYPProposalStudent.objects.create(
            proposal=self.proposal,
            student_id="C5D-STU",
            student_name="Hidden Student Name",
        )
        _manual_bank_entry(
            title="IoT-Based Smart Attendance System",
            supervisor_name="Hidden Student Name",
        )
        self.proposal.title = "Smart IoT Attendance Monitoring System"
        self.proposal.save()
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal,
            requested_by=self.coord,
        )
        blob = (review.similarity_summary or "").lower()
        self.assertNotIn("hidden student", blob)
        self.assertNotIn("c5d-stu", blob)

    def test_upc_can_access_previous_projects_page(self):
        _manual_bank_entry(title="Visible Completed Project")
        client = Client()
        client.force_login(self.upc)
        url = reverse("final_year_projects:previous_completed_projects")
        response = client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Previous Completed FYP Projects")
        self.assertContains(response, "Visible Completed Project")
        self.assertNotContains(response, "Hidden Student")

    def test_previous_projects_grouped_by_specialization_and_term(self):
        _manual_bank_entry(
            title="CE Spring Project",
            specialization="Computer Engineering",
            semester_number=SPRING_2026_SEMESTER_NUMBER,
        )
        _manual_bank_entry(
            title="EE Spring Project",
            specialization="Electrical Engineering",
            semester_number=SPRING_2026_SEMESTER_NUMBER,
        )
        client = Client()
        client.force_login(self.upc)
        response = client.get(reverse("final_year_projects:previous_completed_projects"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Computer Engineering")
        self.assertContains(response, "Electrical Engineering")
        self.assertContains(response, "CE Spring Project")
        self.assertContains(response, "EE Spring Project")

    def test_pc_sees_scoped_specialization_only(self):
        _manual_bank_entry(title="Scoped CE Project", specialization="Computer Engineering")
        _manual_bank_entry(
            title="Other Spec Project",
            specialization="Electrical Engineering",
            semester_number=SPRING_2026_SEMESTER_NUMBER,
        )
        client = Client()
        client.force_login(self.pc)
        response = client.get(reverse("final_year_projects:previous_completed_projects"))
        self.assertContains(response, "Scoped CE Project")
        self.assertNotContains(response, "Other Spec Project")

    def test_hou_and_leadership_read_only_access(self):
        _manual_bank_entry(title="Leadership Visible Project")
        for user in (self.hou, self.hod, self.avc, self.vc):
            client = Client()
            client.force_login(user)
            response = client.get(reverse("final_year_projects:previous_completed_projects"))
            self.assertEqual(response.status_code, 200, msg=user.username)
            self.assertContains(response, "Leadership Visible Project")

    def test_supervisor_denied_previous_projects_page(self):
        client = Client()
        client.force_login(self.sup)
        response = client.get(reverse("final_year_projects:previous_completed_projects"))
        self.assertEqual(response.status_code, 403)

    def test_cross_branch_pc_denied_other_branch_rows(self):
        _manual_bank_entry(title="Muscat Project", branch=UtasBranch.MUSCAT)
        client = Client()
        client.force_login(self.pc_sohar)
        response = client.get(reverse("final_year_projects:previous_completed_projects"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Muscat Project")

    def test_browse_page_default_excludes_summer_rows(self):
        _manual_bank_entry(
            title="Summer Completed Project",
            semester="Summer",
            semester_number=None,
        )
        _manual_bank_entry(title="Regular Completed Project")
        client = Client()
        client.force_login(self.upc)
        response = client.get(reverse("final_year_projects:previous_completed_projects"))
        self.assertContains(response, "Regular Completed Project")
        self.assertNotContains(response, "Summer Completed Project")

    def test_bulk_sync_logs_audit_when_user_provided(self):
        self._mark_completed(self.proposal)
        before = AuditLog.objects.filter(action="FYP_PREVIOUS_TITLES_BANK_SYNCED").count()
        bank_services.sync_previous_titles_from_approved_proposals(user=self.pc, all_history=True)
        after = AuditLog.objects.filter(action="FYP_PREVIOUS_TITLES_BANK_SYNCED").count()
        self.assertEqual(after, before + 1)

    def test_management_command_prints_extended_counts(self):
        self._mark_completed(self.proposal)
        out = StringIO()
        call_command("sync_fyp_previous_titles", "--all-history", stdout=out)
        output = out.getvalue()
        self.assertIn("created=1", output)
        self.assertIn("excluded_no_students=", output)

    def test_management_command_all_history_flag(self):
        self._mark_completed(self.proposal)
        out = StringIO()
        call_command("sync_fyp_previous_titles", "--all-history", stdout=out)
        self.assertIn("created=1", out.getvalue())

    def test_fyp_home_shows_previous_projects_link_for_upc(self):
        client = Client()
        client.force_login(self.upc)
        response = client.get(reverse("final_year_projects:home"))
        self.assertContains(response, "Previous Completed FYP Projects")

    def test_empty_bank_status_and_message(self):
        ctx = bank_services.resolve_similarity_check_context(self.proposal, [])
        self.assertEqual(ctx["status"], bank_services.SIMILARITY_CHECK_EMPTY)
        self.assertEqual(
            ctx["message"],
            "No previous completed project records are available for comparison.",
        )
        self.assertEqual(ctx["badge_label"], "Bank empty")

    def test_checked_no_matches_status_when_bank_populated(self):
        _manual_bank_entry(title="Blockchain Supply Chain Analytics")
        matches = bank_services.find_similar_previous_titles(self.proposal)
        ctx = bank_services.resolve_similarity_check_context(self.proposal, matches)
        self.assertEqual(ctx["status"], bank_services.SIMILARITY_CHECK_CHECKED_NO_MATCHES)
        self.assertIn("bank was checked", ctx["message"].lower())
        self.assertIn("no close matches", ctx["message"].lower())
        self.assertNotIn("records are available for comparison", ctx["message"].lower())

    def test_matches_found_status_includes_closest_title(self):
        _manual_bank_entry(title="Renewable Energy Monitoring Platform")
        matches = bank_services.find_similar_previous_titles(self.proposal)
        ctx = bank_services.resolve_similarity_check_context(self.proposal, matches)
        self.assertEqual(ctx["status"], bank_services.SIMILARITY_CHECK_MATCHES_FOUND)
        self.assertIn("Potentially similar", ctx["message"])
        self.assertIn("Renewable Energy Monitoring Platform", ctx["message"])

    def test_empty_bank_ai_review_ignores_provider_similarity_wording(self):
        from unittest.mock import patch

        from apps.final_year_projects import ai_review_provider as provider

        with patch.object(
            provider,
            "call_openai_chat_json",
            return_value=(
                {
                    "summary": "Advisory summary.",
                    "similarity_summary": (
                        "No previous completed projects were identified for comparison."
                    ),
                    "originality_risk": "LOW",
                    "feasibility_risk": "LOW",
                    "scope_risk": "LOW",
                    "clarity_risk": "LOW",
                    "suggested_improvements": [],
                    "suggested_title_revision": "",
                    "recommendation": "PROCEED",
                    "ethics_or_safety_notes": "",
                },
                "gpt-test-model",
            ),
        ):
            with override_settings(FYP_AI_REVIEW_PROVIDER="platform_ai", OPENAI_API_KEY="test-key"):
                review = ai_services.request_proposal_ai_review(
                    proposal=self.proposal,
                    requested_by=self.coord,
                )
                if review.status == FYPProposalAIReviewStatus.PENDING:
                    from tests.test_fyp_ai_proposal_review_provider_c5e import (
                        _run_queued_platform_ai_review,
                    )

                    _run_queued_platform_ai_review(review)
                review.refresh_from_db()
        self.assertIn(
            "No previous completed project records are available for comparison.",
            review.similarity_summary,
        )
        self.assertNotIn(
            "No previous completed projects were identified for comparison.",
            review.similarity_summary,
        )

    def test_ai_card_shows_similarity_badge_for_empty_bank(self):
        from unittest.mock import patch

        from apps.final_year_projects import ai_review_provider as provider
        from apps.final_year_projects.models import FYPProposalAIReviewStatus

        with patch.object(
            provider,
            "call_openai_chat_json",
            return_value=(
                {
                    "summary": "Advisory summary.",
                    "similarity_summary": "Custom provider similarity text.",
                    "originality_risk": "LOW",
                    "feasibility_risk": "LOW",
                    "scope_risk": "LOW",
                    "clarity_risk": "LOW",
                    "suggested_improvements": [],
                    "suggested_title_revision": "",
                    "recommendation": "PROCEED",
                    "ethics_or_safety_notes": "",
                },
                "gpt-test-model",
            ),
        ):
            with override_settings(FYP_AI_REVIEW_PROVIDER="platform_ai", OPENAI_API_KEY="test-key"):
                review = ai_services.request_proposal_ai_review(
                    proposal=self.proposal,
                    requested_by=self.coord,
                )
                if review.status == FYPProposalAIReviewStatus.PENDING:
                    from tests.test_fyp_ai_proposal_review_provider_c5e import (
                        _run_queued_platform_ai_review,
                    )

                    _run_queued_platform_ai_review(review)
        client = Client()
        client.force_login(self.coord)
        url = reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[self.cycle.pk, self.tpl.pk, self.proposal.pk],
        )
        response = client.get(url)
        self.assertContains(response, "No similarity sources available")
        self.assertContains(response, "Previous completed projects")
        self.assertContains(response, "Current-cycle approved proposals")
        self.assertContains(
            response,
            "No previous completed project records are available for comparison.",
        )

    def test_ai_card_empty_bank_hides_directly_match_wording(self):
        from unittest.mock import patch

        from apps.final_year_projects import ai_review_provider as provider
        from apps.final_year_projects.models import FYPProposalAIReviewStatus

        misleading = (
            "No previous completed projects were found that directly match the proposal's concept."
        )
        with patch.object(
            provider,
            "call_openai_chat_json",
            return_value=(
                {
                    "summary": "Advisory summary.",
                    "similarity_summary": misleading,
                    "originality_risk": "LOW",
                    "feasibility_risk": "LOW",
                    "scope_risk": "LOW",
                    "clarity_risk": "LOW",
                    "suggested_improvements": [],
                    "suggested_title_revision": "",
                    "recommendation": "PROCEED",
                    "ethics_or_safety_notes": "",
                },
                "gpt-test-model",
            ),
        ):
            with override_settings(FYP_AI_REVIEW_PROVIDER="platform_ai", OPENAI_API_KEY="test-key"):
                review = ai_services.request_proposal_ai_review(
                    proposal=self.proposal,
                    requested_by=self.coord,
                )
                if review.status == FYPProposalAIReviewStatus.PENDING:
                    from tests.test_fyp_ai_proposal_review_provider_c5e import (
                        _run_queued_platform_ai_review,
                    )

                    _run_queued_platform_ai_review(review)
        client = Client()
        client.force_login(self.coord)
        url = reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[self.cycle.pk, self.tpl.pk, self.proposal.pk],
        )
        response = client.get(url)
        self.assertContains(
            response,
            "No previous completed project records are available for comparison.",
        )
        self.assertNotContains(response, "directly match")

    def test_report_command_runs_without_student_names(self):
        _manual_bank_entry(
            title="IoT Campus Monitoring",
            supervisor_name="Hidden Supervisor",
        )
        out = StringIO()
        call_command(
            "report_fyp_previous_titles",
            "--branch",
            UtasBranch.MUSCAT,
            "--proposal-id",
            str(self.proposal.pk),
            stdout=out,
        )
        output = out.getvalue()
        self.assertIn("Total active bank records:", output)
        self.assertIn("Candidates after filters:", output)
        self.assertIn("IoT Campus Monitoring", output)
        self.assertNotIn("Hidden Supervisor", output)
        self.assertNotIn("Student One", output)

    def test_branch_filter_excludes_other_branch_entries(self):
        _manual_bank_entry(title="Muscat IoT Project", branch=UtasBranch.MUSCAT)
        _manual_bank_entry(
            title="Sohar IoT Project",
            branch=UtasBranch.SOHAR,
            semester_number=SPRING_2026_SEMESTER_NUMBER,
        )
        matches = bank_services.find_similar_previous_titles(self.proposal)
        titles = {row["title"] for row in matches}
        self.assertNotIn("Sohar IoT Project", titles)

    def test_below_threshold_entry_excluded_from_matches(self):
        _manual_bank_entry(title="Quantum Blockchain Metaverse")
        matches = bank_services.find_similar_previous_titles(self.proposal)
        self.assertEqual(matches, [])
        self.assertGreater(bank_services.count_bank_candidates_for_proposal(self.proposal), 0)
