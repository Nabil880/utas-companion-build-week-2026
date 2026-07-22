# CGA-SMR-DOCX-PLACEHOLDERS-1 — Student Marks Report placeholder inventory

Status: **Plan/report only.** No product code, migrations, or DOCX template edits.

Purpose: give Nabil a complete placeholder inventory for everything **currently shown** under **Student Marks Report** on the CGA offering detail page, mapped to real context keys so placeholders can be placed manually in the official DOCX template.

Related docs:
- `docs/ai/phase_reports/CGA_OFFICIAL_SMR_TEMPLATE_INTAKE.md` — legacy template + export wiring
- `docs/ai/phase_reports/CGA_STUDENT_MARKS_REPORT_INSIGHT_PLACEHOLDER_CONTRACT.md` — future S3B/S3C contract (broader than current page)

---

## 1. Source of truth

| Concern | Primary helper | Used where |
|--------|----------------|------------|
| **Authoritative SMR bundle** | `build_student_marks_report_context(offering)` in `apps/final_results/reporting.py` | Returns `{"preview": …, "docx": …}`. Single calculation path via `calculate_offering_results(offering)`. |
| **Offering page SMR section** | `build_student_marks_report_context(offering)["preview"]` | Passed as `student_marks_report` in `final_results_offering_detail` (`apps/final_results/views.py`). |
| **Marks summary cards (top of SMR)** | `build_theory_marks_report_context(offering)` | Passed separately as `report_context` (not nested inside `student_marks_report`). |
| **Student marks table** | `build_student_marks_report_marks_table(offering, result_rows=…)` | Called inside `build_student_marks_report_context`; exposed as `preview.marks_table` and partially as `docx.official_student_marks_rows`. |
| **Grade distribution (current saved)** | Built inside `build_student_marks_report_marks_table` → `current_distribution`; surfaced as `preview.distribution_preview`, `preview.number_of_grades`, and flat `docx.grade_count_*` / `grade_percent_*` keys. | Counts only **ready** rows (`computed.is_ready`). |
| **Calculated status totals** | `derive_student_exam_status_totals(offering)` in `apps/final_results/student_exam_status.py` | Passed as `student_status_totals` on the offering page (sibling to `student_marks_report`, not inside it). Also in `build_merged_report_context` → `docx` header keys. |
| **Component averages chart (Insights)** | `build_student_marks_report_insights_context(…)` in `apps/final_results/smr_insights.py` | Called from `build_student_marks_report_context`; exposed as `preview.student_marks_insights.charts.component_average_bar_chart`. **On-page HTML only today.** |
| **Official DOCX render** | `render_student_marks_report_docx(template_path, context=docx, offering=…)` in `apps/final_results/docx_exports.py` | Context = `build_student_marks_report_context(offering)["docx"]`. Injects `grade_distribution_chart` PNG and signature `InlineImage`s at render time. |
| **Separate student-facing list DOCX** | `build_student_marks_list_docx_dataset(offering)` in `apps/final_results/student_marks_list_docx.py` | “Download student marks list (DOCX)” button — **not** the official SMR; feeds `official_student_marks_rows` subset in SMR docx context. |

**Template files inspected:**
- `templates/final_results/partials/offering_student_marks_report.html` — SMR UI
- `templates/final_results/partials/chart_component_averages.html` — component averages bars
- `templates/final_results/offering_detail.html` — includes SMR partial

**Runtime template:** resolved by `resolve_official_smr_template_path()` — prefers `FINAL_RESULTS_OFFICIAL_SMR_TEMPLATE` (`media/final_results/student_marks_report_official.docx`), falls back to `media/final_results/merged_report.docx.docx`.

---

## 2. Field placeholders

Columns: **Proposed DOCX placeholder** → **Existing context key(s)** → meaning, source, example, fallback.

> **Naming rule:** Proposed `smr_*` names are **aliases for manual template placement**. They are **not** in code today unless listed under “Already in docx context”. Use the **Existing context key** in docxtpl until an alias layer is added in a later phase.

