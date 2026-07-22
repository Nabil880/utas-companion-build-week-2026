"""
Dashboard Audit Log: staff-facing display labels (read-only; no visibility changes).
"""

from __future__ import annotations

from typing import Any

from apps.workflows.models import Task, WorkflowInstance

# entity_type -> module column (explicit)
_ENTITY_TYPE_MODULE: dict[str, str] = {
    "CDPDocument": "CDP Builder",
    "CDPSignOff": "CDP Builder",
    "CDPTemplate": "CDP Builder",
    "ExamModerationRequest": "Exam Moderation",
    "SecureExamPaper": "Exam Moderation",
    "ExamModerationPackageSecret": "Exam Moderation",
    "SecureExamPaperKeyHandoff": "Exam Moderation",
    "AuthSecurity": "Authentication security",
    "UserMFASetting": "Authentication security",
    "CertificateRequest": "Certificates & Recognition",
    "CourseAuditRequest": "Course Audit",
    "CourseAuditUpload": "Course Audit",
    "FinalResultsOffering": "Course Grade Analysis",
    "FinalResultsLabEntryRequest": "Course Grade Analysis",
    "AdvisingAction": "Advising",
    "AdvisoryAuditRun": "Advising",
    "DepartmentResourceSection": "Department Resources",
    "DepartmentResourceDocument": "Department Resources",
    "OperationsTask": "Academic operations",
    "OperationsTaskTemplate": "Academic operations",
    "FYPTemplate": "Final Year Projects",
    "FYPProposal": "Final Year Projects",
    "FYPProposalStudent": "Final Year Projects",
    "FYPPanelReview": "Final Year Projects",
    "FYPSupervisorAssignment": "Final Year Projects",
    "EjadaCycle": "Ejada",
    "EjadaStaffPlan": "Ejada",
    "EjadaEvidence": "Ejada",
    "EjadaKeyResult": "Ejada",
    "InvigilationCycle": "Exams & Invigilation Duties",
    "PdfExtractionRun": "Exams & Invigilation Duties",
    "ObservatoryAnalysisRun": "The Observatory",
    "ObservatoryBulkScan": "The Observatory",
    "ObservatoryPillarAnalysis": "The Observatory",
    "ObservatorySynthesis": "The Observatory",
}

# Longest prefix first where order matters
_ACTION_PREFIX_MODULE: tuple[tuple[str, str], ...] = (
    ("OBSERVATORY_", "The Observatory"),
    ("ACADEMIC_OPS_", "Academic operations"),
    ("DEPT_RESOURCE_", "Department Resources"),
    ("ADVISING_", "Advising"),
    ("FINAL_RESULTS_", "Course Grade Analysis"),
    ("FYP_", "Final Year Projects"),
    ("EJADA_", "Ejada"),
    ("INVIGILATION_", "Exams & Invigilation Duties"),
    ("COURSE_AUDIT_", "Course Audit"),
    ("CERTIFICATE_", "Certificates & Recognition"),
    ("EXAM_MODERATION_", "Exam Moderation"),
    ("CDP_", "CDP Builder"),
)

_WORKFLOW_TYPE_MODULE: dict[str, str] = {
    "CDP_APPROVAL": "CDP Builder",
    "EXAM_MODERATION": "Exam Moderation",
    "COURSE_AUDIT": "Course Audit",
    "FINAL_RESULTS": "Course Grade Analysis",
    "FYP_TEMPLATE": "Final Year Projects",
    "FYPUnitCycle": "Final Year Projects",
    "ADVISORY_AUDIT": "Advisory Audit",
    "EJADA": "Ejada",
}

