from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.action_services import (
    attach_uploaded_file,
    change_action_status,
    create_or_update_action,
    generate_action_record_document,
    get_student_actions,
)
from apps.advising.evaluation_resolvers import AdvisingContextBuilder
from apps.advising.models import (
    AdvisingAction,
    AdvisingActionAttachment,
    AdvisingActionAuditLog,
    AdvisingActionGeneratedDocument,
    AdvisingActionStatusLog,
    AdvisingStudentProfile,
    CurriculumPlan,
    PolicyPackVersion,
    StudentRuleEvaluationItem,
    StudentRuleEvaluationRun,
)
from apps.advising.policy_registry import DEFAULT_POLICY_PACK_CODE
from apps.advising.policy_services import get_active_policy_version
from apps.artifacts.models import Artifact
from apps.catalog.models import Course
from apps.dashboard.audit_scope import get_audit_logs_for_user
from apps.workflows.models import AuditLog


User = get_user_model()


def _pdf_bytes(lines):
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer)
    y = 800
    for line in lines:
        pdf.drawString(72, y, line)
        y -= 18
    pdf.save()
    return buffer.getvalue()


class AdvisingActionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        lecturer_role, _ = Role.objects.get_or_create(key="LECTURER_ACTIONS", defaults={"name": "Lecturer"})
        registrar_role, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.advisor = User.objects.create_user(username="advisor_actions", password="pass12345", first_name="Advisor", last_name="Actions")
        cls.registrar = User.objects.create_user(username="registrar_actions", password="pass12345", first_name="Registrar", last_name="User")
        StaffProfile.objects.create(user=cls.advisor, name="Advisor Actions", email="advisor@example.com", role=lecturer_role, branch="MUSCAT", unit="EECE")
        StaffProfile.objects.create(user=cls.registrar, name="Registrar User", email="registrar@example.com", role=registrar_role, branch="MUSCAT", unit="EECE")

        cls.policy = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        cls.course = Course.objects.create(code="EGCO2210", title="Computer Networks", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=cls.advisor,
            file=ContentFile(
                _pdf_bytes(
                    [
                        "Student No : 12J9001 Department : Engineering",
                        "Student Name : Action Student Specialization : Computer Engineering",
                        "Semester : 2025 Fall",
                        "EGCO2210 COMPUTER NETWORKS 3 F 0 F",
                    ]
                ),
                name="12J9001.pdf",
            ),
            original_name="12J9001.pdf",
            metadata={"student_id": "12J9001"},
        )
        cls.student = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="12J9001",
            student_name="Action Student",
            specialization="Computer Engineering",
            academic_level="Diploma",
            level="Diploma",
            status_code="ACTIVE",
            semester_gpa="1.90",
            cumulative_gpa="1.95",
            level_gpa="1.95",
            probation_status="Probation",
            probation_label="Probation",
            is_on_probation=True,
            latest_transcript_artifact=artifact,
            transcript_summary_json={"latest_semester": "2025 Fall"},
        )
        cls._attach_run(cls.student, cls.policy)

    @classmethod
    def _attach_run(cls, student, policy):
        builder = AdvisingContextBuilder()
        context = builder.build(student=student)
        run = StudentRuleEvaluationRun.objects.create(
            student=student,
            policy_version=policy,
            curriculum_plan=context.curriculum_plan,
            snapshot_fingerprint=builder.build_fingerprint(context),
            overall_status="WARNING",
            top_issues=["English requirement is not met."],
            top_recommendations=["Collect undertaking."],
            result_count_by_status={},
        )
        StudentRuleEvaluationItem.objects.bulk_create(
            [
                StudentRuleEvaluationItem(
                    run=run,
                    order_index=1,
                    rule_code="withdrawal_allowance",
                    rule_label="Can withdraw?",
                    category="withdrawal",
                    status="UNKNOWN",
                    allowed=None,
                    severity="medium",
                    short_reason="Withdrawal data is incomplete.",
                    detailed_reason="Withdrawal history is not fully available.",
                    source_rule_reference="withdrawal_allowance",
                    recommendation="Advisor should review manually.",
                ),
                StudentRuleEvaluationItem(
                    run=run,
                    order_index=2,
                    rule_code="probation_undertaking",
                    rule_label="Undertaking required?",
                    category="undertaking",
                    status="WARN",
                    allowed=False,
                    severity="medium",
                    short_reason="Undertaking is required.",
                    detailed_reason="Student is on probation.",
                    source_rule_reference="probation_undertaking",
                    recommendation="Record undertaking and schedule follow-up.",
                ),
            ]
        )

    def _login(self, which="advisor"):
        user = self.advisor if which == "advisor" else self.registrar
        self.client.login(username=user.username, password="pass12345")

    def test_create_major_action_types_and_link_courses(self):
        action = create_or_update_action(
            student=self.student,
            actor=self.advisor,
            cleaned_data={
                "action_type": AdvisingAction.TYPE_WITHDRAWAL,
                "title": "Withdrawal review",
                "summary": "Student requested withdrawal.",
                "student_reason": "Personal circumstances",
                "advisor_remarks": "Needs review",
                "courses": [self.course],
                "include_rule_snapshot": True,
            },
        )
        change_action_status(action=action, actor=self.advisor, status=AdvisingAction.STATUS_OPEN, note="Opened for review")
        self.assertEqual(action.linked_courses.count(), 1)
        self.assertTrue(action.rule_snapshot_json["items"])

    def test_generate_document_and_attachment_and_audit(self):
        action = create_or_update_action(
            student=self.student,
            actor=self.advisor,
            cleaned_data={
                "action_type": AdvisingAction.TYPE_MEETING,
                "title": "Meeting",
                "summary": "Discussion held",
                "meeting_date": None,
                "meeting_mode": "",
                "courses": [],
            },
        )
        document = generate_action_record_document(action=action, actor=self.advisor)
        self.assertIsInstance(document, AdvisingActionGeneratedDocument)
        uploaded = ContentFile(b"supporting note", name="note.txt")
        attachment = attach_uploaded_file(action=action, actor=self.advisor, uploaded_file=uploaded, label="Supporting note")
        self.assertIsInstance(attachment, AdvisingActionAttachment)
        self.assertTrue(AdvisingActionAuditLog.objects.filter(action=action, event_type="DOCUMENT_GENERATED").exists())
        self.assertTrue(AdvisingActionAuditLog.objects.filter(action=action, event_type="ATTACHMENT_ADDED").exists())

    def test_status_transition_creates_status_log(self):
        action = create_or_update_action(
            student=self.student,
            actor=self.advisor,
            cleaned_data={"action_type": AdvisingAction.TYPE_UNDERTAKING, "title": "Undertaking", "undertaking_reason": "Probation", "courses": []},
        )
        change_action_status(action=action, actor=self.advisor, status=AdvisingAction.STATUS_SUBMITTED, note="Submitted to registrar")
        self.assertTrue(AdvisingActionStatusLog.objects.filter(action=action, status="SUBMITTED").exists())

    def test_workspace_integration_shows_actions(self):
        action = create_or_update_action(
            student=self.student,
            actor=self.advisor,
            cleaned_data={"action_type": AdvisingAction.TYPE_GENERAL, "title": "General consultation", "summary": "Needs planning", "courses": []},
        )
        self._login("advisor")
        workspace = self.client.get(reverse("advising_workspace", args=[self.student.pk]))
        self.assertEqual(workspace.status_code, 200)
        self.assertNotContains(workspace, "Student Action History")
        self.assertNotContains(workspace, action.title)
        dashboard = self.client.get(reverse("advising_actions_dashboard"))
        self.assertContains(dashboard, action.title)

    def test_actions_dashboard_and_permission_checks(self):
        action = create_or_update_action(
            student=self.student,
            actor=self.advisor,
            cleaned_data={"action_type": AdvisingAction.TYPE_ESCALATION, "title": "Registrar escalation", "escalation_reason": "Needs registrar review", "courses": []},
        )
        self._login("advisor")
        response = self.client.get(reverse("advising_actions_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, action.title)

        self.client.logout()
        outsider = User.objects.create_user(username="outsider_action", password="pass12345")
        self.client.login(username="outsider_action", password="pass12345")
        forbidden = self.client.get(reverse("advising_action_detail", args=[action.pk]))
        self.assertEqual(forbidden.status_code, 403)

    def test_action_detail_upload_and_document_generation(self):
        action = create_or_update_action(
            student=self.student,
            actor=self.advisor,
            cleaned_data={"action_type": AdvisingAction.TYPE_POSTPONEMENT, "title": "Postponement", "student_reason": "Medical", "recommended_decision": "Escalate", "courses": []},
        )
        self._login("advisor")
        response = self.client.post(
            reverse("advising_action_detail", args=[action.pk]),
            {"action": "generate_action_document"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(action.generated_documents.exists())

        upload = ContentFile(b"scan", name="scan.txt")
        response = self.client.post(
            reverse("advising_action_detail", args=[action.pk]),
            {
                "action": "upload_action_attachment",
                f"action-attachment-{action.pk}-label": "Signed scan",
                f"action-attachment-{action.pk}-file": upload,
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(action.attachments.exists())


class AdvisingCentralAuditLogTests(TestCase):
    """Central workflows.AuditLog dual-write for student advising actions (Phase 2)."""

    @classmethod
    def setUpTestData(cls):
        lecturer_role, _ = Role.objects.get_or_create(key="LECTURER_CENTRAL", defaults={"name": "Lecturer Central"})
        cls.advisor = User.objects.create_user(
            username="adv_central", password="pass12345", first_name="Adv", last_name="Central"
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Adv Central",
            email="ac@example.com",
            role=lecturer_role,
            branch="MUSCAT",
            unit="EECE",
        )
        cls.policy = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        cls.course = Course.objects.create(
            code="EGCO3300",
            title="Central Audit Course",
            credit_hours=3,
            specialization="Computer Engineering",
            unit="EECE",
        )
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=cls.advisor,
            file=ContentFile(
                _pdf_bytes(
                    [
                        "Student No : 12J9002 Department : Engineering",
                        "Student Name : Central Student Specialization : Computer Engineering",
                        "Semester : 2025 Fall",
                        "EGCO3300 CENTRAL 3 F 0 F",
                    ]
                ),
                name="12J9002.pdf",
            ),
            original_name="12J9002.pdf",
            metadata={"student_id": "12J9002"},
        )
        cls.student = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="12J9002",
            student_name="Central Student",
            specialization="Computer Engineering",
            academic_level="Diploma",
            level="Diploma",
            status_code="ACTIVE",
            latest_transcript_artifact=artifact,
            transcript_summary_json={"latest_semester": "2025 Fall"},
        )
        AdvisingActionTests._attach_run(cls.student, cls.policy)

    def test_create_writes_one_central_audit_row(self):
        action = create_or_update_action(
            student=self.student,
            actor=self.advisor,
            cleaned_data={
                "action_type": AdvisingAction.TYPE_GENERAL,
                "title": "Central create",
                "summary": "S",
                "courses": [self.course],
            },
        )
        rows = AuditLog.objects.filter(
            entity_type="AdvisingAction",
            entity_id=str(action.pk),
            action="ADVISING_ACTION_CREATED",
        )
        self.assertEqual(rows.count(), 1)
        self.assertTrue(
            AdvisingActionAuditLog.objects.filter(action=action, event_type=AdvisingActionAuditLog.ACTION_CREATED).exists()
        )

    def test_update_writes_central_updated_action(self):
        action = create_or_update_action(
            student=self.student,
            actor=self.advisor,
            cleaned_data={
                "action_type": AdvisingAction.TYPE_GENERAL,
                "title": "First title",
                "summary": "A",
                "courses": [self.course],
            },
        )
        create_or_update_action(
            student=self.student,
            actor=self.advisor,
            cleaned_data={
                "action_type": AdvisingAction.TYPE_GENERAL,
                "title": "Second title",
                "summary": "B",
                "courses": [self.course],
            },
            action=action,
        )
        self.assertTrue(
            AuditLog.objects.filter(
                entity_type="AdvisingAction",
                entity_id=str(action.pk),
                action="ADVISING_ACTION_UPDATED",
            ).exists()
        )
        self.assertGreaterEqual(
            AdvisingActionAuditLog.objects.filter(action=action, event_type=AdvisingActionAuditLog.ACTION_UPDATED).count(),
            1,
        )

    def test_status_change_writes_central_status_action(self):
        action = create_or_update_action(
            student=self.student,
            actor=self.advisor,
            cleaned_data={
                "action_type": AdvisingAction.TYPE_MEETING,
                "title": "Meeting",
                "summary": "M",
                "courses": [self.course],
            },
        )
        change_action_status(
            action=action,
            actor=self.advisor,
            status=AdvisingAction.STATUS_SUBMITTED,
            note="To registrar",
        )
        row = AuditLog.objects.filter(
            entity_type="AdvisingAction",
            entity_id=str(action.pk),
            action="ADVISING_ACTION_STATUS_CHANGED",
        ).first()
        self.assertIsNotNone(row)
        self.assertEqual((row.after or {}).get("status"), AdvisingAction.STATUS_SUBMITTED)
        self.assertTrue(
            AdvisingActionAuditLog.objects.filter(
                action=action, event_type=AdvisingActionAuditLog.ACTION_STATUS_CHANGED
            ).exists()
        )

    def test_attachment_and_document_central_actions(self):
        action = create_or_update_action(
            student=self.student,
            actor=self.advisor,
            cleaned_data={
                "action_type": AdvisingAction.TYPE_MEETING,
                "title": "Doc test",
                "summary": "D",
                "courses": [self.course],
            },
        )
        generate_action_record_document(action=action, actor=self.advisor)
        attach_uploaded_file(
            action=action,
            actor=self.advisor,
            uploaded_file=ContentFile(b"x", name="x.txt"),
            label="L1",
        )
        self.assertTrue(
            AuditLog.objects.filter(
                entity_type="AdvisingAction",
                entity_id=str(action.pk),
                action="ADVISING_ACTION_DOCUMENT_GENERATED",
            ).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(
                entity_type="AdvisingAction",
                entity_id=str(action.pk),
                action="ADVISING_ACTION_ATTACHMENT_ADDED",
            ).exists()
        )

    def test_scoped_pc_sees_advising_action_log_outsider_does_not(self):
        role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        pc_user = User.objects.create_user(username="pc_adv_audit", password="pass12345")
        StaffProfile.objects.create(
            user=pc_user,
            name="PC Adv",
            email="pca@example.com",
            specialization="Computer Engineering",
            role=role_pc,
        )
        other_pc = User.objects.create_user(username="pc_adv_other", password="pass12345")
        StaffProfile.objects.create(
            user=other_pc,
            name="PC Other",
            email="pco@example.com",
            specialization="Mechanical Engineering",
            role=role_pc,
        )
        other_course = Course.objects.create(
            code="MECH9999",
            title="Mech only",
            specialization="Mechanical Engineering",
            unit="ME",
            active=True,
        )
        action_ce = create_or_update_action(
            student=self.student,
            actor=self.advisor,
            cleaned_data={
                "action_type": AdvisingAction.TYPE_GENERAL,
                "title": "Scoped CE",
                "summary": "S",
                "courses": [self.course],
            },
        )
        pc_logs = get_audit_logs_for_user(pc_user, limit=100)
        self.assertTrue(
            any(
                log.entity_type == "AdvisingAction" and log.entity_id == str(action_ce.pk) for log in pc_logs
            ),
            "PC in Computer Engineering scope should see advising action linked to EGCO3300",
        )
        other_logs_for_ce_action = get_audit_logs_for_user(other_pc, limit=100)
        self.assertFalse(
            any(
                log.entity_type == "AdvisingAction" and log.entity_id == str(action_ce.pk)
                for log in other_logs_for_ce_action
            ),
            "Mechanical PC should not see CE-scoped advising action",
        )

        action_me = create_or_update_action(
            student=self.student,
            actor=self.advisor,
            cleaned_data={
                "action_type": AdvisingAction.TYPE_GENERAL,
                "title": "Mech only action",
                "summary": "O",
                "courses": [other_course],
            },
        )
        pc_logs_after = get_audit_logs_for_user(pc_user, limit=100)
        self.assertFalse(
            any(log.entity_type == "AdvisingAction" and log.entity_id == str(action_me.pk) for log in pc_logs_after),
            "CE PC should not see action linked only to MECH9999",
        )
        other_logs_after = get_audit_logs_for_user(other_pc, limit=100)
        self.assertTrue(
            any(log.entity_type == "AdvisingAction" and log.entity_id == str(action_me.pk) for log in other_logs_after),
            "Mechanical PC should see MECH-linked advising action",
        )