### 2.1 Marks summary (from `report_context.header` = `build_theory_marks_report_context`)

| Proposed placeholder | Existing context key | Meaning | Source expression | Example | Blank/fallback | Notes |
|---------------------|---------------------|---------|-------------------|---------|----------------|-------|
| `{{ smr_unit }}` | `report_context.header.unit_of_engineering` | Unit of engineering | `report_metadata_values(offering)["unit_of_engineering"]` | `Engineering Computing` | `""` → template `\|default:"—"` on page | In docx: use `engineering_section` from merged header or add alias |
| `{{ smr_section }}` | `report_context.header.section_label` | Section label(s) | `_section_label(offering)` | `1, 2` | `""` | docx key: `section_label` (via header merge — **not currently flattened to docx top-level**; see gaps) |
| `{{ smr_specialization }}` | `report_context.header.specialization` | Specialization | `offering.course.specialization` | `Software Engineering` | `""` | Page only today |
| `{{ smr_semester }}` | `report_context.header.semester_label_display` | Semester label | `_derive_semester_parts(...)` | `2-Spring` | `""` | docx: `semester_label_display` when wired |
| `{{ smr_academic_year }}` | `report_context.header.academic_year_display` | Academic year | `offering.academic_year` | `2025-26` | `""` | docx: `academic_year_display` |
| `{{ smr_course_level }}` | `report_context.header.course_level` | Course level | `offering.course.course_level` | `Advanced Diploma` | `""` | Page only |
| `{{ smr_course_code_name }}` | `report_context.header.course_code_name` | Code + title | `f"{code} - {title}"` | `EGCO6004 - Embedded Systems` | `—` | Page only |
| `{{ smr_course_code }}` | `docx.course_code` | Course code | `offering.course.code` | `EGCO6004` | `""` | **Already in docx context** |
| `{{ smr_course_title }}` | `docx.course_title` | Course title | `offering.course.title` | `Embedded Systems` | `""` | **Already in docx context** |
| `{{ smr_coordinator_name }}` | `report_context.header.course_coordinator_name` | Course coordinator | `get_course_coordinator_display_name(offering)` | `Rana Lecturer` | `""` | docx merged header uses `course_coordinator_name` in approval block; also `pc_signature_name` when signed |
| `{{ smr_lecturer_names }}` | `report_context.header.course_lecturer_names` | Course lecturer(s) | `get_course_lecturer_names_display(offering)` | `Rana Lecturer` | `""` | docx: `course_coordinator_lecturer` in merged header |
| `{{ smr_course_type }}` | `report_context.header.course_type` | Assessment course type | `scheme["course_type"]["label"]` | `Type 4` | `—` | Page only |
| `{{ smr_theory_weight }}` | `report_context.header.theory_marks_weight` | Theory weight % | scheme theory `total_weight` | `70` | `0` | docx: derive from `assessment_breakdown` weights |
| `{{ smr_lab_weight }}` | `report_context.header.lab_marks_weight` | Lab weight % | lab `lab_total.weight` | `30` | `0` | docx: `practical_work_weight` |
| `{{ smr_total_students }}` | `report_context.header.total_students` | Roster count | `len(roster_entries)` | `30` | `0` | |
| `{{ smr_total_sections }}` | `report_context.header.total_sections` | Distinct sections | derived from roster | `2` | `1` if roster exists | |
| `{{ smr_academic_period }}` | `report_context.header.academic_period_text` | Human-readable period | `_derive_semester_parts` | `Feb-2026 to Jul-2026` | `""` | Page only |
| `{{ smr_branch_campus }}` | `docx.branch_campus` | Delivery branch | `offering_delivery_branch(offering)` | `Muscat` | `—` | **Already in docx context** |
| `{{ smr_department }}` | `docx.department` | Department | `offering.course.department` | `Applied Sciences` | `""` | **Already in docx context** |

### 2.2 Examination dates (shown in SMR; from offering model)

