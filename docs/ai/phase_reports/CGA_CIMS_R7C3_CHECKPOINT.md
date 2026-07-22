# Course Grade Analysis — CIMS verification package checkpoint

Internal phase report for **CGA-CIMS-R7C1 through R7C3B** (post-approval CIMS Mark List verification against approved Course Grade Analysis results). Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## A. Summary

CIMS verification is now a **post-approval handler package workflow**. It does **not** reopen or change the approved CGA result, marks, grades, or formal **Coordinator → PC → HoU** approval statuses.

Each **responsible handler** (section lecturer or coordinator for coordinator-owned sections) has one **verification package** per approved offering. The handler uploads one or more **official CIMS Mark List PDFs** for their assigned sections. The system parses each PDF, aggregates rows across uploads, and **compares the combined CIMS data against approved CGA computed results** for all students in the handler's assigned sections.

When every assigned section is covered and all comparison rows match, the package status becomes **MATCHED**. The handler may **submit the package to AC Head**. Submitted packages appear in the **CIMS verified results** inbox for scoped Assessment Committee Heads. Comparison evidence is **frozen** after submission; further PDF uploads are blocked until a future return/correction phase.

---

## B. Workflow

```
Approved CGA offering (approval_status = APPROVED)
    ↓
Handler package ensured (one per offering + handler + assigned sections snapshot)
    ↓
Handler uploads CIMS Mark List PDF(s) to own package
    ↓
Parse on upload → aggregate comparison refresh
    ↓
Package status:
    NOT_UPLOADED
    PARTIALLY_UPLOADED   (missing section(s) or students in CIMS)
    MATCHED              (all assigned sections covered; no blocking mismatches)
    DIFFERENCES_FOUND    (parsed uploads present but mismatches/blockers remain)
    ↓ (handler submit when MATCHED + can_submit_to_ac_head)
    SUBMITTED_TO_AC_HEAD (evidence frozen; uploads locked)
    ↓
AC Head verified-results inbox (scoped read-only review)
```

**Future (not shipped):** **`NEEDS_CORRECTION`** after AC Head return → handler re-upload → resubmit.

Legacy **R7B offering-level** CIMS upload routes remain for compatibility (redirect to handler package); uploads with **`package=null`** are not backfilled in this programme.

---

## C. Data model

### `FinalResultsCimsVerificationPackage`

Handler-scoped package: unique on **`(offering, handler)`**.

| Field | Role |
|-------|------|
| **`assigned_sections_json`** | Normalized section labels snapshotted at package create |
| **`status`** | Package workflow status (see workflow above) |
| **`comparison_summary_json`** | Aggregate comparison counts, missing sections, **`can_submit_to_ac_head`** |
| **`comparison_rows_json`** | Per-student comparison rows (status, marks, grades) |
| **`compared_at`** | Last comparison refresh timestamp |
| **`submitted_to_ac_head_by`** | User who submitted to AC Head |
| **`submitted_to_ac_head_at`** | Submission timestamp |
| **`remarks`** | Reserved for future AC Head return notes (R7C4) |

### `FinalResultsCimsVerification`

Upload child row (one per PDF). Legacy rows may have **`package=null`** from R7B.

| Field | Role |
|-------|------|
| **`package`** | FK to handler package (nullable for legacy) |
| **`parsed_section`** | Section extracted from PDF |
| **`parse_status`** | **`PENDING`** / **`PARSED`** / **`FAILED`** |
| **`parse_error`** | Parser failure message |
| **`extracted_summary_json`** / **`extracted_rows_json`** | Parsed CIMS metadata and rows |

**Migration:** **`final_results.0017_finalresultscimsverification_parse_error_and_more`** (R7C2A).

---

## D. Permissions matrix

| Actor | View offering CIMS table | View package detail | Upload PDF | Submit to AC Head | AC Head inbox |
|-------|-------------------------|---------------------|------------|-------------------|---------------|
| **Handler** | Own row | Own package | Own package, post-approval | Own **MATCHED** package | No |
| **Course coordinator** | All handler rows | All packages | No | No | No |
| **PC / HoU** | Read-only packages | Read-only | No | No | No |
| **Assessment Committee HEAD** | No | **Submitted** packages only, scoped | No | No | Yes, scoped |
| **Superuser** | All | All | Any package (until submitted) | Any **MATCHED** | All |
| **Cross-branch user** | Denied | Denied | Denied | Denied | Denied |

**Branch:** enforced via **`user_branch_matches_offering`** and offering delivery branch for handlers/coordinators/PC/HoU.

**AC Head scope:** Assessment Committee **`HEAD`** membership + offering branch + course unit (canonical unit key) — not PC/HoU role proxy.

**Submitted packages:** read-only for all viewers; upload and submit disabled.

---

## E. AC Head source of truth

- **No new `AC_HEAD` Role row** was added.
- AC Head access uses existing **`CommitteeDefinition.key = ASSESSMENT_COMMITTEE`** with **`CommitteeMembership.role = HEAD`** (same pattern as Exams & Invigilation cycle management).
- Scope matches **committee branch + unit** to **offering delivery branch + `course.unit`** (via **`_canonical_engineering_unit_key`**).
- **Operational dependency:** Assessment Committee HEAD records must be seeded per branch/unit (e.g. committee seed modules, admin assignment). Empty inbox if no HEAD membership exists for the deployment scope.
- **Superuser** may view all submitted packages and use branch filter on the inbox.

