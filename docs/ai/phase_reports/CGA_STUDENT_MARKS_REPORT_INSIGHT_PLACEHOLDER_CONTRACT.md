# CGA-S3A - Student Marks Report Insight and Placeholder Contract

Status: **Contract only.** No product code, migrations, DOCX templates, or workflow behavior changed.

Scope: design the next Course Grade Analysis Student Marks Report (SMR) so the offering page and official DOCX can share one context and remain aligned with strict calculated marks readiness from CGA-S2.

Out of scope for S3A:
- Product code changes.
- Model or data migrations.
- DOCX template edits.
- Approval workflow redesign.
- CIMS verification changes.
- Full test-suite execution.

---

## 1. Current Report Source Of Truth

### Canonical calculation helper

`calculate_offering_results(offering)` in `apps/final_results/calculations.py` is the authoritative per-student marks calculation.

It returns `ComputedResultRow` objects with:
- `roster_entry`
- `theory_subtotal`
- `lab_total`
- `final_total`
- `final_grade`
- `is_ready`
- `readiness_label`
- `missing_components`

### Complete rows

A row is complete when `ComputedResultRow.is_ready` is `True`.

That means all active required theory components and all active required lab components are present for that roster entry.

Active theory components come from `get_active_theory_components(scheme)`:
- `Test 1/Assignment`
- `Mid`
- `Test 2/Assignment`
- `Final Exam`

Active lab requirements come from `_lab_config(scheme)`:
- lab activity slots, when activity is enabled
- lab mid assessment, when enabled
- lab final assessment, when enabled

### Incomplete rows

A row is incomplete when `ComputedResultRow.missing_components` is not empty.

Current missing component labels include:
- Theory: `Test 1/Assignment`, `Mid`, `Test 2/Assignment`, `Final Exam`
- Lab: `Activity 1`, `Activity 2`, ..., `Lab Mid Assessment`, `Lab Final Assessment`

`summarize_offering_marks_readiness(offering, result_rows)` groups those missing components into:
- `theory_missing_components`
- `lab_missing_components`
- `theory_ready`
- `lab_ready`
- `all_ready`
- `ready_count`
- `incomplete_count`

### Final total and grade

For a ready row:
- `theory_subtotal` is the sum of active entered theory marks.
- `lab_total` is the rounded lab total.
- `final_total` is `theory_subtotal + lab_total`, rounded with `ROUND_HALF_UP` to 2 decimals.
- `final_grade` is assigned from `GRADE_BANDS`.

For an incomplete row:
- `final_total` is `None`.
- `final_grade` is `-`/em dash in display contexts.
- Student Marks Report total/grade must display `-` and must not silently compute a partial grade.

### Lab total rule

Lab activities are averaged across required activity slots, then added to lab mid/final subcomponents when enabled.

Lab total can be `0.00` only when all required lab components are present and valid. Missing required lab components must display `-`, not `0.00`.

### Grade distribution

`summarize_result_distribution(result_rows)` excludes incomplete rows:
- `ready_count` is the number of rows counted in distribution.
- `incomplete_count` is `roster_count - ready_count`.
- `grade_counts` includes only ready rows.

Current Student Marks Report distribution (`build_student_marks_report_marks_table`) also counts only `computed.is_ready` rows.

### Student status totals

`derive_student_exam_status_totals(offering)` in `apps/final_results/student_exam_status.py` derives status counts from roster entries and `FinalResultsTheoryMark.exam_status`.

It returns:
- `registered_students`
- `took_final_exam`
- `withdrawn`
- `debarred`
- `missed_final`
- `cheating_cases`
- `by_status`

Roster entries without theory marks default to "took final exam" because blank theory rows are normally created when the roster is prepared.

---

## 2. Proposed On-Page Student Marks Report Structure

The Student Marks Report should stay on the offering page as one collapsed card, but its internal structure should become insight-led. The existing standalone Mid Analysis card must remain outside the SMR.

### A. Report Summary Cards

Use compact native Companion cards.