# Raw AuditLog.action -> short activity label (staff-facing)
_ACTION_LABEL_OVERRIDES: dict[str, str] = {
    "CDP_CREATED": "CDP created",
    "CDP_UPDATED": "CDP updated",
    "CDP_DELETED": "CDP deleted",
    "CDP_SUBMITTED": "CDP submitted",
    "CDP_STATUS": "CDP status changed",
    "CDP_REJECTED": "CDP rejected",
    "CDP_APPROVED": "CDP approved",
    "CDP_CLONED": "CDP cloned",
    "CDP_SIGNOFF_REQUESTED": "CDP sign-off requested",
    "CDP_SIGNOFF_SIGNED": "CDP sign-off signed",
    "CDP_TEMPLATE_UPDATED": "CDP template updated",
    "WORKFLOW_CREATED": "Workflow created",
    "TASK_CREATED": "Approval task created",
    "TASK_COMPLETED": "Approval task completed",
    "TASK_REJECTED": "Approval task rejected",
    "ARTIFACT_UPLOADED": "Evidence uploaded",
    "CERTIFICATE_REQUEST_SUBMITTED": "Certificate request submitted",
    "CERTIFICATE_REQUEST_HOU_APPROVED": "Certificate request approved (HoU)",
    "CERTIFICATE_REQUEST_RETURNED_BY_HOU": "Certificate request returned (HoU)",
    "CERTIFICATE_REQUEST_HOD_APPROVED": "Certificate request approved (HoD)",
    "CERTIFICATE_REQUEST_RETURNED_BY_HOD": "Certificate request returned (HoD)",
    "CERTIFICATE_DOCX_PREVIEW_GENERATED": "Certificate preview generated",
    "CERTIFICATE_DOCX_PREVIEW_DOWNLOADED": "Certificate preview downloaded",
    "CERTIFICATE_DOCX_FINAL_GENERATED": "Certificate final generated",
    "CERTIFICATE_DOCX_FINAL_DOWNLOADED": "Certificate final downloaded",
    "OBSERVATORY_SCAN_STARTED": "Observatory scan started",
    "OBSERVATORY_BULK_SCAN_QUEUED": "Observatory bulk AI brief scans queued",
    "OBSERVATORY_BULK_SCAN_NOOP": "Observatory bulk AI brief scan checked",
    "OBSERVATORY_BULK_SCAN_BLOCKED": "Observatory bulk AI brief scan blocked",
    "OBSERVATORY_PILLAR_ANALYSIS_COMPLETED": "Observatory pillar analysis completed",
    "OBSERVATORY_SYNTHESIS_COMPLETED": "Observatory synthesis completed",
    "OBSERVATORY_SCAN_FAILED": "Observatory scan failed",
    "OBSERVATORY_SCAN_COMPLETED": "Observatory scan completed",
    "COURSE_EVIDENCE_PACK_DOWNLOADED": "Course Evidence Pack downloaded",
    "FYP_TEMPLATE_CREATED": "FYP template created",
    "FYP_TEMPLATE_UPDATED": "FYP template updated",
    "FYP_LEVEL_COORDINATORS_UPDATED": "FYP level project coordinators updated",
    "FYP_TEMPLATE_OPENED": "FYP template opened",
    "FYP_TEMPLATE_LOCKED": "FYP template locked",
    "FYP_SUPERVISOR_ASSIGNED": "FYP supervisor assigned",
    "FYP_SUPERVISOR_REMOVED": "FYP supervisor removed",
    "FYP_SUPERVISOR_PROPOSAL_REQUIREMENT_UPDATED": "FYP supervisor proposal requirement updated",
    "FYP_SUPERVISOR_PROPOSALS_SUBMITTED": "FYP supervisor proposals submitted",
    "FYP_PROPOSAL_SUBMITTED": "FYP proposal submitted",
    "FYP_PANEL_REVIEW": "FYP panel review recorded",
    "FYP_PANEL_REVIEW_SUBMITTED": "FYP panel review submitted",
    "FYP_PROPOSALS_SENT_TO_PANEL": "FYP proposals sent to panel",
    "FYP_PANEL_APPROVED": "FYP panel approved proposal",
    "FYP_PANEL_MODIFICATIONS_REQUESTED": "FYP panel requested modifications",
    "FYP_PANEL_REJECTED": "FYP panel rejected proposal",
    "FYP_PROPOSAL_REVISION_SUBMITTED": "FYP proposal revision submitted",
    "FYP_STUDENT_ASSIGNED": "FYP student assigned to proposal",
    "FYP_STUDENT_REMOVED": "FYP student removed from proposal",
    "FYP_PROJECT_WORKSPACE_CREATED": "FYP project workspace created",
    "FYP_PROJECT_WORKSPACE_UPDATED": "FYP project workspace updated",
    "FYP_PROJECT_WORKSPACES_SYNCED": "FYP project workspaces synced",
    "FYP_PROPOSAL_SELECTED_FOR_HOU": "FYP proposal selected for Head of Unit package",
    "FYP_PROPOSAL_UNSELECTED_FOR_HOU": "FYP proposal removed from Head of Unit package",
    "FYP_TEMPLATE_SUBMITTED_TO_HOU": "FYP template submitted to Head of Unit",
    "FYP_TEMPLATE_RETURNED_BY_HOU": "FYP template returned by Head of Unit",
    "FYP_TEMPLATE_APPROVED_BY_HOU": "FYP template approved by Head of Unit",
    "FYP_HOU_PROPOSAL_APPROVED": "FYP proposal approved by Head of Unit",
    "FYP_HOU_PROPOSAL_RETURNED": "FYP proposal returned by Head of Unit",
    "FYP_HOU_RETURN_ROUTED_TO_LPC": "FYP HoU-returned proposal routed to Level Project Coordinator",
    "FYP_HOU_RETURN_ROUTED_TO_SUPERVISOR_REPLACEMENT": "FYP replacement proposal requested after HoU return",
    "FYP_TEMPLATE_LOCKED": "FYP template operationally locked",
    "FYP_APPROVED_PROPOSAL_CORRECTED": "FYP approved proposal corrected",
    "FYP_STUDENT_ASSIGNMENT_CORRECTED": "FYP student assignment corrected",
    "FYP_HOU_PACKAGE_SELECTION_CORRECTED": "FYP Head of Unit package selection corrected",
    "FYP_CORRECTION_REQUESTED": "FYP correction requested",
    "FYP_CORRECTION_RETURNED": "FYP correction returned for clarification",
    "FYP_CORRECTION_LEVEL_RECOMMENDED": "FYP correction level recommended",
    "FYP_CORRECTION_LEVEL_NOT_RECOMMENDED": "FYP correction level not recommended",
    "FYP_CORRECTION_LPC_APPROVED_APPLIED": "FYP student correction accepted and applied by Level Project Coordinator",
    "FYP_CORRECTION_LPC_REJECTED": "FYP student correction rejected by Level Project Coordinator",
    "FYP_CORRECTION_PC_APPROVED_APPLIED": "FYP correction approved and applied by Program Coordinator",
    "FYP_CORRECTION_PC_REJECTED": "FYP correction rejected by Program Coordinator",
    "FYP_CORRECTION_UPC_APPROVED_APPLIED": "FYP correction approved and applied by Unit Project Coordinator",
    "FYP_CORRECTION_CANCELLED": "FYP correction request cancelled",
    "FYP_ASSESSMENT_PLAN_CONFIRMED": "FYP assessment plan confirmed by Unit Project Coordinator",
    "FYP_UNIT_CYCLE_CREATED": "FYP unit cycle created",
    "FYP_UNIT_CYCLE_ARCHIVED": "FYP unit cycle archived",
    "FYP_UNIT_CYCLE_DELETED": "FYP unit cycle deleted",
    "FYP_PROPOSAL_QUEUED_HOU": "FYP proposal queued for HoU",
    "FYP_HOU_DECISION": "FYP Head of Unit decision",
    "FYP_DOCX_EXPORTED": "FYP approved titles exported",
    "FYP_TASK_CREATED": "FYP task created",
    "FYP_WORKFLOW_CREATED": "FYP workflow created",
    "EJADA_CYCLE_CREATED": "Ejada cycle created",
    "EJADA_OBJECTIVES_ISSUED": "Ejada objectives issued",
    "EJADA_STAFF_CONFIRMED": "Ejada staff plan confirmed",
    "EJADA_EVIDENCE_UPLOADED": "Ejada evidence uploaded",
    "EJADA_KR_SUBMITTED": "Ejada key result submitted",
    "EJADA_REVIEWER_ASSIGNED": "Ejada reviewer assigned",
    "EJADA_KR_REVIEWED": "Ejada key result reviewed",
    "EJADA_KR_RETURNED": "Ejada key result returned",
    "EJADA_STAFF_PLAN_READY_FOR_HOU_REVIEW": "Ejada staff plan ready for HoU review",
    "EJADA_HOU_APPROVED_STAFF_PLAN": "Ejada staff plan approved by Head of Unit",
    "EJADA_HOU_RETURNED_STAFF_PLAN": "Ejada staff plan returned by Head of Unit",
    "EJADA_HOU_RETURNED_KR_TO_REVIEWER": "Ejada key result returned to reviewer by Head of Unit",
    "EJADA_CYCLE_LOCKED": "Ejada cycle locked",
    "EJADA_CYCLE_ARCHIVED": "Ejada cycle archived",
    "INVIGILATION_CYCLE_CREATED": "Invigilation cycle created",
    "INVIGILATION_PDF_UPLOADED": "Invigilation PDF uploaded",
    "INVIGILATION_EXTRACTION_COMPLETED": "Invigilation extraction completed",
    "INVIGILATION_EXTRACTION_FAILED": "Invigilation extraction failed",
    "INVIGILATION_EXTRACTION_CONFIRMED": "Invigilation extraction confirmed",
    "INVIGILATION_CYCLE_PUBLISHED": "Invigilation cycle published",
    "INVIGILATION_PARSER_FRAGMENT_QUARANTINED": "Invigilation parser fragment quarantined",
    "INVIGILATION_CHART_DUTY_COUNT_RECONCILED": "Invigilation chart duty count reconciled",
    "INVIGILATION_STAFF_DUTY_COUNT_MISMATCH_FOUND": "Invigilation staff duty count mismatch found",
    "INVIGILATION_DEMO_GAMMA_CANONICAL_PROFILE_RESOLVED": "Invigilation DemoGamma canonical profile resolved",
    "COURSE_AUDIT_ADMIN_DELETED": "Course audit administratively deleted",
    "EXAM_PAPER_ENCRYPTED_UPLOADED": "Exam paper encrypted and uploaded",
    "EXAM_PAPER_ACCESS_KEY_CREATED": "Exam paper access key created",
    "EXAM_PAPER_ACCESS_GRANTED": "Exam paper access granted",
    "EXAM_PAPER_ACCESS_DENIED": "Exam paper access denied",
    "EXAM_PAPER_ACCESS_REVOKED": "Exam paper access revoked",
    "EXAM_PAPER_ACCESS_REVOKED_ON_RETURN": "Exam paper access revoked on return",
    "EXAM_PAPER_KEY_HANDOFF_CREATED": "Legacy secure key handoff created",
    "EXAM_PAPER_KEY_HANDOFF_PICKED_UP": "Legacy secure key handoff picked up",
    "EXAM_PAPER_KEY_HANDOFF_REVOKED": "Legacy secure key handoff revoked",
    "ADVISORY_AUDIT_GENERATED": "Advisory audit sample generated",
    "ADVISORY_AUDIT_EXPORTED": "Advisory audit form exported",
    "ADVISORY_AUDIT_COMMENTS_UPDATED": "Advisory audit auditor comments updated",
    "ADVISORY_AUDIT_SENT_TO_ADVISOR": "Advisory audit sent to advisor",
    "ADVISORY_AUDIT_ADVISOR_SIGNED": "Advisory audit advisor signed",
    "ADVISORY_AUDIT_COMPLETED": "Advisory audit advisor row completed",
    "ADVISORY_AUDIT_BULK_EXPORTED": "Advisory audit completed forms bulk export",
    "ADVISORY_AUDIT_RETURNED_BY_ADVISOR": "Advisory audit returned by advisor",
    "ADVISORY_AUDIT_RESENT_TO_ADVISOR": "Advisory audit resent to advisor",
    "ADVISORY_AUDIT_SAMPLE_CORRECTED": "Advisory audit sample checks corrected",
    "EXAM_PAPER_KEY_HANDOFF_EXPIRED": "Legacy secure key handoff expired",
    "EXAM_PACKAGE_SECRET_CREATED": "Exam package shared key created",
    "EXAM_PACKAGE_SECRET_ROTATED": "Exam package shared key rotated",
    "EXAM_PACKAGE_UNLOCK_GRANTED": "Exam package unlock granted",
    "EXAM_PACKAGE_UNLOCK_DENIED": "Exam package unlock denied",
    "EXAM_PACKAGE_FILE_VIEWED": "Exam package file viewed",
    "EXAM_PACKAGE_FILE_DOWNLOADED": "Exam package file downloaded",
    "EXAM_FINAL_EXPORT_AVAILABLE": "Exam final export available",
    "EXAM_FINAL_EXPORT_DOWNLOADED": "Exam final export downloaded (lecturer or HoU)",
    "EXAM_FINAL_EXPORT_EXPIRED": "Exam final export window expired",
    "EXAM_SECURE_UPLOADS_PURGED_AFTER_EXPORT": "Exam secure uploads purged after final export",
    "EXAM_SECURE_UPLOADS_PURGED_AFTER_EXPIRY": "Exam secure uploads purged after export window expired",
    "LOGIN_SUCCESS": "Sign-in succeeded",
    "LOGIN_FAILED": "Sign-in failed",
    "LOGIN_LOCKED": "Sign-in locked (too many attempts)",
    "LOGIN_BLOCKED_LOCKOUT": "Sign-in blocked (lockout active)",
    "PASSWORD_BREACH_BLOCKED": "Password blocked (breach list)",
    "PASSWORD_POLICY_BLOCKED": "Password blocked (policy)",
    "MFA_SETUP_STARTED": "MFA setup started",
    "MFA_ENABLED": "Multi-factor authentication enabled",
    "MFA_SETUP_FAILED": "MFA setup failed",
    "MFA_VERIFICATION_REQUIRED": "MFA verification required",
    "MFA_VERIFICATION_SUCCESS": "MFA verification succeeded",
    "MFA_VERIFICATION_FAILED": "MFA verification failed",
    "MFA_RECOVERY_CODE_USED": "MFA recovery code used",
    "MFA_RECOVERY_CODES_REGENERATED": "MFA recovery codes regenerated",
    "MFA_DISABLED": "Multi-factor authentication disabled",
    "EMAIL_OTP_CREATED": "Email OTP challenge created",
    "EMAIL_OTP_SENT": "Email OTP sent",
    "EMAIL_OTP_RESENT": "Email OTP resent",
    "EMAIL_OTP_VERIFIED": "Email OTP verified",
    "EMAIL_OTP_FAILED": "Email OTP verification failed",
    "EMAIL_OTP_EXPIRED": "Email OTP expired",
    "EMAIL_OTP_RATE_LIMITED": "Email OTP rate limited",
    "EMAIL_OTP_SEND_FAILED": "Email OTP send failed",
    "PASSWORD_RESET_REQUESTED": "Password reset requested",
    "PASSWORD_RESET_VERIFIED": "Password reset verified",
    "PASSWORD_RESET_COMPLETED": "Password reset completed",
    "PASSWORD_RESET_FAILED": "Password reset failed",
    "AUTH_EMAIL_TEST_SENT": "Security test email sent",
    "AUTH_EMAIL_TEST_FAILED": "Security test email failed",
    "AUTH_EMAIL_TEST_BLOCKED": "Security test email blocked",
    "MFA_SETUP_REQUIRED": "MFA setup required by policy",
    "MFA_DISABLE_BLOCKED_BY_POLICY": "MFA disable blocked by policy",
}


