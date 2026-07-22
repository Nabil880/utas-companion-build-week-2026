# Demo Media Reference

## Policy

UTAS Companion expects official source templates under Django `MEDIA_ROOT`. This release preserves those existing paths instead of creating a separate demo-assets architecture.

`.gitignore` keeps required templates and the fictional Build Week handouts while excluding generated exports, signatures, user uploads, historical artifacts, and private runtime documents.

## Advising Templates

| Path | Workflow |
|---|---|
| `media/advising_templates/utas_academic_advising_session_template.docx` | Advising session form generation |
| `media/advising_templates/utas_academic_probation_student_undertaking_template.docx` | Probation undertaking generation |
| `media/advising_templates/utas_mixing_higher_level_courses_undertaking_template.docx` | Higher-level course undertaking |
| `media/advising_templates/UTAS_advisory_file_audit_placeholder_template.docx` | Advisory audit output |
| `media/advising_templates/README.md` | Template notes |

## CDP Templates

| Path | Workflow |
|---|---|
| `media/cdp_templates/cdp_template.docx` | Primary CDP DOCX generation |
| `media/cdp_templates/cdp_template - Copy.docx` | Retained source variant used by existing template work |
| `media/cdp_templates/cdp_template original.docx` | Retained original source reference |
| `media/cdp_templates/README.txt` | Template notes |

## Certificate Templates

| Path | Workflow |
|---|---|
| `media/certificates/templates/flexible_appreciation_certificate_template.docx` | General appreciation certificates |
| `media/certificates/templates/guest_speaker_certificate_template.docx` | Guest speaker certificates |
| `media/certificates/templates/organization_visit_appreciation_template.docx` | Organization and industry visit certificates |
| `media/certificates/templates/event_participation_certificate_template.docx` | Event participation certificates |
| `media/certificates/templates/best_project_certificate_template.docx` | Best-project certificates |
| `media/certificates/templates/README.md` | Runtime mapping notes |
| `media/certificates/utas_certificate_placeholder_contract.json` | Placeholder contract |
| `media/certificates/README_utas_certificate_template_intake_report.md` | Template intake report |
| `media/certificates/README.md` | Certificate media notes |

## Course Audit And Workspace Templates

| Path | Workflow |
|---|---|
| `media/course_audit_templates/course_audit_form_template.docx` | Course Audit form generation |
| `media/course_workspace_templates/utas_timetable_template_sem2_2025_26.docx` | Staff timetable generation |
| `media/course_workspace_templates/utas_timetable_template_sem2_2025_26.new.docx` | Retained compatible timetable source variant |
| `media/course_workspace_templates/README.md` | Template notes |

## Exam Moderation Templates

| Path | Workflow |
|---|---|
| `media/exam_moderation_templates/moderation_form_template.docx` | Moderation form generation |
| `media/exam_moderation_templates/tos_template.docx` | Table-of-specification generation |
| `media/exam_moderation_templates/exam forms/01_exam_envelope_cover_template.docx` | Exam envelope cover |
| `media/exam_moderation_templates/exam forms/02_exam_student_attendance_signature_list_template.docx` | Attendance/signature list |
| `media/exam_moderation_templates/exam forms/03_exam_door_list_template.docx` | Exam door list |
| `media/exam_moderation_templates/exam forms/placeholder_contract.json` | Exam-form placeholder contract |
| `media/exam_moderation_templates/exam forms/template_intake_report.md` | Exam-form intake report |
| `media/exam_moderation_templates/README.txt` | Template notes |

## Course Grade Analysis Template

| Path | Workflow |
|---|---|
| `media/final_results/merged_report.docx.docx` | Merged Course Grade Analysis report fallback template |

The doubled extension is an existing runtime path and is intentionally preserved for compatibility.

## Final-Year Project Templates

| Path | Workflow |
|---|---|
| `media/fyp_templates/CE_FYP_Approved_Titles_DOCX_Template.docx` | Approved-title package |
| `media/fyp_templates/fyp_project_group_logbook_template.docx` | Project group logbook |
| `media/fyp_templates/interim_presentation_marks_template.docx` | Interim presentation marks |
| `media/fyp_templates/final_presentation_poster_marks_template.docx` | Final presentation/poster marks |
| `media/fyp_templates/report_review_committee_marks_template.docx` | Report review committee marks |
| `media/fyp_templates/supervisor_mark_list_template.docx` | Supervisor mark list |

## Invigilation Templates

| Path | Workflow |
|---|---|
| `media/invigilation_templates/Invigilation_Duty_REPLACEMENT_FORM_Template.docx` | Duty replacement request |
| `media/invigilation_templates/Invigilation_Duty_SWAP_FORM_Template.docx` | Duty swap request |
| `media/invigilation_templates/UTAS_Invigilation_Duty_Form_Placeholder_Contract.json` | Placeholder contract |

## Fictional Course Audit Materials

| Database bucket | Artifact path | Purpose |
|---|---|---|
| `THEORY_CURRENT` | `media/build_week_demo/course_audit/demo1101_theory_current.txt` | Current theory material |
| `THEORY_PREVIOUS` | `media/build_week_demo/course_audit/demo1101_theory_previous.txt` | Previous theory comparison |
| `LAB_CURRENT` | `media/build_week_demo/course_audit/demo1101_lab_current.txt` | Current laboratory material |
| `LAB_PREVIOUS` | `media/build_week_demo/course_audit/demo1101_lab_previous.txt` | Previous laboratory comparison |

The seed creates one `Artifact` and one `CourseAuditUpload` for each row. The `Artifact.file` value is the relative path shown after `media/`; metadata includes `demo_namespace=build_week_2026_demo`, bucket, fictional flag, and committed path. SHA-256, size, and MIME type are populated from the committed file.

The Course Audit parser supports these `.txt` demonstration materials through the same chunking boundary used by document sources. This lets a judge run analysis without storing invented binary uploads.

## Not Version Controlled

The following remain runtime-only by design:

- User-uploaded advising ZIPs and transcripts.
- Generated CDPs, audit forms, moderation exports, grade reports, and certificates.
- Signatures and authentication material.
- Historical `media/artifacts/` content.
- Private exam papers and moderation uploads.
- Existing FYP submissions and generated workspaces.
- Department resource uploads.

No seeded database record references one of those excluded historical files. The only demo-upload placeholders are the four committed Course Audit text files above.

## Verification

Run:

```bash
docker compose exec web python manage.py seed_build_week_demo
docker compose exec web python manage.py test tests.test_build_week_demo --verbosity 2
```

The command stops with an error if any required fictional handout is missing. The tests compare all four database file names to their committed paths and verify each file exists under `MEDIA_ROOT`.