Cards:
- Registered students
- Complete marks
- Incomplete marks
- Took final exam
- Missed final
- Withdrawn
- Debarred
- Cheating cases
- Pass rate
- Fail rate
- A/A- rate
- Class average
- Median mark
- Highest mark
- Lowest mark

Rules:
- Completion cards use strict `ComputedResultRow.is_ready`.
- Pass/fail/A-rate/statistics use complete rows only.
- If no complete rows exist, rates/statistics display `-`.

### B. Course / Offering Details

Keep the current detail-grid style, but normalize keys for page and DOCX.

Fields:
- Unit
- Department
- Specialization
- Course code/title
- Section
- Semester/year
- Course type
- Theory/lab weight
- Coordinator
- Lecturers
- Academic period
- Mid exam date
- Final exam date

### C. Completion / Missing Marks Insight

Show a concise completion panel before the student table.

Metrics:
- Students ready
- Students incomplete
- Missing theory count
- Missing lab count
- Most common missing components

Table:
- Student ID
- Student name
- Section
- Missing theory components
- Missing lab components
- Overall readiness

Rules:
- Use `missing_components` from `ComputedResultRow`.
- Split theory/lab using active theory labels from the persisted scheme.
- Do not duplicate calculation logic in templates.

### D. Student Marks Table

Columns:
- S No
- Section
- Student ID
- Student Name
- Test 1 / Assignment
- Mid
- Final Exam
- Lab Total
- Total
- Grade
- Status / readiness
- Missing required marks

Rules:
- Columns remain scheme-driven. Disabled components can be omitted or shown as `-` depending on the official layout decision.
- Incomplete rows show `-` for Total and Grade.
- Lab Total shows `-` when required lab marks are incomplete.
- Readiness and missing marks must visually agree with the Results Readiness table.

### E. Grade Distribution

Include:
- Grade counts
- Grade percentages
- Bar chart
- Donut/pie chart
- Note when incomplete rows are excluded

Rules:
- Count only complete rows.
- If incomplete rows exist, show: `Grade distribution is based on students with complete marks.`
- If no complete rows exist, show: `Complete all required marks before using the final grade distribution for approval.`

### F. Pass/Fail Insight

Include:
- Pass count
- Fail count
- Pass rate
- Fail rate
- Pass/fail donut chart

Rules:
- Use complete rows only.
- Pass grade should use `offering.course.pass_grade`, defaulting to `C`.
- Align with grade justification fail-rate logic.

### G. Student Status Insight

Include:
- Took final exam
- Absent/missed final
- Withdrawn
- Debarred
- Cheating case
- Status pie/donut chart

Rules:
- Use `derive_student_exam_status_totals(offering)`.
- This is independent from marks completeness.

### H. Component Performance Insight

Include:
- Test 1 average
- Mid average
- Final exam average
- Lab average
- Component average bar chart

Rules:
- Average each active component over students with a valid mark for that component.
- Include `included_count` per component so staff can see whether an average is based on partial data.
- Component averages do not override strict final readiness.

### I. Mark Bands / Distribution

Suggested bands:
- 90-100
- 80-89
- 70-79
- 60-69
- 50-59
- Below 50
- Incomplete

Include:
- Histogram/bar chart
- Table with band, count, percent

Rules:
- Bands 90-100 through Below 50 use complete rows.
- Incomplete is a separate band using `incomplete_count`.
- Percent denominator should be documented in the context. Recommendation: use total roster count so incomplete is visible in the same distribution.

### J. Existing Mid Analysis

Keep Mid Analysis as its own standalone offering-page section, outside Student Marks Report.

S3B should not move it back into SMR.

Export recommendation:
- Do not include the full Mid Analysis in the official SMR by default.
- Add optional summary keys only if HoU confirms the official report should include mid-specific distribution.
- Candidate optional keys: `mid_analysis_rows`, `mid_analysis_chart`, `mid_exam_date`, `mid_max_mark`, `mid_students_included`.

---

## 3. Chart Inventory

