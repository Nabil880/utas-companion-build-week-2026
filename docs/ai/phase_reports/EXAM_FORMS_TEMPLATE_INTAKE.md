# Exam Forms Template Intake - EM-R4A

Date: 2026-06-28

Scope: intake and planning only for footer, logo, contact placeholders, and envelope cover row reduction in the Exam Moderation exam forms DOCX templates. No product code, migrations, or DOCX template edits were made in this phase.

## 1. Templates Inspected

### `media/exam_moderation_templates/exam forms/01_exam_envelope_cover_template.docx`

- Purpose: Exam envelope cover for each generated exam forms ZIP.
- Current placeholders found:
  - `{{ academic_year }}`
  - `{{ clinic_phone }}`
  - `{{ college_emergency_phone }}`
  - `{{ course_code }}`
  - `{{ course_name }}`
  - `{{ department }}`
  - `{{ exam_coordinator_1_name }}`
  - `{{ exam_coordinator_1_phone }}`
  - `{{ exam_coordinator_2_name }}`
  - `{{ exam_coordinator_2_phone }}`
  - `{{ exam_date }}`
  - `{{ exam_day }}`
  - `{{ exam_duration }}`
  - `{{ exam_hall }}`
  - `{{ exam_time }}`
  - `{{ exam_type }}`
  - `{{ invigilator_1_name }}`
  - `{{ invigilator_1_signature }}`
  - `{{ invigilator_2_name }}`
  - `{{ invigilator_2_signature }}`
  - `{{ lecturer_mobile }}`
  - `{{ lecturer_name }}`
  - `{{ level_specialization }}`
  - `{{ section_number }}`
  - `{{ semester }}`
  - `{{ total_students }}`
- Current tables/sections:
  - Table 1: 1 row, 3 columns. Header-style row with two embedded images and text: "University of Technology and Applied Sciences, Muscat Department of {{ department }}".
  - Table 2: 13 rows, 2 columns. Operational details, coordinator contacts, college emergency/clinic contact, followed by student examination rules and invigilator manual signature line.
  - Body text includes eight student examination rules.
- Header/logo exists:
  - No DOCX header part exists.
  - Two body media images exist:
    - `word/media/image1.png`, 271x109
    - `word/media/image2.png`, 304x105
  - These appear to be placed in the body/header table, not a formal DOCX header section.
- Footer exists:
  - No DOCX footer part exists.
  - No `footer_*` placeholders currently exist.
- Manual signature areas exist:
  - Yes. Body text includes `Invigilator1 Sign: {{ invigilator_1_signature }}      Invigilator 2 Sign: {{ invigilator_2_signature }}`.
  - These remain manual; no generated signature image behavior should be added.
- Contact fields exist:
  - Yes. Row 13 has `College Emergency contact No:` with `{{ college_emergency_phone }}` and `Clinic: {{ clinic_phone }}`.
  - No `exam_office_contact_number`, contact labels, or new contact placeholders are present yet.
- Row reduction needed or visible:
  - Visible candidate: Table 2 has 13 rows before the examination rules. Rows 9-10 split invigilators across two rows, row 12 combines two exam coordinators into one row, and row 13 combines emergency/clinic contacts.
  - Row reduction may be possible, but it affects an official cover layout and should wait for HoU sample/visual approval.

### `media/exam_moderation_templates/exam forms/02_exam_student_attendance_signature_list_template.docx`

- Purpose: Student attendance/signature list, generated once per 30-student batch.
- Current placeholders found:
  - `{{ absent_student_count }}`
  - `{{ course_code }}`
  - `{{ course_name }}`
  - `{{ exam_date }}`
  - `{{ exam_hall }}`
  - `{{ exam_time }}`
  - `{{ exam_type }}`
  - `{{ invigilator_1_name }}`
  - `{{ invigilator_1_signature }}`
  - `{{ invigilator_2_name }}`
  - `{{ invigilator_2_signature }}`
  - `{{ section_number }}`
  - `{{ student_01_no }}` through `{{ student_30_no }}`
  - `{{ student_01_name }}` through `{{ student_30_name }}`
  - `{{ unit }}`
