"""H2A/H2B-C — Semester QA Compliance display (Staff Timetable card + evidence rows)."""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.models import AbstractBaseUser

from apps.accounts.committee_branch_scope import branches_equivalent
from apps.cdp_builder.cdp_branch_scope import effective_semester_term_for_doc
from apps.cdp_builder.course_workspace_create import (
    academic_year_from_offering_term,
    semester_term_from_offering,
)
from apps.cdp_builder.models import CDPDocument
from apps.catalog.models import AcademicTermSequence
from apps.course_workspace.display import MyCourseRow, split_my_courses_current_and_archives
from apps.course_workspace.models import (
    CourseOffering,
    CourseReviewVerificationEntry,
    StaffSemesterTimetable,
)
from apps.accounts.display import get_staff_display_name
from apps.course_workspace.timetable_constants import (
    DOCX_NOT_APPROVED_MESSAGE,
    DOCX_UNDER_REVISION_MESSAGE,
    REVISION_IN_PROGRESS_HELPER,
    STATUS_APPROVED,
    STATUS_ARCHIVED,
    STATUS_DRAFT,
    STATUS_RETURNED,
    STATUS_REVISION_DRAFT,
    STATUS_SUBMITTED,
)
from apps.course_workspace.timetable_helpers import calculate_total_contact_hours
from apps.course_workspace.timetable_services import (
    get_active_staff_timetable_for_user,
    is_grid_placement_complete,
    user_can_edit_staff_timetable,
    user_can_start_staff_timetable_revision,
)


# Fixed official Course File Audit checklist (H2C-A readiness adapters).
from apps.course_workspace.course_file_audit_constants import COURSE_FILE_AUDIT_ROW_DEFS

COURSE_FILE_AUDIT_ROWS: tuple[tuple[str, str, str], ...] = tuple(
    (r.official_number, r.label, r.source_hint) for r in COURSE_FILE_AUDIT_ROW_DEFS
)

# Future DOCX template (do not hardcode absolute Windows paths in product code).
TIMETABLE_TEMPLATE_RELATIVE_HINT = (
    "media/course_workspace_templates/utas_timetable_template_sem2_2025_26.docx"
)

TIMETABLE_TEMPLATE_NOTES = (
    "Official staff timetable DOCX template exists for future intake. "
    "Placeholders include staff identity, semester label, contact-hour summary, "
    "and weekday time in/out fields. The printed summary table currently shows "
    "only two course rows, but staff may have three or four assigned courses. "
    "Future generation should support dynamic course rows (clone/insert), keep "
    "project supervision / committee / total hours at the bottom, remain one page, "
    "and warn if content may exceed one page. UI must not be limited to two courses."
)

TIMETABLE_CALC_NOTE = (
    "Course contact hours use catalog theory hours × handled section count "
    "(practical/lab hours are not included for Coordinator/Lecturer workload). "
    "Project supervision and committee hours are entered manually. "
    "Total contact hours are calculated."
)


@dataclass(frozen=True)
class CourseFileEvidenceRow:
    code: str
    title: str
    status: str  # Available | Pending | Submitted | In progress | Coming next | N/A
    hint: str
    action_label: str = ""
    action_url: str = ""
    # H2C-A-D attendance self-assessment (cf04–cf08)
    is_attendance: bool = False
    field_name: str = ""
    current_value: str = ""  # BLANK | YES | NO | NA
    editable: bool = False
    allow_na: bool = False
    self_assessment_display: str = ""
    qa_confirmed: bool = False
    final_qa_display: str = ""


@dataclass(frozen=True)
class SemesterQaCourseCard:
    row: MyCourseRow
    approved_cdp: CDPDocument | None
    approved_cdp_status: str  # Available | Pending
    evidence_rows: tuple[CourseFileEvidenceRow, ...]
    is_archived: bool
    can_set_followup_week1: bool = False
    followup_week1_set: bool = False
    followup_setup_url: str = ""
    # H2C-A-D evidence score + attendance form
    can_edit_attendance: bool = False
    attendance_save_url: str = ""
    score_display: str = ""
    score_total_display: str = "100"
    result_label: str = ""
    has_qa_confirmed_attendance: bool = False
    final_qa_entry: CourseReviewVerificationEntry | None = None
    final_qa_score_display: str = ""