| Proposed placeholder | Existing context key | Meaning | Source | Example | Blank/fallback | Notes |
|---------------------|---------------------|---------|--------|---------|----------------|-------|
| `{{ smr_mid_exam_date }}` | `offering.mid_exam_date` / `report_metadata_values["mid_exam_date"]` | Mid exam date | `FinalResultsOffering.mid_exam_date` | `2026-03-10` | Page: `—`; docx: date object or format in template | **Not top-level in docx today** — use `{{ mid_exam_date }}` after alias wiring |
| `{{ smr_final_exam_date }}` | `merged.header.final_exam_date` / `offering.final_exam_date` | Final exam date | `FinalResultsOffering.final_exam_date` | `2026-05-14` | `None` → format as `—` | docx merged header key: `final_exam_date` when flattened |

### 2.3 Calculated status totals (from `student_status_totals` on page; merged header in docx)

| Proposed placeholder | Existing context key | Meaning | Source | Example | Blank/fallback | Notes |
|---------------------|---------------------|---------|--------|---------|----------------|-------|
| `{{ smr_registered_students }}` | `student_status_totals.registered_students` / `docx.registered_students_start_sem` | Registered students | `derive_student_exam_status_totals` | `30` | `0` | **docx key exists** (merged header) |
| `{{ smr_took_final_exam }}` | `student_status_totals.took_final_exam` / `docx.took_final_count` | Took final exam | same | `28` | `0` | **docx key exists** |
| `{{ smr_withdrawn }}` | `student_status_totals.withdrawn` / `docx.withdrawals_count` | Withdrawn | same | `1` | `0` | **docx key exists** |
| `{{ smr_debarred }}` | `student_status_totals.debarred` / `docx.debarred_count` | Debarred | same | `1` | `0` | **docx key exists** |
| `{{ smr_missed_final }}` | `student_status_totals.missed_final` / `docx.missed_final_count` | Missed final | same | `0` | `0` | **docx key exists** |
| `{{ smr_cheating_cases }}` | `student_status_totals.cheating_cases` / `docx.cheating_cases_count` | Cheating cases | same | `0` | `0` | **docx key exists** |

### 2.4 Assessment component maximum weights (docx `assessment_breakdown` — useful for column headers)

| Proposed placeholder | Existing docx key | Meaning | Example | Blank/fallback | Notes |
|---------------------|-------------------|---------|---------|----------------|-------|
| `{{ smr_test1_max }}` | `test1_weight` | Test 1 max weight | `15` | `0` | Disabled component may be `0` |
| `{{ smr_test2_max }}` | `test2_weight` | Test 2 max weight | `15` | `0` | |
| `{{ smr_mid_max }}` | `mid_exam_weight` | Mid max weight | `20` | `0` | |
| `{{ smr_final_exam_max }}` | `final_exam_weight` | Final exam max weight | `50` | `0` | |
| `{{ smr_lab_max }}` | `practical_work_weight` | Lab total max weight | `30` | `0` | |
| `{{ smr_total_max }}` | `total_weight` | Overall scheme total | `100` | `0` | |

Active component **labels** on the page come from `get_active_theory_components(scheme)`:
- `test1` → `Test 1/Assignment`
- `mid` → `Mid`
- `test2` → `Test 2/Assignment`
- `final_exam` → `Final Exam`
- lab → `Lab Total` (when lab enabled)

### 2.5 Grade distribution summary fields

| Proposed placeholder | Existing context key | Meaning | Example | Blank/fallback | Notes |
|---------------------|---------------------|---------|---------|----------------|-------|
| `{{ smr_distribution_included_students }}` | `docx.distribution_included_students` | Students in grade distribution | `28` | `0` | Ready rows only |
| `{{ smr_distribution_note }}` | `preview.distribution_preview.note` | Exclusion note | `Grade distribution is based on students with complete marks.` | `""` | Empty when N/A |
| `{{ smr_distribution_empty_label }}` | `preview.distribution_preview.label` | Empty state text | `No marks have been entered yet.` | | When `included_count == 0` |