- Current tables/sections:
  - Table 1: 4 rows, 2 columns. Subject/course, venue, date, and time.
  - Table 2: 35 rows, 4 columns. Student signature grid with columns: Sl No, Student No, Student Name, Signature. Includes section row and 30 student rows.
  - Body header text: "University of Technology and Applied Sciences, Muscat", "Department of Engineering", `{{ unit }}`, and `{{ exam_type }} Student's List`.
- Header/logo exists:
  - No DOCX header part exists.
  - No embedded media was found.
- Footer exists:
  - No DOCX footer part exists.
  - No `footer_*` placeholders currently exist.
- Manual signature areas exist:
  - Yes, student signature column is manual.
  - Invigilator signature placeholders exist, but should remain manual placeholders if retained.
- Contact fields exist:
  - No contact number placeholders currently appear.
- Row reduction needed or visible:
  - No row reduction recommended. The 30-student capacity matches `ROW_CAPACITY = 30` and current batching logic.

### `media/exam_moderation_templates/exam forms/03_exam_door_list_template.docx`

- Purpose: Student door list, generated once per 30-student batch.
- Current placeholders found:
  - `{{ course_code }}`
  - `{{ course_name }}`
  - `{{ exam_date }}`
  - `{{ exam_hall }}`
  - `{{ exam_time }}`
  - `{{ exam_type }}`
  - `{{ section_number }}`
  - `{{ student_01_no }}` through `{{ student_30_no }}`
  - `{{ student_01_name }}` through `{{ student_30_name }}`
  - `{{ unit }}`
- Current tables/sections:
  - Table 1: 1 row, 2 columns. Body/header-style row with embedded image and title text: "University of Technology and Applied Sciences, Muscat Department of Engineering {{ unit }} Section {{ exam_type }} Student's List".
  - Table 2: 4 rows, 2 columns. Subject/course, venue, date, and time.
  - Table 3: 32 rows, 3 columns. Student list grid with section row and 30 student rows.
- Header/logo exists:
  - No DOCX header part exists.
  - One body media image exists:
    - `word/media/image1.png`, 271x109
- Footer exists:
  - No DOCX footer part exists.
  - No `footer_*` placeholders currently exist.
- Manual signature areas exist:
  - No signature columns or signature placeholders visible in the extracted text.
- Contact fields exist:
  - No contact number placeholders currently appear.
- Row reduction needed or visible:
  - No row reduction recommended. The 30-student capacity matches `ROW_CAPACITY = 30` and current batching logic.

## 2. Current Context Available

### From `apps/exam_moderation/exam_forms_docx.py`

Available directly in `build_exam_forms_text_context()`:

- `department`
- `unit`
- `exam_type`
- `semester`
- `academic_year`
- `level_specialization`
- `course_code`
- `course_name`
- `exam_hall`
- `exam_date`
- `exam_day`
- `exam_time`
- `exam_duration`
- `section_number`
- `total_students`
- `lecturer_name`
- `lecturer_mobile`
- `invigilator_1_name`
- `invigilator_2_name`
- `exam_coordinator_1_name`
- `exam_coordinator_1_phone`
- `exam_coordinator_2_name`
- `exam_coordinator_2_phone`
- `college_emergency_phone`
- `clinic_phone`
- `absent_student_count`
- `student_01_no` through `student_30_no`
- `student_01_name` through `student_30_name`

### From `apps/exam_moderation/footer_context.py`

Available through `build_exam_moderation_footer_context(req, report_code="EXM")`:

- `footer_institution_code`
- `footer_branch_code`
- `footer_unit_code`
- `footer_department_code`
- `footer_course_code`
- `footer_report_code`
- `footer_semester_code`
- `footer_academic_year`
- `footer_effective_date`
- `footer_generated_date`
- `footer_document_code`
- `footer_full_text`

### From `apps/exam_moderation/exam_forms_contact_context.py`

Available through `build_exam_forms_contact_phone_context()`:

- `clinic_phone`
- `college_emergency_phone`
- `exam_coordinator_1_phone`
- `exam_coordinator_2_phone`
- `clinic_contact_number`
- `emergency_contact_number`
- `exam_office_contact_number`
- `clinic_contact_label`
- `emergency_contact_label`
- `exam_office_contact_label`
- `contact_setting_branch`
- `contact_setting_unit`
- `contact_setting_department`