@dataclass(frozen=True)
class StaffTimetableCardState:
    timetable: StaffSemesterTimetable | None
    status_label: str
    helper: str
    calc_note: str
    can_create: bool
    can_edit: bool
    can_submit: bool
    can_view: bool
    can_revise: bool
    revision_helper: str
    show_generate_disabled: bool
    can_generate: bool
    has_generated_docx: bool
    is_under_revision: bool
    download_docx_label: str
    returned_remarks: str
    pending_reviewer_name: str
    total_contact_hours: str
    evidence_status: str  # Pending | In progress | Submitted | Available
    grid_status_helper: str  # "" | "Grid placement incomplete." | "Grid placement complete."
    docx_helper: str


@dataclass(frozen=True)
class SemesterQaCompliancePage:
    term: AcademicTermSequence | None
    term_error: str
    course_cards: tuple[SemesterQaCourseCard, ...]
    timetable_status: str
    timetable_helper: str
    timetable_calc_note: str
    timetable_card: StaffTimetableCardState


def find_approved_cdp_for_offering(offering: CourseOffering) -> CDPDocument | None:
    """
    Best-effort match of an APPROVED CDP to a CourseOffering.

    Matches course code + branch, preferring academic year and semester from the offering term.
    Reuses CDP document fields (no new source of truth).
    """
    if not offering or not offering.course_id:
        return None
    code = (offering.course.code or "").strip()
    if not code:
        return None
    year = academic_year_from_offering_term(offering)
    sem = semester_term_from_offering(offering)
    qs = (
        CDPDocument.objects.filter(status="APPROVED", course_code__iexact=code)
        .order_by("-updated_at")
    )
    branch = (offering.branch or "").strip()
    candidates = []
    for doc in qs:
        if branch and not branches_equivalent(doc.branch or "", branch):
            continue
        candidates.append(doc)
    if not candidates:
        return None
    for doc in candidates:
        if (doc.academic_year or "").strip() != year:
            continue
        if effective_semester_term_for_doc(doc) == sem:
            return doc
    for doc in candidates:
        if (doc.academic_year or "").strip() == year:
            return doc
    return candidates[0]


def staff_timetable_evidence_status(timetable: StaffSemesterTimetable | None) -> str:
    if timetable is None:
        return "Pending"
    if timetable.status == STATUS_APPROVED:
        return "Available"
    if timetable.status == STATUS_SUBMITTED:
        return "Submitted"
    if timetable.status in (STATUS_DRAFT, STATUS_REVISION_DRAFT, STATUS_RETURNED):
        return "In progress"
    if timetable.status == STATUS_ARCHIVED:
        return "Pending"
    return "Pending"


def _reviewer_display_name(user) -> str:
    return get_staff_display_name(user)


def _docx_helper_for_non_approved(tt: StaffSemesterTimetable) -> str:
    if tt.status == STATUS_REVISION_DRAFT or bool(tt.generated_docx):
        if tt.status != STATUS_APPROVED:
            return DOCX_UNDER_REVISION_MESSAGE
    return DOCX_NOT_APPROVED_MESSAGE