Flat per-grade keys (**already in docx**): `grade_count_a`, `grade_count_a_minus`, … `grade_count_fw` and `grade_percent_a`, … `grade_percent_fw` (12 each).

### 2.6 Footer / generated date (official DOCX — already in docx context)

| Proposed placeholder | Existing docx key | Example | Notes |
|---------------------|-------------------|---------|-------|
| `{{ smr_footer_full_text }}` | `footer_full_text` | `UTAS_MCT_APS_ApChe_EGCO6004_CGR_Sem2_AY2025–2026    Effective Date: SPRING AY2025–2026    6/14/2026` | Single-line footer |
| `{{ smr_footer_document_code }}` | `footer_document_code` | `UTAS_MCT_APS_ApChe_EGCO6004_CGR_Sem2_AY2025–2026` | |
| `{{ smr_footer_effective_date }}` | `footer_effective_date` | `SPRING AY2025–2026` | |
| `{{ smr_footer_generated_date }}` | `footer_generated_date` | `6/14/2026` | From `timezone.localdate()` |

Built by `build_official_smr_footer_context(offering)`.

### 2.7 Export-only fields (in docx context but **not** shown on offering page SMR)

These exist for the legacy/runtime template; list for completeness when editing DOCX:

| Existing docx key | Meaning |
|-------------------|---------|
| `observations` | `offering.merged_report_observations` or `—` |
| `recommendations` | `offering.merged_report_recommendations` or `—` |
| `high_a_percentage`, `high_a_justification`, `fail_percentage`, `fail_justification` | From `docx_grade_justification_fields(offering)` |
| `lecturer_signature_name/date/role/image` | Signature trail |
| `ac_verifier_signature_*` | Legacy AC stage; blank when `show_ac_verifier_block` is false |
| `pc_signature_*`, `hou_signature_*` | PC / HoU signatures |
| `overall_course_gpa`, `clos_covered_percent` | Placeholder `—` (not derived) |
| `withdrawal_percent`, `pass_grade`, `number_of_sections` | Merged header fields |

---

## 3. Student marks table placeholders

### 3.1 Primary table — “Student marks” (on-page authoritative table)

**Table name:** Student marks
**Source:** `build_student_marks_report_marks_table(offering)["columns"]` + `["rows"]`
**Page access:** `student_marks_report.marks_table.columns` / `.rows`
**Row shape in template:** `{ "cells": [ … ] }` aligned to `columns` order (page uses positional cells, not named row keys).

**Internal row dict keys** (built in Python before flattening to `cells`):

| Key | Column label | Source expression | Example | Formatting |
|-----|--------------|-------------------|---------|------------|
| `s_no` | S No | `enumerate(roster, start=1)` | `1` | integer |
| `section` | Section | `roster_entry.section_number or "—"` | `1` | |
| `student_id` | Student ID | `roster_entry.student_number` | `99S92001` | |
| `student_name` | Student Name | `roster_entry.student_name` | `Ali Student` | |
| `test1` | Test 1/Assignment | `theory_marks.test1_mark` if component active | `15` or `—` | `—` if None or disabled |
| `mid` | Mid | `theory_marks.mid_mark` if active | `20` | |
| `test2` | Test 2/Assignment | `theory_marks.test2_mark` if active | `15` | omitted from columns when disabled |
| `final_exam` | Final Exam | `theory_marks.final_exam_mark` if active | `45` | |
| `lab_total` | Lab Total | `computed.lab_total` if lab enabled and no lab gaps | `22.00` or `—` | `0.00` allowed when complete |
| `total` | Total | `computed.final_total` if `is_ready` | `95.00` or `—` | strict readiness |
| `grade` | Grade | `computed.final_grade` if `is_ready` | `A` or `—` | |
| `status` | Status | `exam_status_report_label(tm.exam_status)` | `Took final exam` | After grade column |