| Chart name | Chart type | Data source | Includes incomplete rows? | Page placement | DOCX placeholder name | Fallback behavior |
|---|---|---|---|---|---|---|
| Grade distribution bar chart | Bar | `grade_distribution_rows` from complete `ComputedResultRow` grades | No | Grade distribution | `grade_distribution_bar_chart` | Empty image/string and "No complete marks yet" note |
| Grade distribution donut chart | Donut/pie | Same as grade distribution rows | No | Grade distribution | `grade_distribution_donut_chart` | Empty image/string |
| Pass/fail donut chart | Donut/pie | Complete rows + pass grade | No | Pass/fail insight | `pass_fail_donut_chart` | Empty image/string when no complete rows |
| Student status donut chart | Donut/pie | `derive_student_exam_status_totals(offering)` | Yes, all roster rows by exam status | Student status insight | `student_status_donut_chart` | Empty image/string when no roster |
| Component average bar chart | Bar | Active theory marks + strict lab totals where lab complete | Partial component data allowed | Component performance insight | `component_average_bar_chart` | Empty image/string when no component marks |
| Mark band histogram chart | Bar/histogram | Complete final totals plus incomplete band | Yes, incomplete as its own band | Mark bands / distribution | `mark_band_histogram_chart` | Empty image/string when no roster |
| Missing marks bar chart | Bar | Missing component counts from `missing_components` | Yes, incomplete rows only | Completion / missing marks insight | `missing_marks_bar_chart` | Empty image/string when no missing marks |

Implementation note:
- Current `apps/final_results/charts.py` only renders grade distribution bar charts and stacks PNGs.
- S3B can implement page charts first with existing HTML/CSS bar partials where practical.
- S3C/S3D can add Pillow chart helpers for donut/histogram if DOCX image output is approved.

---

## 4. Table Inventory

| Table name | Row source | Columns | Page placement | DOCX placeholder / repeating row name |
|---|---|---|---|---|
| `student_marks_rows` | `ComputedResultRow` joined to theory/lab display values | S No, Section, Student ID, Student Name, Test 1 / Assignment, Mid, Final Exam, Lab Total, Total, Grade, Status, Missing required marks | Student marks table | `{% for row in student_marks_rows %}` |
| `grade_distribution_rows` | Complete rows grouped by grade | Grade, Count, Percent | Grade distribution | `{% for row in grade_distribution_rows %}` |
| `student_status_rows` | `derive_student_exam_status_totals()` | Status, Count, Percent | Student status insight | `{% for row in student_status_rows %}` |
| `component_summary_rows` | Active scheme components + mark aggregates | Component, Max mark, Average, Median, Included students, Missing students | Component performance insight | `{% for row in component_summary_rows %}` |
| `missing_marks_rows` | Incomplete `ComputedResultRow` rows | Section, Student ID, Student Name, Missing theory, Missing lab, Missing count | Completion / missing marks insight | `{% for row in missing_marks_rows %}` |
| `mark_band_rows` | Complete final totals + incomplete band | Band, Count, Percent | Mark bands / distribution | `{% for row in mark_band_rows %}` |
| `report_summary_rows` | Summary metric key/value pairs | Metric, Value, Note | Report summary / optional DOCX compact summary | `{% for row in report_summary_rows %}` |

---

## 5. Official DOCX Placeholder Contract

Legend:
- Required means the context must always include the key.
- Optional means the context must include the key but may render as `-` or empty string.
- Text/table/chart means expected DOCX usage.

### Course / offering placeholders

