# Advising DOCX templates

## Advisory File Audit Form (Phase 2A)

Place the official **Advisory File Audit Form** Word template here:

- **Filename (shipped):** `UTAS_advisory_file_audit_placeholder_template.docx`
- **Setting:** `ADVISORY_AUDIT_DOCX_TEMPLATE_PATH` (default: `media/advising_templates/UTAS_advisory_file_audit_placeholder_template.docx`, relative to project `BASE_DIR`)
- Override with env `ADVISORY_AUDIT_DOCX_TEMPLATE_PATH` on deployment hosts if needed.

Use `{{ placeholder }}` tokens. Required keys include:

- Header: `academic_year`, `semester`, `unit`, `advisor_name`, `audit_date`, `total_advisees`, `audit_sample_count`, `ojt_advisee_count`, `probation_advisee_count`, `mixing_level_advisee_count`, `meeting_records_status`, `auditor_comments`
- Signatures: `auditee_name`, `auditee_signature`, `auditee_signature_date`, `auditor_name`, `auditor_signature`, `auditor_signature_date`
- Six sample rows: `s1_student_id` … `s6_student_id`, `s1_level` … `s6_level`, and for each row `sN_transcript`, `sN_projection`, `sN_advised`, `sN_timetable`, `sN_return`, `sN_mapping`, `sN_withdrawal`, `sN_remarks`, `sN_no` (row “No” column — set to `X` when any check in that row is `No`)
- Optional header ticks in the official template: `list_yes`, `list_no`, `policy_yes`, `policy_no`, `probation_yes`, `probation_no` (probation ticks derived from advisee-pool counts; others left blank until rules are defined)

Generation uses `apps.cdp_builder.docx_template_engine.fill_docx_template`.