**Column order:** fixed prefix (`s_no`, `section`, `student_id`, `student_name`) → **active theory components in scheme order** (`test1`, `mid`, `test2`, `final_exam` subset) → `lab_total` (if lab enabled) → `total`, `grade`, `status`.

**Status labels** (`exam_status_report_label`):
- `Took final exam`
- `Missed final`
- `Withdrawn`
- `Debarred`
- `Cheating case`

**Recommended DOCX loop** (requires new context adapter — see §7):

```jinja
{% for row in smr_student_marks_rows %}
{{ row.s_no }}
{{ row.section }}
{{ row.student_id }}
{{ row.student_name }}
{{ row.test1 }}
{{ row.mid }}
{{ row.test2 }}
{{ row.final_exam }}
{{ row.lab_total }}
{{ row.total }}
{{ row.grade }}
{{ row.status }}
{% endfor %}
```

> Use `{% if smr_has_test2 %}` / column guards in template when scheme disables components — or omit disabled columns in a future adapter.

**Example row** (Type 4, all components, ready student):

| s_no | section | student_id | student_name | test1 | mid | test2 | final_exam | lab_total | total | grade | status |
|------|---------|------------|--------------|-------|-----|-------|------------|-----------|-------|-------|--------|
| 1 | 1 | 99S92001 | Ali Student | 15 | 20 | 15 | 45 | 22.00 | 95.00 | A | Took final exam |

**Example incomplete row:** `lab_total`, `total`, `grade` = `—`; status still populated.

### 3.2 Secondary table — `official_student_marks_rows` (already in docx context)

**Table name:** Official student marks (R5C subset — **not identical to on-page table**)
**Source:** `build_official_student_marks_rows_for_docx` → `build_student_marks_list_docx_dataset`
**Loop:** `{% for row in official_student_marks_rows %}`
**Ready flag:** `official_student_marks_ready`

| Row key | Meaning | Notes |
|---------|---------|-------|
| `s_no` | Serial | |
| `section` | Section | |
| `student_id` | Student ID | |
| `student_name` | Student name | |
| `test1` | Test 1 only | Label in export: “Test 1 / Assignment” |
| `mid` | Mid only | |
| `lab_total` | Lab total | |
| `total` | Final total | |

**Missing vs on-page table:** no `test2`, `final_exam`, `grade`, `status`. Fixed columns in `official_student_marks_columns`.

### 3.3 Grade distribution — “Number of Grades” table

**Table name:** Number of Grades
**Source:** `preview.number_of_grades` / `docx.number_of_grades`
**Structure:**

```python
{
  "headers": ["A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "F", "FW"],
  "count_row": [5, 2, …],      # 12 integers
  "percent_row": ["17%", …],   # 12 strings
}
```

**DOCX placement:** header row = `headers`; row 2 = `count_row` indexed; row 3 = `percent_row`. Alternatively use flat keys `grade_count_a` … `grade_percent_fw`.

### 3.4 Grade distribution — detail table (on-page)

**Loop:** `{% for row in grade_distribution_rows_detailed %}` (docx) or `preview.distribution_preview.rows` (page)

| Row key | Example |
|---------|---------|
| `grade` | `A` |
| `count` | `5` |
| `percent` | `17%` |

---

## 4. Component averages chart placeholders

HoU direction: **only Component averages** under Student Marks Insights (grade/status donuts removed).

