# CGA-R5A — Official Student Marks Report DOCX: Template Intake & Placeholder Map

Status: **Intake only.** No product code, templates, migrations, or workflow changed.
Scope: prepare for the official **Student Marks Report (SMR)** DOCX redesign (CGA-R5B).
This is the **official department report**, distinct from the simple **student-facing marks list** added in CGA-R4.

> **Current runtime template found? YES.**
> Nabil confirmed the current template exists at `media/final_results/merged_report.docx.docx`
> (gitignored/runtime media path, not returned by the repo glob).
> It is a valid DOCX and was inspected for placeholders/tables. It appears to be the **current working
> official template**, not yet the HoU/Applied Science redesign sample with the requested footer style.
> The **visual redesign is still blocked** until HoU provides the target sample/template, but R5B can
> safely preserve backward compatibility with this current runtime template.

---

## 1. Current official export behavior

| Aspect | Current state |
|--------|---------------|
| **Endpoint** | `final_results_export_merged_report_docx` → `apps/final_results/views.py` (`/final-results/offering/<pk>/export/merged-report-docx/`) |
| **Button** | “Download Student Marks Report (DOCX)” in `templates/final_results/partials/offering_student_marks_report.html` (bottom of consolidated SMR card) |
| **Current template path** | `MEDIA_ROOT/final_results/merged_report.docx.docx` (hardcoded in the view via `Path(settings.MEDIA_ROOT) / "final_results" / "merged_report.docx.docx"`) |
| **Renderer** | `render_student_marks_report_docx()` in `apps/final_results/docx_exports.py` — **docxtpl** (`DocxTemplate`) based |
| **Context builder** | `build_student_marks_report_context(offering)["docx"]` in `apps/final_results/reporting.py` |
| **Charts/images** | Renderer builds a **combined grade-distribution bar chart PNG** (detailed + grouped, stacked) via `apps/final_results/charts.py` (`render_grade_distribution_bar_chart_png`, `stack_pngs_vertically`) and injects it as a docxtpl `InlineImage` keyed `grade_distribution_chart` **only when** both `grade_distribution_rows_detailed` and `grade_distribution_rows_grouped` are present. Charts use **Pillow only** (no matplotlib). |
| **Signature placeholders** | `_attach_signature_images()` injects `InlineImage` for `lecturer_signature_image`, `ac_verifier_signature_image`, `pc_signature_image`, `hou_signature_image` from offering `ImageField`s. Missing signatures render as **empty string** (no reserved image box). Name/date/role text placeholders also provided (see §3). |
| **Footer behavior** | **None currently.** No footer text is generated in the view or renderer. Any footer in output would come solely from the static template file. There is **no placeholder-driven footer** today. |
| **Missing-template behavior** | `render_student_marks_report_docx()` raises `FileNotFoundError` if `template_path` does not exist. The view does **not** catch it, so a request would currently **500** if the runtime template is absent. The test `test_student_marks_report_docx_grade_counts_match_context` **skips** when the template is missing. **→ R5B must add graceful missing-template handling in the view.** |
| **Artifact** | Official DOCX export is **not** currently stored as an `Artifact` (unlike the CSV/HTML/student-list exports which call `_store_export_artifact`). Filename: `STUDENT_MARKS_REPORT_<code>_<year>_<semester>.docx`. |

### Dependencies (already in `requirements.txt`)
- `python-docx>=1.0`
- `docxtpl>=0.16`
- `Pillow` (via `PIL` import in `charts.py`)

### Current runtime template inspection

File inspected: `media/final_results/merged_report.docx.docx`  
Size: ~89 KB  
Structure: **11 paragraphs, 7 tables, 1 section, no footer text**

The current template contains:

- Title paragraph: `STUDENT MARKS REPORT`
- Chart placeholder paragraph: `{{ grade_distribution_chart }}`
- Table 1: course code/title, coordinator/lecturer, final exam date, sections, registration/status totals, GPA
- Table 2: assessment breakdown (`test1_weight`, `test2_weight`, `mid_exam_weight`, `practical_work_weight`, `final_exam_weight`, `total_weight`)
- Table 3: CLOs covered, withdrawal %, pass grade, cheating cases
- Table 4: observations
- Table 5: recommendations
- Table 6: grade counts and grade percentages for A through FW
- Table 7: signature/date blocks for Course Coordinator, Assessment Committee Verifier, Program Coordinator, and HoU