Behavior already implemented by INV-R2C:

- Manual `clinic_phone` overrides active `CLINIC` contact setting.
- Blank manual `clinic_phone` falls back to active `CLINIC` phone in same branch/unit/department scope.
- Manual `college_emergency_phone` overrides active `EMERGENCY` contact setting.
- Blank manual `college_emergency_phone` falls back to active `EMERGENCY` phone in same branch/unit/department scope.
- `EXAM_OFFICE` feeds `exam_office_contact_number`.
- `OTHER` is not used automatically.

## 3. Placeholder Map

Recommended placeholders for EM-R4B:

| Placeholder | Meaning | Source helper/model | Example value | Required | Target template(s) |
| --- | --- | --- | --- | --- | --- |
| `{{ footer_full_text }}` | Complete official footer string | `build_exam_moderation_footer_context()` | `UTAS_MCT_EECE_ApChe_EGCO3120_EXM_Sem2_AY2025-2026 Effective Date: SPRING AY2025-2026 6/28/2026` | Required if using one footer line | All three exam forms |
| `{{ footer_document_code }}` | Generated document code | `build_exam_moderation_footer_context()` | `UTAS_MCT_EECE_ApChe_EGCO3120_EXM_Sem2_AY2025-2026` | Optional if using split footer fields | All three exam forms |
| `{{ footer_effective_date }}` | Effective date label | `build_exam_moderation_footer_context()` | `SPRING AY2025-2026` | Optional if using split footer fields | All three exam forms |
| `{{ footer_generated_date }}` | Generation date | `build_exam_moderation_footer_context()` | `6/28/2026` | Optional if using split footer fields | All three exam forms |
| `{{ footer_institution_code }}` | Institution code | `build_exam_moderation_footer_context()` | `UTAS` | Optional | All three exam forms |
| `{{ footer_branch_code }}` | Branch code | `build_exam_moderation_footer_context()` | `MCT` | Optional | All three exam forms |
| `{{ footer_unit_code }}` | Unit code | `build_exam_moderation_footer_context()` | `EECE` | Optional | All three exam forms |
| `{{ footer_department_code }}` | Department code | `build_exam_moderation_footer_context()` | `ApChe` | Optional | All three exam forms |
| `{{ footer_course_code }}` | Course code portion of footer | `build_exam_moderation_footer_context()` | `EGCO3120` | Optional | All three exam forms |
| `{{ footer_report_code }}` | Report/export code for exam forms | `build_exam_moderation_footer_context(report_code="EXM")` | `EXM` | Optional | All three exam forms |
| `{{ footer_semester_code }}` | Semester token | `build_exam_moderation_footer_context()` | `Sem2` | Optional | All three exam forms |
| `{{ footer_academic_year }}` | Academic year token | `build_exam_moderation_footer_context()` | `AY2025-2026` | Optional | All three exam forms |
| `{{ clinic_contact_label }}` | Label for clinic setting | `build_exam_forms_contact_phone_context()` from `ExamInvigilationContactSetting.display_label` | `Clinic contact number` | Optional | Envelope cover |
| `{{ clinic_contact_number }}` | Clinic phone with manual override preserved | `build_exam_forms_contact_phone_context()` | `+968 1234 5678` | Optional, blank allowed | Envelope cover |
| `{{ emergency_contact_label }}` | Label for emergency setting | `build_exam_forms_contact_phone_context()` | `Emergency contact number` | Optional | Envelope cover |
| `{{ emergency_contact_number }}` | Emergency phone with manual override preserved | `build_exam_forms_contact_phone_context()` | `9999` | Optional, blank allowed | Envelope cover |
| `{{ exam_office_contact_label }}` | Label for exam office setting | `build_exam_forms_contact_phone_context()` | `Exam office contact number` | Optional | Envelope cover |
| `{{ exam_office_contact_number }}` | Active exam office phone | `build_exam_forms_contact_phone_context()` | `2456 7890` | Optional, blank allowed | Envelope cover |
| `{{ contact_setting_branch }}` | Contact setting branch actually resolved | `build_exam_forms_contact_phone_context()` | `Muscat` | Optional diagnostics/reference only, not recommended for normal visible layout | Usually not visible |
| `{{ contact_setting_unit }}` | Contact setting unit actually resolved | `build_exam_forms_contact_phone_context()` | `Computer Engineering` | Optional diagnostics/reference only, not recommended for normal visible layout | Usually not visible |
| `{{ contact_setting_department }}` | Contact setting department actually resolved | `build_exam_forms_contact_phone_context()` | `Engineering & Technology` | Optional diagnostics/reference only, not recommended for normal visible layout | Usually not visible |