| Item | Value |
|------|-------|
| **Proposed chart placeholder** | `{{ smr_component_averages_chart }}` |
| **Existing context path** | `preview.student_marks_insights.charts.component_average_bar_chart` |
| **Chart type** | Horizontal bar chart (HTML/CSS on page; **no DOCX image today**) |
| **Source helper** | `build_student_marks_report_insights_context` → `_component_average_bar` in `smr_insights.py` |
| **Title** | `Component averages` (`chart["title"]`) |
| **Subtitle** | `Component average marks across entered theory and lab components.` |
| **Row fields** | `label`, `value_display`, `max_display`, `included_count`, `percent` (bar width 0–100) |
| **Labels used** | Active theory component labels (`Test 1/Assignment`, `Mid`, …) + `Lab average` when lab enabled |
| **Values used** | Mean of entered marks per component; lab mean uses strict complete lab totals only |
| **Image placeholder?** | **No — not generated for DOCX.** Page uses `chart_component_averages.html`. |
| **Recommended DOCX dimensions** | Width **170 mm** (match existing `grade_distribution_chart` in `docx_exports.py`); height ~80–120 mm depending on component count |
| **Empty state** | `has_data: false` → message: `Not enough completed marks to show this chart.` (`EMPTY_CHART_MESSAGE`) |

**Smallest future implementation (CGA-SMR-DOCX-2 suggestion):**
1. Add `render_component_averages_bar_chart_png(rows, title=…)` to `apps/final_results/charts.py` (reuse Pillow bar pattern).
2. In `render_student_marks_report_docx`, when insight rows exist, set `smr_component_averages_chart` / `component_average_bar_chart` to `InlineImage`.
3. When `has_data` is false, set key to `""` and guard template with `{% if smr_component_averages_chart %}`.

**Example chart row data:**

```python
{
  "label": "Mid",
  "value_display": "18.50",
  "max_display": "20.00",
  "included_count": 28,
  "percent": "93",  # bar width only
}
```

---

## 5. Other tables under SMR

### Included on current offering page (inside SMR `<details>`)

| Table / block | In SMR section? | DOCX today? | Notes |
|---------------|-----------------|-------------|-------|
| Marks summary cards | Yes | Partial (merged header fields) | Not a repeating table |
| Examination dates | Yes | Partial (`final_exam_date` in merged header) | |
| Calculated status totals | Yes | Yes (merged header keys) | Grid, not loop table |
| **Student marks** | Yes | Partial (`official_student_marks_rows` subset) | Full page table not in docx |
| **Number of Grades** | Yes | Yes (`number_of_grades` + flat counts) | |
| Grade distribution detail | Yes | Yes (`grade_distribution_rows_detailed`) | |
| Grade distribution bar chart (page) | Yes | Yes (`grade_distribution_chart` PNG in docx) | |
| **Component averages (Insights)** | Yes | **No** | HTML only |

### Not included in current SMR DOCX scope (on page elsewhere or removed)

| Item | Location / status |
|------|-------------------|
| MID Analysis tables & bands | Standalone `#mid-analysis` section on offering page — **outside SMR** |
| Observations & recommendations | Export-only (`docx.observations/recommendations`); hidden from page |
| All marks distribution matrix | Removed (CGA-S1) |
| Pass/fail insight table/chart | Not on page (removed per CGA-H2-1) |
| Student status donut chart | Not on page |
| Mark band histogram | Not on page |
| Missing marks insight table | Not on page |
| Component summary table (tabular) | Not on page — only bar chart |
| Student-facing marks list DOCX | Separate download button — not part of official SMR body |

---

## 6. Placeholder naming contract

### Fields (scalar text)

**Use in template today (exist in `docx` context):**

```
branch_campus, department, course_code, course_title,
registered_students_start_sem, took_final_count, withdrawals_count,
debarred_count, missed_final_count, cheating_cases_count,
test1_weight, test2_weight, mid_exam_weight, final_exam_weight,
practical_work_weight, total_weight,
distribution_included_students,
grade_count_a … grade_count_fw,
grade_percent_a … grade_percent_fw,
observations, recommendations,
high_a_percentage, high_a_justification, fail_percentage, fail_justification,
footer_document_code, footer_effective_date, footer_generated_date, footer_full_text,
lecturer_signature_name, lecturer_signature_date, lecturer_signature_role,
pc_signature_name, pc_signature_date, pc_signature_role,
hou_signature_name, hou_signature_date, hou_signature_role,
show_ac_verifier_block
```