Important current-template gaps for R5B:

- It has **no student marks repeating table**.
- It has **no footer content** and no footer placeholders.
- It has **no explicit branch/campus, unit, department, section, semester, or academic-year display fields** beyond the available summary/status fields.
- It includes the **AC verifier signature block**, so R5B must keep it or render it conditionally until CGA-R6.

---

## 2. Official report redesign scope requested by HoU

The redesigned official SMR DOCX should include:

- **Course/offering details** — branch/campus, unit, department, course code, course title, section(s), semester, academic year, course type, theory/lab weighting.
- **Student list table** — per-student marks (official column set, to be confirmed against sample).
- **Calculated status totals** — registered, took final, withdrawn, debarred, missed final, cheating cases (truthful derived totals from CGA-R2).
- **Marks summary** — coordinator/lecturer names, weights, totals.
- **Grade distribution** — counts + percents per grade band (A…FW), “Number of Grades” table.
- **Useful charts/graphs** — grade-distribution bar chart(s) (reuse existing Pillow chart helper).
- **Observations / recommendations** — official narrative (export-only; hidden from offering page per R3).
- **Signature sections** — **official export only** (Course Coordinator, AC Verifier [legacy, see §4], Program Coordinator, Head of Unit).
- **Footer in HoU sample style**, e.g.:
  ```
  UTAS_MCT_APS_[ApChe]_[CourseCode]_CGR_Sem2_AY2025–2026    Effective Date: SPRING AY 2025–2026    6/14/2026
  ```
  → footer must be **placeholder-driven**, not hardcoded (see §6).

> **Exact column order, section ordering, fonts, logos, and the footer token grammar must be confirmed against the HoU/Applied Science sample.** Until then, layout is provisional.

---

## 3. Placeholder map

Legend: **Req** = Required / **Opt** = Optional. “Source” names the model field or helper that already produces the value (so R5B mostly wires existing context). All listed `docx` keys already exist in `build_student_marks_report_context(offering)["docx"]` unless marked **NEW (R5B)**.

### 3.1 Branch / institutional identity
| Placeholder | Meaning | Source model/helper | Example | Req/Opt | Notes |
|---|---|---|---|---|---|
| `branch_campus` | Delivery campus/branch | `offering.branch` / `offering_delivery_branch()` | `Muscat` | Req | **NEW (R5B)** wire into docx ctx; used in footer token (`MCT`) |
| `unit_of_engineering` | Unit | `report_metadata_defaults` → `offering.course.unit` | `Engineering Computing` | Req | already in `docx` header |
| `department` | Department | `offering.course.department` | `Applied Sciences` | Opt | fallback to unit when blank |
| `engineering_section` | Unit/dept label used in merged header | `build_merged_report_context.header.engineering_section` | `Engineering Computing` | Opt | existing merged key |

### 3.2 Course / offering details
| Placeholder | Meaning | Source | Example | Req/Opt | Notes |
|---|---|---|---|---|---|
| `course_code` | Course code | `offering.course.code` | `EGCO6004` | Req | in `docx` |
| `course_title` | Course title | `offering.course.title` | `Embedded Systems` | Req | in `docx` |
| `section_label` | Section(s) | `_section_label(offering)` | `1, 2` | Req | comma-joined distinct sections |
| `semester_label_display` | Semester label | `report_metadata_defaults` | `2-Spring` | Req | in `docx` |
| `academic_year_display` | Academic year | `offering.academic_year` | `2025-26` | Req | in `docx` |
| `semester_no_display` | Institutional semester no | `offering.course.semester_number` | `69` | Opt | in `docx` |
| `academic_period_text` | Human period | derived | `Feb-2026 to Jul-2026` | Opt | in `docx` |
| `course_level` | Level | `offering.course.course_level` | `Advanced Diploma` | Opt | in `docx` |
| `course_type` | CGA course type | scheme | `Type 4` | Req | header |