def _safe_int(entity_id: str) -> int | None:
    try:
        return int(str(entity_id).strip())
    except (TypeError, ValueError):
        return None


def _module_from_workflow(wf: WorkflowInstance | None) -> str:
    if wf is None:
        return "Workflow"
    return _WORKFLOW_TYPE_MODULE.get(wf.workflow_type, "Workflow")


def _resolve_module_label(log) -> str:
    entity_type = (getattr(log, "entity_type", None) or "").strip()
    action = (getattr(log, "action", None) or "").strip()

    if entity_type in _ENTITY_TYPE_MODULE:
        return _ENTITY_TYPE_MODULE[entity_type]

    for prefix, label in _ACTION_PREFIX_MODULE:
        if action.startswith(prefix):
            return label

    eid = _safe_int(getattr(log, "entity_id", "") or "")
    if entity_type == "Task" and eid is not None:
        try:
            t = Task.objects.select_related("workflow").get(pk=eid)
            return _module_from_workflow(t.workflow)
        except Task.DoesNotExist:
            return "Workflow"

    if entity_type == "WorkflowInstance" and eid is not None:
        try:
            wf = WorkflowInstance.objects.get(pk=eid)
            return _module_from_workflow(wf)
        except WorkflowInstance.DoesNotExist:
            return "Workflow"

    if entity_type == "Artifact" and eid is not None:
        from apps.artifacts.models import Artifact

        try:
            art = Artifact.objects.select_related("workflow").get(pk=eid)
        except Artifact.DoesNotExist:
            return "Evidence / Artifact"
        if art.workflow_id:
            return _module_from_workflow(art.workflow)
        return "Evidence / Artifact"

    return "Other"


