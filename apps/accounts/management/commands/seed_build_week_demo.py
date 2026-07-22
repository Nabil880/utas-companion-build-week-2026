"""Create the complete fictional OpenAI Build Week 2026 judging dataset."""

from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.academic_operations.models import OperationsTask
from apps.accounts.models import (
    Committee,
    CommitteeDefinition,
    CommitteeMembership,
    Role,
    StaffProfile,
    UserRole,
)
from apps.advising.models import (
    AdvisingAIJob,
    AdvisingAIOutput,
    AdvisingAdvisorNote,
    AdvisingImportBatch,
    AdvisingStudentProfile,
    StudentCurrentRegistration,
)
from apps.artifacts.models import Artifact
from apps.catalog.leadership_course_scope import resolve_leadership_course_scope
from apps.catalog.models import AcademicTermSequence, Course
from apps.cdp_builder.ai_review_v3_pipeline import run_cdp_ai_review_v3_pipeline
from apps.cdp_builder.cdp_data import default_cdp_data
from apps.cdp_builder.models import (
    CDPAIApprovalReview,
    CDPAIReviewBaseline,
    CDPAIReviewJob,
    CDPDocument,
    CDPSignOff,
    CDPTemplate,
)
from apps.certificates.models import CertificateRequest
from apps.course_audit.ai_direct_review import map_direct_review_to_legacy_result
from apps.course_audit.models import CourseAuditAIJob, CourseAuditRequest, CourseAuditUpload
from apps.course_workspace.course_file_audit_constants import COURSE_FILE_AUDIT_ROW_DEFS
from apps.course_workspace.models import (
    CourseAttendanceSelfAssessment,
    CourseElearningVerification,
    CourseElearningVerificationResponse,
    CourseFileAudit,
    CourseFileAuditItem,
    CourseOffering,
    CourseReviewVerificationEntry,
    CourseReviewVerificationItem,
    CourseStaffAssignment,
)
from apps.exam_moderation.models import (
    ExamModerationCourseModeratorAssignment,
    ExamModerationRequest,
)
from apps.final_results.models import (
    FinalResultsLabActivityMark,
    FinalResultsLabMark,
    FinalResultsOffering,
    FinalResultsRosterEntry,
    FinalResultsSectionContribution,
    FinalResultsTheoryMark,
)
from apps.final_year_projects.models import (
    FYPProjectWorkspace,
    FYPProposal,
    FYPProposalStudent,
    FYPSupervisorAssignment,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPUnitCycle,
    ProjectCoordinatorLevel,
)
from apps.observatory.models import (
    ObservatoryAnalysisRun,
    ObservatoryMetricSnapshot,
    ObservatoryPillarAnalysis,
    ObservatorySynthesis,
)
from apps.observatory.services.measurement import build_observatory_snapshot
from apps.observatory.services.persistence import canonical_json_hash, count_metrics
from apps.platform_ai.demo_provider import (
    DEMO_MODEL,
    call_demo_chat_json,
    observatory_demo_response,
)
from apps.workflows.models import Task, WorkflowInstance


User = get_user_model()

DEMO_NAMESPACE = "build_week_2026_demo"
DEMO_BRANCH = "Muscat"
DEMO_CAMPUS = "Build Week Demonstration Campus"
DEMO_DEPARTMENT = "Engineering Demonstration Department"
DEMO_UNIT = "Computer Engineering Demonstration Unit"
DEMO_SPECIALIZATION = "Computer Engineering"
DEMO_TERM_LABEL = "Build Week 2026 Demo"
DEMO_ACADEMIC_YEAR = "Build Week 2026 Demo"
DEMO_SEMESTER = "Summer"
DEMO_COURSE_CODES = ("DEMO1101", "DEMO2202", "DEMO3303")
DEMO_USERNAMES = ("faculty_demo", "coordinator_demo", "leader_demo")
DEMO_STUDENT_IDS = ("DEMO-STU-001", "DEMO-STU-002", "DEMO-STU-003")
DEMO_COMMITTEE_KEY = "BUILD_WEEK_DEMO_CURRICULUM_COMMITTEE"
DEMO_COMMITTEE_NAME = "Build Week Demonstration Quality Assurance Committee"
DEMO_COMMITTEE_NAMES = (
    DEMO_COMMITTEE_NAME,
    "Build Week Demonstration Curriculum Committee",
)
DEMO_FYP_CYCLE_NAME = "Build Week 2026 Demo FYP Cycle"
DEMO_CERT_PREFIX = "DEMO-CERT-"

DEMO_USERS = (
    {
        "username": "faculty_demo",
        "password": "FacultyDemo2026!",
        "email": "layla.faculty@example.com",
        "name": "Dr. Layla Al-Harthy",
        "first_name": "Layla",
        "last_name": "Al-Harthy",
        "role": "LECTURER",
        "role_name": "Lecturer / Staff",
        "designation": "Senior Lecturer (Fictional Demo)",
        "is_superuser": False,
    },
    {
        "username": "coordinator_demo",
        "password": "CoordinatorDemo2026!",
        "email": "omar.coordinator@example.com",
        "name": "Mr. Omar Al-Rawahi",
        "first_name": "Omar",
        "last_name": "Al-Rawahi",
        "role": "PROGRAM_COORDINATOR",
        "role_name": "Program Coordinator",
        "designation": "Program Coordinator (Fictional Demo)",
        "is_superuser": False,
    },
    {
        "username": "leader_demo",
        "password": "LeaderDemo2026!",
        "email": "mariam.leader@example.com",
        "name": "Dr. Mariam Al-Balushi",
        "first_name": "Mariam",
        "last_name": "Al-Balushi",
        "role": "HOD",
        "role_name": "Head of Department",
        "designation": "Department Leader (Fictional Demo)",
        "is_superuser": True,
    },
)

DEMO_MEDIA = {
    "THEORY_CURRENT": "build_week_demo/course_audit/demo1101_theory_current.txt",
    "THEORY_PREVIOUS": "build_week_demo/course_audit/demo1101_theory_previous.txt",
    "LAB_CURRENT": "build_week_demo/course_audit/demo1101_lab_current.txt",
    "LAB_PREVIOUS": "build_week_demo/course_audit/demo1101_lab_previous.txt",
}