### 3.3 Assessment scheme (theory/lab components)
| Placeholder | Meaning | Source | Example | Req/Opt | Notes |
|---|---|---|---|---|---|
| `test1_weight` | Test 1 / assignment weight | `assessment_breakdown.test1_weight` | `15` | Opt | in `docx` |
| `test2_weight` | Test 2 weight | `assessment_breakdown.test2_weight` | `15` | Opt | in `docx` |
| `mid_exam_weight` | Mid weight | `assessment_breakdown.mid_exam_weight` | `20` | Opt | in `docx` |
| `final_exam_weight` | Final exam weight | `assessment_breakdown.final_exam_weight` | `50` | Opt | in `docx` |
| `practical_work_weight` | Lab/practical weight | `assessment_breakdown.practical_work_weight` | `0` | Opt | 0 when no lab |
| `total_weight` | Total | `assessment_breakdown.total_weight` | `100` | Opt | in `docx` |

### 3.4 People
| Placeholder | Meaning | Source | Example | Req/Opt | Notes |
|---|---|---|---|---|---|
| `course_coordinator_name` | Coordinator | `get_course_coordinator_display_name` | `Rana Lecturer` | Req | header |
| `course_lecturer_names` | Lecturer(s) | `get_course_lecturer_names_display` | `Rana Lecturer` | Req | header (multi-line) |

### 3.5 Calculated status totals (CGA-R2 derived, truthful)
| Placeholder | Meaning | Source | Example | Req/Opt | Notes |
|---|---|---|---|---|---|
| `registered_students_start_sem` | Registered | `student_status_totals.registered_students` | `30` | Req | merged header |
| `took_final_count` | Took final | `…took_final_exam` | `28` | Req | |
| `withdrawals_count` | Withdrawn | `…withdrawn` | `1` | Req | |
| `debarred_count` | Debarred (=FW) | `…debarred` | `1` | Req | |
| `missed_final_count` | Missed final | `…missed_final` | `0` | Req | |
| `cheating_cases_count` | Cheating cases | `…cheating_cases` | `0` | Req | |
| `withdrawal_percent` | Withdrawal % | derived | `3%` | Opt | |
| `number_of_sections` | Section count | derived | `2` | Opt | |
| `pass_grade` | Catalog pass grade | `offering.course.pass_grade` | `C` | Opt | |

### 3.6 Student marks rows (repeating table)
| Placeholder | Meaning | Source | Example | Req/Opt | Notes |
|---|---|---|---|---|---|
| `student_rows` | Loop of per-student rows | `build_student_marks_report_marks_table(offering)["rows"]` (+ `columns`) | list | Req | **NEW (R5B)**: expose the marks-table rows/columns into `docx` ctx for a docxtpl `{% for %}` table. Each row already has `cells` aligned to `columns`. Ordering: section → student_id → id (matches page + R4 export). |
| `distribution_columns` | Dynamic theory columns | `report_context.distribution_columns` | `Test-1, Mid Exam, …` | Opt | for “all marks distribution” style sheet |
| `report_rows` | Distribution-sheet rows | `build_report_style_context` rows | list | Opt | only if HoU sample uses the workbook-style sheet |

### 3.7 Grade distribution
| Placeholder | Meaning | Source | Example | Req/Opt | Notes |
|---|---|---|---|---|---|
| `grade_count_a` … `grade_count_fw` | Per-grade counts | `docx` flat keys | `5` | Req | 12 keys A…FW |
| `grade_percent_a` … `grade_percent_fw` | Per-grade percents | `docx` flat keys | `17%` | Req | 12 keys |
| `number_of_grades` | Headers + count row + percent row | `docx.number_of_grades` | dict | Opt | matches on-page table |
| `grade_distribution_rows_detailed` | Detailed rows (A…FW) | `docx` | list | Opt | feeds chart |
| `grade_distribution_rows_grouped` | Grouped rows | `docx` | list | Opt | feeds chart |
| `distribution_included_students` | N included | `docx` | `28` | Opt | |

