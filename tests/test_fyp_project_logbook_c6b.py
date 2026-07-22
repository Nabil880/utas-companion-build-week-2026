"""FYP Phase C6B — Project Logbook foundation."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import logbook_services
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    FYPProjectLogbookEntry,
    FYPProjectLogbookEntryStatus,
    FYPProjectLogbookMeetingType,
    FYPProjectWorkspace,
    FYPProposal,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.workflows.models import AuditLog

from tests.fyp_workspace_test_helpers import (
    add_student_for_workspace_fixture,
    hou_approve_proposal_for_student_assignment,
)

EECE_UNIT = "Electrical, Electronics & Computer Engineering"
FYP_FLAGS = {
    "FYP_ENABLE_SUPERVISOR_PROPOSALS": True,
    "FYP_ENABLE_PANEL_REVIEW": False,
    "FYP_ENABLE_AI_PROPOSAL_REVIEW": True,
    "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW": True,
    "FYP_ENABLE_HOU_APPROVAL": True,
    "FYP_ENABLE_STUDENT_ASSIGNMENT": True,
}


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


def _entry_payload(**overrides):
    data = {
        "entry_date": date.today(),
        "week_no": 3,
        "meeting_type": FYPProjectLogbookMeetingType.SUPERVISION_MEETING,
        "work_completed": "Implemented initial prototype modules.",
        "issues_or_challenges": "Hardware delay.",
        "next_actions": "Complete integration testing next week.",
        "supervisor_feedback": "Good progress on prototype scope.",
    }
    data.update(overrides)
    return data


@override_settings(**FYP_FLAGS)
class FYPProjectLogbookC6BTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.pc = User.objects.create_user("c6b_pc", "c6b_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6b_upc", "c6b_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6b_coord", "c6b_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("c6b_sup", "c6b_sup@test.edu", "pass")
        cls.other_sup = User.objects.create_user("c6b_other_sup", "c6b_other@test.edu", "pass")
        cls.hou = User.objects.create_user("c6b_hou", "c6b_hou@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6b_upc_s", "c6b_upc_s@test.edu", "pass")
        unit = EECE_UNIT
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.coord, cls.role_lec),
            (cls.sup, cls.role_lec),
            (cls.other_sup, cls.role_lec),
            (cls.hou, cls.role_hou),
        ):
            _staff(u, unit=unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=role)
        _staff(
            cls.upc_s,
            unit=unit,
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=cls.role_upc,
        )
        cls.tpl = FYPTemplate.objects.create(
            unit=unit,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        cls.tpl.refresh_from_db()
        cls.cycle = cls.tpl.unit_cycle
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
        fyp_services.ensure_proposal_slots_for_assignment(cls.assign)
        cls.proposal = cls.assign.proposals.get(slot=1)
        cls.proposal.title = "C6B Logbook Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def setUp(self):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        add_student_for_workspace_fixture(
            proposal=self.proposal,
            actor=self.sup,
            student_id="C6B-1",
            student_name="Student One",
        )
        self.workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)

    def _workspace_url(self):
        return reverse("final_year_projects:project_workspace_detail", args=[self.workspace.pk])

    def _new_url(self):
        return reverse("final_year_projects:logbook_entry_create", args=[self.workspace.pk])

    def _create_entry(self, user=None, **overrides):
        return logbook_services.create_logbook_entry(
            workspace=self.workspace,
            user=user or self.sup,
            **_entry_payload(**overrides),
        )

    def test_entry_created_with_auto_increment_entry_no(self):
        first = self._create_entry()
        second = self._create_entry(work_completed="Second week work.", next_actions="Continue testing.")
        self.assertEqual(first.entry_no, 1)
        self.assertEqual(second.entry_no, 2)

    def test_entry_no_unique_per_workspace(self):
        self._create_entry()
        with self.assertRaises(Exception):
            FYPProjectLogbookEntry.objects.create(
                workspace=self.workspace,
                entry_no=1,
                entry_date=date.today(),
                work_completed="Duplicate",
                next_actions="Duplicate",
            )

    def test_required_fields_enforced(self):
        with self.assertRaises(ValueError):
            logbook_services.create_logbook_entry(
                workspace=self.workspace,
                user=self.sup,
                entry_date=date.today(),
                work_completed="",
                next_actions="Next",
            )

    def test_draft_entry_editable_by_supervisor(self):
        entry = self._create_entry()
        logbook_services.update_logbook_entry(
            entry=entry,
            user=self.sup,
            work_completed="Updated work completed text.",
        )
        entry.refresh_from_db()
        self.assertEqual(entry.work_completed, "Updated work completed text.")

    def test_finalized_entry_not_editable_by_supervisor(self):
        entry = self._create_entry()
        logbook_services.finalize_logbook_entry(entry=entry, user=self.sup)
        with self.assertRaises(ValueError):
            logbook_services.update_logbook_entry(
                entry=entry,
                user=self.sup,
                work_completed="Blocked edit.",
            )

    def test_logbook_summary_counts_entries_and_latest_date(self):
        entry = self._create_entry(entry_date=date.today() - timedelta(days=2))
        self._create_entry(entry_date=date.today(), work_completed="Latest work.", next_actions="Latest next.")
        summary = logbook_services.get_workspace_logbook_summary(self.workspace)
        self.assertEqual(summary["total_entries"], 2)
        self.assertEqual(summary["latest_entry_date"], date.today())

    def test_supervisor_cannot_create_for_other_supervisor_workspace(self):
        with self.assertRaises(ValueError):
            logbook_services.create_logbook_entry(
                workspace=self.workspace,
                user=self.other_sup,
                **_entry_payload(),
            )

    def test_pc_can_view_but_not_edit(self):
        entry = self._create_entry()
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:logbook_entry_detail", args=[entry.pk]))
        self.assertEqual(r.status_code, 200)
        with self.assertRaises(ValueError):
            logbook_services.update_logbook_entry(
                entry=entry,
                user=self.pc,
                work_completed="Blocked",
            )

    def test_upc_can_view_but_not_edit(self):
        entry = self._create_entry()
        c = Client()
        c.force_login(self.upc)
        r = c.get(reverse("final_year_projects:logbook_entry_detail", args=[entry.pk]))
        self.assertEqual(r.status_code, 200)
        with self.assertRaises(ValueError):
            logbook_services.create_logbook_entry(
                workspace=self.workspace,
                user=self.upc,
                **_entry_payload(work_completed="Blocked create."),
            )

    def test_level_pc_can_view_assigned_level_workspace(self):
        entry = self._create_entry()
        c = Client()
        c.force_login(self.coord)
        r = c.get(self._workspace_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Logbook meetings")
        r2 = c.get(reverse("final_year_projects:logbook_entry_detail", args=[entry.pk]))
        self.assertEqual(r2.status_code, 200)

    def test_hou_read_only(self):
        entry = self._create_entry()
        c = Client()
        c.force_login(self.hou)
        r = c.get(reverse("final_year_projects:logbook_entry_detail", args=[entry.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Finalize entry")

    def test_cross_branch_denied(self):
        c = Client()
        c.force_login(self.upc_s)
        r = c.get(self._workspace_url())
        self.assertEqual(r.status_code, 403)

    def test_superuser_full_support(self):
        admin = User.objects.create_superuser("c6b_admin", "c6b_admin@test.edu", "pass")
        entry = self._create_entry(user=admin)
        logbook_services.update_logbook_entry(
            entry=entry,
            user=admin,
            work_completed="Admin updated.",
        )
        logbook_services.finalize_logbook_entry(entry=entry, user=admin)
        entry.refresh_from_db()
        self.assertEqual(entry.status, FYPProjectLogbookEntryStatus.REVIEWED)

    def test_workspace_detail_shows_logbook_section(self):
        self._create_entry()
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._workspace_url())
        self.assertContains(r, "Logbook meetings")
        self.assertContains(r, "Total entries:")
        self.assertContains(r, "Add logbook entry")
        self.assertContains(r, "Report Review")
        self.assertNotContains(r, "Other project activities")

    def test_add_button_hidden_for_pc(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._workspace_url())
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Add logbook entry")

    def test_create_view_and_finalize_flow(self):
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._new_url())
        self.assertEqual(r.status_code, 200)
        payload = {
            "entry_date": date.today().isoformat(),
            "week_no": 4,
            "meeting_type": FYPProjectLogbookMeetingType.PROGRESS_UPDATE,
            "work_completed": "Completed literature review.",
            "issues_or_challenges": "",
            "next_actions": "Start implementation.",
            "supervisor_feedback": "Proceed with design.",
        }
        r2 = c.post(self._new_url(), payload)
        self.assertEqual(r2.status_code, 302)
        entry = FYPProjectLogbookEntry.objects.get(workspace=self.workspace)
        detail_url = reverse("final_year_projects:logbook_entry_detail", args=[entry.pk])
        r3 = c.get(detail_url)
        self.assertContains(r3, "Completed literature review.")
        self.assertNotContains(r3, "AuditLog")
        r4 = c.post(detail_url, {"action": "finalize"})
        self.assertEqual(r4.status_code, 302)
        entry.refresh_from_db()
        self.assertEqual(entry.status, FYPProjectLogbookEntryStatus.REVIEWED)

    def test_edit_draft_via_route(self):
        entry = self._create_entry()
        edit_url = reverse("final_year_projects:logbook_entry_edit", args=[entry.pk])
        c = Client()
        c.force_login(self.sup)
        r = c.post(
            edit_url,
            {
                "entry_date": date.today().isoformat(),
                "week_no": 5,
                "meeting_type": FYPProjectLogbookMeetingType.TECHNICAL_WORK,
                "work_completed": "Edited work completed.",
                "issues_or_challenges": "",
                "next_actions": "Edited next actions.",
                "supervisor_feedback": "",
            },
        )
        self.assertEqual(r.status_code, 302)
        entry.refresh_from_db()
        self.assertEqual(entry.work_completed, "Edited work completed.")

    def test_unauthorized_create_denied(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._new_url())
        self.assertEqual(r.status_code, 403)

    def test_assessment_plan_pending_note_still_allows_logbook(self):
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._workspace_url())
        self.assertContains(r, "Add logbook entry")
        self.assertContains(r, "Logbook meetings")
        self.assertEqual(c.get(self._new_url()).status_code, 200)

    def test_audit_actions_logged(self):
        entry = self._create_entry()
        logbook_services.update_logbook_entry(
            entry=entry,
            user=self.sup,
            supervisor_feedback="Updated feedback.",
        )
        logbook_services.finalize_logbook_entry(entry=entry, user=self.sup)
        self.assertTrue(
            AuditLog.objects.filter(action="FYP_LOGBOOK_ENTRY_CREATED", entity_id=str(entry.pk)).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(action="FYP_LOGBOOK_ENTRY_UPDATED", entity_id=str(entry.pk)).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(action="FYP_LOGBOOK_ENTRY_FINALIZED", entity_id=str(entry.pk)).exists()
        )

    def test_supervisor_can_set_attendance_on_edit(self):
        from apps.final_year_projects.models import FYPProjectLogbookEntryAttendanceStatus

        entry = self._create_entry()
        row = logbook_services.get_logbook_entry_attendance_rows(entry)[0]
        c = Client()
        c.force_login(self.sup)
        payload = _entry_payload()
        payload[f"attendance_status_{row.proposal_student_id}"] = (
            FYPProjectLogbookEntryAttendanceStatus.LATE
        )
        r = c.post(
            reverse("final_year_projects:logbook_entry_edit", args=[entry.pk]),
            payload,
        )
        self.assertEqual(r.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.attendance_status, FYPProjectLogbookEntryAttendanceStatus.LATE)

    def test_attendance_visible_on_detail(self):
        from apps.final_year_projects.models import FYPProjectLogbookEntryAttendanceStatus

        entry = self._create_entry()
        row = entry.student_attendance.get()
        row.attendance_status = FYPProjectLogbookEntryAttendanceStatus.EXCUSED
        row.save(update_fields=["attendance_status", "updated_at"])
        c = Client()
        c.force_login(self.sup)
        r = c.get(reverse("final_year_projects:logbook_entry_detail", args=[entry.pk]))
        self.assertContains(r, "Student attendance")
        self.assertContains(r, "Excused")