class Command(BaseCommand):
    help = "Seed the complete fictional OpenAI Build Week 2026 judging dataset."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Delete only Build Week demo-owned records, then rebuild them.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        self._assert_media_files()
        if options["reset"]:
            self._reset_demo_data()

        people = self._seed_users()
        term = self._seed_term()
        courses, offerings = self._seed_catalog(term, people)
        self._seed_committee(people)
        workflows = self._seed_dashboard_tasks(people)
        cdp = self._seed_cdp(courses["DEMO1101"], people, workflows)
        self._seed_advising(people)
        audit_request = self._seed_course_audit(
            courses["DEMO1101"], cdp, people, workflows
        )
        self._seed_course_qa(
            courses["DEMO1101"], offerings["DEMO1101"], term, people
        )
        self._seed_exam_moderation(
            courses["DEMO1101"], cdp, people, workflows
        )
        self._seed_grade_analysis(courses["DEMO1101"], cdp, people, workflows)
        self._seed_fyp(people, workflows)
        self._seed_observatory_evidence(people)
        observatory_run = self._seed_observatory_scan(people)

        counts = {
            "users": User.objects.filter(username__in=DEMO_USERNAMES).count(),
            "courses": Course.objects.filter(code__in=DEMO_COURSE_CODES).count(),
            "offerings": CourseOffering.objects.filter(
                course__code__in=DEMO_COURSE_CODES,
                term=term,
            ).count(),
            "students": AdvisingStudentProfile.objects.filter(
                student_id__in=DEMO_STUDENT_IDS
            ).count(),
            "course_audit_files": audit_request.uploads.count(),
            "observatory_pillars": observatory_run.pillar_analyses.count(),
        }
        rendered = ", ".join(f"{key}={value}" for key, value in counts.items())
        self.stdout.write(
            self.style.SUCCESS(
                f"Build Week fictional demo ready ({rendered}). "
                "Credentials are documented in README.md; passwords were not printed."
            )
        )

    def _assert_media_files(self):
        missing = [
            relative
            for relative in DEMO_MEDIA.values()
            if not (Path(settings.MEDIA_ROOT) / relative).is_file()
        ]
        if missing:
            raise CommandError(
                "Required Build Week demo media are missing: " + ", ".join(missing)
            )

    def _reset_demo_data(self):
        demo_runs = ObservatoryAnalysisRun.objects.filter(
            model_profile__demo_namespace=DEMO_NAMESPACE
        )
        snapshot_ids = list(demo_runs.values_list("snapshot_id", flat=True))
        demo_runs.delete()
        ObservatoryMetricSnapshot.objects.filter(pk__in=snapshot_ids).delete()
        ObservatoryMetricSnapshot.objects.filter(
            snapshot_json__demo_namespace=DEMO_NAMESPACE
        ).delete()

        CertificateRequest.objects.filter(
            reference_number__startswith=DEMO_CERT_PREFIX
        ).delete()
        FYPUnitCycle.objects.filter(display_name=DEMO_FYP_CYCLE_NAME).delete()
        FinalResultsOffering.objects.filter(
            course__code__in=DEMO_COURSE_CODES,
            academic_year=DEMO_ACADEMIC_YEAR,
        ).delete()
        ExamModerationRequest.objects.filter(
            course_code__in=DEMO_COURSE_CODES,
            academic_year=DEMO_ACADEMIC_YEAR,
        ).delete()
        CourseFileAudit.objects.filter(
            course__code__in=DEMO_COURSE_CODES,
            term__term_label=DEMO_TERM_LABEL,
        ).delete()
        CourseReviewVerificationEntry.objects.filter(
            course_offering__course__code__in=DEMO_COURSE_CODES,
            course_offering__term__term_label=DEMO_TERM_LABEL,
        ).delete()
        CourseAuditRequest.objects.filter(
            workflow__context__demo_namespace=DEMO_NAMESPACE
        ).delete()
        CDPAIReviewBaseline.objects.filter(
            cdp_document__course_code__in=DEMO_COURSE_CODES,
            cdp_document__academic_year=DEMO_ACADEMIC_YEAR,
        ).delete()
        CDPDocument.objects.filter(
            course_code__in=DEMO_COURSE_CODES,
            academic_year=DEMO_ACADEMIC_YEAR,
        ).delete()
        AdvisingStudentProfile.objects.filter(student_id__in=DEMO_STUDENT_IDS).delete()
        AdvisingImportBatch.objects.filter(
            summary_json__demo_namespace=DEMO_NAMESPACE
        ).delete()
        OperationsTask.objects.filter(title__startswith="[Build Week Demo]").delete()
        Artifact.objects.filter(metadata__demo_namespace=DEMO_NAMESPACE).delete()
        WorkflowInstance.objects.filter(
            context__demo_namespace=DEMO_NAMESPACE
        ).delete()
        Committee.objects.filter(name__in=DEMO_COMMITTEE_NAMES).delete()
        CommitteeDefinition.objects.filter(key=DEMO_COMMITTEE_KEY).delete()
        CourseOffering.objects.filter(
            course__code__in=DEMO_COURSE_CODES,
            term__term_label=DEMO_TERM_LABEL,
        ).delete()
        Course.objects.filter(code__in=DEMO_COURSE_CODES).delete()
        AcademicTermSequence.objects.filter(term_label=DEMO_TERM_LABEL).delete()
        User.objects.filter(username__in=DEMO_USERNAMES).delete()
        self.stdout.write("Removed Build Week demo-owned records only.")

    def _seed_users(self):
        people = {}
        for row in DEMO_USERS:
            role, _ = Role.objects.update_or_create(
                key=row["role"], defaults={"name": row["role_name"]}
            )
            user, _ = User.objects.update_or_create(
                username=row["username"],
                defaults={
                    "email": row["email"],
                    "first_name": row["first_name"],
                    "last_name": row["last_name"],
                    "is_active": True,
                    "is_staff": row["is_superuser"],
                    "is_superuser": row["is_superuser"],
                },
            )
            user.set_password(row["password"])
            user.save(update_fields=["password"])
            UserRole.objects.filter(user=user).exclude(role=role).delete()
            UserRole.objects.get_or_create(user=user, role=role)
            profile, _ = StaffProfile.objects.update_or_create(
                user=user,
                defaults={
                    "name": row["name"],
                    "email": row["email"],
                    "unit": DEMO_UNIT,
                    "designation": row["designation"],
                    "department": DEMO_DEPARTMENT,
                    "branch": DEMO_BRANCH,
                    "specialization": DEMO_SPECIALIZATION,
                    "office": "Demo Building, Room 2026",
                    "extension": "2026",
                    "mobile_number": "",
                    "role": role,
                    "initial_code": "",
                },
            )
            self._disable_mfa(user)
            people[row["username"]] = {"user": user, "profile": profile, "role": role}
        return people

    @staticmethod
    def _disable_mfa(user):
        try:
            from apps.auth_security.models import UserMFASetting
        except ImportError:
            return
        setting, _ = UserMFASetting.objects.get_or_create(
            user=user, defaults={"is_enabled": False}
        )
        if setting.is_enabled or setting.encrypted_totp_secret:
            setting.is_enabled = False
            setting.encrypted_totp_secret = ""
            setting.totp_secret_fingerprint = ""
            setting.confirmed_at = None
            setting.last_verified_at = None
            setting.recovery_codes_generated_at = None
            setting.recovery_codes_remaining = 0
            setting.save()

    def _seed_term(self):
        existing = AcademicTermSequence.objects.filter(term_label=DEMO_TERM_LABEL).first()
        year = 2026
        term_code = AcademicTermSequence.TERM_SUMMER
        collision = AcademicTermSequence.objects.exclude(term_label=DEMO_TERM_LABEL).filter(
            year=year, term_code=term_code
        )
        if collision.exists():
            year = 2090
            while AcademicTermSequence.objects.exclude(
                term_label=DEMO_TERM_LABEL
            ).filter(year=year, term_code=term_code).exists():
                year += 1

        semester_number = 202600
        while AcademicTermSequence.objects.exclude(term_label=DEMO_TERM_LABEL).filter(
            semester_number=semester_number
        ).exists():
            semester_number += 1

        defaults = {
            "year": year,
            "term_code": term_code,
            "semester_number": semester_number,
            "sort_order": 202600,
            "start_date": date(2026, 6, 1),
            "end_date": date(2026, 8, 31),
            "is_active": True,
        }
        if existing:
            for key, value in defaults.items():
                setattr(existing, key, value)
            existing.save()
            term = existing
        else:
            term = AcademicTermSequence.objects.create(
                term_label=DEMO_TERM_LABEL, **defaults
            )
        if year != 2026:
            self.stdout.write(
                self.style.WARNING(
                    "The 2026 Summer term key was already occupied; the demo label and 2026 "
                    "dates were preserved using an isolated internal sequence year."
                )
            )
        return term

    def _seed_catalog(self, term, people):
        specs = (
            (
                "DEMO1101",
                "Introduction to Programming",
                "Certificate-level foundations",
                1,
                "hybrid",
            ),
            (
                "DEMO2202",
                "Computer Networks",
                "Diploma-level systems",
                2,
                "offline",
            ),
            (
                "DEMO3303",
                "Data and Intelligent Systems",
                "Bachelor-level integration",
                3,
                "online",
            ),
        )
        courses = {}
        offerings = {}
        leader = people["leader_demo"]["user"]
        for index, (code, title, level, course_type, mode) in enumerate(specs, start=1):
            course, _ = Course.objects.update_or_create(
                code=code,
                defaults={
                    "title": f"{title} (Fictional Demo)",
                    "credit_hours": 3,
                    "hours_theory": 2,
                    "hours_practical": 2,
                    "course_level": level,
                    "pass_mark": 50,
                    "pass_grade": "C",
                    "semester_number": term.semester_number,
                    "course_type_text": "Fictional Build Week demonstration",
                    "course_type": course_type,
                    "department": DEMO_DEPARTMENT,
                    "unit": DEMO_UNIT,
                    "specialization": DEMO_SPECIALIZATION,
                    "branch": DEMO_BRANCH,
                    "course_delivery_mode": mode,
                    "active": True,
                },
            )
            courses[code] = course
            offering, _ = CourseOffering.objects.update_or_create(
                course=course,
                term=term,
                defaults={
                    "branch": DEMO_BRANCH,
                    "unit": DEMO_UNIT,
                    "department": DEMO_DEPARTMENT,
                    "specialization": DEMO_SPECIALIZATION,
                    "status": CourseOffering.Status.ACTIVE,
                    "created_by": leader,
                    "archived_by": None,
                    "archived_at": None,
                    "archive_note": "",
                },
            )
            offerings[code] = offering
            for username, assignment_role in (
                ("faculty_demo", CourseStaffAssignment.Role.LECTURER),
                ("coordinator_demo", CourseStaffAssignment.Role.COORDINATOR),
            ):
                CourseStaffAssignment.objects.update_or_create(
                    offering=offering,
                    staff_profile=people[username]["profile"],
                    role=assignment_role,
                    defaults={
                        "assigned_by": leader,
                        "is_active": True,
                        "note": "Build Week fictional demonstration assignment.",
                    },
                )

        courses["DEMO2202"].prerequisites.set([courses["DEMO1101"]])
        courses["DEMO3303"].prerequisites.set([courses["DEMO1101"]])
        return courses, offerings

    def _seed_committee(self, people):
        definition, _ = CommitteeDefinition.objects.update_or_create(
            key=DEMO_COMMITTEE_KEY,
            defaults={
                "display_name": DEMO_COMMITTEE_NAME,
                "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
                "default_scope_level": "UNIT",
                "aliases": ["Build Week Demo Committee"],
                "active": True,
                "sort_order": 2026,
                "description": "Fictional committee used only by the local judging dataset.",
            },
        )
        committee, _ = Committee.objects.update_or_create(
            name=DEMO_COMMITTEE_NAME,
            scope_level="UNIT",
            branch=DEMO_BRANCH,
            unit=DEMO_UNIT,
            department="",
            defaults={
                "definition": definition,
                "active": True,
                "created_by": people["leader_demo"]["user"],
            },
        )
        for username, role in (
            ("coordinator_demo", "HEAD"),
            ("faculty_demo", "MEMBER"),
            ("leader_demo", "MEMBER"),
        ):
            CommitteeMembership.objects.update_or_create(
                committee=committee,
                staff_profile=people[username]["profile"],
                defaults={"role": role},
            )

    def _workflow(self, key, workflow_type, created_by, status="IN_PROGRESS"):
        matches = WorkflowInstance.objects.filter(
            context__demo_namespace=DEMO_NAMESPACE,
            context__demo_key=key,
        ).order_by("pk")
        workflow = matches.first()
        if workflow is None:
            workflow = WorkflowInstance.objects.create(
                workflow_type=workflow_type,
                status=status,
                context={
                    "demo_namespace": DEMO_NAMESPACE,
                    "demo_key": key,
                    "fictional": True,
                    "campus_label": DEMO_CAMPUS,
                },
                created_by=created_by,
            )
        else:
            matches.exclude(pk=workflow.pk).delete()
            workflow.workflow_type = workflow_type
            workflow.status = status
            workflow.created_by = created_by
            workflow.context = {
                "demo_namespace": DEMO_NAMESPACE,
                "demo_key": key,
                "fictional": True,
                "campus_label": DEMO_CAMPUS,
            }
            workflow.save()
        return workflow

    def _seed_dashboard_tasks(self, people):
        now = timezone.now()
        leader = people["leader_demo"]["user"]
        workflow_specs = (
            ("dashboard_assigned", "CDP_APPROVAL", "IN_PROGRESS"),
            ("dashboard_issued", "COURSE_AUDIT", "IN_PROGRESS"),
            ("dashboard_completed", "FINAL_RESULTS", "COMPLETED"),
            ("cdp", "CDP_APPROVAL", "COMPLETED"),
            ("course_audit", "COURSE_AUDIT", "IN_PROGRESS"),
            ("exam_moderation", "EXAM_MODERATION", "COMPLETED"),
            ("final_results", "FINAL_RESULTS", "COMPLETED"),
            ("fyp", "FYP_TEMPLATE", "COMPLETED"),
        )
        workflows = {
            key: self._workflow(key, kind, leader, status)
            for key, kind, status in workflow_specs
        }
        task_specs = (
            (
                "dashboard_assigned",
                "BUILD_WEEK_ASSIGNED",
                "Review the fictional DEMO1101 delivery plan",
                "DOING",
                "faculty_demo",
                now + timedelta(days=2),
            ),
            (
                "dashboard_issued",
                "BUILD_WEEK_ISSUED",
                "Verify the fictional course evidence package",
                "TODO",
                "coordinator_demo",
                now + timedelta(days=4),
            ),
            (
                "dashboard_completed",
                "BUILD_WEEK_COMPLETED",
                "Approve the fictional grade analysis",
                "DONE",
                "leader_demo",
                now - timedelta(days=1),
            ),
        )
        for workflow_key, task_type, title, status, username, due_at in task_specs:
            Task.objects.update_or_create(
                workflow=workflows[workflow_key],
                task_type=task_type,
                defaults={
                    "title": title,
                    "status": status,
                    "assigned_to": people[username]["user"],
                    "payload": {
                        "demo_namespace": DEMO_NAMESPACE,
                        "fictional": True,
                        "course_code": "DEMO1101",
                    },
                    "due_at": due_at,
                    "completed_at": now if status == "DONE" else None,
                },
            )

        operation_specs = (
            ("Prepare the fictional course evidence index", "new", "high", 3),
            ("Confirm fictional student advising follow-ups", "in_progress", "medium", 5),
            ("Archive the completed fictional moderation pack", "done", "low", -1),
        )
        for label, status, priority, days in operation_specs:
            OperationsTask.objects.update_or_create(
                title=f"[Build Week Demo] {label}",
                defaults={
                    "description": "Fictional local judging task; it does not represent institutional work.",
                    "scope_type": OperationsTask.SCOPE_UNIT,
                    "target_department": "",
                    "target_unit": DEMO_UNIT,
                    "target_branch": DEMO_BRANCH,
                    "priority": priority,
                    "status": status,
                    "start_date": date(2026, 7, 20),
                    "due_date": date(2026, 7, 20) + timedelta(days=days),
                    "requires_acknowledgement": status != "done",
                    "created_by": leader,
                    "updated_by": leader,
                    "is_active": True,
                    "generation_metadata_json": {
                        "demo_namespace": DEMO_NAMESPACE,
                        "fictional": True,
                    },
                },
            )
        return workflows

    @staticmethod
    def _cdp_payload(faculty_user):
        data = default_cdp_data()
        data.update(
            {
                "credit_hours": "3",
                "course_level": "Certificate-level foundations",
                "contact_hours_total": "60",
                "contact_hours_theory": "30",
                "contact_hours_practical": "30",
                "semester_term": DEMO_TERM_LABEL,
                "passing_grade": "C (50%)",
                "prerequisites": "None",
                "course_type": ["Theory", "Practical"],
                "date_of_submission": "2026-07-20",
                "faculty": [
                    {
                        "staff": str(faculty_user.pk),
                        "name": "Dr. Layla Al-Harthy",
                        "room_no": "Demo Building 2026",
                        "office_hours": "Sunday and Tuesday, 12:00-13:00",
                        "office_extension": "2026",
                        "email": "layla.faculty@example.com",
                        "schedule": [
                            {
                                "section": "DEMO-A",
                                "days": "Sunday / Tuesday",
                                "time": "09:00-10:00",
                                "location": "Demo Lab 1",
                                "tutorial_hours": "0",
                            }
                        ],
                    }
                ],
                "course_description": (
                    "A fictional demonstration course introducing program design, data, "
                    "testing, and responsible use of AI-assisted development tools."
                ),
                "course_objectives": [
                    "Explain foundational programming and problem-solving concepts.",
                    "Develop, test, and document small programs.",
                    "Use evidence and peer feedback to improve a solution.",
                ],
                "clos": [
                    {
                        "code": "CLO1",
                        "description": "Explain core programming constructs and data representation.",
                        "ga": "GA1",
                    },
                    {
                        "code": "CLO2",
                        "description": "Implement and test a modular program from a stated problem.",
                        "ga": "GA2, GA5",
                    },
                    {
                        "code": "CLO3",
                        "description": "Evaluate a solution and communicate evidence-based improvements.",
                        "ga": "GA4, GA10",
                    },
                ],
                "weekly_theory": [
                    {
                        "week_no": str(week),
                        "topic": topic,
                        "contact_hours": "2",
                        "clos_covered": clos,
                        "gas_covered": ga,
                        "methods": method,
                        "assessment_methods": check,
                    }
                    for week, topic, clos, ga, method, check in (
                        (1, "Problem decomposition and algorithms", "CLO1", "GA1", "Mini-lecture and worked examples", "Diagnostic quiz"),
                        (2, "Variables, types, and expressions", "CLO1", "GA1", "Live coding and pair explanation", "Exit ticket"),
                        (3, "Selection and iteration", "CLO1, CLO2", "GA1, GA2", "Guided coding cases", "Quiz 1"),
                        (4, "Functions and modular design", "CLO2", "GA2", "Design studio", "Function-design checkpoint"),
                        (5, "Collections and data processing", "CLO2", "GA2, GA5", "Collaborative problem solving", "Code review"),
                        (6, "Testing and debugging", "CLO2, CLO3", "GA4, GA5", "Fault-injection workshop", "Test-evidence submission"),
                        (7, "Files and structured data", "CLO2", "GA2", "Case-based coding", "Practical checkpoint"),
                        (8, "Objects and simple abstraction", "CLO1, CLO2", "GA1, GA2", "Concept mapping and coding", "Mid-semester examination"),
                        (9, "APIs and networked data", "CLO2", "GA2, GA5", "Demonstration and guided build", "API evidence log"),
                        (10, "Responsible AI-assisted development", "CLO3", "GA4, GA10", "Evidence critique", "Reflection memo"),
                        (11, "Project integration", "CLO2, CLO3", "GA2, GA5", "Team studio", "Project milestone"),
                        (12, "Evaluation and communication", "CLO3", "GA4, GA10", "Peer review and presentation", "Final project review"),
                    )
                ],
                "weekly_practical": [
                    {
                        "week_no": str(week),
                        "topic": topic,
                        "contact_hours": "2",
                        "clos_covered": clos,
                        "gas_covered": ga,
                        "methods": "Supervised laboratory with an evidence checkpoint",
                        "assessment_methods": evidence,
                    }
                    for week, topic, clos, ga, evidence in (
                        (1, "Development environment and first program", "CLO1", "GA1", "Lab sheet 1"),
                        (2, "Data and expressions lab", "CLO1", "GA1", "Lab sheet 2"),
                        (3, "Control-flow exercises", "CLO2", "GA2", "Test cases"),
                        (4, "Modular calculator", "CLO2", "GA2", "Function checklist"),
                        (5, "Collection-processing task", "CLO2", "GA2, GA5", "Repository checkpoint"),
                        (6, "Debugging clinic", "CLO2, CLO3", "GA4, GA5", "Defect log"),
                        (7, "CSV analysis", "CLO2", "GA2", "Output dataset"),
                        (8, "Object model", "CLO2", "GA2", "Class diagram and code"),
                        (9, "API client", "CLO2", "GA2, GA5", "Response validation log"),
                        (10, "AI output verification", "CLO3", "GA4, GA10", "Verification report"),
                        (11, "Integrated project build", "CLO2, CLO3", "GA2, GA5", "Milestone demonstration"),
                        (12, "Project presentation", "CLO3", "GA10", "Demo and reflection"),
                    )
                ],
                "assessments_theory": [
                    {"no": 1, "component": "Quizzes", "weightage_percent": "10", "clos_covered": "CLO1"},
                    {"no": 2, "component": "Mid-semester examination", "weightage_percent": "20", "clos_covered": "CLO1, CLO2"},
                    {"no": 3, "component": "Final examination", "weightage_percent": "30", "clos_covered": "CLO1, CLO2, CLO3"},
                ],
                "assessments_practical": [
                    {"no": 1, "component": "Laboratory portfolio", "weightage_percent": "20", "clos_covered": "CLO2"},
                    {"no": 2, "component": "Integrated project", "weightage_percent": "20", "clos_covered": "CLO2, CLO3"},
                ],
                "references_textbooks": "Downey, Think Python, 2nd ed. (fictional course reference selection).",
                "references_books": "UTAS Companion Build Week demonstration laboratory handbook.",
                "references_web": "Official Python documentation, accessed for the fictional demo.",
                "references_software": "Python 3, Git, and a local code editor.",
                "references_hardware": "General-purpose computer laboratory.",
                "prepared_by": [
                    {
                        "staff_user_id": str(faculty_user.pk),
                        "staff_name": "Dr. Layla Al-Harthy",
                        "branch": DEMO_BRANCH,
                        "signature_image": "",
                        "submission_date": "2026-07-20",
                    }
                ],
                "approval": {
                    "status": "Approved for fictional demonstration",
                    "review_note": "Human approval retained after deterministic AI guidance.",
                },
            }
        )
        return data

    def _seed_cdp(self, course, people, workflows):
        now = timezone.now()
        faculty = people["faculty_demo"]["user"]
        coordinator = people["coordinator_demo"]["user"]
        data = self._cdp_payload(faculty)
        cdp, _ = CDPDocument.objects.update_or_create(
            course_code=course.code,
            academic_year=DEMO_ACADEMIC_YEAR,
            owner=faculty,
            defaults={
                "course_title": course.title,
                "semester": DEMO_SEMESTER,
                "branch": DEMO_BRANCH,
                "status": "APPROVED",
                "data": data,
                "revision": 1,
                "workflow": workflows["cdp"],
            },
        )
        CDPTemplate.objects.update_or_create(
            course=course,
            defaults={
                "title": "Build Week fictional demonstration CDP",
                "revision_label": "Build Week 2026",
                "data": data,
                "source": "DEMO",
                "active": True,
            },
        )
        for key, assigned, signed in (
            ("PREPARED_BY_1", faculty, faculty),
            ("PROGRAM_COORDINATOR_APPROVAL", coordinator, coordinator),
        ):
            CDPSignOff.objects.update_or_create(
                cdp_document=cdp,
                signoff_key=key,
                defaults={
                    "assigned_to": assigned,
                    "status": "SIGNED",
                    "signed_by": signed,
                    "signed_at": now,
                    "revision_at_sign": cdp.revision,
                },
            )

        input_payload = data | {
            "course_code": cdp.course_code,
            "course_title": cdp.course_title,
            "practical_lab_applicable": True,
        }
        owner_job = self._seed_cdp_ai_job(
            cdp,
            faculty,
            CDPAIReviewJob.Purpose.OWNER_REVIEW,
            "build-week-demo-owner",
            input_payload,
        )
        CDPAIReviewBaseline.objects.update_or_create(
            cdp_document=cdp,
            defaults={
                "source_job": owner_job,
                "baseline_output_json": owner_job.output_json,
                "baseline_full_review_text": owner_job.full_review_text,
                "model_used": owner_job.model_used,
                "created_by": faculty,
            },
        )
        approval_job = self._seed_cdp_ai_job(
            cdp,
            coordinator,
            CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            "build-week-demo-approval",
            input_payload | {"creator_context": owner_job.output_json},
        )
        synth = (approval_job.output_json.get("stages") or {}).get("synthesis") or {}
        reviews = CDPAIApprovalReview.objects.filter(cdp_document=cdp, run_by=coordinator)
        review = reviews.order_by("pk").first()
        if review is None:
            review = CDPAIApprovalReview(cdp_document=cdp, run_by=coordinator)
        else:
            reviews.exclude(pk=review.pk).delete()
        review.quick_verdict = synth.get("quick_summary", approval_job.quick_verdict)
        review.full_review = approval_job.full_review_text
        review.suggested_rejection_reasons = "\n".join(
            approval_job.suggested_rejection_reasons
        )
        review.save()
        return cdp

    @staticmethod
    def _seed_cdp_ai_job(cdp, requested_by, purpose, correlation_id, payload):
        jobs = CDPAIReviewJob.objects.filter(
            cdp_document=cdp,
            purpose=purpose,
            correlation_id=correlation_id,
        ).order_by("pk")
        job = jobs.first()
        if job is None:
            job = CDPAIReviewJob(
                cdp_document=cdp,
                purpose=purpose,
                correlation_id=correlation_id,
            )
        else:
            jobs.exclude(pk=job.pk).delete()
        fingerprint = hashlib.sha256(
            json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        job.requested_by = requested_by
        job.status = CDPAIReviewJob.Status.RUNNING
        job.input_payload_json = payload
        job.input_fingerprint = fingerprint
        job.started_at = timezone.now()
        job.completed_at = None
        job.error_code = ""
        job.user_message = ""
        job.admin_diagnostic_json = {"demo_namespace": DEMO_NAMESPACE}
        job.save()
        output, full_text, model_used = run_cdp_ai_review_v3_pipeline(
            job, call_json=call_demo_chat_json
        )
        synth = (output.get("stages") or {}).get("synthesis") or {}
        job.status = CDPAIReviewJob.Status.COMPLETED
        job.output_json = output
        job.full_review_text = full_text
        job.quick_verdict = synth.get("quick_summary", "Deterministic demonstration review complete.")
        reasons = synth.get("suggested_rejection_reasons") or []
        job.suggested_rejection_reasons = reasons if isinstance(reasons, list) else []
        job.model_used = model_used
        job.completed_at = timezone.now()
        job.save()
        return job

    def _seed_advising(self, people):
        now = timezone.now()
        faculty = people["faculty_demo"]["user"]
        batch_qs = AdvisingImportBatch.objects.filter(
            summary_json__demo_namespace=DEMO_NAMESPACE
        ).order_by("pk")
        batch = batch_qs.first()
        if batch is None:
            batch = AdvisingImportBatch(created_by=faculty)
        else:
            batch_qs.exclude(pk=batch.pk).delete()
        batch.status = "IMPORTED"
        batch.summary_json = {
            "demo_namespace": DEMO_NAMESPACE,
            "fictional": True,
            "source": "Equivalent completed ZIP transcript import",
            "students_imported": 3,
            "files_processed": 6,
            "warnings": [],
        }
        batch.save()

        students = (
            {
                "id": "DEMO-STU-001",
                "name": "Aisha Noor",
                "standing": "Good standing",
                "probation": False,
                "cgpa": "3.28",
                "sgpa": "3.34",
                "trend": "stable",
                "failed": [],
                "risk": "low",
                "summary": "Stable fictional student with consistent progress and a balanced load.",
            },
            {
                "id": "DEMO-STU-002",
                "name": "Salim Rashid",
                "standing": "Academic support recommended",
                "probation": False,
                "cgpa": "2.18",
                "sgpa": "1.82",
                "trend": "declining",
                "failed": ["DEMO2202"],
                "risk": "medium",
                "summary": "Fictional student with a GPA decline and one failed course requiring follow-up.",
            },
            {
                "id": "DEMO-STU-003",
                "name": "Maha Khalid",
                "standing": "Probation - intervention required",
                "probation": True,
                "cgpa": "1.72",
                "sgpa": "1.41",
                "trend": "intervention_required",
                "failed": ["DEMO1101", "DEMO2202"],
                "risk": "high",
                "summary": "Fictional intervention case with probation, repeated failures, and a reduced-load recommendation.",
            },
        )
        profiles = []
        for index, row in enumerate(students, start=1):
            profile, _ = AdvisingStudentProfile.objects.update_or_create(
                student_id=row["id"],
                defaults={
                    "advisor": faculty,
                    "student_name": row["name"],
                    "utas_email": f"{row['id'].lower()}@example.com",
                    "mobile_number": "",
                    "status_code": "ACTIVE",
                    "department": DEMO_DEPARTMENT,
                    "unit": DEMO_UNIT,
                    "specialization": DEMO_SPECIALIZATION,
                    "academic_level": "Bachelor",
                    "intake_semester": "Build Week Demo Intake",
                    "dept_entry_term_label": DEMO_TERM_LABEL,
                    "dept_entry_sem_number": 1,
                    "intake_regime": "DEMO",
                    "intake_classification_basis": "Seeded local demo record",
                    "current_semester_label": DEMO_TERM_LABEL,
                    "total_advised_current_sem": 4 if index < 3 else 3,
                    "total_registered_current_sem": 4 if index < 3 else 3,
                    "cumulative_gpa": Decimal(row["cgpa"]),
                    "semester_gpa": Decimal(row["sgpa"]),
                    "level_gpa": Decimal(row["cgpa"]),
                    "level": "Bachelor",
                    "program": "Computer Engineering (Fictional Demo)",
                    "academic_standing": row["standing"],
                    "eligibility_status": "Eligible with advisor review",
                    "probation_label": row["standing"] if row["probation"] else "Not on probation",
                    "probation_status": "ON_PROBATION" if row["probation"] else "CLEAR",
                    "is_on_probation": row["probation"],
                    "source_freshness_json": {
                        "demo_namespace": DEMO_NAMESPACE,
                        "as_of": "2026-07-20",
                        "fictional": True,
                    },
                    "analysis_status": "READY",
                    "analysis_json": {
                        "demo_output": True,
                        "summary": row["summary"],
                        "risk_level": row["risk"],
                        "gpa_trend": row["trend"],
                        "failed_courses": row["failed"],
                        "recommended_actions": [
                            "Review the evidence with the student.",
                            "Agree a realistic load and a dated follow-up.",
                        ],
                        "human_review_required": True,
                    },
                    "analysis_ran_at": now,
                    "analysis_model": DEMO_MODEL,
                    "transcript_summary_json": {
                        "demo_namespace": DEMO_NAMESPACE,
                        "fictional": True,
                        "completed_credits": 54 - (index * 6),
                        "attempted_credits": 57,
                        "failed_course_codes": row["failed"],
                        "recent_semesters": [
                            {"label": "Demo Previous Term", "gpa": str(Decimal(row["cgpa"]) + Decimal("0.15"))},
                            {"label": DEMO_TERM_LABEL, "gpa": row["sgpa"]},
                        ],
                    },
                    "latest_import_batch": batch,
                },
            )
            profiles.append(profile)
            registrations = (
                ("DEMO1101", "Introduction to Programming", "DEMO-A"),
                ("DEMO2202", "Computer Networks", "DEMO-A"),
                ("DEMO3303", "Data and Intelligent Systems", "DEMO-B"),
            )
            for course_code, title, section in registrations[: 3 if index == 3 else 2]:
                StudentCurrentRegistration.objects.update_or_create(
                    profile=profile,
                    course_code=course_code,
                    term_label=DEMO_TERM_LABEL,
                    defaults={
                        "course_title": f"{title} (Fictional Demo)",
                        "section": section,
                        "session_slots": 2,
                        "source_path_in_zip": f"fictional/{row['id']}/registration.txt",
                        "import_batch": batch,
                    },
                )
            job_qs = AdvisingAIJob.objects.filter(
                profile=profile, correlation_id=f"build-week-demo-{row['id'].lower()}"
            ).order_by("pk")
            job = job_qs.first()
            if job is None:
                job = AdvisingAIJob(profile=profile)
            else:
                job_qs.exclude(pk=job.pk).delete()
            job.requested_by = faculty
            job.status = AdvisingAIJob.Status.COMPLETED
            job.purpose = "PROFILE_ANALYSIS"
            job.correlation_id = f"build-week-demo-{row['id'].lower()}"
            job.model_used = DEMO_MODEL
            job.privacy_summary_json = {
                "demo_namespace": DEMO_NAMESPACE,
                "fictional": True,
                "external_request": False,
            }
            job.input_hash = hashlib.sha256(row["id"].encode("utf-8")).hexdigest()
            job.started_at = now
            job.completed_at = now
            job.save()

            for output_type, purpose in (
                ("STUDENT_INSIGHT", "advising_student_insight"),
                ("TALKING_POINTS", "advising_talking_points"),
            ):
                content, model = call_demo_chat_json([], purpose=purpose)
                AdvisingAIOutput.objects.update_or_create(
                    student=profile,
                    output_type=output_type,
                    defaults={
                        "status": "READY",
                        "content_json": content
                        | {
                            "demo_namespace": DEMO_NAMESPACE,
                            "student_risk": row["risk"],
                        },
                        "prompt_version": "build_week_demo_v1",
                        "model_name": model,
                        "source_fingerprint": job.input_hash,
                        "stale": False,
                        "error_message": "",
                        "generated_at": now,
                    },
                )
            AdvisingAdvisorNote.objects.update_or_create(
                student=profile,
                author=faculty,
                defaults={
                    "body": (
                        "Build Week fictional note: confirm the evidence with the student "
                        "and record an accountable follow-up."
                    ),
                    "pinned": row["risk"] == "high",
                },
            )
        return profiles

    @staticmethod
    def _artifact_for_media(workflow, uploaded_by, bucket, relative_path):
        absolute = Path(settings.MEDIA_ROOT) / relative_path
        raw = absolute.read_bytes()
        original_name = absolute.name
        matches = Artifact.objects.filter(
            workflow=workflow,
            artifact_type=f"COURSE_AUDIT_{bucket}",
            original_name=original_name,
            metadata__demo_namespace=DEMO_NAMESPACE,
        ).order_by("pk")
        artifact = matches.first()
        if artifact is None:
            artifact = Artifact(
                workflow=workflow,
                artifact_type=f"COURSE_AUDIT_{bucket}",
                original_name=original_name,
            )
        else:
            matches.exclude(pk=artifact.pk).delete()
        artifact.uploaded_by = uploaded_by
        artifact.file.name = relative_path
        artifact.sha256 = hashlib.sha256(raw).hexdigest()
        artifact.size_bytes = len(raw)
        artifact.mime_type = "text/plain"
        artifact.metadata = {
            "demo_namespace": DEMO_NAMESPACE,
            "fictional": True,
            "bucket": bucket,
            "committed_media_path": relative_path,
        }
        artifact.save()
        return artifact

    def _seed_course_audit(self, course, cdp, people, workflows):
        now = timezone.now()
        faculty = people["faculty_demo"]["user"]
        coordinator = people["coordinator_demo"]["user"]
        leader = people["leader_demo"]["user"]
        direct, model = call_demo_chat_json([], purpose="course_audit_direct_review")
        legacy = map_direct_review_to_legacy_result(
            direct, has_previous_materials=True
        )
        truth = {
            "demo_namespace": DEMO_NAMESPACE,
            "fictional": True,
            "course_code": course.code,
            "cdp_revision": cdp.revision,
            "material_buckets": list(DEMO_MEDIA),
        }
        request, _ = CourseAuditRequest.objects.update_or_create(
            workflow=workflows["course_audit"],
            defaults={
                "audit_truth_snapshot_json": truth,
                "audit_input_snapshot_json": truth | {"four_material_sets_present": True},
                "audit_result_json": legacy,
                "pc_review_override_json": {},
                "cc_review_override_json": {},
                "pc_return_note": "",
                "ai_provider": "demo",
                "ai_model": model,
                "ai_ran_at": now,
                "ai_error": "",
                "ai_ran_by": faculty,
                "pc_assigned_to": coordinator,
                "cc_assigned_to": leader,
                "lecturer_assigned_to": faculty,
                "intended_lecturer": faculty,
                "status": "SENT_TO_PC",
                "course": course,
                "cdp_document": cdp,
                "branch": DEMO_BRANCH,
                "created_by": faculty,
                "is_deleted": False,
                "deleted_at": None,
                "deleted_by": None,
                "deletion_reason": "",
            },
        )
        for bucket, relative_path in DEMO_MEDIA.items():
            artifact = self._artifact_for_media(
                workflows["course_audit"], faculty, bucket, relative_path
            )
            CourseAuditUpload.objects.update_or_create(
                request=request,
                artifact=artifact,
                bucket=bucket,
                defaults={"uploaded_by": faculty},
            )

        job_qs = CourseAuditAIJob.objects.filter(
            request=request, correlation_id="build-week-demo-course-audit"
        ).order_by("pk")
        job = job_qs.first()
        if job is None:
            job = CourseAuditAIJob(request=request)
        else:
            job_qs.exclude(pk=job.pk).delete()
        job.requested_by = faculty
        job.status = CourseAuditAIJob.Status.COMPLETED
        job.purpose = "COURSE_AUDIT_REVIEW"
        job.model_used = model
        job.correlation_id = "build-week-demo-course-audit"
        job.pipeline_outputs_json = {
            "schema_version": "course_audit_demo_pipeline_v1",
            "demo_namespace": DEMO_NAMESPACE,
            "direct_review": direct,
            "stages": {
                "material_overview": "completed",
                "cdp_alignment": "completed",
                "final_review": "completed",
            },
            "external_request": False,
        }
        job.result_json = legacy
        job.input_snapshot_json = request.audit_input_snapshot_json
        job.truth_snapshot_json = request.audit_truth_snapshot_json
        job.started_at = now
        job.completed_at = now
        job.save()
        return request

    def _seed_course_qa(self, course, offering, term, people):
        now = timezone.now()
        faculty_profile = people["faculty_demo"]["profile"]
        coordinator_profile = people["coordinator_demo"]["profile"]
        coordinator = people["coordinator_demo"]["user"]
        faculty = people["faculty_demo"]["user"]
        audit, _ = CourseFileAudit.objects.update_or_create(
            course_offering=offering,
            defaults={
                "term": term,
                "course": course,
                "branch": DEMO_BRANCH,
                "unit": DEMO_UNIT,
                "specialization": DEMO_SPECIALIZATION,
                "audited_staff_profile": faculty_profile,
                "qa_auditor": coordinator_profile,
                "status": CourseFileAudit.Status.COMPLETED,
                "audit_date": date(2026, 7, 21),
                "auditor_comments": (
                    "Fictional demonstration audit: connected evidence is available; "
                    "two actionable items remain visible for judging."
                ),
                "staff_acknowledged_by": faculty_profile,
                "staff_acknowledged_at": now,
                "staff_signature_date": date(2026, 7, 21),
                "created_by": coordinator,
                "completed_at": now,
                "archived_at": None,
                "archive_note": "",
            },
        )
        system_cycle = ("AVAILABLE", "AVAILABLE", "PENDING", "NOT_OK", "COMING_NEXT")
        reviewer_cycle = ("CHECKED", "CHECKED", "BLANK", "NOT_OK", "NA")
        for index, row in enumerate(COURSE_FILE_AUDIT_ROW_DEFS):
            CourseFileAuditItem.objects.update_or_create(
                audit=audit,
                item_key=row.item_key,
                defaults={
                    "official_number": row.official_number,
                    "label": row.label,
                    "evidence_source": row.source_hint,
                    "system_status": system_cycle[index % len(system_cycle)],
                    "reviewer_result": reviewer_cycle[index % len(reviewer_cycle)],
                    "remarks": (
                        "Build Week fictional evidence row. "
                        + ("Action required before the next review." if index % 5 == 3 else "Human reviewer decision retained.")
                    ),
                    "source_module": "build_week_demo",
                    "source_object_label": "Fictional connected evidence",
                    "source_object_id": f"{DEMO_NAMESPACE}:{row.item_key}",
                },
            )

        CourseAttendanceSelfAssessment.objects.update_or_create(
            course_offering=offering,
            staff_profile=faculty_profile,
            defaults={
                "term": term,
                "course": course,
                "branch": DEMO_BRANCH,
                "unit": DEMO_UNIT,
                "specialization": DEMO_SPECIALIZATION,
                "cf04_attendance_record": "YES",
                "cf05_classroom_attendance": "YES",
                "cf06_cims_uploaded_regularly": "NO",
                "cf07_cims_sample_available": "YES",
                "cf08_warning_letters": "NA",
                "remarks": "Fictional self-assessment with one visible follow-up item.",
                "created_by": faculty,
                "submitted_at": now,
            },
        )
        elearning, _ = CourseElearningVerification.objects.update_or_create(
            course_offering=offering,
            staff_profile=faculty_profile,
            defaults={
                "term": term,
                "course": course,
                "branch": DEMO_BRANCH,
                "unit": DEMO_UNIT,
                "specialization": DEMO_SPECIALIZATION,
                "token": "build-week-demo-elearning-1101",
                "status": CourseElearningVerification.Status.CLOSED,
                "opened_at": now - timedelta(days=2),
                "closed_at": now,
                "created_by": coordinator,
            },
        )
        for index, student_id in enumerate(DEMO_STUDENT_IDS, start=1):
            CourseElearningVerificationResponse.objects.update_or_create(
                verification=elearning,
                student_id=student_id,
                defaults={
                    "section_number": 1,
                    "q1_uses_platform": True,
                    "q2_materials_available": index != 3,
                    "q3_marks_shared": index == 1,
                    "comment": "Fictional Build Week student verification response.",
                },
            )

        entry_qs = CourseReviewVerificationEntry.objects.filter(
            course_offering=offering,
            staff_profile=faculty_profile,
            status__in=["PENDING", "CONFIRMED"],
        ).order_by("pk")
        entry = entry_qs.first()
        if entry is None:
            entry = CourseReviewVerificationEntry(
                course_offering=offering, staff_profile=faculty_profile
            )
        else:
            entry_qs.exclude(pk=entry.pk).delete()
        entry.role_snapshot = "LECTURER"
        entry.course_display_code_snapshot = course.code
        entry.branch_snapshot = DEMO_BRANCH
        entry.unit_snapshot = DEMO_UNIT
        entry.specialization_snapshot = DEMO_SPECIALIZATION
        entry.term_label_snapshot = term.term_label
        entry.status = CourseReviewVerificationEntry.Status.CONFIRMED
        entry.queued_by = coordinator
        entry.queued_at = now - timedelta(days=1)
        entry.confirmed_by = coordinator
        entry.confirmed_at = now
        entry.final_score = Decimal("87.5")
        entry.final_result = CourseReviewVerificationEntry.FinalResult.MEET_EXPECTATIONS
        entry.final_confirmed_by = coordinator
        entry.final_confirmed_at = now
        entry.final_remarks = (
            "Fictional final verification: expectations met with an attendance-upload action."
        )
        entry.save()
        for index, row in enumerate(COURSE_FILE_AUDIT_ROW_DEFS[:15]):
            answer = "YES" if index % 4 not in (2, 3) else ("NO" if index % 4 == 2 else "NA")
            CourseReviewVerificationItem.objects.update_or_create(
                verification_entry=entry,
                item_key=row.item_key,
                defaults={
                    "staff_value_snapshot": "YES" if index % 5 else "NO",
                    "staff_source_snapshot": row.source_hint,
                    "current_status_snapshot": system_cycle[index % len(system_cycle)],
                    "current_source_snapshot": "Build Week fictional connected module evidence.",
                    "qa_value": answer,
                    "qa_remarks": "Fictional QA verification decision.",
                    "confirmed_value_snapshot": answer,
                    "confirmed_by": coordinator,
                    "confirmed_at": now,
                },
            )

    def _seed_exam_moderation(self, course, cdp, people, workflows):
        now = timezone.now()
        faculty = people["faculty_demo"]["user"]
        coordinator = people["coordinator_demo"]["user"]
        leader = people["leader_demo"]["user"]
        request_qs = ExamModerationRequest.objects.filter(
            course_code=course.code,
            academic_year=DEMO_ACADEMIC_YEAR,
            template_used_for="FINAL",
        ).order_by("pk")
        request = request_qs.first()
        if request is None:
            request = ExamModerationRequest(course_code=course.code)
        else:
            request_qs.exclude(pk=request.pk).delete()
        values = {
            "created_by": faculty,
            "owner": faculty,
            "program_coordinator": coordinator,
            "moderator": leader,
            "source_type": "APPROVED_CDP",
            "source_course": course,
            "source_cdp": cdp,
            "branch": DEMO_BRANCH,
            "semester": DEMO_SEMESTER,
            "academic_year": DEMO_ACADEMIC_YEAR,
            "unit": DEMO_UNIT,
            "course_title": course.title,
            "nature_of_course": "Theory and practical (fictional demonstration)",
            "level": course.course_level,
            "specialization": DEMO_SPECIALIZATION,
            "template_used_for": "FINAL",
            "number_of_students_enrolled": 24,
            "mid_sem_exam_marks": 20,
            "final_exam_marks": 40,
            "status": "MODERATION_APPROVED",
            "submitted_at": now - timedelta(days=3),
            "moderator_assigned_at": now - timedelta(days=2),
            "approved_at": now,
            "date_of_examination": date(2026, 8, 15),
            "section_numbers_text": "DEMO-A",
            "moderation_form_moderator_checklist": {
                "coverage": True,
                "clarity": True,
                "mark_balance": True,
                "fictional": True,
            },
            "moderation_form_moderator_remarks": "Fictional paper is balanced and mapped to the CDP.",
            "moderation_form_moderator_signed_at": now - timedelta(days=1),
            "moderation_form_pc_checklist": {"approved": True, "fictional": True},
            "moderation_form_pc_remarks": "Approved for the local judging demonstration.",
            "moderation_form_pc_signed_at": now,
            "moderator_decision": "APPROVED",
            "moderator_comments": "Human moderator approval retained after evidence review.",
            "moderator_signed_at": now - timedelta(days=1),
            "mapping_matrix_summary": {
                "CLO1": 35,
                "CLO2": 45,
                "CLO3": 20,
                "demo_namespace": DEMO_NAMESPACE,
            },
            "tos_snapshot": {
                "remember": 20,
                "apply": 45,
                "analyze": 35,
                "fictional": True,
            },
            "course_outcomes_complete": True,
            "mapping_matrix_complete": True,
            "tos_generated_ok": True,
            "workflow": workflows["exam_moderation"],
        }
        for key, value in values.items():
            setattr(request, key, value)
        request.save()
        ExamModerationCourseModeratorAssignment.objects.update_or_create(
            course=course,
            defaults={"moderator": leader, "assigned_by": coordinator},
        )
        return request

    def _seed_grade_analysis(self, course, cdp, people, workflows):
        now = timezone.now()
        faculty = people["faculty_demo"]["user"]
        coordinator = people["coordinator_demo"]["user"]
        leader = people["leader_demo"]["user"]
        offering, _ = FinalResultsOffering.objects.update_or_create(
            course=course,
            semester=DEMO_SEMESTER,
            academic_year=DEMO_ACADEMIC_YEAR,
            branch=DEMO_BRANCH,
            defaults={
                "source_cdp": cdp,
                "mid_exam_date": date(2026, 7, 15),
                "final_exam_date": date(2026, 8, 15),
                "merged_report_observations": (
                    "Fictional cohort shows sound fundamentals with a small debugging gap."
                ),
                "merged_report_recommendations": (
                    "Retain the debugging clinic and add an earlier formative checkpoint."
                ),
                "merged_report_total_registered": 3,
                "merged_report_debar_count": 0,
                "merged_report_mfe_count": 0,
                "merged_report_cheating_cases_count": 0,
                "merged_report_withdrawn_count": 0,
                "merged_report_total_took_final": 3,
                "high_a_percentage": Decimal("33.33"),
                "fail_percentage": Decimal("33.33"),
                "high_a_justification": "One fictional student demonstrated consistently strong evidence.",
                "fail_justification": "One fictional intervention case missed two core outcomes.",
                "grade_justification_updated_by": coordinator,
                "grade_justification_updated_at": now,
                "approval_status": "APPROVED",
                "ac_verifier": people["coordinator_demo"]["profile"],
                "lecturer_signed_by": faculty,
                "lecturer_signed_at": now - timedelta(days=2),
                "ac_verified_by": coordinator,
                "ac_verified_at": now - timedelta(days=1),
                "pc_assigned_to": coordinator,
                "pc_signed_by": coordinator,
                "pc_signed_at": now - timedelta(hours=6),
                "final_approver_assigned_to": leader,
                "hou_approved_by": leader,
                "hou_approved_at": now,
                "submitted_to_ac_at": now - timedelta(days=2),
                "submitted_to_pc_at": now - timedelta(days=1),
                "submitted_to_hou_at": now - timedelta(hours=8),
                "approved_at": now,
                "workflow": workflows["final_results"],
                "assessment_scheme_json": {
                    "demo_namespace": DEMO_NAMESPACE,
                    "theory": {"quiz": 10, "mid": 20, "final": 30},
                    "practical": {"labs": 20, "project": 20},
                },
                "status": "ROSTER_READY",
                "created_by": faculty,
            },
        )
        FinalResultsSectionContribution.objects.update_or_create(
            offering=offering,
            section_label="DEMO-A",
            defaults={
                "lecturer": faculty,
                "status": "CONFIRMED_BY_COORDINATOR",
                "submitted_at": now - timedelta(days=2),
                "reviewed_by": coordinator,
                "reviewed_at": now - timedelta(days=1),
                "coordinator_notes": "Fictional section contribution confirmed.",
            },
        )
        marks = (
            ("DEMO-STU-001", "Aisha Noor", "8.5", "17", "8", "27", "9", "9", ("4", "5")),
            ("DEMO-STU-002", "Salim Rashid", "6", "12", "6", "20", "7", "7", ("3", "4")),
            ("DEMO-STU-003", "Maha Khalid", "4", "8", "4", "14", "5", "5", ("2", "3")),
        )
        for student_id, name, test1, mid, test2, final, lab_mid, lab_final, activities in marks:
            roster, _ = FinalResultsRosterEntry.objects.update_or_create(
                offering=offering,
                student_number=student_id,
                defaults={
                    "student_name": name,
                    "section_number": "DEMO-A",
                    "absent_percentage": Decimal("4.50"),
                },
            )
            FinalResultsTheoryMark.objects.update_or_create(
                roster_entry=roster,
                defaults={
                    "test1_mark": Decimal(test1),
                    "mid_mark": Decimal(mid),
                    "test2_mark": Decimal(test2),
                    "final_exam_mark": Decimal(final),
                    "exam_status": "TOOK_EXAM",
                    "status_remarks": "Fictional Build Week result.",
                },
            )
            lab, _ = FinalResultsLabMark.objects.update_or_create(
                roster_entry=roster,
                defaults={
                    "lab_mid_assessment_mark": Decimal(lab_mid),
                    "lab_final_assessment_mark": Decimal(lab_final),
                },
            )
            for activity_no, mark in enumerate(activities, start=1):
                FinalResultsLabActivityMark.objects.update_or_create(
                    lab_mark=lab,
                    activity_no=activity_no,
                    defaults={
                        "mark": Decimal(mark),
                        "label": f"Demo lab activity {activity_no}",
                    },
                )
        return offering

    def _seed_fyp(self, people, workflows):
        now = timezone.now()
        faculty = people["faculty_demo"]["user"]
        coordinator = people["coordinator_demo"]["user"]
        leader = people["leader_demo"]["user"]
        cycle, _ = FYPUnitCycle.objects.update_or_create(
            unit=DEMO_UNIT,
            branch=DEMO_BRANCH,
            academic_year=DEMO_ACADEMIC_YEAR,
            semester=DEMO_SEMESTER,
            defaults={
                "display_name": DEMO_FYP_CYCLE_NAME,
                "status": FYPUnitCycle.STATUS_OPEN,
                "created_by": leader,
                "proposal_deadline": date(2026, 8, 10),
                "hou_review_deadline": date(2026, 8, 20),
            },
        )
        template, _ = FYPTemplate.objects.update_or_create(
            unit=DEMO_UNIT,
            branch=DEMO_BRANCH,
            specialization=DEMO_SPECIALIZATION,
            academic_year=DEMO_ACADEMIC_YEAR,
            semester=DEMO_SEMESTER,
            defaults={
                "proposal_deadline": date(2026, 8, 10),
                "hou_review_deadline": date(2026, 8, 20),
                "status": FYPTemplate.STATUS_LOCKED,
                "locked_at": now,
                "lock_reason": "Approved fictional Build Week package",
                "hou_package_state": FYPTemplate.HOU_PACKAGE_APPROVED,
                "hou_submitted_at": now - timedelta(days=1),
                "hou_submitted_by": coordinator,
                "hou_approved_at": now,
                "hou_reviewed_by": leader,
                "unit_cycle": cycle,
                "created_by": leader,
                "workflow": workflows["fyp"],
            },
        )
        FYPTemplateProjectCoordinator.objects.update_or_create(
            template=template,
            level=ProjectCoordinatorLevel.BTECH_B,
            defaults={"user": coordinator},
        )
        assignment, _ = FYPSupervisorAssignment.objects.update_or_create(
            template=template,
            supervisor=faculty,
            defaults={
                "level": ProjectCoordinatorLevel.BTECH_B,
                "assigned_by": coordinator,
                "required_proposal_count": 1,
            },
        )
        proposal, _ = FYPProposal.objects.update_or_create(
            assignment=assignment,
            slot=1,
            defaults={
                "title": "Evidence-Aware Laboratory Learning Companion (Fictional Demo)",
                "description": (
                    "A fictional student project that links laboratory checkpoints, "
                    "feedback, and human-approved academic evidence."
                ),
                "objectives": (
                    "Design a scoped prototype; evaluate usability; document limitations "
                    "and responsible AI controls."
                ),
                "expected_outcomes": (
                    "A tested prototype, evaluation report, and auditable evidence package."
                ),
                "nature_of_project": "Applied software prototype (fictional demonstration)",
                "software_used": "Django, PostgreSQL, and deterministic demo AI",
                "idea_source": "Build Week fictional academic operations scenario",
                "status": FYPProposal.STATUS_APPROVED,
                "panel_feedback": "Approved for the fictional local demonstration scope.",
                "submitted_at": now - timedelta(days=2),
                "flagged_for_hou": False,
            },
        )
        student_qs = FYPProposalStudent.objects.filter(
            proposal=proposal, student_id="DEMO-STU-001"
        ).order_by("pk")
        student = student_qs.first()
        if student is None:
            student = FYPProposalStudent(proposal=proposal, student_id="DEMO-STU-001")
        else:
            student_qs.exclude(pk=student.pk).delete()
        student.student_name = "Aisha Noor"
        student.save()
        FYPProjectWorkspace.objects.update_or_create(
            proposal=proposal,
            defaults={
                "template": template,
                "unit_cycle": cycle,
                "title": proposal.title,
                "approved_title": proposal.title,
                "level": ProjectCoordinatorLevel.BTECH_B,
                "specialization": DEMO_SPECIALIZATION,
                "unit": DEMO_UNIT,
                "branch": DEMO_BRANCH,
                "supervisor": faculty,
                "supervisor_name": "Dr. Layla Al-Harthy",
                "status": "ACTIVE",
                "student_count": 1,
                "reference_code": "BW26-FYP-001",
                "notes": "Fictional Build Week workspace; no actual student data.",
                "created_from_student_assignment": True,
                "created_by": coordinator,
            },
        )

    def _seed_observatory_evidence(self, people):
        now = timezone.now()
        leader = people["leader_demo"]["user"]
        evidence = (
            ("RESEARCH", "SEMINAR_SPEAKER", "Research Evidence Methods Seminar", "Research evidence is intentionally thin"),
            ("INDUSTRY", "INDUSTRY_VISIT", "Fictional Industry Systems Visit", "Industry-linked learning discussion"),
            ("INNOVATION", "PROJECT_EXHIBITION", "Fictional Student Prototype Exhibition", "Evidence-aware learning prototype"),
            ("RECOGNITION", "BEST_PROJECT", "Fictional Build Week Recognition Event", "Responsible academic evidence project"),
            ("TEACHING", "WORKSHOP_FACILITATOR", "Fictional Evidence-Based Teaching Workshop", "Human approval and traceability"),
        )
        for key, category, event_name, topic in evidence:
            CertificateRequest.objects.update_or_create(
                reference_number=f"{DEMO_CERT_PREFIX}{key}",
                defaults={
                    "created_by": leader,
                    "unit_snapshot": DEMO_UNIT,
                    "department_snapshot": DEMO_DEPARTMENT,
                    "branch_snapshot": DEMO_BRANCH,
                    "status": CertificateRequest.Status.COMPLETED,
                    "certificate_type": CertificateRequest.CertificateType.APPRECIATION,
                    "category": category,
                    "activity_type": "Fictional Build Week evidence signal",
                    "event_name": event_name,
                    "event_date": date(2026, 7, 20),
                    "certificate_date": date(2026, 7, 21),
                    "academic_year": "2026",
                    "semester": CertificateRequest.Semester.SUMMER,
                    "academic_level": CertificateRequest.AcademicLevel.BACHELOR,
                    "specialization": DEMO_SPECIALIZATION,
                    "project_title": topic,
                    "lecture_or_topic_title": topic,
                    "external_organization": "Build Week Demonstration Partner (Fictional)",
                    "current_assignee": None,
                    "hou_reviewer": leader,
                    "hod_reviewer": leader,
                    "hou_approved_at": now - timedelta(hours=2),
                    "hod_approved_at": now - timedelta(hours=1),
                    "completed_at": now,
                },
            )

    def _seed_observatory_scan(self, people):
        leader = people["leader_demo"]["user"]
        scope = resolve_leadership_course_scope(leader)
        snapshot = build_observatory_snapshot(scope)
        data = snapshot.to_jsonable()
        data["demo_namespace"] = DEMO_NAMESPACE
        data["fictional"] = True
        data["campus_label"] = DEMO_CAMPUS
        data["snapshot_materialized_course_ids"] = sorted(int(pk) for pk in scope.course_ids)
        data["snapshot_materialized_course_codes"] = sorted(str(code) for code in scope.course_codes)
        data.setdefault("warnings", []).append(
            "Build Week fictional demonstration data only; not actual institutional performance."
        )
        generated_at = timezone.now()
        input_hash = canonical_json_hash(data)
        snapshots = ObservatoryMetricSnapshot.objects.filter(
            snapshot_json__demo_namespace=DEMO_NAMESPACE
        ).order_by("pk")
        metric = snapshots.first()
        if metric is None:
            metric = ObservatoryMetricSnapshot()
        else:
            stale_snapshot_ids = list(snapshots.exclude(pk=metric.pk).values_list("pk", flat=True))
            ObservatoryAnalysisRun.objects.filter(snapshot_id__in=stale_snapshot_ids).delete()
            ObservatoryMetricSnapshot.objects.filter(pk__in=stale_snapshot_ids).delete()
        metric.snapshot_json = data
        metric.snapshot_version = str(data.get("snapshot_version") or "")
        metric.scope_type = str(data.get("scope_type") or "")
        metric.scope_label = "Build Week fictional global demonstration scope"
        metric.generated_at = generated_at
        metric.input_hash = input_hash
        metric.course_count = len(scope.course_ids)
        metric.metric_count = count_metrics(data)
        metric.save()

        runs = ObservatoryAnalysisRun.objects.filter(
            model_profile__demo_namespace=DEMO_NAMESPACE
        ).order_by("pk")
        run = runs.first()
        if run is None:
            run = ObservatoryAnalysisRun(snapshot=metric, created_by=leader)
        else:
            runs.exclude(pk=run.pk).delete()
        run.snapshot = metric
        run.created_by = leader
        run.status = ObservatoryAnalysisRun.Status.COMPLETED
        run.prompt_bundle_version = "observatory_build_week_demo_v1"
        run.model_profile = {
            "demo_namespace": DEMO_NAMESPACE,
            "model": DEMO_MODEL,
            "external_request": False,
            "fictional": True,
        }
        run.overall_error = ""
        run.started_at = generated_at
        run.completed_at = generated_at
        run.celery_group_id = ""
        run.save()
        pillar_keys = [
            str(p.get("key"))
            for p in data.get("pillars", [])
            if isinstance(p, dict) and p.get("key")
        ]
        for pillar_key in pillar_keys:
            output, model = observatory_demo_response(f"observatory_pillar:{pillar_key}")
            ObservatoryPillarAnalysis.objects.update_or_create(
                run=run,
                pillar_key=pillar_key,
                defaults={
                    "status": ObservatoryPillarAnalysis.Status.COMPLETED,
                    "output_json": output,
                    "model_used": model,
                    "prompt_version": "observatory_build_week_demo_v1",
                    "input_hash": hashlib.sha256(pillar_key.encode("utf-8")).hexdigest(),
                    "error_message": "",
                    "raw_response_meta": {"external_request": False, "fictional": True},
                    "started_at": generated_at,
                    "completed_at": generated_at,
                },
            )
        run.pillar_analyses.exclude(pillar_key__in=pillar_keys).delete()
        synthesis, model = observatory_demo_response("observatory_synthesis")
        ObservatorySynthesis.objects.update_or_create(
            run=run,
            defaults={
                "status": ObservatorySynthesis.Status.COMPLETED,
                "output_json": synthesis,
                "model_used": model,
                "prompt_version": "observatory_build_week_demo_v1",
                "input_hash": input_hash,
                "error_message": "",
                "raw_response_meta": {"external_request": False, "fictional": True},
                "started_at": generated_at,
                "completed_at": generated_at,
            },
        )
        return run
