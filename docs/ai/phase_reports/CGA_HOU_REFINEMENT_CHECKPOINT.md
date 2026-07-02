# Course Grade Analysis — HoU refinement checkpoint

Internal phase report for **CGA-R1 through CGA-R7B** (HoU-requested Course Grade Analysis refinements). Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

Phase summary: post-approval operational polish, consolidated Student Marks Report UX, official SMR export preparation, approval workflow simplification, and CIMS verification upload shell.

---

## Scope

HoU-directed refinements to Course Grade Analysis (`apps.final_results`) covering:

- Roster integrity and staff-facing language
- Per-student exam status and truthful derived totals
- Consolidated Student Marks Report page and readiness cleanup
- Student-facing marks DOCX export (separate from official SMR)
- Official Student Marks Report template intake and export alignment
- Approval workflow change: **Coordinator → PC → HoU** (legacy AC verifier path preserved)
- Post-approval **CIMS marks verification** upload shell (no extraction/comparison yet)

**Explicitly out of scope for this checkpoint:**

- Real CIMS PDF extraction or marks comparison
- AC Head follow-up page
- Official DOCX visual layout redesign
- Changes to branch/section access rules beyond existing CGA-1–2D behaviour
- Full test suite regression after these refinements

---

## Completed phase summaries

### CGA-R1 — Roster mismatch hard block + staff-facing wording

- Hard block when uploaded Class Absent Percentage PDF course code/title does not match the offering
- Staff-facing labels: **student list** (not roster/canonical/absent-percentage jargon in primary UI)
- Student list upload closed once marks have started
- Collapsed approval cards on offering detail

### CGA-R2 — Student status/remarks + truthful derived totals

- **`FinalResultsTheoryMark.exam_status`** and **`status_remarks`**
- Derived exam-status totals and course totals reflect entered status (not silent overrides)
- Migration **`0014_finalresultstheorymark_exam_status_and_more`**

### CGA-R3 / R3B / R3C — Consolidated Student Marks Report page

- Single **Student Marks Report** preview on offering detail
- Removed separate Observations & Recommendations readiness card from normal UI flow
- Readiness checks aligned with consolidated report bar
- Mid-analysis and theory report context preserved for exports where applicable

### CGA-R4 — Student-facing marks DOCX export

- **`build_student_marks_list_export`** / **`final_results_export_student_marks_list_docx`**
- Lightweight student marks list DOCX (not the official SMR template)
- Branch-scoped export access enforced

### CGA-R5A — Official SMR template intake

- Template intake report: **`docs/ai/phase_reports/CGA_OFFICIAL_SMR_TEMPLATE_INTAKE.md`**
- Documents official template placeholders, footer tokens, AC legacy flags, and fidelity constraints
- No real HoU Applied Science sample in repo at intake time

### CGA-R5B — Official SMR export alignment

- **`resolve_official_smr_template_path()`** and settings **`FINAL_RESULTS_OFFICIAL_SMR_TEMPLATE`**
- Footer context, AC legacy render flags, graceful missing-template handling on export
- Official template file path configurable; layout unchanged

### CGA-R6B — Approval workflow: Coordinator → PC → HoU

- Coordinator **Sign and submit to Program Coordinator** (direct to **`SUBMITTED_TO_PC`**)
- AC verifier dropdown removed from submit form for new submissions
- Legacy AC verifier approval path retained for in-flight rows at **`SUBMITTED_TO_AC_VERIFIER`** / **`AC_VERIFIED`**
- Audit action **`FINAL_RESULTS_APPROVAL_SUBMITTED_TO_PC`** on new submit path
- Signature trail context conditional on whether AC stage applies

### CGA-R7B — Post-approval CIMS verification upload shell

- **`FinalResultsCimsVerification`** model + migration **`0015_finalresultscimsverification`**
- PDF upload via existing **`Artifact`** pattern (**`FINAL_RESULTS_CIMS_MARKS_PDF`**)
- Status **`UPLOADED_PENDING_REVIEW`** only in this phase
- **`extracted_*`** / **`comparison_*`** JSON record sample-blocked state (no parser)
- Permissions: **`user_may_upload_cims_verification`** / **`user_may_view_cims_verification`** (post-**APPROVED** only; branch-scoped; not **`user_may_manage_offering()`**)
- Routes: **`final_results_cims_verification_detail`**, **`final_results_cims_verification_upload`**
- Central audit **`FINAL_RESULTS_CIMS_UPLOADED`**
- **No** extraction, comparison, or AC Head submission

---

## Migrations created (this refinement programme)

| Migration | Purpose |
|-----------|---------|
| **`final_results.0014_finalresultstheorymark_exam_status_and_more`** | Per-student **`exam_status`**, **`status_remarks`**, derived total behaviour |
| **`final_results.0015_finalresultscimsverification`** | **`FinalResultsCimsVerification`** post-approval CIMS upload shell |

