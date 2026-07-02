from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user_model

from apps.accounts.models import StaffProfile
from apps.accounts.staff_org import resolve_unit_for_org_chart
from apps.advising.evaluation_resolvers import (
    WITHDRAWN_GRADES,
    _extract_course_attempts_from_text,
    _semester_sort_key,
)
from apps.advising.models import AdvisingAction, AdvisingActionAttachment, AdvisingStudentProfile
from apps.advising.services import _extract_pdf_text
from apps.advising.projection_services import (
    current_projection_context_for_user,
    latest_projection_run_for_advisor,
    merged_current_registration_rows_for_profile,
)

from .advisory_audit_advisors import is_pt_student_id

User = get_user_model()


def _has_advisee_report_match(student: AdvisingStudentProfile) -> bool:
    freshness = student.source_freshness_json or {}
    if freshness.get("advisee_report_imported_at") or freshness.get("advisee_report_refreshed_at"):
        return True
    if (
        student.intake_classification_basis == "DEPT_SEM_THRESHOLD"
        and (student.intake_semester or student.dept_entry_term_label)
    ):
        return True
    summary_fields = [
        student.utas_email,
        student.mobile_number,
        student.intake_semester,
        student.total_advised_current_sem,
        student.total_registered_current_sem,
        student.eligibility_status,
        student.fdl4_score,
        student.ielts_score,
    ]
    return any(value not in ("", None) for value in summary_fields)

CHECK_KEYS = ("A", "B", "C", "D", "E", "F", "G")


def is_transfer_student(profile: AdvisingStudentProfile) -> bool:
    """Detect transfer cases from profile / transcript text (not PT-prefixed IDs)."""
    if is_pt_student_id(profile.student_id):
        return False
    sid = (profile.student_id or "").strip().upper()
    if sid.startswith("TR"):
        return True
    haystacks = [
        profile.program or "",
        profile.specialization or "",
        profile.eligibility_status or "",
        profile.academic_standing or "",
    ]
    summary = profile.transcript_summary_json or {}
    for key in ("program", "specialization", "standing", "notes"):
        val = summary.get(key)
        if val:
            haystacks.append(str(val))
    combined = " ".join(haystacks).lower()
    return "transfer" in combined


def has_mapping_form_evidence(profile: AdvisingStudentProfile) -> bool:
    """
    True when an advising action for this student has an attachment or note indicating a mapping form on file.
    """
    actions = AdvisingAction.objects.filter(student=profile).prefetch_related("attachments__artifact")
    for action in actions:
        blob = " ".join(
            [
                action.title or "",
                action.summary or "",
                action.notes or "",
                action.advisor_remarks or "",
                str(action.structured_payload_json or {}),
            ]
        ).lower()
        if "mapping form" in blob or "mapping_form" in blob:
            return True
        for att in action.attachments.all():
            label = (att.label or "").lower()
            if "mapping" in label:
                return True
            artifact = att.artifact
            if artifact and artifact.file:
                name = (artifact.file.name or "").lower()
                if "mapping" in name:
                    return True
    return (
        AdvisingActionAttachment.objects.filter(action__student=profile)
        .filter(label__icontains="mapping")
        .exists()
    )


def _check_a_transcript(profile: AdvisingStudentProfile, *, advisor_unit: str) -> dict[str, str]:
    summary = profile.transcript_summary_json or {}
    cgpa = profile.cumulative_gpa
    sgpa = profile.semester_gpa
    lgpa = profile.level_gpa
    level = profile.academic_level or profile.level or summary.get("latest_level") or ""
    spec = profile.specialization or summary.get("specialization") or ""
    dept = profile.department or summary.get("department") or ""
    has_artifact = bool(profile.latest_transcript_artifact_id)
    mismatch = False
    mismatch_note = ""
    if advisor_unit and dept:
        dept_norm = dept.strip().lower()
        unit_norm = advisor_unit.strip().lower()
        if unit_norm and dept_norm and unit_norm not in dept_norm and dept_norm not in unit_norm:
            mismatch = True
            mismatch_note = f"Transcript department ({dept}) does not align with advisor unit ({advisor_unit})."
    parts = []
    if cgpa is not None:
        parts.append(f"CGPA {cgpa}")
    if sgpa is not None:
        parts.append(f"Sem GPA {sgpa}")
    if lgpa is not None:
        parts.append(f"Level GPA {lgpa}")
    if level:
        parts.append(f"Level {level}")
    if spec:
        parts.append(spec)
    value = "OK" if has_artifact and parts else ("Missing" if not has_artifact else "Partial")
    remark = "; ".join(parts) if parts else "No transcript artifact on profile."
    if not has_artifact:
        remark = "Latest transcript upload missing."
    elif mismatch:
        value = "Review"
        remark = f"{remark} {mismatch_note}".strip()
    elif value == "OK":
        remark = f"Transcript on file. {remark}"
    return {"value": value, "remark": remark[:500]}