| Placeholder name | Meaning | Source helper/model | Example value | Required/optional | Type | Notes |
|---|---|---|---|---|---|---|
| `branch_campus` | Delivery campus | `offering_delivery_branch(offering)` / `offering.branch` | Muscat | Required | Text | Existing docx key |
| `unit` | Unit | `offering.course.unit` / `report_metadata_values` | Engineering Computing | Required | Text | New normalized alias; keep `unit_of_engineering` for legacy |
| `department` | Department | `offering.course.department` | Engineering | Optional | Text | Existing docx key |
| `specialization` | Specialization | `offering.course.specialization` | Software | Optional | Text | Existing header value |
| `course_code` | Course code | `offering.course.code` | EGCO6004 | Required | Text | Existing docx key |
| `course_title` | Course title | `offering.course.title` | Report Course | Required | Text | Existing docx key |
| `section` | Section label(s) | `_section_label(offering)` | 1, 2 | Required | Text | New normalized alias; keep `section_label` for legacy |
| `semester_label` | Semester label | `report_metadata_values` | 2-Spring | Required | Text | New normalized alias; keep `semester_label_display` |
| `academic_year` | Academic year | `offering.academic_year` | 2025-26 | Required | Text | New normalized alias; keep `academic_year_display` |
| `course_type` | Course type label | persisted assessment scheme | Type 4 | Required | Text | Existing page header value |
| `theory_weight` | Theory total weight | scheme components | 100 | Required | Text | New normalized alias |
| `lab_weight` | Lab total weight | scheme lab item | 30 | Required | Text | New normalized alias |
| `coordinator_name` | Course coordinator | `get_course_coordinator_display_name(offering)` | Rana Lecturer | Required | Text | New alias |
| `lecturer_names` | Course lecturers | `get_course_lecturer_names_display(offering)` | Rana Lecturer | Required | Text | New alias |
| `academic_period` | Academic period text | `report_metadata_values` | Feb-2026 to Jul-2026 | Optional | Text | New alias |
| `mid_exam_date` | Mid exam date | `offering.mid_exam_date` | 2026-03-10 | Optional | Text | Existing report metadata |
| `final_exam_date` | Final exam date | `offering.final_exam_date` | 2026-05-14 | Optional | Text | Existing merged header |

### Summary placeholders

| Placeholder name | Meaning | Source helper/model | Example value | Required/optional | Type | Notes |
|---|---|---|---|---|---|---|
| `registered_students` | Roster count | `derive_student_exam_status_totals` | 30 | Required | Text | Alias for existing `registered_students_start_sem` |
| `complete_marks_count` | Ready rows | `summarize_offering_marks_readiness.ready_count` | 28 | Required | Text | Strict readiness |
| `incomplete_marks_count` | Incomplete rows | `summarize_offering_marks_readiness.incomplete_count` | 2 | Required | Text | Strict readiness |
| `took_final_exam_count` | Took final exam | `derive_student_exam_status_totals` | 28 | Required | Text | Alias for `took_final_count` |
| `missed_final_count` | Missed final/absent | `derive_student_exam_status_totals` | 1 | Required | Text | Existing key |
| `withdrawn_count` | Withdrawn students | `derive_student_exam_status_totals` | 1 | Required | Text | Alias for `withdrawals_count` |
| `debarred_count` | Debarred students | `derive_student_exam_status_totals` | 0 | Required | Text | Existing key |
| `cheating_cases_count` | Cheating cases | `derive_student_exam_status_totals` | 0 | Required | Text | Existing key |
| `pass_count` | Complete rows at/above pass grade | strict result rows + pass grade | 25 | Required | Text | New |
| `fail_count` | Complete rows below pass grade | strict result rows + pass grade | 3 | Required | Text | New |
| `pass_rate` | Pass percent | `pass_count / complete_marks_count` | 89% | Required | Text | `-` when no complete rows |
| `fail_rate` | Fail percent | `fail_count / complete_marks_count` | 11% | Required | Text | `-` when no complete rows |
| `a_grade_rate` | A/A- percent | strict grade counts | 18% | Required | Text | User requested A/A- rate; grade justification still uses exact A unless changed separately |
| `class_average` | Average final total | complete `final_total` values | 74.25 | Required | Text | `-` when no complete rows |
| `class_median` | Median final total | complete `final_total` values | 73.50 | Required | Text | `-` when no complete rows |
| `highest_mark` | Highest final total | complete rows | 96.00 | Required | Text | `-` when no complete rows |
| `lowest_mark` | Lowest final total | complete rows | 42.00 | Required | Text | `-` when no complete rows |

### Table placeholders

