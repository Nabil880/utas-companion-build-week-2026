from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from apps.cdp_builder.models import CDPDocument
from apps.final_results.section_access import (
    get_course_coordinator_display_name,
    get_course_lecturer_names_display,
    get_section_lecturer_display_name,
)
from apps.final_results.models import FinalResultsLabActivityMark, FinalResultsOffering
from apps.final_results.student_exam_status import derive_student_exam_status_totals, exam_status_report_label
from apps.final_results.calculations import (
    ActiveTheoryComponent,
    _activity_average,
    _lab_config,
    calculate_offering_results,
    get_active_theory_components,
    row_has_lab_gaps,
    summarize_offering_marks_readiness,
)
from apps.final_results.calculations import GRADE_BANDS
from apps.final_results.calculations import summarize_result_distribution
from apps.final_results.services import ensure_assessment_scheme, offering_delivery_branch


def _string_or_empty(value) -> str:
    return "" if value is None else str(value)


def _distribution_sheet_column_label(key: str) -> str:
    return {
        "test1": "Test -1",
        "mid": "Mid Exam",
        "test2": "Test -2",
        "final_exam": "Final Exam",
    }.get(key, key)


def distribution_sheet_column_plan(scheme: dict, active_components: list[ActiveTheoryComponent]) -> list[dict]:
    """
    Column order matches common spreadsheets: theory components (except final), lab block, then final exam.
    """
    lab_enabled_display = bool(scheme.get("lab_enabled")) and bool(
        ((scheme.get("components") or {}).get("lab") or {}).get("enabled")
    )
    pre_final = [c for c in active_components if c.key != "final_exam"]
    has_final = any(c.key == "final_exam" for c in active_components)
    plan: list[dict] = []
    for c in pre_final:
        plan.append({"kind": "theory", "key": c.key, "label": _distribution_sheet_column_label(c.key)})
    if lab_enabled_display:
        plan.append({"kind": "lab", "key": "lab_total", "label": "Lab Total"})
    if has_final:
        plan.append({"kind": "theory", "key": "final_exam", "label": _distribution_sheet_column_label("final_exam")})
    return plan


def compute_saved_percentage_grade(
    tm,
    lm,
    scheme: dict,
    active_theory: list[ActiveTheoryComponent],
    lab_enabled: bool,
    *,
    activity_bucket: dict[int, object] | None = None,
) -> tuple[Decimal | None, str | None]:
    """
    Same rule as the Student Marks Report \"current saved\" total % and letter:
    sum(entered marks) / sum(maxima for entered components) * 100.
    Missing components are omitted from numerator and denominator (not treated as zero).

    Lab activities: when any activity marks exist, add the same activity average used in
    canonical totals and add the configured lab_activity weight to the denominator.
    """
    theory_items = ((scheme.get("components") or {}).get("theory") or {}).get("items") or {}
    lab_items = (((scheme.get("components") or {}).get("lab") or {}).get("items") or {})

    def _max_for_component(key: str) -> Decimal:
        cfg = theory_items.get(key) or {}
        try:
            return Decimal(str(cfg.get("weight") or "0"))
        except Exception:
            return Decimal("0")

    def _lab_max_for_component(key: str) -> Decimal:
        cfg = lab_items.get(key) or {}
        try:
            return Decimal(str(cfg.get("weight") or "0"))
        except Exception:
            return Decimal("0")

    num = Decimal("0")
    denom = Decimal("0")

    for c in active_theory:
        v = getattr(tm, c.field_name, None) if tm else None
        if v is None:
            continue
        max_v = _max_for_component(c.key)
        if max_v <= 0:
            continue
        num += Decimal(v)
        denom += max_v

    lab_cfg = _lab_config(scheme)
    if lab_enabled and lm:
        bucket = activity_bucket or {}
        if lab_cfg["activity_enabled"] and lab_cfg["activity_count"] > 0:
            vals: list[Decimal] = []
            for n in range(1, lab_cfg["activity_count"] + 1):
                raw = bucket.get(n)
                if raw is not None:
                    vals.append(Decimal(raw))
            if vals:
                avg = _activity_average(vals)
                num += avg
                act_w = _lab_max_for_component("lab_activity")
                if act_w > 0:
                    denom += act_w
        if lab_cfg["mid_enabled"]:
            v_mid = getattr(lm, "lab_mid_assessment_mark", None)
            if v_mid is not None:
                max_v = _lab_max_for_component("lab_mid_assessment")
                if max_v > 0:
                    num += Decimal(v_mid)
                    denom += max_v
        if lab_cfg["final_enabled"]:
            v_final = getattr(lm, "lab_final_assessment_mark", None)
            if v_final is not None:
                max_v = _lab_max_for_component("lab_final_assessment")
                if max_v > 0:
                    num += Decimal(v_final)
                    denom += max_v

    if denom <= 0:
        return None, None
    pct = (num * Decimal("100")) / denom
    return pct, grade_letter_from_percentage(pct)


def offering_saved_grades_complete_for_approval(
    offering,
    *,
    result_rows: list | None = None,
) -> bool:
    """
    True when every roster student is strictly ready per ``calculate_offering_results``
    (all required theory and lab components present and valid).
    """
    summary = summarize_offering_marks_readiness(offering, result_rows)
    if summary.roster_count == 0:
        return True
    return summary.all_ready


def _section_label(offering) -> str:
    sections = [
        value
        for value in offering.roster_entries.order_by("section_number").values_list("section_number", flat=True).distinct()
        if (value or "").strip()
    ]
    return ", ".join(sections)