Existing placeholders that should remain:

- `{{ clinic_phone }}` and `{{ college_emergency_phone }}` remain compatible aliases for existing cover layout.
- `{{ exam_coordinator_1_phone }}` and `{{ exam_coordinator_2_phone }}` remain manual-only.
- `{{ invigilator_1_name }}` and `{{ invigilator_2_name }}` remain selected/stored display names.
- `{{ lecturer_name }}`, `{{ lecturer_mobile }}`, course/date/room fields, and `{{ student_XX_no }}` / `{{ student_XX_name }}` remain unchanged.

## 4. Footer Strategy

Recommended footer approach:

- Use placeholder-driven footer only.
- Do not hardcode footer text in views, services, or template rendering code.
- Prefer `{{ footer_full_text }}` for a one-line footer if the official sample is also one line.
- Use individual `footer_*` placeholders only if the HoU sample requires separate cells/segments.
- Keep report code `EXM` for exam forms. Do not merge ToS and Moderation Form exports; those keep their own contexts and report codes.

Placement decision:

- The current three exam form templates have no DOCX footer part.
- Best technical option: add a real DOCX footer section containing `{{ footer_full_text }}` so it repeats naturally on each page.
- If the official HoU sample shows the footer as a visible bottom row/table inside the page body, use a bottom row/table instead.
- HoU sample or visual approval is needed before choosing between a DOCX footer section and visible bottom row/table because page fidelity matters more than implementation convenience.

## 5. Logo Strategy

Current logo/media status:

- Envelope cover:
  - No DOCX header section.
  - Two embedded body images: `image1.png` 271x109 and `image2.png` 304x105.
- Attendance/signature list:
  - No DOCX header section.
  - No embedded media.
- Door list:
  - No DOCX header section.
  - One embedded body image: `image1.png` 271x109.

Recommended logo approach:

- Do not add new logo assets in EM-R4B unless an existing logo/source image is available and placement is obvious from the current template or HoU sample.
- For envelope and door list, preserve existing embedded logos/images unless HoU asks for repositioning.
- For attendance list, add a logo only if HoU sample confirms it should have the same visible logo treatment as the door list/envelope cover.
- Avoid hardcoded local file paths. If a logo asset must be inserted later, use repository/media/template conventions and document the source.

HoU sample need:

- Yes. Placement fidelity for logo/header differs across the three templates, especially because the attendance list currently has no embedded media while envelope and door list do.

## 6. Contact Number Strategy

Recommended contact placeholders:

- On the envelope cover, replace or supplement the existing contact row with:
  - `{{ emergency_contact_label }}: {{ emergency_contact_number }}`
  - `{{ clinic_contact_label }}: {{ clinic_contact_number }}`
  - `{{ exam_office_contact_label }}: {{ exam_office_contact_number }}`
- Preserve existing `{{ college_emergency_phone }}` and `{{ clinic_phone }}` compatibility if the current row is not redesigned.
- Do not remove manual phone fields from the exam forms UI.
- Do not change INV-R2C behavior:
  - Manual clinic/emergency values win.
  - Blank manual clinic/emergency values use active contact settings.
  - No cross-branch or cross-unit fallback.
  - `EXAM_OFFICE` comes from active settings and currently has no manual override field.

Target templates:

- Envelope cover: recommended visible contact section.
- Attendance list: no contact numbers needed unless HoU sample explicitly shows them.
- Door list: no contact numbers needed unless HoU sample explicitly shows them.

## 7. Envelope Cover Row Reduction

Current layout:

- Header-style table: 1 row, 3 columns, with two images and institution/department text.
- Detail table: 13 rows, 2 columns.
- Contact row exists as row 13.
- Long student examination rules follow the details.
- Invigilator manual signature line follows the rules.

Finding:

