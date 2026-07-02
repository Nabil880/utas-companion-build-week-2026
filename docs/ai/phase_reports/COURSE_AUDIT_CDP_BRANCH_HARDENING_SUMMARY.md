# Course Audit — CDP branch hardening summary

Internal phase report for CA-1, CA-2, CA-2B, and CA-3. Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## Scope delivered

### CA-1 — CDP picker / access / branch validation

- **`approved_cdps_for_course_audit(user)`** in `apps/cdp_builder/access.py` (mirrors Exam Moderation helper pattern).
- **`user_can_use_cdp_for_course_audit`** enforced at create — **owner/coordinator only**; scheduled lecturers and signature-only staff **cannot** start Course Audit from an approved CDP (not CGA-style section-lecturer access).
- **`audit_course_choice_dicts`** uses central helper; approved CDP picker label includes branch prefix when set (e.g. `Muscat · EGCO3120 — … · Fall · 2025-26 · Rev 1`).
- Create blocked when selected approved CDP has no **`CDPDocument.branch`**.
- **`COURSE_AUDIT_CREATED`** central audit **`after`** includes **`course`**, **`cdp_document_id`**, and **`branch`** when set.

### CA-2 — Branch snapshot and display

- **`CourseAuditRequest.branch`** (`UtasBranch`, blank default for legacy rows).
- Set from **`cdp_document.branch`** at create only — not guessed from **`Course`** or creator **`StaffProfile`**.
- **`branch_display()`** and **`delivery_branch_display()`** on request; legacy rows with blank stored **`branch`** may show linked CDP branch for display only (stored value unchanged).
- Branch shown in **list** subtitle and **detail** overview; **admin** list display and filter.

### CA-2B — Legacy branch backfill command

- **`apps/course_audit/branch_backfill.py`** — classify, report, and apply helpers.
- Management command **`report_course_audit_branch_backfill`** — **dry-run by default**; **`--apply`** required to write.
- Updates only when **`CourseAuditRequest.branch`** is blank **and** **`cdp_document`** exists **and** **`cdp_document.branch`** is non-blank.
- Does **not** infer from **`Course.branch`**, **`StaffProfile.branch`**, course code, semester, or academic year.
- Does **not** modify rows with **`cdp_document=NULL`** or blank CDP branch.
- No **`AuditLog`** entries; no workflow, DOCX, AI, or PC/CC routing changes.

**Dry-run (local dev, illustrative):**

```bash
docker compose exec web python manage.py report_course_audit_branch_backfill
```

| Metric | Count |
|--------|-------|
| Total `CourseAuditRequest` rows | 19 |
| Blank `branch` | 19 |
| Already populated | 0 |
| Backfill candidates | 14 |
| Unresolved | 5 |

Output: **DRY RUN — no records updated.**

**Ops-controlled apply (not run automatically):**

```bash
docker compose exec web python manage.py report_course_audit_branch_backfill --apply
```

### CA-3 — CC reviewer scoping from delivery branch

- **`CourseAuditRequest.audit_delivery_branch_for_scoping()`** — branch priority: **`request.branch`** → linked **`cdp_document.branch`** → creator **`StaffProfile.branch`** legacy fallback only; never **`Course.branch`**.
- **`_unit_level_curriculum_committee_for_audit`** in **`apps/course_audit/ui_helpers.py`** uses delivery branch for Curriculum Committee lookup; unit matching unchanged.
- Committee queryset filtered with **`branch__iexact`** when branch is non-blank (case-insensitive match, e.g. **`Muscat`** vs committee **`MUSCAT`**).
- **`cc_users_for_audit`** picks up updated scoping; **`set_cc_reviewer`** and **`send_to_cc`** validation unchanged in pattern (still call **`cc_users_for_audit`**).
- **Detail UI:** empty-state message when no CC reviewers configured for unit + delivery branch (includes **`delivery_branch_display`** when available).
- **No auto-reassign** of existing **`cc_assigned_to`** or in-flight **`COURSE_AUDIT_CC_REVIEW_SIGN`** tasks.