**Proposed `smr_*` aliases for manual placement (map in next implementation phase):**

```
smr_branch_campus, smr_department, smr_course_code, smr_course_title,
smr_section, smr_semester, smr_academic_year, smr_unit, smr_specialization,
smr_course_level, smr_course_code_name, smr_coordinator_name, smr_lecturer_names,
smr_course_type, smr_theory_weight, smr_lab_weight,
smr_total_students, smr_total_sections, smr_academic_period,
smr_mid_exam_date, smr_final_exam_date,
smr_registered_students, smr_took_final_exam, smr_withdrawn, smr_debarred,
smr_missed_final, smr_cheating_cases,
smr_test1_max, smr_test2_max, smr_mid_max, smr_final_exam_max, smr_lab_max, smr_total_max,
smr_distribution_included_students, smr_distribution_note,
smr_footer_full_text, smr_footer_document_code, smr_footer_effective_date, smr_footer_generated_date
```

### Student rows (repeating)

| Loop variable | Recommended for official SMR | Status |
|---------------|---------------------------|--------|
| `smr_student_marks_rows` | Full on-page table row dicts | **Needs adapter** |
| `official_student_marks_rows` | Legacy R5C subset (test1/mid/lab/total) | **Exists in docx** |

### Summary rows (grade distribution)

| Loop / structure | Keys |
|------------------|------|
| `grade_distribution_rows_detailed` | `grade`, `count`, `percent` |
| `grade_distribution_rows_grouped` | `grade` (A/B/C/D/F/FW grouped), `count`, `percent` |
| `number_of_grades.headers` / `.count_row` / `.percent_row` | 12-wide matrix |

### Chart images

| Placeholder | Status |
|-------------|--------|
| `grade_distribution_chart` | **Exists** — `InlineImage` injected at render when detailed+grouped rows present; else `—` in context |
| `smr_component_averages_chart` / `component_average_bar_chart` | **Missing** — needs PNG helper + render hook |

### Optional / future placeholders

From S3A contract but **not on current page** — do not place unless product adds them:

```
pass_fail_donut_chart, student_status_donut_chart, mark_band_histogram_chart,
missing_marks_bar_chart, smr_complete_marks_count, smr_incomplete_marks_count,
smr_pass_rate, smr_fail_rate, smr_class_average, mid_analysis_rows, …
```

---

## 7. Implementation gap list

| Item | Status | Notes |
|------|--------|-------|
| Scalar course/status/grade-count fields in docx | **Exists now** | Via `build_student_marks_report_context()["docx"]` |
| Marks summary header fields (section, semester, course_type, …) | **Needs context alias** | Present in `report_context` on page; not all flattened to docx top-level |
| Full student marks row loop matching on-page table | **Needs row-loop adapter** | Page uses `cells[]`; docx has narrower `official_student_marks_rows` |
| Dynamic theory columns (test2/final_exam) in official rows | **Gap** | `official_student_marks_rows` omits test2, final_exam, grade, status |
| `number_of_grades` matrix | **Exists now** | In docx context |
| `grade_distribution_chart` PNG | **Exists now** | Rendered in `render_student_marks_report_docx` |
| Component averages DOCX chart | **Needs chart image generation** | On-page HTML only |
| `smr_*` prefixed aliases | **Needs context alias only** | Optional ergonomics for template authoring |
| Footer placeholders | **Exists now** | `build_official_smr_footer_context` merged into docx |
| Signature images | **Exists now** | Attached at render when `offering` passed |
| Mid exam date in docx | **Needs alias** | On model; not top-level docx key today |
| Grade distribution note / empty label | **Preview only** | Not in docx context |
| HoU official visual template | **External blocker** | Path: `media/final_results/student_marks_report_official.docx` |

---

## 8. Manual DOCX placement guide (for Nabil)

### Field placeholders