| Placeholder name | Meaning | Source helper/model | Example value | Required/optional | Type | Notes |
|---|---|---|---|---|---|---|
| `student_marks_rows` | Per-student marks table | shared insight context from `ComputedResultRow` | list | Required | Table | Include readiness and missing required marks |
| `grade_distribution_rows` | Detailed grade counts | strict distribution rows | list | Required | Table | Complete rows only |
| `student_status_rows` | Exam status totals | `derive_student_exam_status_totals` | list | Required | Table | All roster rows by status |
| `component_summary_rows` | Component averages | active scheme + entered component marks | list | Required | Table | Include included/missing counts |
| `missing_marks_rows` | Students with incomplete marks | incomplete result rows | list | Required | Table | Empty list if all ready |
| `mark_band_rows` | Mark histogram rows | complete final totals + incomplete band | list | Required | Table | Total roster denominator recommended |
| `report_summary_rows` | Compact summary key/value rows | insight summary metrics | list | Optional | Table | Useful if DOCX layout prefers table cards |

### Chart placeholders

| Placeholder name | Meaning | Source helper/model | Example value | Required/optional | Type | Notes |
|---|---|---|---|---|---|---|
| `grade_distribution_bar_chart` | Detailed grade distribution bar chart | `grade_distribution_rows` | InlineImage | Optional | Chart | New canonical chart key |
| `grade_distribution_donut_chart` | Detailed grade distribution donut | `grade_distribution_rows` | InlineImage | Optional | Chart | Requires new chart helper |
| `pass_fail_donut_chart` | Pass/fail split | pass/fail metrics | InlineImage | Optional | Chart | Requires new chart helper |
| `student_status_donut_chart` | Student status split | `student_status_rows` | InlineImage | Optional | Chart | Requires new chart helper |
| `component_average_bar_chart` | Component averages | `component_summary_rows` | InlineImage | Optional | Chart | Could reuse bar renderer with generalized labels |
| `mark_band_histogram_chart` | Mark bands | `mark_band_rows` | InlineImage | Optional | Chart | Requires histogram/bar helper |
| `missing_marks_bar_chart` | Missing component frequency | missing component counts | InlineImage | Optional | Chart | Empty when all ready |
| `grade_distribution_chart` | Legacy combined grade chart | current docx renderer | InlineImage | Optional | Chart | Keep for legacy template compatibility |

### Footer placeholders from R5B

| Placeholder name | Meaning | Source helper/model | Example value | Required/optional | Type | Notes |
|---|---|---|---|---|---|---|
| `footer_institution_code` | Institution token | `build_official_smr_footer_context` | UTAS | Required | Text | Existing |
| `footer_branch_code` | Branch token | branch mapping | MCT | Required | Text | Existing |
| `footer_unit_code` | Unit/faculty token | footer builder | APS | Required | Text | Existing but token grammar needs HoU confirmation |
| `footer_department_code` | Department/program token | footer builder | ApChe | Required | Text | Existing but source mapping needs confirmation |
| `footer_course_code` | Course token | `offering.course.code` | EGCO6004 | Required | Text | Existing |
| `footer_report_code` | Report token | footer builder | CGR | Required | Text | Existing |
| `footer_semester_code` | Semester token | footer builder | Sem2 | Required | Text | Existing |
| `footer_academic_year` | Academic year token | `offering.academic_year` | AY2025-2026 | Required | Text | Existing |
| `footer_effective_date` | Effective date text | footer builder | SPRING AY 2025-2026 | Required | Text | Existing |
| `footer_generated_date` | Generated/printed date | `timezone.localdate()` | 2026-06-28 | Required | Text | Existing |
| `footer_document_code` | Full document code | composed footer tokens | UTAS_MCT_APS_ApChe_EGCO6004_CGR_Sem2_AY2025-2026 | Required | Text | Existing |
| `footer_full_text` | Complete footer line | footer builder | UTAS_MCT... Effective Date: ... | Required | Text | Existing |

### Approval / signature placeholders