def build_staff_timetable_card_state(
    user: AbstractBaseUser | None,
    term: AcademicTermSequence | None,
) -> StaffTimetableCardState:
    tt = get_active_staff_timetable_for_user(user, term=term) if term else None
    evidence = staff_timetable_evidence_status(tt)
    calc_note = TIMETABLE_CALC_NOTE

    if tt is None:
        return StaffTimetableCardState(
            timetable=None,
            status_label="Not started",
            helper=(
                "Create your staff timetable for this semester, enter handled sections "
                "and workload hours, then submit for approval."
            ),
            calc_note=calc_note,
            can_create=bool(term and user and getattr(user, "is_authenticated", False)),
            can_edit=False,
            can_submit=False,
            can_view=False,
            can_revise=False,
            revision_helper="",
            show_generate_disabled=False,
            can_generate=False,
            has_generated_docx=False,
            is_under_revision=False,
            download_docx_label="Download official timetable",
            returned_remarks="",
            pending_reviewer_name="",
            total_contact_hours="",
            evidence_status=evidence,
            grid_status_helper="",
            docx_helper="",
        )

    status_label = tt.get_status_display()
    can_edit = user_can_edit_staff_timetable(user, tt)
    can_revise = user_can_start_staff_timetable_revision(user, tt)
    is_under_revision = tt.status == STATUS_REVISION_DRAFT or (
        tt.status in (STATUS_SUBMITTED, STATUS_RETURNED) and bool(tt.generated_docx)
    )
    grid_complete = is_grid_placement_complete(tt) if tt.course_lines.exists() else False
    can_submit = can_edit and tt.course_lines.exists() and grid_complete
    pending_name = ""
    remarks = ""
    helper = (
        "Staff timetable covers all assigned courses for this semester and is "
        "submitted for approval before generating the official timetable."
    )
    show_generate_disabled = False
    can_generate = False
    has_docx = bool(tt.generated_docx)
    download_label = (
        "Download last approved timetable DOCX"
        if has_docx and tt.status != STATUS_APPROVED
        else "Download official timetable"
    )
    docx_helper = ""
    grid_helper = ""
    if can_edit and tt.course_lines.exists():
        grid_helper = (
            "Grid placement complete."
            if grid_complete
            else "Grid placement incomplete."
        )

    if tt.status == STATUS_RETURNED:
        remarks = (tt.review_remarks or "").strip()
        helper = "This timetable was returned for revision. Update and submit again."
        show_generate_disabled = True
        docx_helper = _docx_helper_for_non_approved(tt)
    elif tt.status == STATUS_SUBMITTED:
        pending_name = _reviewer_display_name(tt.submitted_to)
        helper = (
            f"Pending review by {pending_name}."
            if pending_name
            else "Pending review."
        )
        show_generate_disabled = True
        docx_helper = _docx_helper_for_non_approved(tt)
    elif tt.status == STATUS_APPROVED:
        helper = ""
        from apps.course_workspace.timetable_docx import (
            assess_docx_generation_eligibility,
        )

        eligibility = assess_docx_generation_eligibility(user, tt)
        can_generate = eligibility.ok
        show_generate_disabled = not can_generate
        if eligibility.ok:
            docx_helper = ""
        else:
            docx_helper = eligibility.error
    elif tt.status == STATUS_ARCHIVED:
        helper = "This timetable is archived and read-only."
        show_generate_disabled = True
        docx_helper = DOCX_NOT_APPROVED_MESSAGE
    elif tt.status == STATUS_REVISION_DRAFT:
        helper = REVISION_IN_PROGRESS_HELPER
        show_generate_disabled = True
        docx_helper = DOCX_UNDER_REVISION_MESSAGE
    elif tt.status == STATUS_DRAFT:
        helper = (
            "Complete course sections, workload hours, time in/out, and grid placement, "
            "then submit for approval."
        )
        show_generate_disabled = True
        docx_helper = DOCX_NOT_APPROVED_MESSAGE

    total = ""
    try:
        total = str(calculate_total_contact_hours(tt))
    except Exception:
        total = ""

    return StaffTimetableCardState(
        timetable=tt,
        status_label=status_label,
        helper=helper,
        calc_note=calc_note,
        can_create=False,
        can_edit=can_edit,
        can_submit=can_submit,
        can_view=True,
        can_revise=can_revise,
        revision_helper="",
        show_generate_disabled=show_generate_disabled and not can_generate,
        can_generate=can_generate,
        has_generated_docx=has_docx,
        is_under_revision=is_under_revision,
        download_docx_label=download_label,
        returned_remarks=remarks,
        pending_reviewer_name=pending_name,
        total_contact_hours=total,
        evidence_status=evidence,
        grid_status_helper=grid_helper,
        docx_helper=docx_helper,
    )