*(CGA-1–2D migrations **`0012`**, **`0013`** remain the branch/section foundation — unchanged by this checkpoint.)*

---

## Approval workflow transition summary

| Aspect | Before R6B (typical new flow) | After R6B |
|--------|-------------------------------|-----------|
| Coordinator submit target | AC verifier selection → **`SUBMITTED_TO_AC_VERIFIER`** | Direct → **`SUBMITTED_TO_PC`** |
| AC verifier UI on submit | Dropdown on offering detail | Removed for new submissions |
| PC / HoU chain | PC after AC sign-off | PC after coordinator sign-off |
| Legacy in-flight rows | AC verifier path | **Preserved** — existing statuses and actions still work |
| Post-approval locks | Unchanged | Unchanged |
| CIMS upload | N/A | Available only after **`APPROVED`** |

Formal approval chain for new submissions: **Course Coordinator → Program Coordinator → Head of Unit**.

---

## Official DOCX status

| Output | Status |
|--------|--------|
| **Student-facing marks list DOCX (R4)** | Shipped — lightweight export, not official SMR layout |
| **Official Student Marks Report DOCX (R5B)** | Export path + footer/context/AC flags aligned to intake report; template resolver + graceful missing-file handling |
| **Visual layout redesign** | **Not done** — waits for HoU Applied Science official sample/template |
| **Footer token grammar (e.g. APS / ApChe)** | Documented in R5A intake; **confirm with official sample** before visual redesign |

---

## CIMS status and blockers

| Item | Status |
|------|--------|
| Upload shell (R7B) | **Shipped** — PDF stored as **`Artifact`**, verification row created |
| Extraction | **Blocked** — no official CIMS marks PDF sample in repo/media/fixtures |
| Comparison vs **`calculate_offering_results()`** | **Not started** (R7D) |
| Discrepancy review table | **Not started** |
| Submit matched verification to AC Head | **Not started** (R7E) |
| AC Head semester-grouped follow-up page | **Not started** (R8 — separate from formal CGA approval) |

**Blocker for R7C:** HoU/Nabil must provide a real **CIMS marks PDF sample** so extraction can be implemented without guessing layout.

---

## Tests / commands evidence

Targeted checkpoints only — **full suite not run** after these CGA refinements.

| Checkpoint | Result |
|------------|--------|
| R1–R4 targeted regression | **123 / 123 passed** |
| R1–R6B targeted regression | **145 / 145 passed** |
| R5B targeted regression | **150 / 150 passed** |
| R7B + CGA regression modules | **52 / 52 passed** (`test_final_results_cims_verification`, `test_final_results_approval_workflow`, `test_final_results_branch_scope`, `test_final_results_section_contributions`) |

Representative Docker commands:

```bash
docker compose exec web python manage.py check
docker compose exec web python manage.py makemigrations final_results --name finalresultscimsverification
docker compose exec web python manage.py migrate --noinput
docker compose exec web python manage.py test \
  tests.test_final_results_cims_verification \
  tests.test_final_results_approval_workflow \
  tests.test_final_results_branch_scope \
  tests.test_final_results_section_contributions \
  --noinput
```

---

## Intentionally unchanged

- **Official DOCX visual layout** — template file and pixel/layout fidelity not redesigned in this programme
- **CIMS extraction and comparison** — deferred pending sample (R7C+)
- **AC Head follow-up page** — separate future phase (R8)
- **Legacy AC verifier rows** — in-flight offerings at AC stages retain existing behaviour
- **Branch scoping (CGA-1)** and **section contribution rules (CGA-2B–2D)** — not weakened for CIMS or approval changes
- **Student-facing marks export semantics (R4)** — unchanged by R5B official SMR work
- **Central audit patterns** — extended with new actions only; no per-module activity timelines on detail pages

---

## Recommended next phase

1. **Exam Moderation HoU refinements** — unless a **CIMS marks PDF sample** is provided first.
2. If sample arrives: **CGA-R7C** (CIMS extraction) → **R7D** (comparison) → **R7E** (submit to AC Head) → **R8** (AC Head follow-up UI).
3. **Official SMR visual redesign** — after HoU Applied Science sample/template and footer token confirmation.

---

## Related documents

- **`docs/ai/DELIVERY_LEDGER.md`** — checkpoint entry
- **`docs/ai/MODULE_REGISTRY.md`** — Course Grade Analysis row
- **`docs/ai/OPEN_BACKLOG.md`** — completed items and remaining CGA blockers
- **`docs/ai/phase_reports/CGA_OFFICIAL_SMR_TEMPLATE_INTAKE.md`** — R5A intake
- **`docs/ai/phase_reports/CGA_BRANCH_SECTION_UPGRADE_FINAL_SUMMARY.md`** — CGA-1–2D foundation