1. Open the official template (`student_marks_report_official.docx` when available, or legacy `merged_report.docx.docx`).
2. Place **scalar fields** in header/summary tables using **existing docx keys** from §6 (e.g. `{{ course_code }}`, `{{ branch_campus }}`, `{{ registered_students_start_sem }}`).
3. Place **footer** in the Word footer section: `{{ footer_full_text }}` or decomposed `{{ footer_document_code }}`, `{{ footer_effective_date }}`, `{{ footer_generated_date }}`.
4. For marks-summary fields only on the page today (section, semester label, course type), either:
   - wait for alias wiring in the next code phase, or
   - temporarily use merged keys if duplicated in template intake tables.

### Table loops

1. **Student marks (full):** create one template row with placeholders; wrap in `{% for row in smr_student_marks_rows %}` **after** code adds that list (today use `official_student_marks_rows` for a reduced column set).
2. **Number of Grades:** one header row with 12 grade letters; count row uses `grade_count_a` … or `{% for v in number_of_grades.count_row %}`; percent row similarly.
3. **Grade detail:** optional `{% for row in grade_distribution_rows_detailed %}{{ row.grade }} {{ row.count }} {{ row.percent }}{% endfor %}`.

Use **Table Grid** style rows; keep header row outside the loop.

### Chart image placeholders

1. **Grade distribution:** single paragraph `{{ grade_distribution_chart }}` — already supported; renderer replaces with PNG (~170 mm wide).
2. **Component averages:** reserve a paragraph `{{ smr_component_averages_chart }}` — **will stay empty until next code phase** adds PNG generation. Guard: `{% if smr_component_averages_chart %}{{ smr_component_averages_chart }}{% endif %}`.

### What not to modify

- Do **not** change approval workflow statuses or signature capture logic.
- Do **not** remove legacy AC verifier blocks until R6 — use `{% if show_ac_verifier_block %}`.
- Do **not** embed calculation logic in the template (no Jinja math for totals/grades).
- Do **not** confuse **official SMR** with **student marks list** export (`render_student_marks_list_docx` — separate simplified DOCX).
- Do **not** duplicate `grade_count_a` across columns (see `scripts/patch_student_marks_docx_template.py`).

---

## Files inspected

- `apps/final_results/reporting.py`
- `apps/final_results/smr_insights.py`
- `apps/final_results/student_marks_list_docx.py`
- `apps/final_results/docx_exports.py`
- `apps/final_results/grade_justification.py`
- `apps/final_results/student_exam_status.py`
- `apps/final_results/calculations.py` (active components, readiness)
- `apps/final_results/charts.py`
- `apps/final_results/views.py` (offering detail + export)
- `apps/final_results/models.py` (referenced via offering fields)
- `templates/final_results/partials/offering_student_marks_report.html`
- `templates/final_results/partials/chart_component_averages.html`
- `templates/final_results/offering_detail.html`
- `scripts/patch_student_marks_docx_template.py`
- `tests/test_final_results_report_sheet.py`
- `tests/test_final_results_exports.py`
- `tests/test_final_results_phase2b.py`
- `tests/test_final_results_calculations.py`
- `docs/ai/phase_reports/CGA_OFFICIAL_SMR_TEMPLATE_INTAKE.md`
- `docs/ai/phase_reports/CGA_STUDENT_MARKS_REPORT_INSIGHT_PLACEHOLDER_CONTRACT.md`

---

## Recommended next implementation phase

**CGA-SMR-DOCX-2 — Wire full SMR table + component chart into docx context**

1. Add `smr_student_marks_rows` projection from `build_student_marks_report_marks_table` (named keys, not only `cells`).
2. Flatten marks-summary header fields into docx (or `smr_*` alias dict).
3. Add `render_component_averages_bar_chart_png` + inject `smr_component_averages_chart` in `render_student_marks_report_docx`.
4. Place placeholders in HoU-approved `student_marks_report_official.docx`.
5. Targeted tests: context keys present, DOCX renders without unresolved placeholders, component chart skipped when `has_data` is false.

Do **not** run full suite until template placement is confirmed with Nabil/HoU sample.