| Placeholder name | Meaning | Source helper/model | Example value | Required/optional | Type | Notes |
|---|---|---|---|---|---|---|
| `course_coordinator_name` | Course coordinator display | `get_course_coordinator_display_name` / signature context | Rana Lecturer | Required | Text | Header/person field |
| `course_coordinator_signed_at` | Coordinator signed timestamp | `offering.lecturer_signed_at` | 2026-06-28 08:10 | Optional | Text | New alias; keep `lecturer_signature_date` |
| `program_coordinator_name` | Program Coordinator name | `offering.pc_signed_by` | Paula Coordinator | Optional | Text | New alias; keep `pc_signature_name` |
| `program_coordinator_signed_at` | PC signed timestamp | `offering.pc_signed_at` | 2026-06-28 08:15 | Optional | Text | New alias |
| `head_of_unit_name` | HoU name | `offering.hou_approved_by` | Head of Unit | Optional | Text | New alias; keep `hou_signature_name` |
| `head_of_unit_signed_at` | HoU signed timestamp | `offering.hou_approved_at` | 2026-06-28 08:20 | Optional | Text | New alias |
| `legacy_ac_verifier_name` | Legacy AC verifier name | `offering.ac_verified_by` | AC Verifier | Optional | Text | Legacy/conditional only |
| `legacy_ac_verifier_signed_at` | Legacy AC verifier timestamp | `offering.ac_verified_at` | 2026-06-28 08:12 | Optional | Text | Legacy/conditional only |
| `show_ac_verifier_block` | Whether to render legacy AC block | `has_legacy_ac_verifier_stage(offering)` | false | Required | Text/control | Direct-to-PC rows should not treat AC verifier as active |

Important AC verifier rule:
- AC verifier is legacy/conditional only after CGA-R6B/direct-to-PC changes.
- New direct-to-PC rows must not treat AC verifier as active.
- Do not remove legacy AC placeholders yet; keep them blank/conditional.

---

## 6. Report Context Architecture

Recommended shared helper:

```python
def build_student_marks_report_insight_context(offering) -> dict:
    ...
```

This helper should feed:
- Offering page Student Marks Report section.
- Official Student Marks Report DOCX export.
- Future placeholder rendering.

### Recommended context shape

```python
{
    "course": {...},
    "summary": {...},
    "readiness": {...},
    "student_marks": {
        "columns": [...],
        "rows": [...],
    },
    "grade_distribution": {
        "rows": [...],
        "number_of_grades": {...},
        "note": "...",
    },
    "pass_fail": {...},
    "student_status": {
        "rows": [...],
        "totals": {...},
    },
    "component_summary": {
        "rows": [...],
    },
    "missing_marks": {
        "rows": [...],
        "component_counts": [...],
    },
    "mark_bands": {
        "rows": [...],
    },
    "charts": {
        "grade_distribution_bar_chart": "",
        "grade_distribution_donut_chart": "",
        "pass_fail_donut_chart": "",
        "student_status_donut_chart": "",
        "component_average_bar_chart": "",
        "mark_band_histogram_chart": "",
        "missing_marks_bar_chart": "",
    },
    "docx": {...}
}
```

### Architecture rules

- Call `calculate_offering_results(offering)` once.
- Reuse returned rows for every marks, readiness, distribution, and statistics section.
- Use `summarize_offering_marks_readiness(offering, result_rows)` for completeness metrics.
- Use `summarize_result_distribution(result_rows)` or equivalent strict distribution derived from ready rows only.
- Use `derive_student_exam_status_totals(offering)` for student status insight.
- Incomplete rows must display `-` for final total/grade.
- Grade distribution must exclude incomplete rows.
- Templates should render context values only; no calculations in templates.
- DOCX context should be a flattened projection of the same shared context, not a separate calculation path.

### Relationship to current helpers

Current helper | S3B recommendation
---|---
`build_student_marks_report_context(offering)` | Keep as compatibility wrapper, internally call new insight context.
`build_student_marks_report_marks_table(offering)` | Either move into the new helper or make it a projection of `student_marks.rows`.
`build_theory_marks_report_context(offering)` | Keep for current page compatibility until S3B replaces the SMR internals.
`build_official_student_marks_rows_for_docx(offering)` | Replace with/shared projection from `student_marks_rows`.
`compute_saved_percentage_grade()` | Do not use for official readiness/SMR totals; keep only for legacy/partial preview paths if still needed.