### 3.8 Chart images
| Placeholder | Meaning | Source | Example | Req/Opt | Notes |
|---|---|---|---|---|---|
| `grade_distribution_chart` | Inline bar chart image | `charts.render_grade_distribution_bar_chart_png` + `stack_pngs_vertically` → docxtpl `InlineImage` | image | Opt | Already injected by renderer when detailed+grouped rows exist; otherwise placeholder is `"—"`. Guard in template with `{% if grade_distribution_chart %}`. |

### 3.9 Narrative (official, export-only)
| Placeholder | Meaning | Source | Example | Req/Opt | Notes |
|---|---|---|---|---|---|
| `observations` | Observations | `offering.merged_report_observations` (→ `narrative.observations`) | `…` | Opt | hidden on page since R3; preserved in export. Defaults to `—`. |
| `recommendations` | Recommendations | `offering.merged_report_recommendations` | `…` | Opt | same |
| `high_a_justification` / `high_a_percentage` | A-rate justification | `docx_grade_justification_fields` | `…` / `12%` | Opt | already in `docx` |
| `fail_justification` / `fail_percentage` | Fail-rate justification | same | `…` / `4%` | Opt | already in `docx` |

### 3.10 Approval / signatures (official export only — see §4)
| Placeholder | Meaning | Source | Example | Req/Opt | Notes |
|---|---|---|---|---|---|
| `lecturer_signature_name` / `_date` / `_role` | Course Coordinator | `offering.lecturer_signed_by/_at`; role const | `Rana Lecturer` / `2026-06-10 12:00` / `Course Coordinator` | Opt | in `docx` |
| `lecturer_signature_image` | CC signature image | `offering.lecturer_signature_image` | image | Opt | InlineImage or "" |
| `ac_verifier_signature_name` / `_date` / `_role` | AC Verifier | `offering.ac_verified_by/_at` | … / `Assessment Committee Verifier` | Opt | **LEGACY** (see §4) |
| `ac_verifier_signature_image` | AC signature image | `offering.ac_verifier_signature_image` | image | Opt | **LEGACY** |
| `pc_signature_name` / `_date` / `_role` / `_image` | Program Coordinator | `offering.pc_signed_by/_at`, image | … | Opt | in `docx` |
| `hou_signature_name` / `_date` / `_role` / `_image` | Head of Unit | `offering.hou_approved_by/_at`, image | … | Opt | in `docx` |

### 3.11 Footer fields (NEW — placeholder-driven, see §6)
| Placeholder | Meaning | Source | Example | Req/Opt | Notes |
|---|---|---|---|---|---|
| `footer_document_code` | HoU document code token | composed in builder | `UTAS_MCT_APS_ApChe_EGCO6004_CGR_Sem2_AY2025–2026` | Req | **NEW (R5B)**; token grammar must match sample |
| `footer_effective_date` | Effective term | composed | `SPRING AY 2025–2026` | Req | **NEW (R5B)** |
| `footer_generated_date` | Print/generated date | `timezone.localdate()` | `6/14/2026` | Req | **NEW (R5B)** |
| `footer_program_code` | Program token (e.g. `ApChe`) | course/program field or manual | `ApChe` | Opt | **needs source confirmation** — may require a manual field if not derivable |

> **Open data gap:** the footer `program_code` (`ApChe`) and the `APS` (Applied Sciences) tokens are **not currently modeled** on the offering/course in a confirmed way. R5B may need either a derivation rule or a small manual field — **pending HoU sample + Nabil decision.**

---

## 4. AC verifier placeholder warning

- The **current approval workflow still includes the AC Verifier stage** (`final_results_approval_ac_sign_and_send_to_pc`, `ac_verifier`, `ac_verified_by/_at`, `ac_verifier_signature_image`).
- HoU has requested **removal of the AC verifier** later, in **CGA-R6**.
- **For R5/R5B: KEEP the legacy AC verifier placeholders.** Treat them as **conditional/legacy**:
  - Render with `{% if ac_verifier_signature_name and ac_verifier_signature_name != "—" %}…{% endif %}` so an unused stage doesn’t print an empty official block.
  - Do **not** delete the placeholders, model fields, or workflow in R5A/R5B.