def _check_b_projection(profile: AdvisingStudentProfile, *, target_term: str) -> dict[str, str]:
    advisor = profile.advisor
    if not advisor:
        return {"value": "—", "remark": "No advisor linked on profile."}
    run = latest_projection_run_for_advisor(advisor)
    if not run:
        return {"value": "0", "remark": "No projection run on file for this advisor (not regenerated during audit)."}
    if target_term and run.target_term not in {target_term, "ANY"}:
        return {
            "value": "—",
            "remark": f"Latest run is for {run.target_term}, not current target {target_term}.",
        }
    projection = run.student_projections.filter(student=profile).prefetch_related("items").first()
    if not projection:
        return {"value": "0", "remark": "Student not included in the advisor's latest projection run."}
    count = projection.items.filter(included=True, manually_removed=False).count()
    eng = projection.engine_payload_json or {}
    pred_len = len(eng.get("predicted_courses") or [])
    display_count = count or pred_len
    return {
        "value": str(display_count),
        "remark": f"{display_count} next-term course(s) in latest projection run #{run.pk} (read-only).",
    }


def _check_c_my_advisee(profile: AdvisingStudentProfile) -> dict[str, str]:
    fresh = _has_advisee_report_match(profile)
    advised = profile.total_advised_current_sem
    if not fresh:
        return {
            "value": "Missing",
            "remark": "My Advisee report freshness missing; latest roster upload required.",
        }
    if advised is None:
        return {
            "value": "—",
            "remark": "My Advisee report present but advised course count not parsed.",
        }
    return {
        "value": str(advised),
        "remark": f"My Advisee report on file; {advised} advised course(s) this semester.",
    }


def _check_d_timetable(profile: AdvisingStudentProfile) -> dict[str, str]:
    freshness = profile.source_freshness_json or {}
    imported = freshness.get("timetable_imported_at") or ""
    rows = merged_current_registration_rows_for_profile(profile)
    count = len(rows)
    if not imported and count == 0:
        return {
            "value": "Missing",
            "remark": "Timetable import missing; current registration count unavailable.",
        }
    term = freshness.get("timetable_term_label") or (rows[0].get("term_label") if rows else "")
    term_note = f" Term: {term}." if term else ""
    return {
        "value": str(count),
        "remark": f"{count} registered course(s) from latest timetable snapshot.{term_note}",
    }


def _check_e_advisory_return_sps(profile: AdvisingStudentProfile, *, target_term: str) -> dict[str, str]:
    has_transcript = bool(profile.latest_transcript_artifact_id)
    fresh_advisee = _has_advisee_report_match(profile)
    timetable_rows = merged_current_registration_rows_for_profile(profile)
    has_timetable = bool(timetable_rows) and bool((profile.source_freshness_json or {}).get("timetable_imported_at"))
    advisor = profile.advisor
    has_projection = False
    if advisor:
        run = latest_projection_run_for_advisor(advisor)
        if run and (not target_term or run.target_term in {target_term, "ANY"}):
            has_projection = run.student_projections.filter(student=profile).exists()
    plan_ok = bool((profile.specialization or "").strip())
    ready = has_transcript and fresh_advisee and has_timetable and has_projection and plan_ok
    if ready:
        return {
            "value": "Yes",
            "remark": "Transcript, My Advisee, timetable, and projection/plan evidence are present for SPS return review.",
        }
    missing = []
    if not has_transcript:
        missing.append("transcript")
    if not fresh_advisee:
        missing.append("My Advisee")
    if not has_timetable:
        missing.append("timetable")
    if not has_projection:
        missing.append("projection")
    if not plan_ok:
        missing.append("specialization/plan")
    return {
        "value": "No",
        "remark": f"SPS return not fully supported — missing: {', '.join(missing)}.",
    }


def _check_f_mapping_forms(
    profile: AdvisingStudentProfile,
    *,
    advisor_has_pt_advisees: bool,
) -> dict[str, str]:
    pt_student = is_pt_student_id(profile.student_id)
    transfer = is_transfer_student(profile)
    needs_mapping = pt_student or transfer
    if not needs_mapping and not advisor_has_pt_advisees:
        return {
            "value": "NA",
            "remark": "Not a PT or transfer case; mapping form not required for this sample.",
        }
    if not needs_mapping:
        return {
            "value": "NA",
            "remark": "Advisor has PT advisees but this sampled student is a standard case.",
        }
    if has_mapping_form_evidence(profile):
        label = "PT" if pt_student else "transfer"
        return {
            "value": "Yes",
            "remark": f"Mapping form evidence found on file for this {label} student.",
        }
    label = "PT" if pt_student else "transfer"
    return {
        "value": "No",
        "remark": f"No mapping form attachment or record found for this {label} student.",
    }


