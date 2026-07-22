# UTAS Exam Form Template Intake Report

## Scope
The Excel workbook contains **two forms**:
1. `signature` sheet → Exam Student Attendance / Signature List
2. `Door list` sheet → Exam Door List

The uploaded Word document is the third form:
3. Exam Envelope Cover Page for Final Exam

The export workflow should therefore generate **three outputs** after the user uploads the required `ClassAbsentList` PDF.

## Source-to-template decisions
- Non-DOCX sources are treated as reference samples and reconstructed as DOCX placeholder templates.
- The Excel student list rows are template-driven and mapped from extracted PDF data.
- The envelope cover page keeps the official metadata grid, UTAS/Oman visual identity, examination rules, emergency contacts, and invigilator signature area.
- Student names/numbers are not manually requested from the user; they are extracted from the uploaded `ClassAbsentList` PDF before export.

## Forms produced in this pack
| Form ID | File | Purpose |
|---|---|---|
| `exam_envelope_cover` | `01_exam_envelope_cover_template.docx` | Cover sheet for exam envelope, rules, contacts, invigilator signatures |
| `exam_attendance_signature_list` | `02_exam_student_attendance_signature_list_template.docx` | Student attendance list with physical signature column |
| `exam_door_list` | `03_exam_door_list_template.docx` | Door-posted student list without signature column |

## Placeholder map

### Common exam placeholders
| Placeholder | Meaning | Source |
|---|---|---|
| `{{ department }}` | Department name, default `Engineering` | App default/manual |
| `{{ unit }}` | Unit/section label, e.g. `EECE` | PDF or manual |
| `{{ exam_type }}` | Exam type, default `Final Exam` | App default/manual |
| `{{ semester }}` | Semester number | Manual or schedule source |
| `{{ academic_year }}` | Academic year, e.g. `2025-26` | Manual or schedule source |
| `{{ level_specialization }}` | Level/specialization | Manual or PDF if available |
| `{{ course_code }}` | Course code | PDF if available/manual fallback |
| `{{ course_name }}` | Course name | PDF if available/manual fallback |
| `{{ exam_hall }}` | Exam hall / room number | Manual |
| `{{ exam_date }}` | Exam date | Manual or schedule source |
| `{{ exam_day }}` | Day name | Derived from date |
| `{{ exam_time }}` | Exam start time | Manual or schedule source |
| `{{ exam_duration }}` | Exam duration | Manual or schedule source |
| `{{ section_number }}` | Section number | PDF if available/manual fallback |
| `{{ total_students }}` | Count of students in extracted list | Derived from PDF |

### Student row placeholders
The starter DOCX files use a 30-row official layout:
- `{{ student_01_no }}` through `{{ student_30_no }}`
- `{{ student_01_name }}` through `{{ student_30_name }}`

Mapping rule:
- Populate these from `students[]` extracted from the uploaded `ClassAbsentList` PDF.
- If the class has more than 30 students, duplicate the same form/page/block for the next batch or implement row-block cloning in the orchestrator.
- The physical `Signature` column on the attendance sheet should remain blank for handwritten student signatures.

### Cover-page placeholders
| Placeholder | Meaning |
|---|---|
| `{{ lecturer_name }}` | Lecturer name |
| `{{ lecturer_mobile }}` | Lecturer mobile number |
| `{{ invigilator_1_name }}` | First invigilator name |
| `{{ invigilator_2_name }}` | Second invigilator name |
| `{{ exam_coordinator_1_name }}` | First coordinator name |
| `{{ exam_coordinator_1_phone }}` | First coordinator phone |
| `{{ exam_coordinator_2_name }}` | Second coordinator name |
| `{{ exam_coordinator_2_phone }}` | Second coordinator phone |
| `{{ college_emergency_phone }}` | College emergency number |
| `{{ clinic_phone }}` | Clinic number |

## Signature Placeholder Map
| Placeholder | Form(s) | Type | Notes |
|---|---|---|---|
| `{{ invigilator_1_signature }}` | Cover page, attendance/signature list | Image placeholder | Supplied by UTAS Companion signature canvas/upload |
| `{{ invigilator_2_signature }}` | Cover page, attendance/signature list | Image placeholder | Supplied by UTAS Companion signature canvas/upload |

No student-signature image placeholders are used because the attendance list expects students to sign physically during the exam.

## DOCX layout reconstruction plan
1. Keep each official form as a separate DOCX template.
2. Use the `ClassAbsentList` PDF as the required data source before enabling export.
3. Extract student numbers and names into `students[]`.
4. Derive `total_students` from the extracted list.
5. Fill rows `student_01` to `student_30`; duplicate blocks if needed for larger classes.
6. Fill metadata fields from PDF extraction, schedule data, defaults, or user input.
7. Insert invigilator signatures as images where provided by the app.
8. Export all three completed DOCX/PDF outputs together.

## Assets needed
- Oman Vision 2040 logo
- UTAS logo
- Optional: verified official logo versions if the embedded source logos are later replaced by brand-approved assets

## Manual Word adjustment checklist
- Confirm logos are the latest approved UTAS/Oman assets.
- Confirm the department/unit wording: `Department of Engineering`, `EECE Unit`, and `EECE Section`.
- Confirm whether the envelope cover signature line should remain on page 2 or be moved onto page 1.
- Confirm whether emergency contacts and exam coordinator names should remain dynamic or be hardcoded defaults.
- Confirm the official behavior for classes with more than 30 students: duplicate page, duplicate template, or generate additional section pages.
- In Word, test with a real `ClassAbsentList` extraction to ensure long student names do not overflow.

## Final placeholder contract summary
- Required first upload: `classabsentlist_pdf`
- Required extracted collection: `students[]`
- Student row capacity per generated form instance: 30
- Attendance signature column: blank/manual handwritten
- Supported signature images: `invigilator_1_signature`, `invigilator_2_signature`