Helpers: **`user_is_cims_ac_head_for_offering`**, **`user_may_view_cims_ac_head_table`**, **`visible_cims_packages_for_ac_head`** in **`apps/final_results/cims_verification.py`**.

---

## F. Routes / UI

| Route | Name | Purpose |
|-------|------|---------|
| **`/final-results/offering/<pk>/cims-verification/package/<package_id>/`** | **`final_results_cims_package_detail`** | Package evidence, comparison, upload (handler), submit (handler when MATCHED) |
| **`/final-results/offering/<pk>/cims-verification/package/<package_id>/upload/`** | **`final_results_cims_package_upload`** | POST PDF upload |
| **`/final-results/offering/<pk>/cims-verification/package/<package_id>/submit/`** | **`final_results_cims_package_submit`** | POST submit to AC Head |
| **`/final-results/cims/ac-head/`** | **`final_results_cims_ac_head_list`** | AC Head verified-results inbox |

**Legacy (compat):**

- **`final_results_cims_verification_detail`** — redirects handler to own package
- **`final_results_cims_verification_upload`** — redirects; no legacy upload

**Navigation:**

- Dashboard **Course Grade Analysis** card: **CIMS verified results** link when **`can_view_cims_ac_head_verified_results`**
- CGA list header: same link for AC Head / superuser
- Context flag from **`apps/dashboard/context_processors.py`**

**Templates:** **`cims_package_detail.html`**, **`partials/offering_cims_verification.html`**, **`cims_ac_head_list.html`**

---

## G. AuditLog

Central audit via **`audit_final_results_offering()`** on **`FinalResultsOffering`**. No raw student names in payloads.

| Action | When |
|--------|------|
| **`FINAL_RESULTS_CIMS_PACKAGE_CREATED`** | Handler package first created |
| **`FINAL_RESULTS_CIMS_PDF_UPLOADED`** | PDF stored on package |
| **`FINAL_RESULTS_CIMS_PARSED`** | Parse succeeded |
| **`FINAL_RESULTS_CIMS_PARSE_FAILED`** | Parse failed |
| **`FINAL_RESULTS_CIMS_COMPARISON_COMPLETED`** | Package comparison refreshed |
| **`FINAL_RESULTS_CIMS_PACKAGE_SUBMITTED_TO_AC_HEAD`** | Handler/superuser submit |

No new audit action for inbox list viewing. No visible raw activity timeline on package detail pages.

---

## H. Tests

Targeted checkpoints only — **full suite not run** after R7C programme.

| Phase | Focus | Count |
|-------|--------|-------|
| **R7C1** | PDF parser, handler sections, aggregate comparison | **32** |
| **R7C2A** | Package model, services, refresh | **46** |
| **R7C2B** | Upload UI, permissions, parse-on-upload, legacy routes | **68** |
| **R7C3A** | Submit, upload lock, evidence freeze | **75** |
| **R7C3B** | AC Head inbox, scope, read-only detail | **137** |

Primary modules: **`test_final_results_cims_mark_list_pdf`**, **`test_final_results_cims_handler_sections`**, **`test_final_results_cims_comparison`**, **`test_final_results_cims_packages`**, **`test_final_results_cims_verification`**, **`test_final_results_branch_scope`**.

Example command (R7C3B checkpoint):

```bash
docker compose exec web python manage.py test \
  tests.test_final_results_cims_verification \
  tests.test_final_results_cims_packages \
  tests.test_final_results_branch_scope \
  --noinput
```

---

## I. Deferred work

| Item | Notes |
|------|--------|
| **R7C4 AC Head return/correction** | Set **`NEEDS_CORRECTION`**, remarks, unlock handler re-upload |
| **Handler re-upload after return** | Blocked until R7C4 |
| **AC Head remarks on return** | **`package.remarks`** field exists; UI/workflow deferred |
| **Optional comparison export** | Spreadsheet/PDF of comparison rows for AC Head archive |
| **Optional multi-section single-PDF parser** | One PDF spanning multiple sections |
| **Legacy `package=null` cleanup** | R7B rows valid; no risky backfill in R7C |
| **Committee HEAD seed verification** | Ops checklist before departmental go-live |
| **Official SMR visual redesign** | Separate HoU refinement track |
| **DOCX template changes** | None in R7C |

---

## Intentionally unchanged

- **`FinalResultsOffering.approval_status`** and formal approval workflow statuses
- Marks, grade calculations, theory/lab entry
- PC/HoU approval signatures and saved-signature behaviour
- Official Student Marks Report DOCX templates and export layout
- Legacy AC verifier approval path for in-flight offerings

---

## Key files

| Area | Path |
|------|------|
| Parser | **`apps/final_results/cims_mark_list_pdf.py`** |
| Handler sections | **`apps/final_results/cims_handler_sections.py`** |
| Comparison | **`apps/final_results/cims_comparison.py`** |
| Package services | **`apps/final_results/cims_packages.py`** |
| Permissions / AC Head scope | **`apps/final_results/cims_verification.py`** |
| Views / URLs | **`apps/final_results/views.py`**, **`urls.py`** |
| Models | **`apps/final_results/models.py`** |