def _transcript_text_for_profile(profile: AdvisingStudentProfile) -> str:
    artifact = profile.latest_transcript_artifact
    if not artifact or not artifact.file:
        return ""
    try:
        with artifact.file.open("rb") as handle:
            raw = handle.read()
    except Exception:
        return ""
    mime = (artifact.mime_type or "").lower()
    name = (artifact.original_name or artifact.file.name or "").lower()
    if mime.startswith("text/") or name.endswith(".txt"):
        return raw.decode("utf-8", errors="replace")
    return _extract_pdf_text(raw) or ""


def _last_semester_withdrawal_detected(profile: AdvisingStudentProfile) -> bool | None:
    """
    True when the latest transcript semester includes a W/WD grade; False when it does not;
    None when last-semester results cannot be determined from the transcript.
    """
    text = _transcript_text_for_profile(profile)
    if not text.strip():
        return None
    attempts = _extract_course_attempts_from_text(text)
    if not attempts:
        return None

    labeled = [attempt for attempt in attempts if (attempt.semester_label or "").strip()]
    if labeled:
        latest_label = max(
            {attempt.semester_label for attempt in labeled},
            key=_semester_sort_key,
        )
        last_semester_attempts = [a for a in labeled if a.semester_label == latest_label]
        if not last_semester_attempts:
            return None
        return any(attempt.withdrawn for attempt in last_semester_attempts)

    summary = profile.transcript_summary_json or {}
    latest = (
        (summary.get("latest_semester") or profile.current_semester_label or "").strip()
    )
    if latest:
        matched = [a for a in attempts if (a.semester_label or "").strip() == latest]
        if matched:
            return any(attempt.withdrawn for attempt in matched)
        return None

    if any(
        (attempt.grade or "").upper() in WITHDRAWN_GRADES or attempt.withdrawn
        for attempt in attempts
    ):
        return None
    return False


def _check_g_withdrawal(profile: AdvisingStudentProfile) -> dict[str, str]:
    """
    G column: withdrawal-form evidence (not withdrawal allowance / policy limits).

    When Advising Actions supports withdrawal undertaking and CIMS report evidence, prefer:
    - no W in last semester => NA
    - W present + required evidence on file => Yes
    - W present + evidence missing => No
    - unable to verify from transcript => Review
    """
    detected = _last_semester_withdrawal_detected(profile)
    if detected is False:
        return {
            "value": "NA",
            "remark": "No withdrawal detected in last semester transcript.",
        }
    if detected is True:
        return {
            "value": "Review",
            "remark": (
                "Withdrawal detected in transcript; withdrawal form evidence is not yet "
                "available in the system."
            ),
        }
    return {
        "value": "Review",
        "remark": "Unable to verify withdrawal status from transcript.",
    }


def advisor_has_explicit_my_advisee_roster(advisor_id: int) -> bool:
    """
    True when the advisor has uploaded a My Advisee roster (explicit import timestamps).

    Uses only ``advisee_report_refreshed_at`` / ``advisee_report_imported_at`` on advisee
    profiles—not per-student summary fallbacks used for check C on individual samples.
    """
    for profile in AdvisingStudentProfile.objects.filter(advisor_id=advisor_id).only(
        "source_freshness_json"
    ):
        freshness = profile.source_freshness_json or {}
        if freshness.get("advisee_report_imported_at") or freshness.get("advisee_report_refreshed_at"):
            return True
    return False


def _profile_is_probation_advisee(profile: AdvisingStudentProfile) -> bool:
    return bool(profile.is_on_probation or (profile.probation_label or "").strip())


def profile_has_probation_maintenance_evidence(
    profile: AdvisingStudentProfile,
    *,
    run=None,
) -> bool:
    """Probation maintenance evidence for an advisee (official forms when run is given)."""
    from .advisory_audit_form_evidence import profile_has_probation_evidence_for_audit

    if run is not None:
        return profile_has_probation_evidence_for_audit(profile, run)
    from .advisory_audit_form_evidence import (
        find_probation_undertaking_evidence,
        profile_has_legacy_probation_maintenance_evidence,
    )

    if find_probation_undertaking_evidence(profile, run=None):
        return True
    return profile_has_legacy_probation_maintenance_evidence(profile)


def advisor_probation_maintenance_has_evidence(advisor_id: int, *, run=None) -> bool:
    for profile in AdvisingStudentProfile.objects.filter(advisor_id=advisor_id).only(
        "pk",
        "is_on_probation",
        "probation_label",
    ):
        if not _profile_is_probation_advisee(profile):
            continue
        if profile_has_probation_maintenance_evidence(profile, run=run):
            return True
    return False