def _academic_year_bounds(academic_year: str) -> tuple[int | None, int | None]:
    raw = (academic_year or "").strip()
    if "-" not in raw:
        return (None, None)
    left, right = raw.split("-", 1)
    try:
        start_year = int(left)
        right_val = int(right)
    except ValueError:
        return (None, None)
    if right_val < 100:
        end_year = (start_year // 100) * 100 + right_val
    else:
        end_year = right_val
    return (start_year, end_year)


def _derive_semester_parts(semester_value: str, academic_year: str) -> tuple[str, str, str]:
    raw = (semester_value or "").strip().casefold()
    start_year, end_year = _academic_year_bounds(academic_year)

    def spring_period() -> str:
        if end_year is not None:
            return f"Feb-{end_year} to Jul-{end_year}"
        return "Feb to July"

    def fall_period() -> str:
        if start_year is not None and end_year is not None:
            return f"Sept-{start_year} to Jan-{end_year}"
        return "Sept to Jan"

    if raw in {"2", "spring", "2-spring", "spring-2"}:
        return ("2", "2-Spring", spring_period())
    if raw in {"1", "fall", "1-fall", "fall-1"}:
        return ("1", "1-Fall", fall_period())

    if not raw:
        month = timezone.localdate().month
        if 2 <= month <= 7:
            return ("2", "2-Spring", spring_period())
        return ("1", "1-Fall", fall_period())

    if "spring" in raw:
        return ("2", "2-Spring", spring_period())
    if "fall" in raw:
        return ("1", "1-Fall", fall_period())
    return (str(semester_value).strip(), "", "")


def _display_name(user) -> str:
    if not user:
        return ""
    return (user.get_full_name() or user.username or "").strip()


def _matching_approved_cdp(offering):
    if offering.source_cdp_id:
        doc = offering.source_cdp
        if doc and doc.status == "APPROVED":
            return doc
    semester_raw = (offering.semester or "").strip()
    qs = CDPDocument.objects.filter(
        course_code__iexact=offering.course.code,
        academic_year__iexact=offering.academic_year,
        status="APPROVED",
    ).select_related("owner")
    if semester_raw:
        qs = qs.filter(semester__iexact=semester_raw)
    branch = (offering.branch or "").strip()
    if branch:
        qs = qs.filter(branch__iexact=branch)
    return qs.order_by("-updated_at").first()


COURSE_COORDINATOR_SIGNATURE_ROLE = "Course Coordinator"

# Provisional footer tokens until HoU confirms exact grammar (CGA-R5B).
_DEFAULT_FOOTER_UNIT_CODE = "APS"
_DEFAULT_FOOTER_DEPARTMENT_CODE = "ApChe"

_BRANCH_FOOTER_CODES = {
    "Muscat": "MCT",
    "Sohar": "SOH",
    "Shinas": "SHN",
    "Nizwa": "NIZ",
    "Musannah": "MSN",
    "Rustaq": "RST",
    "Salalah": "SLH",
    "Sur": "SUR",
    "Ibra": "IBR",
    "Ibri": "IBR",
    "Musandam": "MSD",
}


def has_legacy_ac_verifier_stage(offering: FinalResultsOffering) -> bool:
    """True when this offering used or is using the legacy AC verifier approval stage."""
    return (
        offering.approval_status == FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER
        or bool(offering.ac_verifier_id or offering.ac_verified_at or offering.submitted_to_ac_at)
    )


def _footer_branch_code(branch: str) -> str:
    cleaned = (branch or "").strip()
    if not cleaned:
        return "MCT"
    return _BRANCH_FOOTER_CODES.get(cleaned, "".join(ch for ch in cleaned if ch.isalnum())[:3].upper() or "MCT")


def _footer_department_code(offering: FinalResultsOffering) -> str:
    """
    Short department token for the official footer.

    Falls back to ApChe when no reliable short code can be derived (pending HoU sample).
    """
    department = (offering.course.department or "").strip()
    if not department:
        return _DEFAULT_FOOTER_DEPARTMENT_CODE
    words = [w for w in department.replace("&", " and ").replace(",", " ").split() if w]
    if not words:
        return _DEFAULT_FOOTER_DEPARTMENT_CODE
    if len(words) == 1:
        token = words[0][:5]
    else:
        token = "".join(word[0] for word in words[:4])
        if len(token) < 3:
            token = "".join(words)[:5]
    return token[:5] or _DEFAULT_FOOTER_DEPARTMENT_CODE


def _footer_unit_code(offering: FinalResultsOffering) -> str:
    unit = (offering.course.unit or offering.course.department or "").casefold()
    if "applied" in unit:
        return "APS"
    if "engineering" in unit:
        return "ENG"
    return _DEFAULT_FOOTER_UNIT_CODE


def _footer_academic_year_token(academic_year: str) -> str:
    start_year, end_year = _academic_year_bounds(academic_year)
    if start_year is None or end_year is None:
        raw = (academic_year or "").strip()
        return f"AY{raw}" if raw else "AY"
    return f"AY{start_year}\u2013{end_year}"


def _footer_semester_token(semester_value: str) -> str:
    sem_no, sem_label, _period = _derive_semester_parts(semester_value, "")
    if sem_no:
        return f"Sem{sem_no}"
    label = (sem_label or semester_value or "").strip()
    if label:
        return "".join(ch for ch in label if ch.isalnum())[:8] or "Sem"
    return "Sem"


def _footer_effective_date_label(semester_value: str, academic_year: str) -> str:
    _sem_no, sem_label, _period = _derive_semester_parts(semester_value, academic_year)
    year_token = _footer_academic_year_token(academic_year)
    season = (sem_label or semester_value or "Semester").strip()
    if "-" in season:
        season = season.split("-", 1)[-1].strip()
    return f"{season.upper()} {year_token}" if season else year_token


def build_official_smr_footer_context(offering: FinalResultsOffering) -> dict:
    """Compose footer placeholder values for the official Student Marks Report DOCX."""
    branch = offering_delivery_branch(offering)
    course_code = (offering.course.code or "").strip()
    branch_code = _footer_branch_code(branch)
    unit_code = _footer_unit_code(offering)
    department_code = _footer_department_code(offering)
    semester_code = _footer_semester_token(offering.semester or "")
    academic_year_token = _footer_academic_year_token(offering.academic_year or "")
    document_code = "_".join(
        part
        for part in (
            "UTAS",
            branch_code,
            unit_code,
            department_code,
            course_code,
            "CGR",
            semester_code,
            academic_year_token,
        )
        if part
    )
    effective_date = _footer_effective_date_label(offering.semester or "", offering.academic_year or "")
    try:
        generated_date = timezone.localdate().strftime("%-m/%-d/%Y")
    except ValueError:
        generated_date = timezone.localdate().strftime("%m/%d/%Y")
    footer_full_text = f"{document_code}    Effective Date: {effective_date}    {generated_date}"
    return {
        "footer_institution_code": "UTAS",
        "footer_branch_code": branch_code,
        "footer_unit_code": unit_code,
        "footer_department_code": department_code,
        "footer_course_code": course_code,
        "footer_report_code": "CGR",
        "footer_semester_code": semester_code,
        "footer_academic_year": academic_year_token,
        "footer_effective_date": effective_date,
        "footer_generated_date": generated_date,
        "footer_document_code": document_code,
        "footer_full_text": footer_full_text,
    }


def build_official_student_marks_rows_for_docx(offering) -> dict:
    """
    Dataset for a future official student marks table in the SMR DOCX (R5C layout).

    Reuses the student-facing marks list builder; not inserted into the current template.
    """
    from apps.final_results.student_marks_list_docx import build_student_marks_list_docx_dataset

    dataset = build_student_marks_list_docx_dataset(offering)
    return {
        "official_student_marks_rows": dataset.get("rows") or [],
        "official_student_marks_columns": [
            "S No",
            "Section",
            "Student ID",
            "Student Name",
            "Test 1 / Assignment",
            "Mid",
            "Lab Total",
            "Total",
        ],
        "official_student_marks_ready": bool(dataset.get("rows")),
    }


def report_metadata_defaults(offering) -> dict:
    semester_no, semester_label, academic_period = _derive_semester_parts(
        offering.semester or "",
        offering.academic_year or "",
    )
    return {
        "unit_of_engineering": offering.course.unit or offering.course.department or "",
        "section_label": _section_label(offering),
        "specialization": offering.course.specialization or "",
        "course_level": offering.course.course_level or "",
        "semester_no_display": str(offering.course.semester_number or semester_no or ""),
        "semester_label_display": semester_label,
        "academic_year_display": (offering.academic_year or "").strip(),
        "academic_period_text": academic_period,
        "course_coordinator_name": get_course_coordinator_display_name(offering),
        "course_lecturer_names": get_course_lecturer_names_display(offering),
    }


def report_metadata_values(offering) -> dict:
    defaults = report_metadata_defaults(offering)
    return {
        "unit_of_engineering": defaults["unit_of_engineering"],
        "section_label": defaults["section_label"],
        "specialization": defaults["specialization"],
        "course_level": defaults["course_level"],
        "semester_no_display": defaults["semester_no_display"],
        "semester_label_display": defaults["semester_label_display"],
        "academic_year_display": defaults["academic_year_display"],
        "academic_period_text": defaults["academic_period_text"],
        "mid_exam_date": offering.mid_exam_date,
        "final_exam_date": offering.final_exam_date,
        "course_coordinator_name": defaults["course_coordinator_name"],
        "course_lecturer_names": defaults["course_lecturer_names"],
    }


def _grade_distribution_counts(distribution: dict) -> list[dict]:
    grade_order = ["A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "F", "FW"]
    count_map = dict(getattr(distribution, "grade_counts", ()) or ())
    total = int(getattr(distribution, "ready_count", 0) or 0)
    rows = []
    for grade in grade_order:
        count = int(count_map.get(grade) or 0)
        percent = Decimal("0")
        if total > 0:
            percent = (Decimal(count) * Decimal("100")) / Decimal(total)
        rows.append(
            {
                "grade": grade,
                "count": count,
                "percent": f"{percent.quantize(Decimal('1'))}%",
            }
        )
    return rows


def build_merged_report_context(offering, distribution: dict) -> dict:
    header = report_metadata_values(offering)
    scheme = ensure_assessment_scheme(offering)
    theory_items = ((scheme.get("components") or {}).get("theory") or {}).get("items") or {}
    lab_items = (((scheme.get("components") or {}).get("lab") or {}).get("items") or {})
    roster_count = int(getattr(distribution, "roster_count", 0) or 0)
    grade_rows = _grade_distribution_counts(distribution)
    grade_lookup = {
        row["grade"]: row for row in grade_rows
    }
    status_totals = derive_student_exam_status_totals(offering)
    total_registered = status_totals["registered_students"]
    debar_count = status_totals["debarred"]
    mfe_count = status_totals["missed_final"]
    cheating_cases_count = status_totals["cheating_cases"]
    withdrawn_count = status_totals["withdrawn"]
    total_took_final = status_totals["took_final_exam"]
    section_count = offering.roster_entries.exclude(section_number="").values("section_number").distinct().count()
    if section_count == 0 and offering.roster_entries.exists():
        section_count = 1
    withdrawal_percent = Decimal("0")
    if total_registered:
        withdrawal_percent = (Decimal(withdrawn_count) * Decimal("100")) / Decimal(total_registered)

    return {
        "header": {
            "engineering_section": offering.course.unit or offering.course.department or "",
            "course_code": offering.course.code,
            "course_title": offering.course.title,
            "course_coordinator_lecturer": header["course_lecturer_names"],
            "final_exam_date": offering.final_exam_date,
            "number_of_sections": section_count,
            "registered_students_start_sem": total_registered,
            "withdrawals_count": withdrawn_count,
            "debarred_count": debar_count,
            "missed_final_count": mfe_count,
            "incomplete_postponed_count": 0,
            "took_final_count": total_took_final,
            "overall_course_gpa": "",
            "clos_covered_percent": "100%",
            "withdrawal_percent": f"{withdrawal_percent.quantize(Decimal('1'))}%",
            "pass_grade": offering.course.pass_grade or "C",
            "cheating_cases_count": cheating_cases_count,
        },
        "assessment_breakdown": {
            "test1_weight": theory_items.get("test1", {}).get("weight") or 0,
            "test2_weight": theory_items.get("test2", {}).get("weight") or 0,
            "mid_exam_weight": theory_items.get("mid", {}).get("weight") or 0,
            "practical_work_weight": lab_items.get("lab_total", {}).get("weight") or 0,
            "final_exam_weight": theory_items.get("final_exam", {}).get("weight") or 0,
            "total_weight": scheme.get("overall_total_weight") or 0,
        },
        "narrative": {
            "observations": offering.merged_report_observations or "",
            "recommendations": offering.merged_report_recommendations or "",
        },
        "manual_totals": {
            "total_registered": total_registered,
            "debar_fw": debar_count,
            "absent_final_exam": mfe_count,
            "cheating_case": cheating_cases_count,
            "withdrawn": withdrawn_count,
            "took_final_exam": total_took_final,
        },
        "student_status_totals": status_totals,
        "grade_distribution": {
            "rows": grade_rows,
            "total_count": total_registered,
            "total_percent": "100%" if total_registered else "0%",
            "counts": {
                "a": grade_lookup["A"]["count"],
                "a_minus": grade_lookup["A-"]["count"],
                "b_plus": grade_lookup["B+"]["count"],
                "b": grade_lookup["B"]["count"],
                "b_minus": grade_lookup["B-"]["count"],
                "c_plus": grade_lookup["C+"]["count"],
                "c": grade_lookup["C"]["count"],
                "c_minus": grade_lookup["C-"]["count"],
                "d_plus": grade_lookup["D+"]["count"],
                "d": grade_lookup["D"]["count"],
                "f": grade_lookup["F"]["count"],
                "fw": grade_lookup["FW"]["count"],
            },
            "percents": {
                "a": grade_lookup["A"]["percent"],
                "a_minus": grade_lookup["A-"]["percent"],
                "b_plus": grade_lookup["B+"]["percent"],
                "b": grade_lookup["B"]["percent"],
                "b_minus": grade_lookup["B-"]["percent"],
                "c_plus": grade_lookup["C+"]["percent"],
                "c": grade_lookup["C"]["percent"],
                "c_minus": grade_lookup["C-"]["percent"],
                "d_plus": grade_lookup["D+"]["percent"],
                "d": grade_lookup["D"]["percent"],
                "f": grade_lookup["F"]["percent"],
                "fw": grade_lookup["FW"]["percent"],
            },
        },
        "approval_footer": {
            "lecturer_coordinator_name": header["course_lecturer_names"],
            "lecturer_coordinator_signature": "",
            "lecturer_coordinator_signed_date": "",
            "assessment_committee_verifier_name": "",
            "assessment_committee_verifier_signature": "",
            "assessment_committee_verifier_signed_date": "",
            "program_coordinator_name": header["course_coordinator_name"],
            "program_coordinator_signature": "",
            "program_coordinator_signed_date": "",
            "hos_name": "",
            "hos_signature": "",
            "hos_signed_date": "",
        },
    }


def build_theory_marks_report_context(offering) -> dict:
    scheme = ensure_assessment_scheme(offering)
    active_list = list(get_active_theory_components(scheme))
    active_keys = {c.key for c in active_list}
    theory_labels = {c.label for c in active_list}
    result_rows = calculate_offering_results(offering)
    result_by_roster = {row.roster_entry.id: row for row in result_rows}
    roster_entries = list(
        offering.roster_entries.select_related("theory_marks", "lab_marks")
        .order_by("section_number", "student_number", "id")
    )

    theory_items = ((scheme.get("components") or {}).get("theory") or {}).get("items") or {}
    lab_items = (((scheme.get("components") or {}).get("lab") or {}).get("items") or {})
    overall_total_weight = scheme.get("overall_total_weight") or 0

    report_rows: list[dict] = []
    for roster_entry in roster_entries:
        result = result_by_roster.get(roster_entry.id)
        theory_marks = getattr(roster_entry, "theory_marks", None)
        lab_marks = getattr(roster_entry, "lab_marks", None)

        if result is not None and result.is_ready:
            final_total_disp = str(result.final_total)
            final_grade_disp = result.final_grade
        else:
            final_total_disp = "—"
            final_grade_disp = "—"

        if result is not None and not row_has_lab_gaps(result, theory_labels):
            lab_cell = str(result.lab_total)
        else:
            lab_cell = "—"

        report_rows.append(
            {
                "roster_entry": roster_entry,
                "department": offering.course.department or "",
                "section_lecturer_name": get_section_lecturer_display_name(
                    offering, roster_entry.section_number
                ),
                "test1": _string_or_empty(getattr(theory_marks, "test1_mark", None)) if "test1" in active_keys else "—",
                "mid": _string_or_empty(getattr(theory_marks, "mid_mark", None)) if "mid" in active_keys else "—",
                "test2": _string_or_empty(getattr(theory_marks, "test2_mark", None)) if "test2" in active_keys else "—",
                "lab_total": lab_cell,
                "final_exam": _string_or_empty(getattr(theory_marks, "final_exam_mark", None)) if "final_exam" in active_keys else "—",
                "final_total": final_total_disp,
                "final_grade": final_grade_disp,
            }
        )

    section_count = offering.roster_entries.exclude(section_number="").values("section_number").distinct().count()
    if section_count == 0 and offering.roster_entries.exists():
        section_count = 1

    max_row = {
        "semester_no": report_metadata_values(offering).get("semester_no_display") or "—",
        "test1": theory_items.get("test1", {}).get("weight") if theory_items.get("test1", {}).get("enabled") else "—",
        "mid": theory_items.get("mid", {}).get("weight") if theory_items.get("mid", {}).get("enabled") else "—",
        "test2": theory_items.get("test2", {}).get("weight") if theory_items.get("test2", {}).get("enabled") else "—",
        "lab_total": lab_items.get("lab_total", {}).get("weight") if lab_items.get("lab_total", {}).get("enabled") else "—",
        "final_exam": theory_items.get("final_exam", {}).get("weight") if theory_items.get("final_exam", {}).get("enabled") else "—",
        "total": f"Total / {overall_total_weight}" if overall_total_weight else "Total",
        "grade": "A-F",
    }

    distribution_columns = distribution_sheet_column_plan(scheme, active_list)
    for item in distribution_columns:
        if item["kind"] == "lab":
            w = max_row["lab_total"]
        else:
            w = max_row[item["key"]]
        item["max_cell"] = "—" if w == "—" else f"Max {w}"

    for rw in report_rows:
        cells_out = []
        rdict = {k: rw.get(k) for k in ("test1", "mid", "test2", "final_exam", "lab_total")}
        for item in distribution_columns:
            if item["kind"] == "lab":
                cells_out.append(rw.get("lab_total"))
            else:
                cells_out.append(rdict.get(item["key"]))
        rw["distribution_cells"] = cells_out

    return {
        "header": {
            **report_metadata_values(offering),
            "course_code_name": f"{offering.course.code} - {offering.course.title}",
            "course_type": scheme.get("course_type", {}).get("label") or "—",
            "theory_marks_weight": ((scheme.get("components") or {}).get("theory") or {}).get("total_weight") or 0,
            "lab_marks_weight": lab_items.get("lab_total", {}).get("weight") or 0,
            "total_students": len(roster_entries),
            "total_sections": section_count,
        },
        "rows": report_rows,
        "max_row": max_row,
        "distribution_columns": distribution_columns,
    }


def build_student_marks_report_context(offering) -> dict:
    """
    Authoritative Student Marks Report context (for on-page preview and DOCX export).
    Keep this derived from the same canonical result rows used by readiness/exports.
    """
    result_rows = calculate_offering_results(offering)
    # Keep the existing merged report context for header/totals/notes (workbook-style).
    # Grade distribution for Student Marks Report preview/DOCX is "current saved distribution" (below),
    # not gated on final readiness.
    final_distribution = summarize_result_distribution(result_rows)
    merged = build_merged_report_context(offering, final_distribution)
    mid = build_mid_analysis_context(offering)
    marks_table = build_student_marks_report_marks_table(offering, result_rows=result_rows)
    current_dist = marks_table.get("current_distribution") or {}
    incomplete_count = final_distribution.incomplete_count

    any_marks_exist = marks_table.get("has_any_marks", False)
    included_count = int(current_dist.get("included_count") or 0)
    if included_count > 0:
        preview_distribution_label = "Current saved grade distribution"
        preview_distribution_rows = current_dist.get("rows") or []
    else:
        preview_distribution_label = "No marks have been entered yet."
        preview_distribution_rows = []

    distribution_note = ""
    if incomplete_count > 0 and included_count > 0:
        distribution_note = "Grade distribution is based on students with complete marks."
    elif incomplete_count > 0:
        distribution_note = "Complete all required marks before using the final grade distribution for approval."

    merged = {
        **merged,
        "distribution_preview": {
            "label": preview_distribution_label,
            "rows": preview_distribution_rows,
            "incomplete_count": incomplete_count,
            "note": distribution_note,
        },
        "marks_table": marks_table,
        "number_of_grades": current_dist.get("number_of_grades") or None,
        "mid_preview": mid if (mid.get("enabled") and mid.get("has_data")) else None,
        "has_any_marks": any_marks_exist,
    }

    # Flatten *current saved* distribution for DOCX placeholders (A, A-, B+, ..., FW).
    counts = (current_dist.get("counts") or {})
    percents = (current_dist.get("percents") or {})
    flat_grades = {
        "grade_count_a": counts.get("a", 0),
        "grade_count_a_minus": counts.get("a_minus", 0),
        "grade_count_b_plus": counts.get("b_plus", 0),
        "grade_count_b": counts.get("b", 0),
        "grade_count_b_minus": counts.get("b_minus", 0),
        "grade_count_c_plus": counts.get("c_plus", 0),
        "grade_count_c": counts.get("c", 0),
        "grade_count_c_minus": counts.get("c_minus", 0),
        "grade_count_d_plus": counts.get("d_plus", 0),
        "grade_count_d": counts.get("d", 0),
        "grade_count_f": counts.get("f", 0),
        "grade_count_fw": counts.get("fw", 0),
        "grade_percent_a": percents.get("a", "0%"),
        "grade_percent_a_minus": percents.get("a_minus", "0%"),
        "grade_percent_b_plus": percents.get("b_plus", "0%"),
        "grade_percent_b": percents.get("b", "0%"),
        "grade_percent_b_minus": percents.get("b_minus", "0%"),
        "grade_percent_c_plus": percents.get("c_plus", "0%"),
        "grade_percent_c": percents.get("c", "0%"),
        "grade_percent_c_minus": percents.get("c_minus", "0%"),
        "grade_percent_d_plus": percents.get("d_plus", "0%"),
        "grade_percent_d": percents.get("d", "0%"),
        "grade_percent_f": percents.get("f", "0%"),
        "grade_percent_fw": percents.get("fw", "0%"),
    }

    header = merged.get("header") or {}
    grouped_rows = _grouped_grade_distribution_rows(current_dist or {})

    def _user_name(u) -> str:
        if not u:
            return "—"
        return u.get_full_name() or u.username or "—"

    def _dt(d) -> str:
        if not d:
            return "—"
        try:
            return d.strftime("%Y-%m-%d %H:%M")
        except Exception:
            return "—"

    sig_ctx = {
        "lecturer_signature_name": _user_name(offering.lecturer_signed_by),
        "lecturer_signature_date": _dt(offering.lecturer_signed_at),
        "lecturer_signature_role": COURSE_COORDINATOR_SIGNATURE_ROLE,
        "ac_verifier_signature_name": _user_name(offering.ac_verified_by),
        "ac_verifier_signature_date": _dt(offering.ac_verified_at),
        "ac_verifier_signature_role": "Assessment Committee Verifier",
        "pc_signature_name": _user_name(offering.pc_signed_by),
        "pc_signature_date": _dt(offering.pc_signed_at),
        "pc_signature_role": "Program Coordinator",
        "hou_signature_name": _user_name(offering.hou_approved_by),
        "hou_signature_date": _dt(offering.hou_approved_at),
        "hou_signature_role": "Head of Unit",
    }
    legacy_ac_stage = has_legacy_ac_verifier_stage(offering)
    if not legacy_ac_stage:
        sig_ctx["ac_verifier_signature_name"] = ""
        sig_ctx["ac_verifier_signature_date"] = ""
        sig_ctx["ac_verifier_signature_role"] = ""
    footer_ctx = build_official_smr_footer_context(offering)
    official_rows_ctx = build_official_student_marks_rows_for_docx(offering)
    branch_campus = offering_delivery_branch(offering) or "—"
    from apps.final_results.grade_justification import docx_grade_justification_fields

    gj_docx = docx_grade_justification_fields(offering)
    from apps.final_results.smr_insights import build_student_marks_report_insights_context

    student_marks_insights = build_student_marks_report_insights_context(
        offering,
        result_rows=result_rows,
        grade_distribution_rows=preview_distribution_rows,
    )
    from apps.final_results.smr_docx_tables import (
        SMR_STUDENT_MARKS_TABLE_MARKER,
        build_smr_student_marks_docx_rows,
    )

    smr_student_marks_rows = build_smr_student_marks_docx_rows(offering, result_rows=result_rows)
    component_average_chart = (student_marks_insights.get("charts") or {}).get(
        "component_average_bar_chart"
    ) or {}
    if component_average_chart:
        component_average_chart = {
            **component_average_chart,
            "subtitle": student_marks_insights.get("subtitle") or "",
        }
    return {
        "preview": {
            **merged,
            "signatures": sig_ctx,
            **gj_docx,
            "show_ac_verifier_block": legacy_ac_stage,
            "has_legacy_ac_verifier_stage": legacy_ac_stage,
            **footer_ctx,
            "student_marks_insights": student_marks_insights,
        },
        "docx": {
            **(header or {}),
            **(merged.get("assessment_breakdown") or {}),
            "branch_campus": branch_campus,
            "department": offering.course.department or "",
            "course_code": offering.course.code or "",
            "course_title": offering.course.title or "",
            "grade_distribution_rows_detailed": current_dist.get("rows") or [],
            "grade_distribution_rows_grouped": grouped_rows,
            # Same structure as the offering-page "Number of Grades" table (headers + two rows)
            "number_of_grades": current_dist.get("number_of_grades") or {},
            "distribution_included_students": current_dist.get("included_count") or 0,
            **flat_grades,
            "observations": (merged.get("narrative") or {}).get("observations") or "—",
            "recommendations": (merged.get("narrative") or {}).get("recommendations") or "—",
            **sig_ctx,
            "show_ac_verifier_block": legacy_ac_stage,
            "has_legacy_ac_verifier_stage": legacy_ac_stage,
            **footer_ctx,
            **official_rows_ctx,
            # Future-safe signature placeholders (workflow not implemented yet)
            "lecturer_signature_label": "—",
            "lecturer_signed_at": "—",
            "verifier_signature_label": "—",
            "verifier_signed_at": "—",
            "pc_signature_label": "—",
            "pc_signed_at": "—",
            "hou_signature_label": "—",
            "hou_signed_at": "—",
            # Template keys present but not reliably derived in Course Grade Analysis yet
            "overall_course_gpa": "—",
            "clos_covered_percent": "—",
            "grade_distribution_chart": "—",
            "smr_student_marks_rows": smr_student_marks_rows,
            "smr_student_marks_table": SMR_STUDENT_MARKS_TABLE_MARKER,
            "smr_component_averages_chart": "",
            "smr_component_averages_chart_data": component_average_chart,
            **gj_docx,
        },
    }


def build_student_marks_report_marks_table(offering, *, result_rows: list | None = None) -> dict:
    scheme = ensure_assessment_scheme(offering)
    active_theory = get_active_theory_components(scheme)
    theory_labels = {component.label for component in active_theory}
    lab_enabled = bool(scheme.get("lab_enabled")) and bool(((scheme.get("components") or {}).get("lab") or {}).get("enabled"))

    if result_rows is None:
        result_rows = calculate_offering_results(offering)
    result_by_id = {r.roster_entry.id: r for r in result_rows}

    roster = list(
        offering.roster_entries.select_related("theory_marks", "lab_marks")
        .order_by("section_number", "student_number", "id")
    )
    lab_mark_ids_tbl = [r.lab_marks.id for r in roster if getattr(r, "lab_marks", None)]
    activities_by_lab_mark_tbl: dict[int, dict[int, object]] = {}
    if lab_mark_ids_tbl:
        for activity in FinalResultsLabActivityMark.objects.filter(lab_mark_id__in=lab_mark_ids_tbl).only(
            "lab_mark_id", "activity_no", "mark"
        ):
            b = activities_by_lab_mark_tbl.setdefault(activity.lab_mark_id, {})
            b[activity.activity_no] = activity.mark

    def disp(v):
        return "—" if v is None else str(v)

    columns = [
        {"key": "s_no", "label": "S No"},
        {"key": "section", "label": "Section"},
        {"key": "student_id", "label": "Student ID"},
        {"key": "student_name", "label": "Student Name"},
    ]
    for c in active_theory:
        columns.append({"key": c.key, "label": c.label})
    if lab_enabled:
        columns.append({"key": "lab_total", "label": "Lab Total"})
    columns.extend(
        [
            {"key": "total", "label": "Total"},
            {"key": "grade", "label": "Grade"},
            {"key": "status", "label": "Status"},
        ]
    )

    rows = []
    has_any_marks = False
    # distribution buckets (include FW column for workbook parity; FW is 0 unless existing rules add it later)
    grade_order = ["A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "F", "FW"]
    dist_counts = {g: 0 for g in grade_order}
    included_count = 0
    for idx, r in enumerate(roster, start=1):
        tm = getattr(r, "theory_marks", None)
        lm = getattr(r, "lab_marks", None)
        computed = result_by_id.get(r.id)

        row = {
            "s_no": idx,
            "section": r.section_number or "—",
            "student_id": r.student_number,
            "student_name": r.student_name,
        }

        for c in active_theory:
            field = c.field_name
            v = getattr(tm, field, None) if tm else None
            if v is not None:
                has_any_marks = True
            row[c.key] = disp(v)

        if lab_enabled:
            if computed is not None and not row_has_lab_gaps(computed, theory_labels):
                row["lab_total"] = str(computed.lab_total)
                if (
                    lm
                    and (
                        lm.lab_mid_assessment_mark is not None
                        or lm.lab_final_assessment_mark is not None
                        or activities_by_lab_mark_tbl.get(lm.id)
                    )
                ):
                    has_any_marks = True
            else:
                row["lab_total"] = "—"

        if computed is not None and computed.is_ready:
            included_count += 1
            dist_counts[computed.final_grade] = dist_counts.get(computed.final_grade, 0) + 1
            row["total"] = str(computed.final_total)
            row["grade"] = computed.final_grade
        else:
            row["total"] = "—"
            row["grade"] = "—"

        status_code = tm.exam_status if tm else None
        row["status"] = exam_status_report_label(status_code)

        cell_values = [row.get(c["key"], "—") for c in columns]
        rows.append({"cells": cell_values, "fields": dict(row)})

    # build distribution rows + "Number of Grades" table
    def pct_str(count: int) -> str:
        if included_count <= 0:
            return "0%"
        p = (Decimal(count) * Decimal("100")) / Decimal(included_count)
        return f"{p.quantize(Decimal('1'))}%"

    dist_rows = [{"grade": g, "count": dist_counts.get(g, 0), "percent": pct_str(dist_counts.get(g, 0))} for g in grade_order]
    counts_keyed = {
        "a": dist_counts["A"],
        "a_minus": dist_counts["A-"],
        "b_plus": dist_counts["B+"],
        "b": dist_counts["B"],
        "b_minus": dist_counts["B-"],
        "c_plus": dist_counts["C+"],
        "c": dist_counts["C"],
        "c_minus": dist_counts["C-"],
        "d_plus": dist_counts["D+"],
        "d": dist_counts["D"],
        "f": dist_counts["F"],
        "fw": dist_counts["FW"],
    }
    percents_keyed = {
        "a": pct_str(dist_counts["A"]),
        "a_minus": pct_str(dist_counts["A-"]),
        "b_plus": pct_str(dist_counts["B+"]),
        "b": pct_str(dist_counts["B"]),
        "b_minus": pct_str(dist_counts["B-"]),
        "c_plus": pct_str(dist_counts["C+"]),
        "c": pct_str(dist_counts["C"]),
        "c_minus": pct_str(dist_counts["C-"]),
        "d_plus": pct_str(dist_counts["D+"]),
        "d": pct_str(dist_counts["D"]),
        "f": pct_str(dist_counts["F"]),
        "fw": pct_str(dist_counts["FW"]),
    }
    nog_headers = grade_order
    nog_counts = [counts_keyed["a"], counts_keyed["a_minus"], counts_keyed["b_plus"], counts_keyed["b"], counts_keyed["b_minus"], counts_keyed["c_plus"], counts_keyed["c"], counts_keyed["c_minus"], counts_keyed["d_plus"], counts_keyed["d"], counts_keyed["f"], counts_keyed["fw"]]
    nog_pcts = [percents_keyed["a"], percents_keyed["a_minus"], percents_keyed["b_plus"], percents_keyed["b"], percents_keyed["b_minus"], percents_keyed["c_plus"], percents_keyed["c"], percents_keyed["c_minus"], percents_keyed["d_plus"], percents_keyed["d"], percents_keyed["f"], percents_keyed["fw"]]

    current_dist = {
        "included_count": included_count,
        "rows": dist_rows,
        "counts": counts_keyed,
        "percents": percents_keyed,
        "total_count": included_count,
        "number_of_grades": {
            "headers": nog_headers,
            "count_row": nog_counts,
            "percent_row": nog_pcts,
        },
    }

    return {"columns": columns, "rows": rows, "has_any_marks": has_any_marks, "current_distribution": current_dist}


def grade_letter_from_percentage(percent: Decimal) -> str:
    for grade, minimum in GRADE_BANDS:
        if percent >= minimum:
            return grade
    return "F"


def _grouped_grade_distribution_rows(grade_distribution: dict) -> list[dict]:
    # Grouped: A, B, C, D, F, FW (A includes A/A-, etc.)
    rows = grade_distribution.get("rows") or []
    by_grade = {r.get("grade"): int(r.get("count") or 0) for r in rows}
    total = int(grade_distribution.get("total_count") or 0)

    def pct(count: int) -> str:
        if total <= 0:
            return "0%"
        p = (Decimal(count) * Decimal("100")) / Decimal(total)
        return f"{p.quantize(Decimal('1'))}%"

    grouped = {
        "A": by_grade.get("A", 0) + by_grade.get("A-", 0),
        "B": by_grade.get("B+", 0) + by_grade.get("B", 0) + by_grade.get("B-", 0),
        "C": by_grade.get("C+", 0) + by_grade.get("C", 0) + by_grade.get("C-", 0),
        "D": by_grade.get("D+", 0) + by_grade.get("D", 0),
        "F": by_grade.get("F", 0),
        "FW": by_grade.get("FW", 0),
    }
    return [{"grade": g, "count": grouped[g], "percent": pct(grouped[g])} for g in ["A", "B", "C", "D", "F", "FW"]]


def build_mid_analysis_context(offering) -> dict:
    """
    UI-only Mid Analysis context.
    Grade computed from (mid_mark / mid_max) * 100 using the current grading scale.
    """
    scheme = ensure_assessment_scheme(offering)
    theory_items = ((scheme.get("components") or {}).get("theory") or {}).get("items") or {}
    mid_cfg = theory_items.get("mid") or {}
    mid_enabled = bool(mid_cfg.get("enabled"))
    try:
        mid_max = Decimal(str(mid_cfg.get("weight") or "0"))
    except Exception:
        mid_max = Decimal("0")
    roster = list(offering.roster_entries.select_related("theory_marks").order_by("section_number", "student_number", "id"))

    if not mid_enabled:
        return {"enabled": False, "has_data": False, "mid_exam_date": offering.mid_exam_date}

    percents: list[Decimal] = []
    for r in roster:
        tm = getattr(r, "theory_marks", None)
        v = getattr(tm, "mid_mark", None) if tm else None
        if v is None or mid_max <= 0:
            continue
        percents.append((Decimal(v) * Decimal("100")) / mid_max)

    if not percents:
        return {
            "enabled": True,
            "has_data": False,
            "mid_exam_date": offering.mid_exam_date,
            "mid_max": mid_max,
            "total_students": len(roster),
        }

    # Detailed buckets without FW for mid analysis
    buckets = ["A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "F"]
    counts = {b: 0 for b in buckets}
    for p in percents:
        g = grade_letter_from_percentage(p)
        if g not in counts:
            g = "F"
        counts[g] += 1
    total = len(percents)
    rows = []
    for g in buckets:
        c = counts[g]
        pct = (Decimal(c) * Decimal("100")) / Decimal(total) if total else Decimal("0")
        rows.append({"grade": g, "count": c, "percent": f"{pct.quantize(Decimal('1'))}%"})

    # MID analysis band table (workbook-style)
    band_specs = [
        ("A", Decimal("95"), "95-100", "X", "EXCELLENT"),
        ("A-", Decimal("90"), "90-94.99", "X", "EXCELLENT"),
        ("B+", Decimal("85"), "85-89.99", "X", "VERY GOOD"),
        ("B", Decimal("80"), "80-84.99", "X", "VERY GOOD"),
        ("B-", Decimal("75"), "75-79.99", "X", "GOOD"),
        ("C+", Decimal("70"), "70-74.99", "X", "GOOD"),
        ("C", Decimal("65"), "65-69.99", "OPTIONAL", "AVERAGE"),
        ("C-", Decimal("60"), "60-64.99", "OPTIONAL", "AVERAGE"),
        ("D+", Decimal("55"), "55-59.99", "MANDATORY", "BELOW AVERAGE"),
        ("D", Decimal("50"), "50-54.99", "MANDATORY", "BELOW AVERAGE"),
        ("F", Decimal("0"), "<50", "MANDATORY", "POOR -WORSE"),
    ]

    def _mark_threshold(pct: Decimal) -> Decimal:
        if mid_max <= 0:
            return Decimal("0")
        return (mid_max * pct) / Decimal("100")

    detail_rows = []
    for grade, pct_low, pct_range, tutorial, analysis in band_specs:
        mark_low = _mark_threshold(pct_low)
        if grade == "F":
            range_display = f"< {(_mark_threshold(Decimal('50'))).quantize(Decimal('1.00'))}"
        else:
            range_display = f"{mark_low.quantize(Decimal('1.00'))}"
        c = counts.get(grade, 0)
        p = (Decimal(c) * Decimal("100")) / Decimal(total) if total else Decimal("0")
        detail_rows.append(
            {
                "percent_range": pct_range,
                "range_display": range_display,
                "grade": grade,
                "mse_percent": f"{p.quantize(Decimal('1'))}%",
                "marks_count": c,
                "tutorial": tutorial,
                "analysis": analysis,
            }
        )
    detail_rows.append(
        {
            "percent_range": "",
            "range_display": "",
            "grade": "TOTAL",
            "mse_percent": "100%" if total else "0%",
            "marks_count": total,
            "tutorial": "—",
            "analysis": "",
        }
    )
    return {
        "enabled": True,
        "has_data": True,
        "mid_exam_date": offering.mid_exam_date,
        "mid_max": mid_max,
        "total_students": total,
        "rows": rows,
        "detail_rows": detail_rows,
    }