- Removal/cleanup of AC verifier placeholders is **explicitly deferred to CGA-R6**.

---

## 5. Observations / recommendations staff path

Currently observations/recommendations are **hidden from the offering page** (R3) and **not a readiness gate** (R3B), editable only via the legacy POST endpoint (`final_results_merged_report_metadata_update`, `form_kind=notes`) or admin. Options:

- **Option A — keep hidden, legacy endpoint/admin only** until official workflow redesign. Lowest risk, but no clear staff UI.
- **Option B — small “Official report notes” card**, visible only to coordinator/manager, **not** a readiness gate. Reuses existing notes endpoint and permission checks; clean operational path; no workflow impact.
- **Option C — capture notes during a final export review step.** More cohesive with official export, but introduces a new review surface (more scope).

**Recommendation for R5B: Option B.** Add a small coordinator/manager-only “Official report notes” card (observations + recommendations) that writes through the **existing** notes endpoint, **without** becoming a readiness/submit gate. It restores a staff path lost in R3, stays UI-contract compliant (reuse card/form patterns), and keeps approval workflow untouched. Option A is the fallback if we want R5B to stay export-only.

---

## 6. Footer strategy

- **Do not hardcode** footer text in the view or renderer.
- **Recommended:** footer lives in the **DOCX template’s footer section** with docxtpl placeholders (`{{ footer_document_code }}`, `{{ footer_effective_date }}`, `{{ footer_generated_date }}`). docxtpl renders Jinja tags inside Word header/footer parts, so this works with the current `DocxTemplate` renderer **without** extra python-docx footer manipulation.
- The **builder** composes the token strings (so token grammar is centralized and testable); the **template** only positions them.
- Avoid python-docx post-processing of the footer unless the sample needs dynamic per-section footers (not expected for a single-section report).
- **Token grammar (`UTAS_<campus>_<faculty>_<program>_<course>_CGR_Sem<n>_AY<years>`) and the `APS`/`ApChe` tokens must be confirmed from the HoU sample** before finalizing the composition rule.

---

## 7. Chart feasibility

- **Reusable now:** `render_grade_distribution_bar_chart_png()` (Pillow bar chart) + `stack_pngs_vertically()`. The official renderer already builds a stacked **detailed + grouped** grade-distribution chart and embeds it as a docxtpl `InlineImage` (`grade_distribution_chart`, width 170 mm).
- **Inputs available:** `grade_distribution_rows_detailed`, `grade_distribution_rows_grouped` (both in `docx` ctx). Mid-analysis distribution rows also exist if a mid chart is wanted.
- **Limitations:**
  - Pillow font fallback: `arial.ttf` may be absent in the container → falls back to `ImageFont.load_default()` (smaller, less crisp labels). Acceptable; no failure.
  - Charts are **raster PNGs** embedded as fixed-width images — not native Word charts (not editable in Word). Fine for an official report.
  - Image only embeds when both detailed+grouped rows are present; template must guard the placeholder so a no-marks export doesn’t show a broken image.
  - No matplotlib dependency is introduced (keeps build light).

---

## 8. Template file strategy

- **Recommended canonical path:** `media/final_results/student_marks_report_official.docx`
  (clear, non-duplicated extension, distinct from the student-facing list).
- **Backward compatibility:** the current view points at `media/final_results/merged_report.docx.docx` (note the doubled `.docx.docx`). Nabil confirmed this file exists in runtime media. Recommendation for R5B:
  - Add a setting, e.g. `FINAL_RESULTS_OFFICIAL_SMR_TEMPLATE` (default → canonical path), and have the view resolve it.
  - **Fallback chain:** prefer `student_marks_report_official.docx`; if absent, fall back to the legacy `merged_report.docx.docx` so any already-deployed template keeps working.
  - Add **graceful missing-template handling** in the view (user-facing message + redirect, or 409/Artifact-skip) instead of the current uncaught `FileNotFoundError` → 500.
