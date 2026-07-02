# Exam Moderation — hardening summary

Internal phase report for EM-1, EM-S1, EM-2A, PC routing/checklist fixes, and exam forms export. Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## Scope delivered

### EM-1 — CDP source / branch hardening (create path)

- Owner-only approved CDP picker on staff create path (coordinator/scheduled-faculty rules unchanged from CDP Builder cross-module policy).
- Branch shown in approved CDP picker label; create blocked when selected CDP has no branch.
- Audit **`EXAM_MODERATION_CREATED`** includes **`source_cdp_id`** when set.
- Superuser **`COURSE_DB`** / **`CDP_UPLOAD`** paths unchanged (no approved CDP requirement).

### EM-S1 — Secure package key workflow

- Fixed nested forms in package secret panel (generate/unlock actions work on edit page).
- Package secret panel visible before first save where applicable; secure uploads processed on earlier saves.
- **Owner-only** package key generation.
- Lecturer submit blocked when secure exam-paper uploads exist but no package key has been generated.
- Repeated upload success messages consolidated.

### PC routing by course specialization

- **`pc_resolution.resolve_program_coordinator_for_exam_moderation`** resolves PC from course specialization (not first PC row in database).
- **`sync_program_coordinator_for_request`** applied at create and before PC review task assignment.
- In-flight requests created with wrong PC may need re-submit or admin task reassignment.

### PC Step 5 — return and checklist fixes

- **Return for correction:** safe deletion when moderator ToS and moderation-form signatures share one **`Artifact`** (no **`DoesNotExist`** crash).
- **Checklist sign-off:** visible validation when PC checklist incomplete (client-side validation + error banner; no silent HTML5 **`required`** on hidden radios).

### Exam forms export (post-approval)

- Available after **`MODERATION_APPROVED`** on review page: **Exam forms (envelope, attendance, door list)**.
- Flow: upload Class Absent List PDF → parse student list → attendance checkboxes (default attending) → manual exam fields → ZIP of DOCX outputs (door lists batched by 30).
- Templates under **`media/exam_moderation_templates/exam forms/`** (deployment must include template pack; **`media/`** gitignored).

### EM-2A — Persist `source_cdp` and `branch`

- **`ExamModerationRequest.source_cdp`** (nullable FK, **`SET_NULL`**) and **`branch`** (`UtasBranch`, blank default).
- Set from approved CDP only on staff **`APPROVED_CDP`** create path; superuser manual paths keep **`source_cdp=None`**, **`branch=""`**.
- Branch shown in list subtitle and edit header when present; admin list/filter/raw_id.
- Audit create payload adds **`branch`** when set.

---

## Intentionally unchanged

| Area | Behavior |
|------|----------|
| **MID + FINAL from same CDP** | Still allowed (no duplicate blocking by CDP). |
| **ToS / moderation-form DOCX branch** | **`creator_branch_display()`** from lecturer **`StaffProfile`** — not **`request.branch`**. |
| **Export branch alignment (EM-2C)** | Deferred until product approves changing ToS/DOCX behavior. |
| **Legacy requests** | No automatic backfill of **`source_cdp`** / **`branch`** (EM-2B+ optional). |

---

## Data model changes

| Change | Migration |
|--------|-----------|
| **`ExamModerationExamFormsExport`** + related fields | `exam_moderation.0026_exam_forms_export` |
| **`ExamModerationRequest.source_cdp`**, **`branch`**, **`branch_display()`** | `exam_moderation.0027_exammoderationrequest_branch_and_more` |

No new migrations in this wrap-up.

---

## Key modules

| Area | Primary files |
|------|----------------|
| Create / CDP access | `forms.py`, `views.py`, `apps/cdp_builder/access.py` |
| Package secret | `package_secret.py`, `view_helpers_secure.py`, `partials/package_secret_panel.html` |
| PC resolution | `pc_resolution.py`, `views.py` (`_ensure_pc_review_task`) |
| PC Step 5 | `step5_pc.py`, `partials/moderation_form_step5.html`, signature clear helpers in `views.py` |
| Exam forms | `exam_forms_services.py`, `exam_forms_docx.py`, `exam_forms_views.py` |
| Branch display (ToS, unchanged) | `moderation_form_header.py` (`creator_branch_display`) |

---

## Regression tests (targeted)

130 tests OK in wrap-up bundle:

- `tests.test_exam_moderation_create_source`
- `tests.test_exam_moderation_cdp_access`
- `tests.test_exam_moderation_package_secret`
- `tests.test_exam_moderation_upload_requirements`
- `tests.test_exam_moderation_secure_papers`
- `tests.test_exam_moderation_exam_paper_pdf`
- `tests.test_exam_moderation_tos_signature`
- `tests.test_exam_moderation_moderation_form_docx_export`
- `tests.test_exam_moderation_workflow_semantics`
- `tests.test_exam_moderation_pc_routing`
- `tests.test_exam_moderation_step5_pc_completion`
- `tests.test_exam_moderation_step5_pc_checklist`
- `tests.test_exam_moderation_exam_forms`

Full suite not run in wrap-up.

---

## Manual smoke checklist (trial)

- [ ] Lecturer creates request from approved CDP; branch visible; audit shows **`source_cdp_id`** / **`branch`**.
- [ ] MID and FINAL from same CDP both creatable.
- [ ] Secure upload → owner generates package key → moderator unlocks and views papers.
- [ ] Submit blocked without key when secure uploads present.
- [ ] Lecturer submit routes PC task to specialization-matched PC.
- [ ] PC return-for-correction clears signatures without error.
- [ ] PC checklist incomplete shows visible error (not silent).
- [ ] After approval, exam forms ZIP downloads with expected DOCX set.
- [ ] ToS/DOCX branch still matches lecturer profile branch (not CDP branch on legacy display path).

---

## Open / optional next

- **EM-2B:** backfill **`source_cdp`** / **`branch`** on legacy requests; optional review/history display.
- **EM-2C:** use persisted **`request.branch`** in exports when explicitly scoped.
- **Exam forms polish:** invigilator signature images; pre-fill exam date from Step 5.
- **In-flight PC correction:** re-submit or admin reassignment for requests created before PC routing fix.
- **Template pack:** ensure **`media/exam_moderation_templates/exam forms/`** exists on each deployment host.

---

## Audit / traceability

- Create, package key, workflow transitions, exam forms generation, and PC actions continue through existing Exam Moderation audit patterns and central scoped Audit Log helpers.
- No new visible per-module raw activity timelines on detail pages.