def _evidence_rows_for_course(
    *,
    offering: CourseOffering,
    audited_staff_profile=None,
    user: AbstractBaseUser | None = None,
    viewer_role: str | None = None,
):
    """Build Semester QA evidence rows + evidence score from H2C-A readiness adapters.

    Returns ``(rows, score, can_edit_attendance)``. cf16 / item 8 is hidden
    staff-facing (H2C-A-D) but remains in the internal readiness contract.
    """
    from apps.course_workspace.course_file_audit_readiness import (
        INSTRUCTOR_NA_ITEM_KEYS,
        LECTURER_COURSE_LEVEL_ITEM_KEYS,
        apply_role_aware_readiness_overlays,
        summarize_course_file_audit_readiness,
    )

    from django.urls import reverse

    from apps.course_workspace.course_file_audit_constants import (
        ADAPTER_APPROVED_CDP,
        ADAPTER_APPROVED_CGA,
        ADAPTER_APPROVED_EXAM_MODERATION,
        ADAPTER_ATTENDANCE_SELF_ASSESSMENT,
        ADAPTER_COMPLETED_COURSE_AUDIT,
        ADAPTER_COURSE_AUDIT_MATERIAL_UPDATED,
        ADAPTER_COURSE_DELIVERY_FOLLOWUP,
        ADAPTER_ELEARNING_VERIFICATION,
        ADAPTER_OVERALL_COURSE_FILE,
        ADAPTER_STAFF_TIMETABLE,
        ATTENDANCE_ITEM_FIELDS,
        ATTENDANCE_NA_ITEM_KEYS,
        STAFF_HIDDEN_ITEM_KEYS,
        SYSTEM_AVAILABLE,
        SYSTEM_NOT_APPLICABLE,
    )
    from apps.course_workspace.attendance_self_assessment_services import (
        get_attendance_self_assessment,
        user_can_edit_attendance_self_assessment,
        user_can_self_assess_offering,
    )
    from apps.course_workspace.course_file_score import compute_course_file_score
    from apps.course_workspace.elearning_verification_services import (
        is_elearning_verification_open_for_week10,
    )
    from apps.course_workspace.role_display import ROLE_INSTRUCTOR, ROLE_LECTURER

    system_adapters = {
        ADAPTER_STAFF_TIMETABLE,
        ADAPTER_APPROVED_CDP,
        ADAPTER_APPROVED_CGA,
        ADAPTER_APPROVED_EXAM_MODERATION,
        ADAPTER_COMPLETED_COURSE_AUDIT,
        ADAPTER_COURSE_AUDIT_MATERIAL_UPDATED,
    }

    readiness = summarize_course_file_audit_readiness(
        offering,
        audited_staff_profile=audited_staff_profile,
    )
    readiness = apply_role_aware_readiness_overlays(readiness, viewer_role)
    score = compute_course_file_score(readiness)
    final_qa_entry = (
        CourseReviewVerificationEntry.objects.filter(
            course_offering=offering,
            staff_profile=audited_staff_profile,
            final_confirmed_at__isnull=False,
        )
        .exclude(status=CourseReviewVerificationEntry.Status.REMOVED)
        .select_related("final_confirmed_by")
        .order_by("-final_confirmed_at", "-pk")
        .first()
    )
    final_values = {}
    if final_qa_entry is not None:
        final_values = {
            item.item_key: item.confirmed_value_snapshot
            for item in final_qa_entry.verification_items.all()
        }

    followup_url = reverse(
        "course_workspace:course_delivery_followup", args=[offering.pk]
    )
    elearning_url = reverse(
        "course_workspace:elearning_verification_detail", args=[offering.pk]
    )
    week10 = is_elearning_verification_open_for_week10(offering)
    if week10.is_open:
        elearning_action_label = "Open verification"
    elif week10.open_date is None:
        elearning_action_label = "Requires Week 1 setup"
    else:
        elearning_action_label = f"Opens on {week10.open_date.isoformat()}"

    # Attendance self-assessment edit ability (owner staff / superuser).
    assessment = get_attendance_self_assessment(offering, audited_staff_profile)
    if assessment is not None:
        can_edit_attendance = user_can_edit_attendance_self_assessment(user, assessment)
    else:
        can_edit_attendance = user_can_self_assess_offering(
            user, offering, audited_staff_profile
        )
    value_display = {"YES": "Yes", "NO": "No", "NA": "N/A", "BLANK": "Not set", "": "Not set"}

    role = (viewer_role or "").strip().upper()

    rows: list[CourseFileEvidenceRow] = []
    for r in readiness:
        if r.item_key in STAFF_HIDDEN_ITEM_KEYS:
            continue
        action_label = ""
        action_url = ""
        is_attendance = False
        field_name = ""
        current_value = ""
        allow_na = False
        self_display = ""
        final_value = final_values.get(r.item_key, "")
        if r.item_key in ATTENDANCE_ITEM_FIELDS:
            final_qa_display = {
                "YES": "Yes", "NO": "No", "NA": "N/A"
            }.get(final_value, "")
        else:
            final_qa_display = {
                "YES": "Checked", "NO": "Not OK", "NA": "N/A"
            }.get(final_value, "")

        # Role-aware action overrides (H2C-A-E).
        if role == ROLE_INSTRUCTOR and r.item_key in INSTRUCTOR_NA_ITEM_KEYS:
            rows.append(
                CourseFileEvidenceRow(
                    code=r.official_number,
                    title=r.label,
                    status=r.display_status,
                    hint=r.source_label or r.remarks,
                    action_label="Not applicable",
                    action_url="",
                    final_qa_display=final_qa_display,
                )
            )
            continue
        if role == ROLE_LECTURER and r.item_key in LECTURER_COURSE_LEVEL_ITEM_KEYS:
            rows.append(
                CourseFileEvidenceRow(
                    code=r.official_number,
                    title=r.label,
                    status=r.display_status,
                    hint=r.source_label or r.remarks,
                    action_label="Handled at course level",
                    action_url="",
                    final_qa_display=final_qa_display,
                )
            )
            continue

        if r.source_module == ADAPTER_ATTENDANCE_SELF_ASSESSMENT:
            is_attendance = True
            field_name = ATTENDANCE_ITEM_FIELDS.get(r.item_key, "")
            current_value = (
                getattr(assessment, field_name, "BLANK") if assessment else "BLANK"
            )
            allow_na = r.item_key in ATTENDANCE_NA_ITEM_KEYS
            self_display = value_display.get(current_value, "Not set")
            action_label = "Self-assessment"
        elif r.system_status == SYSTEM_NOT_APPLICABLE:
            action_label = "Not applicable"
        elif r.source_module in system_adapters:
            action_label = "System evidence"
        elif r.source_module == ADAPTER_COURSE_DELIVERY_FOLLOWUP:
            if "Requires approved CDP" in (r.source_label or ""):
                action_label = "Requires approved CDP"
            elif r.system_status == SYSTEM_AVAILABLE:
                action_label = "View follow-up"
                action_url = followup_url
            else:
                action_label = "Open follow-up"
                action_url = followup_url
        elif r.source_module == ADAPTER_ELEARNING_VERIFICATION:
            action_label = elearning_action_label
            if week10.is_open:
                action_url = elearning_url
        elif r.source_module == ADAPTER_OVERALL_COURSE_FILE:
            action_label = "Overall check"
        else:
            action_label = "Coming next"
        rows.append(
            CourseFileEvidenceRow(
                code=r.official_number,
                title=r.label,
                status=r.display_status,
                hint=r.source_label or r.remarks,
                action_label=action_label,
                action_url=action_url,
                is_attendance=is_attendance,
                field_name=field_name,
                current_value=current_value,
                editable=is_attendance and can_edit_attendance,
                allow_na=allow_na,
                self_assessment_display=self_display,
                qa_confirmed=is_attendance and r.source_label.startswith("QA verification:"),
                final_qa_display=final_qa_display,
            )
        )
    return tuple(rows), score, can_edit_attendance, final_qa_entry