- Row reduction is visible and potentially useful because the cover is dense.
- Low-risk candidates if HoU approves:
  - Combine rows 9 and 10 into one row with first and second invigilator names.
  - Keep coordinator row as one row but add line breaks between coordinator 1 and 2.
  - Replace row 13 with a compact contact row using clinic/emergency/exam office labels and numbers.
- Do not reduce student examination rules or remove signature lines without HoU approval.
- Do not change row count in EM-R4B unless the official sample clearly supports it.

HoU sample/visual approval required:

- Yes. Row reduction changes an official cover form layout and should be visually approved before editing the DOCX.

## 8. Signature Policy

- Signatures remain manual.
- Do not generate signature images.
- Do not automate workflow signatures.
- Existing invigilator signature placeholders can remain blank/manual placeholders if retained.
- Student signature columns remain physical/manual signing spaces.

## 9. Recommended Implementation Phase

### EM-R4B prompt

Implement EM-R4B: add footer/contact placeholders to existing Exam Moderation exam forms DOCX templates.

Do not change product code unless a template-rendering test fails because a context key is missing.
Do not create migrations.
Do not change ToS or Moderation Form exports.
Do not merge ToS and Moderation Form exports.
Do not remove manual phone fields.
Do not automate signatures.
Do not add new model/data fields.

Scope:

1. Edit only these existing DOCX templates:
   - `media/exam_moderation_templates/exam forms/01_exam_envelope_cover_template.docx`
   - `media/exam_moderation_templates/exam forms/02_exam_student_attendance_signature_list_template.docx`
   - `media/exam_moderation_templates/exam forms/03_exam_door_list_template.docx`

2. Footer:
   - Add placeholder-driven footer placement.
   - Prefer `{{ footer_full_text }}` unless HoU sample requires split footer fields.
   - Do not hardcode footer text in code.
   - Place footer in real DOCX footer section if visual/sample approval supports it; otherwise use a visible bottom row/table only if the sample shows that.

3. Contacts:
   - On the envelope cover, add placeholders for:
     - `{{ clinic_contact_label }}`
     - `{{ clinic_contact_number }}`
     - `{{ emergency_contact_label }}`
     - `{{ emergency_contact_number }}`
     - `{{ exam_office_contact_label }}`
     - `{{ exam_office_contact_number }}`
   - Preserve existing compatibility placeholders `{{ clinic_phone }}` and `{{ college_emergency_phone }}` unless replacing them with equivalent new placeholders is explicitly approved.
   - Manual override behavior from INV-R2C must remain unchanged.

4. Logo:
   - Preserve existing logos/images.
   - Add or reposition logo only if an existing source is available and HoU sample makes placement obvious.

5. Envelope cover rows:
   - Do not perform row reduction unless HoU sample/visual approval clearly confirms the reduced layout.

Run:

```bash
docker compose exec web python manage.py check
docker compose exec web python manage.py test tests.test_exam_moderation_exam_forms tests.test_exam_moderation_final_export tests.test_exam_moderation_footer_context --noinput
```

Do not run:

```bash
docker compose exec web python manage.py test --noinput
```

## 10. Tests Required For EM-R4B

Targeted tests:

- Generated DOCX contains footer text when templates include footer placeholders.
- Clinic contact value renders.
- Emergency contact value renders.
- Exam office contact value renders.
- Manual clinic/emergency overrides still win.
- Attendance list still contains all confirmed students.
- Envelope cover still renders.
- Door list still renders.
- Final ZIP still includes:
  - `ExamEnvelopeCover-*.docx`
  - `ExamAttendanceList-*.docx`
  - `ExamDoorList-*.docx`
- Separate ToS and Moderation Form exports remain unchanged.

Suggested command:

```bash
docker compose exec web python manage.py test tests.test_exam_moderation_exam_forms tests.test_exam_moderation_final_export tests.test_exam_moderation_footer_context --noinput
```

## Open Inputs Needed Before Template Editing

- HoU sample or visual approval for exact footer placement.
- HoU decision: footer as DOCX footer section vs visible bottom row/table.
- HoU decision: whether attendance list should receive the same logo/header treatment as envelope cover and door list.
- HoU approval for any envelope cover row reduction.
- Logo source confirmation if adding/repositioning logos beyond existing embedded images.