- Do **not** commit the official template binary until HoU provides it; document the expected path in `AGENTS.md`/settings.

---

## 9. Tests required for R5B (targeted)

In `tests/test_final_results_exports.py` (and `tests/test_final_results_report_sheet.py` for context wiring):

1. **Export returns DOCX when template exists** — use `media/final_results/merged_report.docx.docx` or a test copy of the R5B template; assert 200 + correct content-type.
2. **Missing-template behavior** — view returns a graceful response (not a 500); assert message/redirect or safe status.
3. **Placeholders render expected values** — unzip `word/document.xml`; assert course code/title, section, semester/year, totals appear; assert no unresolved `{{ … }}` / duplicate placeholder leakage (extend existing `grade_count_a` uniqueness check).
4. **Observations/recommendations preserved in export** — set fields, assert text present in rendered docx (and still absent from the offering page).
5. **Calculated totals appear** — registered/took final/withdrawn/debarred/missed/cheating render from derived totals.
6. **Student table appears** — at least one student row with id/name/marks in the rendered table.
7. **Charts included or skipped safely** — with marks: image part present; with no marks: no broken placeholder, export still 200.
8. **Footer placeholders render** — `footer_document_code`, `footer_effective_date`, `footer_generated_date` resolved (no literal `{{ }}`).
9. **Branch / cross-branch access unchanged** — owner downloads; cross-branch unauthorized user gets 403 (reuse R4 pattern). Superuser unchanged.
10. **AC verifier legacy placeholder** — present but conditionally rendered (does not print an empty official block when stage unused).

---

## 10. R5B implementation prompt (use only after this intake + sample received)

> **CGA-R5B: Implement redesigned official Student Marks Report DOCX.**
> Preconditions: current runtime template exists at `media/final_results/merged_report.docx.docx`;
> HoU/Applied Science redesign sample provided and placed/agreed at
> `media/final_results/student_marks_report_official.docx`.
>
> Do: do not change approval workflow; no CIMS verification; no AC verifier removal (keep legacy/conditional); no migrations unless a new manual footer/program field is explicitly approved.
>
> 1. Add `FINAL_RESULTS_OFFICIAL_SMR_TEMPLATE` setting → canonical path, with fallback to legacy `merged_report.docx.docx`.
> 2. Update `final_results_export_merged_report_docx` to resolve template via setting, add **graceful missing-template handling** (no 500), and optionally store the official export as an `Artifact`.
> 3. Extend `build_student_marks_report_context(offering)["docx"]` to expose: `branch_campus`, repeating `student_rows`/`columns`, and footer fields (`footer_document_code`, `footer_effective_date`, `footer_generated_date`, `footer_program_code`). Centralize footer token composition in the builder.
> 4. Wire chart placeholder guard and conditional AC-verifier signature block in the template.
> 5. (If Option B approved) add a coordinator/manager-only “Official report notes” card using the existing notes endpoint — **not** a readiness gate.
> 6. Preserve existing `user_may_view_offering()` access checks and branch scoping.
> 7. Add the targeted tests in §9.
> 8. Run: `docker compose exec web python manage.py check` and the targeted final_results export/report/branch/section test bundle (not the full suite).

---

## Blockers needing Nabil/HoU input
1. **HoU target sample/template** (`.docx` strongly preferred) — **hard blocker** for visual layout, column order, section order, fonts/logos. Current runtime template exists, but it is missing the requested footer and student table.
2. **Footer token grammar** — confirm `UTAS_<campus>_<faculty>_<program>_<course>_CGR_Sem<n>_AY<years>` and the `APS`/`ApChe` tokens; identify the source of `program_code` (derive vs. small manual field).
3. **Observations/recommendations staff path** — confirm Option B (recommended) vs. keep export-only (Option A).
4. **AC verifier** — confirm it remains in R5 output (legacy/conditional) and is removed only in R6.
5. **Artifact storage** — confirm whether the official DOCX should be persisted as an `Artifact` (currently it is not).