def build_semester_qa_compliance_page(
    user: AbstractBaseUser | None,
) -> SemesterQaCompliancePage:
    from apps.accounts.role_policy import has_staff_profile
    from apps.course_workspace.display import (
        _my_course_row_for,
        list_assigned_offerings_for_user,
    )
    from apps.course_workspace.role_display import primary_role_key
    from apps.course_workspace.services import CURRENT_TERM_NOT_CONFIGURED, resolve_current_term_result

    term, term_error = resolve_current_term_result()
    card_state = build_staff_timetable_card_state(user, term)
    cards: list[SemesterQaCourseCard] = []
    if term is not None and user and getattr(user, "is_authenticated", False):
        offerings = [
            o
            for o in list_assigned_offerings_for_user(user)
            if o.term_id == term.pk
        ]
        offerings.sort(key=lambda o: o.course.code)
        for offering in offerings:
            row = _my_course_row_for(user, offering)
            if row is None:
                continue
            approved = find_approved_cdp_for_offering(offering)
            # Personal evidence (timetable, follow-up, attendance, e-learning)
            # is scoped to the viewing staff member when they are assigned.
            if has_staff_profile(user):
                audited_profile = user.staff_profile
            else:
                from apps.course_workspace.course_file_audit_services import (
                    resolve_audited_staff_profile,
                )

                audited_profile = resolve_audited_staff_profile(offering)

            from django.urls import reverse

            from apps.course_workspace.course_delivery_followup_services import (
                get_schedule,
                user_can_set_week1,
            )

            can_set_week1 = user_can_set_week1(user, offering)
            week1_set = get_schedule(offering) is not None
            setup_url = reverse(
                "course_workspace:course_delivery_followup_setup", args=[offering.pk]
            )
            viewer_role = primary_role_key(row.role_keys)
            evidence_rows, score, can_edit_attendance, final_qa_entry = _evidence_rows_for_course(
                offering=offering,
                audited_staff_profile=audited_profile,
                user=user,
                viewer_role=viewer_role,
            )
            attendance_save_url = reverse(
                "course_workspace:attendance_self_assessment_save", args=[offering.pk]
            )
            cards.append(
                SemesterQaCourseCard(
                    row=row,
                    approved_cdp=approved,
                    approved_cdp_status="Available" if approved else "Pending",
                    evidence_rows=evidence_rows,
                    is_archived=offering.status == CourseOffering.Status.ARCHIVED,
                    can_set_followup_week1=can_set_week1,
                    followup_week1_set=week1_set,
                    followup_setup_url=setup_url,
                    can_edit_attendance=can_edit_attendance,
                    attendance_save_url=attendance_save_url,
                    score_display=score.score_display,
                    score_total_display=score.total_display,
                    result_label=score.result_label,
                    has_qa_confirmed_attendance=any(
                        row.qa_confirmed for row in evidence_rows
                    ),
                    final_qa_entry=final_qa_entry,
                    final_qa_score_display=(
                        f"{float(final_qa_entry.final_score):g}"
                        if final_qa_entry and final_qa_entry.final_score is not None
                        else ""
                    ),
                )
            )
    return SemesterQaCompliancePage(
        term=term,
        term_error=term_error or (CURRENT_TERM_NOT_CONFIGURED if term is None else ""),
        course_cards=tuple(cards),
        timetable_status=card_state.status_label,
        timetable_helper=card_state.helper,
        timetable_calc_note=card_state.calc_note,
        timetable_card=card_state,
    )


def user_has_current_term_assignments(user: AbstractBaseUser | None) -> bool:
    current_sections, _ = split_my_courses_current_and_archives(user)
    return bool(current_sections)