def _activity_label(action: str) -> str:
    a = (action or "").strip()
    if not a:
        return "—"
    if a in _ACTION_LABEL_OVERRIDES:
        return _ACTION_LABEL_OVERRIDES[a]
    return a.replace("_", " ").strip().title()


def _json_lookup(log, keys: tuple[str, ...]) -> str | None:
    data = getattr(log, "after", None)
    if not isinstance(data, dict):
        data = getattr(log, "before", None)
    if not isinstance(data, dict):
        return None
    for k in keys:
        v = data.get(k)
        if v is not None and str(v).strip():
            return str(v).strip()[:200]
    return None


def _course_audit_admin_deleted_record_label(log, entity_id: str) -> str | None:
    before = getattr(log, "before", None)
    if not isinstance(before, dict):
        return None
    code = (before.get("course_code") or "").strip()
    title = (before.get("course_title") or "").strip()
    audit_id = before.get("audit_id") or entity_id
    if code and title:
        return f"{code} — {title[:80]} / Audit #{audit_id}"
    if code:
        return f"{code} · audit #{audit_id}"
    return None


def _resolve_record_label(log) -> str:
    entity_type = (getattr(log, "entity_type", None) or "").strip()
    entity_id = str(getattr(log, "entity_id", "") or "").strip()
    action = (getattr(log, "action", None) or "").strip()
    if entity_type == "CourseAuditRequest" and action == "COURSE_AUDIT_ADMIN_DELETED":
        admin_label = _course_audit_admin_deleted_record_label(log, entity_id)
        if admin_label:
            return admin_label
    fallback = f"{entity_type} #{entity_id}" if entity_type or entity_id else "—"
    if entity_type == "ObservatoryBulkScan":
        lab = _json_lookup(log, ("active_scope_label",))
        if lab:
            return lab[:200]
        return entity_id[:200] if entity_id else "—"

    eid = _safe_int(entity_id)
    if eid is None:
        return fallback or "—"

    try:
        if entity_type == "CDPDocument":
            from apps.cdp_builder.models import CDPDocument

            doc = CDPDocument.objects.filter(pk=eid).only("course_code", "course_title").first()
            if doc:
                return f"{doc.course_code} · {(doc.course_title or '')[:80]}".strip(" ·")

        if entity_type == "CDPSignOff":
            from apps.cdp_builder.models import CDPSignOff

            so = CDPSignOff.objects.select_related("cdp_document").filter(pk=eid).first()
            if so and so.cdp_document:
                d = so.cdp_document
                return f"{d.course_code} · sign-off {so.signoff_key}"

        if entity_type == "CDPTemplate":
            from apps.cdp_builder.models import CDPTemplate

            tpl = CDPTemplate.objects.select_related("course").filter(pk=eid).first()
            if tpl and tpl.course:
                return f"Template · {tpl.course.code}"

        if entity_type == "ExamModerationRequest":
            from apps.exam_moderation.models import ExamModerationRequest

            req = ExamModerationRequest.objects.filter(pk=eid).only("course_code").first()
            if req:
                return f"{req.course_code} · moderation #{eid}"

        if entity_type == "CertificateRequest":
            from apps.certificates.models import CertificateRequest

            cr = CertificateRequest.objects.filter(pk=eid).only("reference_number", "pk").first()
            if cr:
                ref = (cr.reference_number or "").strip()
                return ref or f"Request #{cr.pk}"
            jr = _json_lookup(log, ("reference_number",))
            if jr:
                return jr

        if entity_type == "CourseAuditRequest":
            from apps.course_audit.models import CourseAuditRequest

            r = (
                CourseAuditRequest.objects.select_related("course")
                .filter(pk=eid)
                .only("course__code", "pk")
                .first()
            )
            if r and r.course:
                return f"{r.course.code} · audit #{r.pk}"

        if entity_type == "CourseAuditUpload":
            from apps.course_audit.models import CourseAuditUpload

            u = (
                CourseAuditUpload.objects.select_related("request__course")
                .filter(pk=eid)
                .first()
            )
            if u and u.request_id and u.request.course:
                return f"{u.request.course.code} · upload ({u.get_bucket_display()})"

        if entity_type == "FinalResultsOffering":
            from apps.final_results.models import FinalResultsOffering

            off = (
                FinalResultsOffering.objects.select_related("course")
                .filter(pk=eid)
                .only("course__code", "semester", "academic_year")
                .first()
            )
            if off and off.course:
                return f"{off.course.code} · {off.semester} {off.academic_year}".strip()

        if entity_type == "FinalResultsLabEntryRequest":
            from apps.final_results.models import FinalResultsLabEntryRequest

            lr = (
                FinalResultsLabEntryRequest.objects.select_related("offering__course")
                .filter(pk=eid)
                .first()
            )
            if lr and lr.offering and lr.offering.course:
                return f"{lr.offering.course.code} · lab entry"

        if entity_type == "AdvisingAction":
            from apps.advising.models import AdvisingAction

            act = (
                AdvisingAction.objects.select_related("student")
                .filter(pk=eid)
                .only("title", "student__student_id")
                .first()
            )
            if act:
                sid = (act.student.student_id if act.student else "") or ""
                ttl = (act.title or "").strip()[:60]
                if sid and ttl:
                    return f"{sid} · {ttl}"
                return sid or ttl or f"Action #{eid}"

        if entity_type == "DepartmentResourceSection":
            from apps.department_resources.models import DepartmentResourceSection

            sec = DepartmentResourceSection.objects.filter(pk=eid).only("title").first()
            if sec:
                return sec.title

        if entity_type == "DepartmentResourceDocument":
            from apps.department_resources.models import DepartmentResourceDocument

            doc = DepartmentResourceDocument.objects.filter(pk=eid).only("title").first()
            if doc:
                return doc.title

        if entity_type == "OperationsTask":
            from apps.academic_operations.models import OperationsTask

            t = OperationsTask.objects.filter(pk=eid).only("title").first()
            if t:
                return (t.title or "")[:200] or f"Task #{eid}"

        if entity_type == "OperationsTaskTemplate":
            from apps.academic_operations.models import OperationsTaskTemplate

            t = OperationsTaskTemplate.objects.filter(pk=eid).only("title").first()
            if t:
                return (t.title or "")[:200] or f"Template #{eid}"

        if entity_type == "ObservatoryAnalysisRun":
            from apps.observatory.models import ObservatoryAnalysisRun

            oar = (
                ObservatoryAnalysisRun.objects.select_related("snapshot")
                .filter(pk=eid)
                .only("snapshot__scope_label", "pk")
                .first()
            )
            if oar and oar.snapshot_id:
                label = (oar.snapshot.scope_label or "").strip()
                if label:
                    return f"Observatory scan · {label[:160]}"
            lab = _json_lookup(log, ("scope_label",))
            if lab:
                return f"Observatory scan · {lab[:160]}"

        if entity_type == "ObservatoryPillarAnalysis":
            from apps.observatory.models import ObservatoryPillarAnalysis

            pa = (
                ObservatoryPillarAnalysis.objects.select_related("run")
                .filter(pk=eid)
                .only("pillar_key", "run_id")
                .first()
            )
            if pa:
                return f"Pillar {pa.pillar_key} · run #{pa.run_id}"

        if entity_type == "ObservatorySynthesis":
            from apps.observatory.models import ObservatorySynthesis

            syn = ObservatorySynthesis.objects.filter(pk=eid).only("run_id").first()
            if syn:
                return f"Synthesis · run #{syn.run_id}"

        if entity_type == "FYPTemplate":
            from apps.final_year_projects.models import FYPTemplate

            tpl = FYPTemplate.objects.filter(pk=eid).only("specialization", "semester", "academic_year", "branch").first()
            if tpl:
                return f"{tpl.specialization} · {tpl.semester} {tpl.academic_year} · {tpl.branch}"

        if entity_type == "EjadaCycle":
            from apps.ejada.models import EjadaCycle

            cycle = EjadaCycle.objects.filter(pk=eid).only("title", "semester", "academic_year", "unit", "branch").first()
            if cycle:
                return cycle.display_title

        if entity_type == "InvigilationCycle":
            from apps.exams_invigilation.models import InvigilationCycle

            cycle = InvigilationCycle.objects.filter(pk=eid).only("title", "semester", "academic_year", "unit", "branch").first()
            if cycle:
                return cycle.display_title

        if entity_type == "PdfExtractionRun":
            from apps.exams_invigilation.models import PdfExtractionRun

            run = PdfExtractionRun.objects.select_related("cycle").filter(pk=eid).first()
            if run:
                return f"Extraction run {run.run_number} · {run.cycle.display_title}"

        if entity_type == "EjadaStaffPlan":
            from apps.ejada.models import EjadaStaffPlan

            plan = (
                EjadaStaffPlan.objects.select_related("staff_profile", "cycle")
                .filter(pk=eid)
                .only(
                    "staff_profile__name",
                    "cycle__title",
                    "cycle__semester",
                    "cycle__academic_year",
                    "cycle__unit",
                    "cycle__branch",
                )
                .first()
            )
            if plan:
                return f"{plan.staff_profile.name} · {plan.cycle.display_title}"

        if entity_type == "EjadaKeyResult":
            from apps.ejada.models import EjadaKeyResult

            kr = (
                EjadaKeyResult.objects.select_related(
                    "objective__staff_plan__staff_profile",
                    "objective__staff_plan__cycle",
                )
                .filter(pk=eid)
                .only(
                    "title",
                    "code",
                    "objective__staff_plan__staff_profile__name",
                    "objective__staff_plan__cycle__title",
                    "objective__staff_plan__cycle__branch",
                    "objective__staff_plan__cycle__unit",
                )
                .first()
            )
            if kr:
                plan = kr.objective.staff_plan
                label = (kr.title or kr.code or "Key result").strip()
                cycle = plan.cycle
                return f"{plan.staff_profile.name} · {label} · {cycle.unit} · {cycle.get_branch_display()}"

        if entity_type == "EjadaEvidence":
            from apps.ejada.models import EjadaEvidence

            evidence = (
                EjadaEvidence.objects.select_related("key_result__objective__staff_plan__staff_profile")
                .filter(pk=eid)
                .only("title", "key_result__objective__staff_plan__staff_profile__name")
                .first()
            )
            if evidence:
                return evidence.title

        if entity_type == "FYPProposal":
            from apps.final_year_projects.models import FYPProposal

            pr = (
                FYPProposal.objects.select_related("assignment__template")
                .filter(pk=eid)
                .only("slot", "title", "assignment__template__specialization")
                .first()
            )
            if pr and pr.assignment and pr.assignment.template:
                t = pr.assignment.template
                ttl = (pr.title or "").strip()[:80]
                return f"{t.specialization} · slot {pr.slot}" + (f" · {ttl}" if ttl else "")

        if entity_type == "FYPProposalStudent":
            from apps.final_year_projects.models import FYPProposalStudent

            st = (
                FYPProposalStudent.objects.select_related("proposal__assignment__template")
                .filter(pk=eid)
                .only("student_id", "student_name", "proposal__assignment__template__specialization")
                .first()
            )
            if st and st.proposal_id and st.proposal.assignment and st.proposal.assignment.template:
                t = st.proposal.assignment.template
                return f"{t.specialization} · student {st.student_id}"

        if entity_type == "FYPSupervisorAssignment":
            from apps.final_year_projects.models import FYPSupervisorAssignment

            sa = (
                FYPSupervisorAssignment.objects.select_related("template", "supervisor")
                .filter(pk=eid)
                .only("template__specialization", "supervisor__username")
                .first()
            )
            if sa and sa.template:
                return f"{sa.template.specialization} · supervisor {sa.supervisor_id}"

        if entity_type == "Task":
            t = Task.objects.filter(pk=eid).only("title", "task_type").first()
            if t:
                return f"{(t.title or t.task_type or 'Task')[:120]}"

        if entity_type == "WorkflowInstance":
            wf = WorkflowInstance.objects.filter(pk=eid).only("workflow_type", "pk").first()
            if wf:
                return f"{wf.get_workflow_type_display()} · #{wf.pk}"

        if entity_type == "Artifact":
            from apps.artifacts.models import Artifact

            art = Artifact.objects.filter(pk=eid).only("original_name", "artifact_type").first()
            if art:
                name = (art.original_name or "").strip()
                if name:
                    return name[:200]
                return art.artifact_type or f"Artifact #{eid}"

    except Exception:
        return fallback

    return fallback


def _technical_reference(log) -> str:
    action = (getattr(log, "action", None) or "").strip()
    et = (getattr(log, "entity_type", None) or "").strip()
    eid = str(getattr(log, "entity_id", "") or "").strip()
    return f"{action} · {et} #{eid}".strip()


def build_audit_log_display(log) -> dict[str, Any]:
    """
    Build presentation fields for one AuditLog row (dashboard only).

    Returns:
        module_label, activity_label, record_label, technical_reference
    """
    return {
        "module_label": _resolve_module_label(log),
        "activity_label": _activity_label(getattr(log, "action", "") or ""),
        "record_label": _resolve_record_label(log),
        "technical_reference": _technical_reference(log),
    }