---

## 7. DOCX Template Strategy

Current runtime template path:
- `media/final_results/merged_report.docx.docx`

Current status:
- Treat as legacy runtime template.
- Keep compatibility until a new official template is approved and deployed.
- Existing intake (`CGA_OFFICIAL_SMR_TEMPLATE_INTAKE.md`) documents that it contains the title, grade chart placeholder, summary tables, grade counts, and signature blocks, but lacks the final requested student marks table/footer layout.

Recommended canonical template path:
- `media/final_results/student_marks_report_official.docx`

Strategy:
- S3A: no template edits.
- S3B: no template edits; build shared context and on-page insights.
- S3C: wire official DOCX context to the shared insight context while preserving the legacy template fallback.
- S3D: place placeholders/charts/tables in the official DOCX template after HoU visual/sample approval.

HoU sample/template need:
- Still needed for final visual layout.
- Must confirm section order, logos, fonts, footer grammar, table column order, chart placement, and conditional legacy AC block.

Chart placeholder strategy:
- DOCX chart placeholders should be normal docxtpl image placeholders.
- Renderer should inject `InlineImage` values only when source data exists.
- Template should guard optional charts with `{% if chart_key %}` blocks where possible.
- Keep legacy `grade_distribution_chart` until the current runtime template is retired.

Repeating table strategy:
- Use docxtpl row loops:
  - `{% for row in student_marks_rows %}`
  - `{% for row in grade_distribution_rows %}`
  - `{% for row in missing_marks_rows %}`
- Keep column names stable in context even if a template chooses not to display all columns.
- For dynamic scheme-driven student mark columns, prefer normalized row keys over positional `cells` for DOCX readability.

---

## 8. Recommended Implementation Phases

### CGA-S3B

Implement the shared insight context helper and update the on-page Student Marks Report.

Scope:
- Add `build_student_marks_report_insight_context(offering)`.
- Use strict calculated rows as the only source for readiness, totals, distribution, and insight stats.
- Add on-page summary cards, missing marks insight, pass/fail insight, student status insight, component summary, and mark bands.
- Use existing Companion card/table/badge styles.
- Use existing chart support where practical; HTML/CSS bars are acceptable for page-only charts.
- Do not edit DOCX templates.
- Do not change approval workflow.

### CGA-S3C

Wire official DOCX context to the shared insight context.

Scope:
- Flatten shared insight context into official DOCX placeholder keys.
- Add tests for all required placeholder keys.
- Preserve legacy `merged_report.docx.docx` fallback.
- Preserve legacy AC placeholders as conditional/blank for direct-to-PC rows.
- No visual template edits unless explicitly approved.

### CGA-S3D

DOCX template placement and visual finalization.

Scope:
- Requires HoU visual/sample approval.
- Place footer, charts, student marks table, summary tables, and conditional legacy AC block.
- Confirm final chart/table order.
- Add rendered DOCX tests for no unresolved placeholders and expected table/chart parts.

---

## 9. Tests Needed For S3B/S3C

### S3B tests

- Summary metrics are correct for all-ready, partially incomplete, and no-complete-row offerings.
- Incomplete rows are excluded from grade distribution.
- Incomplete rows are included in missing marks insight.
- Pass/fail counts and rates are correct against catalog pass grade.
- A/A- rate is correct.
- Class average, median, highest, and lowest use complete rows only.
- Component averages are correct and expose included/missing counts.
- Mark bands count complete rows and incomplete band correctly.
- Charts or chart data are generated safely when there is no data.
- Page renders all insight sections using existing UTAS Companion style.
- Existing Mid Analysis remains standalone and outside SMR.
- Branch/section access behavior is unchanged.

### S3C tests

- DOCX context includes all required placeholder keys.
- DOCX context table lists are present even when empty.
- Official export still handles missing template safely.
- Legacy runtime template fallback still works.
- Direct-to-PC context hides AC verifier block.
- Legacy AC context keeps AC verifier placeholders.
- Chart placeholders are empty/safe when no data exists.
- Student marks rows display `-` for incomplete final total/grade.
- Grade distribution placeholders count complete rows only.
- Footer placeholder keys are present.