def build_header_checklist_context(advisor_row) -> dict[str, str]:
    """
    Official Advisory File Audit Form header checklist placeholders.

    List tick uses explicit My Advisee / Advisor Advisee Report upload evidence.
    Policy is marked yes while bylaws/guidelines are accessible through Companion resources.
    Probation uses official FORM_PROBATION_UNDERTAKING evidence for the audit term.
    """
    from .advisory_audit_form_evidence import probation_evidence_summary_for_advisor_row

    advisor_id = advisor_row.advisor_id
    roster_fresh = advisor_has_explicit_my_advisee_roster(advisor_id)
    if roster_fresh:
        list_yes, list_no = "✓", ""
    else:
        list_yes, list_no = "", "X"

    policy_yes, policy_no = "✓", ""

    probation_summary = probation_evidence_summary_for_advisor_row(advisor_row)

    return {
        "list_yes": list_yes,
        "list_no": list_no,
        "policy_yes": policy_yes,
        "policy_no": policy_no,
        "probation_yes": str(probation_summary.get("probation_yes") or ""),
        "probation_no": str(probation_summary.get("probation_no") or ""),
        "list_note": "",
        "policy_note": (
            "Marked yes because advising policy, bylaws, and ARD guidelines are "
            "accessible through UTAS Companion resources."
        ),
        "probation_note": str(probation_summary.get("probation_note") or ""),
    }


def header_checklist_display_items(advisor_row) -> list[dict[str, str]]:
    """Compact UI rows for the three official header checklist items."""
    ctx = build_header_checklist_context(advisor_row)

    def _result(yes_key: str, no_key: str) -> str:
        if ctx.get(yes_key):
            return "Yes"
        if ctx.get(no_key):
            return "No"
        return "—"

    return [
        {
            "number": "1",
            "label": (
                "Maintaining Students List with basic personal, academic, and "
                "IELTS/FDL4 data (Advisor Advisee Report)"
            ),
            "result": _result("list_yes", "list_no"),
            "note": ctx.get("list_note") or "",
        },
        {
            "number": "2",
            "label": (
                "Having a copy of Advising & Registration policy, bylaws, "
                "ARD-Guidelines for advising"
            ),
            "result": _result("policy_yes", "policy_no"),
            "note": ctx.get("policy_note") or "",
        },
        {
            "number": "3",
            "label": (
                "Maintaining details of probation students, counselling schedule "
                "and counselling data"
            ),
            "result": _result("probation_yes", "probation_no"),
            "note": ctx.get("probation_note") or "",
        },
    ]


def build_checks_for_sample(
    profile: AdvisingStudentProfile,
    *,
    advisor_has_pt_advisees: bool,
    target_term: str,
    scope_unit: str,
) -> dict[str, Any]:
    advisor_unit = ""
    if profile.advisor_id:
        try:
            sp = profile.advisor.staff_profile
            advisor_unit = resolve_unit_for_org_chart((sp.unit or "").strip())
        except StaffProfile.DoesNotExist:
            advisor_unit = scope_unit
    checks = {
        "A": _check_a_transcript(profile, advisor_unit=advisor_unit or scope_unit),
        "B": _check_b_projection(profile, target_term=target_term),
        "C": _check_c_my_advisee(profile),
        "D": _check_d_timetable(profile),
        "E": _check_e_advisory_return_sps(profile, target_term=target_term),
        "F": _check_f_mapping_forms(profile, advisor_has_pt_advisees=advisor_has_pt_advisees),
        "G": _check_g_withdrawal(profile),
    }
    stratification = []
    if profile.is_on_probation or (profile.probation_label or "").strip():
        stratification.append("probation")
    if is_pt_student_id(profile.student_id):
        stratification.append("pt")
    if is_transfer_student(profile):
        stratification.append("transfer")
    return {
        "checks": checks,
        "stratification_tags": stratification,
        "student_id": profile.student_id,
        "student_name": profile.student_name,
        "level": profile.academic_level or profile.level or "",
        "specialization": profile.specialization or "",
    }


def current_audit_semester_for_user(user=None) -> dict[str, str]:
    """
    Operational audit semester from the institutional AcademicTermSequence mapping.

    Uses the same current-semester anchor as course projections (not the next projection target).
    """
    ctx = current_projection_context_for_user(user)
    return {
        "semester_code": (ctx.get("current_term_code") or "").strip(),
        "semester_label": (ctx.get("current_term_label") or "").strip(),
    }


def projection_target_term_for_audit(user=None) -> str:
    ctx = current_projection_context_for_user(user)
    return ctx.get("target_term_code") or ""
