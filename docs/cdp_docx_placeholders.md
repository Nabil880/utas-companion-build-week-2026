# CDP Docx template (structure-based, no placeholders)

The CDP **Generate Docx** feature fills your Word template so the exported document matches it exactly. The template (e.g. **DBMS CDP Sem 68 (2).docx**) is used as-is: header/logo stay unchanged; only specific table cells are filled from CDP data. There are **no placeholders** in the template; filling is done by a **(table, row, cell) → field** mapping in code.

## Setup

1. **Copy your approved template** (e.g. `DBMS CDP Sem 68 (2).docx`) to:
   ```
   media/cdp_templates/cdp_template.docx
   ```
   Or set **CDP_DOCX_TEMPLATE_PATH** in settings to another path.

2. **Inspect the template** to get the structure:
   ```bash
   python manage.py inspect_cdp_docx
   ```
   This prints each table index, row, and cell with the current text (e.g. `[0,0,1]: "EGCO3120"`). Use this to know which cell should get which field.

3. **Add the cell mapping** in `apps/cdp_builder/cdp_docx.py`: edit **CDP_TEMPLATE_CELL_MAP** and add entries:
   ```python
   (table_ix, row_ix, cell_ix, "course_code"),   # value from context
   (table_ix, row_ix, cell_ix, ("image", "signature_prepared_1")),  # signature image
   ```

4. After the mapping is complete, **Generate Docx** will produce a document that looks exactly like your template with data filled in the mapped cells.

## Context keys (for cell mapping)

Use these as the 4th element in each mapping tuple (text cells):

- **Document:** `course_code`, `course_title`, `semester`, `academic_year`, `revision`, `status`
- **Section 1:** `credit_hours`, `contact_hours_theory`, `contact_hours_practical`, `contact_hours_total`, `passing_grade`, `prerequisites`, `semester_term`, `course_level`
- **Section 3:** `course_description`
- **Faculty (1–5):** `faculty_1_name`, `faculty_1_email`, `faculty_1_room_no`, `faculty_1_office_extension`, then `faculty_2_...`, …, `faculty_5_...`
- **Objectives (1–15):** `objective_1`, …, `objective_15`
- **CLOs (1–15):** `clo_1`, …, `clo_15`
- **Weekly theory (1–20):** `weekly_theory_1_topic`, `weekly_theory_1_contact_hours`, `weekly_theory_1_week_no`, `weekly_theory_1_clos_covered`, `weekly_theory_1_gas_covered`, then `weekly_theory_2_...`, …
- **Weekly practical (1–20):** `weekly_practical_1_topic`, `weekly_practical_1_contact_hours`, `weekly_practical_1_week_no`, …
- **References:** `references_textbooks`, `references_books`, `references_web`, `references_software`, `references_hardware`
- **Assessments theory (1–10):** `assessment_theory_1_component`, `assessment_theory_1_weightage_percent`, `assessment_theory_1_clos_covered`, …
- **Assessments practical (1–10):** `assessment_practical_1_component`, …
- **Prepared by (1–5):** `prepared_1_staff_name`, `prepared_1_branch`, …, `prepared_5_...`
- **Approved by:** `approved_by_name`

**Image keys** (use as `("image", key)` in the mapping):

- `signature_prepared_1`, …, `signature_prepared_5`
- `signature_approval`

## Reuse for other forms

The same engine (`docx_template_engine.fill_docx_by_cell_map`) can be used for other modules: use a different template path and build a context + cell map for that form.