---

## 10. First Implementation Prompt - CGA-S3B

Use this prompt only after S3A is accepted.

```text
CGA-S3B: Implement shared Student Marks Report insight context and on-page insights.

Do not create migrations.
Do not change approval workflow, approval actors, approval statuses, CIMS verification, or official DOCX templates.
Do not run the full suite.

Context:
CGA-S1/S2 stabilized CGA layout and strict readiness. S3A created:
docs/ai/phase_reports/CGA_STUDENT_MARKS_REPORT_INSIGHT_PLACEHOLDER_CONTRACT.md

Goal:
Implement build_student_marks_report_insight_context(offering) and update the on-page Student Marks Report to use it.

Inspect first:
- apps/final_results/calculations.py
- apps/final_results/reporting.py
- apps/final_results/charts.py
- templates/final_results/partials/offering_student_marks_report.html
- templates/final_results/offering_detail.html
- tests/test_final_results_report_sheet.py
- tests/test_final_results_calculations.py
- tests/test_final_results_exports.py

Scope:
1. Add build_student_marks_report_insight_context(offering) in apps/final_results/reporting.py.
2. The helper must call calculate_offering_results(offering) once and reuse those rows for:
   - summary metrics
   - complete/incomplete counts
   - missing marks insight
   - student marks rows
   - grade distribution
   - pass/fail metrics
   - student status insight
   - component averages
   - mark bands
3. Keep build_student_marks_report_context(offering) as a compatibility wrapper/projection where possible.
4. Update the offering-page Student Marks Report partial to render:
   - summary cards
   - course/offering details
   - completion/missing marks insight
   - student marks table with readiness and missing marks
   - grade distribution
   - pass/fail insight
   - student status insight
   - component performance insight
   - mark bands
5. Keep Mid Analysis standalone outside Student Marks Report.
6. Do not edit official DOCX templates.
7. Do not change student-facing marks list export behavior except where it naturally consumes the same strict context.

Tests:
Add/update targeted tests for:
- summary metrics correct
- incomplete rows excluded from grade distribution
- incomplete rows included in missing marks insight
- pass/fail counts correct
- component averages correct
- mark bands correct
- page renders insight sections
- Mid Analysis remains standalone
- branch/section access unchanged

Run:
docker compose exec web python manage.py check
docker compose exec web python manage.py test tests.test_final_results_calculations tests.test_final_results_report_sheet tests.test_final_results_exports tests.test_final_results_branch_scope tests.test_final_results_section_contributions --noinput

Do not run:
docker compose exec web python manage.py test --noinput

Stop and report if:
- strict readiness cannot be reused without duplicating calculation logic
- official DOCX context would require immediate template edits
- branch/section permissions would be affected
- a migration appears necessary

Final report:
1. Files changed
2. Migrations created
3. Product behavior changed
4. Shared insight context implemented
5. On-page report sections added
6. Tests/commands run
7. Remaining risks / next phase
```

---

## 11. Blockers Needing Nabil / HoU Input

1. **HoU official visual sample/template**
   - Needed before S3D.
   - Must confirm final layout, section order, logo/header/footer placement, table column order, fonts, and chart placement.

2. **Footer token grammar**
   - Existing footer helper has provisional token support.
   - HoU must confirm exact `APS` / department-program code mapping and effective-date grammar.

3. **DOCX chart set**
   - Need approval on whether the official report should include all recommended charts or only selected ones.
   - Donut/pie/histogram images require new chart helpers.

4. **Mid Analysis export**
   - Need decision on whether mid-analysis summary should appear in official SMR or remain page-only.

5. **Legacy AC verifier block**
   - Keep conditional placeholders now.
   - Confirm final removal timing only when R6/R6B cleanup is approved.

6. **Official template path**
   - Recommendation is `media/final_results/student_marks_report_official.docx`.
   - Keep `media/final_results/merged_report.docx.docx` as legacy fallback until the new template is approved and deployed.