**Targeted tests (CA-3 checkpoint):** **30 passed**

```bash
docker compose exec web python manage.py test tests.test_course_audit_workflow tests.test_course_audit_cdp_access tests.test_course_audit_cc_branch_scoping --noinput
```

---

## Intentionally unchanged

| Area | Behavior |
|------|----------|
| **Owner → PC → CC workflow** | Status sequence, manual PC pick, **`send_to_cc`** task creation unchanged. |
| **PC assignment** | **`program_coordinator_users_for_audit`** global role list unchanged. |
| **AI pipeline** | Handout review, Celery jobs, staged pipeline unchanged. |
| **Official DOCX** | Course Audit Form generation unchanged; no branch placeholder added. |
| **CDP access** | Owner/coordinator-only create rules unchanged. |
| **In-flight CC** | Existing **`cc_assigned_to`** and CC tasks not auto-reassigned. |

---

## Data model changes

| Change | Migration |
|--------|-----------|
| **`CourseAuditRequest.branch`** | `course_audit.0013_courseauditrequest_branch` |

No new migrations in CA-2B or CA-3.

---

## Key modules

| Area | Primary files |
|------|----------------|
| CDP access | `apps/cdp_builder/access.py` |
| Picker labels / CC scoping | `apps/course_audit/ui_helpers.py` |
| Create + audit | `apps/course_audit/services.py` |
| Model / display / scoping helpers | `apps/course_audit/models.py` |
| Legacy backfill | `apps/course_audit/branch_backfill.py`, `management/commands/report_course_audit_branch_backfill.py` |
| List/detail UI | `templates/course_audit/list.html`, `detail.html` |
| Admin | `apps/course_audit/admin.py` |
| CC branch scoping tests | `tests/test_course_audit_cc_branch_scoping.py` |

---

## Regression tests (targeted)

**CA-3 checkpoint bundle (30 tests):**

- `tests.test_course_audit_workflow`
- `tests.test_course_audit_cdp_access`
- `tests.test_course_audit_cc_branch_scoping`

**CA-2B bundle (28+ tests)** also includes:

- `tests.test_course_audit_branch_backfill_command`
- `tests.test_cross_module_cdp_usage`

Full suite not run in checkpoint.

---

## Manual smoke checklist (trial)

- [ ] CDP owner sees approved CDPs with branch in create picker.
- [ ] Branchless approved CDP cannot start Course Audit.
- [ ] Scheduled lecturer / signature-only staff cannot POST create for owner CDP.
- [ ] New audit list/detail show **Branch:** from stored snapshot.
- [ ] Legacy audit with blank **`branch`** but linked CDP still shows branch in UI (display fallback).
- [ ] **`report_course_audit_branch_backfill`** dry-run reports candidates/unresolved; **`--apply`** updates safe rows only.
- [ ] CC reviewer dropdown shows members from **delivery branch** unit Curriculum Committee (not creator profile branch when they differ).
- [ ] Empty CC reviewer list shows operational message with delivery branch when known.
- [ ] Owner → upload → sign → PC → AI → CC workflow unchanged.
- [ ] Course Audit Form DOCX download still works after PC/CC sign-off.

---

## Deployment recommendation

Before or alongside CA-3 rollout in environments with legacy rows:

1. Run **`report_course_audit_branch_backfill`** dry-run to review candidates and unresolved rows.
2. Apply with **`--apply`** when ops approves (populates **`request.branch`** from linked CDP only; scoping already falls back to CDP branch when **`request.branch`** is blank).

---

## Open / optional next

- **CA-4:** official DOCX branch alignment only after HoU/template review.

---

## Audit / traceability

- **`COURSE_AUDIT_CREATED`** enriched in CA-1; other workflow audit actions unchanged.
- Backfill command does not write **`AuditLog`** entries.
- CA-3 does not add new audit actions; CC selection validation tightened via existing **`set_cc_reviewer`** / **`send_to_cc`** paths.
- No new visible per-module raw activity timelines on detail pages.
