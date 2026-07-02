# Exam Moderation / Invigilation — HoU refinement checkpoint

Internal phase report for **EM-R1 through EM-R4A** and **INV-R1, ACC-R1, INV-R2A through INV-R2C**. Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## Scope

HoU-directed refinements across Exam Moderation exam forms workflow, Exams & Invigilation contact settings, and Staff Profile mobile number — without merging ToS and Moderation Form exports or editing official exam form DOCX templates pending HoU sample approval.

**Apps touched:**

- `apps.exam_moderation` — exam forms wording, attendance confirmation, footer context, invigilator dropdowns, contact export context
- `apps.exams_invigilation` — contact settings model, services, management UI, audit
- `apps.accounts` — optional `StaffProfile.mobile_number`

---

## Completed phase summaries

### EM-R1 — Exam forms wording cleanup

- Staff-facing Class Absent List labels on exam forms page
- Removed internal/legacy wording (Course Grade Analysis, ClassAbsentList, parsed jargon)

### EM-R2 — Attending checkbox removed

- All extracted students confirmed on save
- No per-student Attending checkbox on Step 2
- `absent_student_count` derived from non-attending rows (currently all confirmed)

### EM-R3 — Footer context (separate exports)

- `build_exam_moderation_footer_context()` prepares `footer_*` keys
- Wired into ToS (`TOS`), Moderation Form (`EMF`), and exam forms (`EXM`) separately
- **ToS and Moderation Form remain separate DOCX downloads** — not merged

### INV-R1 — Branch-scoped invigilator dropdowns

- First/Second invigilator on exam forms use Alpine searchable selects
- Branch-scoped staff queryset; cross-branch POST rejected
- Display names stored in existing `manual_fields_json` keys

### ACC-R1 — StaffProfile mobile number

- Optional `StaffProfile.mobile_number` field
- Admin exposure; `get_staff_mobile_number()` helper
- **Not yet wired** into official form exports

### INV-R2A — Contact settings foundation

- `ExamInvigilationContactSetting` model (CLINIC, EMERGENCY, EXAM_OFFICE, OTHER)
- Active uniqueness: branch + unit + department + contact_type
- Services: create/update/archive with central AuditLog
- AC Head manages own branch+unit; superuser manages all

### INV-R2B — Contact settings management UI

- Module home card for AC Head/superuser
- List/create/edit/archive at `/exams-invigilation/contact-settings/`
- Server-side permission guards

### INV-R2C — Contact settings export context

- Active settings feed exam forms DOCX context when manual phone fields blank
- Manual `clinic_phone` / `college_emergency_phone` override preserved
- Future placeholder keys: `clinic_contact_number`, `emergency_contact_number`, `exam_office_contact_number`, labels, scope keys
- No template edits in this phase

### EM-R4A — Exam forms template intake

- Template intake report: **`docs/ai/phase_reports/EXAM_FORMS_TEMPLATE_INTAKE.md`**
- Inspected envelope cover, attendance list, door list DOCX templates
- Documented existing placeholders, footer/logo/contact gaps, row reduction candidates
- **No DOCX template edits**

---

## Migrations created

| Migration | Description |
|-----------|-------------|
| `accounts/0020_staffprofile_mobile_number` | Optional `StaffProfile.mobile_number` |
| `exams_invigilation/0007_exam_invigilation_contact_setting` | `ExamInvigilationContactSetting` model |

---

## Tests / commands evidence

**Targeted checkpoint (107 tests passed):**

```bash
docker compose exec web python manage.py test \
  tests.test_exam_moderation_exam_forms \
  tests.test_exam_moderation_final_export \
  tests.test_exam_moderation_footer_context \
  tests.test_exam_moderation_moderation_form_docx_export \
  tests.test_exams_invigilation_contact_settings \
  tests.test_exams_invigilation_permissions \
  tests.test_staff_profile_mobile \
  --noinput
```

**Documentation checkpoint:**

```bash
docker compose exec web python manage.py check
```

**Full test suite not run** after these refinements.

---

## Intentionally unchanged

- **Separate ToS and Moderation Form exports** — distinct DOCX downloads and report codes (`TOS`, `EMF`)
- **Official exam form DOCX templates** — no footer/logo/contact placeholder placement until HoU approval
- **Footer visual placement** — context keys ready; templates unchanged
- **Logo placement** — existing embedded images preserved; no repositioning
- **Envelope cover row reduction** — not performed; awaits HoU visual approval
- **Manual phone override behavior** — clinic/emergency manual fields remain; manual wins over DB settings
- **Branch/approval permissions** — contact settings branch+unit scoped; department-only AC Head ownership deferred
- **Exam Moderation manual phone fields** — not removed from exam forms page

---

## Blockers needing HoU decision

1. **Footer placement** — DOCX footer section vs visible bottom row/table; exact token grammar
2. **Logo/header consistency** — attendance list has no embedded logo; envelope and door list do
3. **Envelope cover row reduction** — combine invigilator rows, compact contact row
4. **Exam office contact** — whether to show on envelope cover and in what layout
5. **Department-only AC Head ownership** — contact settings currently branch+unit; department stored for future refinement

---

## Recommended next phase

**Primary:** Wait for official HoU template sample/visual approval before **EM-R4B** (add footer/contact placeholders to existing exam form DOCX templates only — no model/view changes).

**Optional parallel planning:** Mobile autofill from `StaffProfile.mobile_number` for lecturer mobile on exam forms (ACC-R1 follow-up) — does not require template approval.

**Reference docs:**

- Template intake: **`docs/ai/phase_reports/EXAM_FORMS_TEMPLATE_INTAKE.md`**
- Prior hardening: **`docs/ai/phase_reports/EXAM_MODERATION_HARDENING_SUMMARY.md`**
