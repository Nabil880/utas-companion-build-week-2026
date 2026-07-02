# CDP Builder upgrade — final summary

Internal phase report for the CDP Builder major upgrade. Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## Scope delivered

### 1. Branch-scoped CDP records

- **`CDPDocument.branch`** auto-scoped from creator **`StaffProfile.branch`** on create/clone.
- Branch shown **read-only** in staff UI; no branch selector or edit field.
- Duplicate prevention includes branch: same course + term + year + **branch** blocked; different branch allowed.
- Creators without a resolvable branch cannot create CDPs.

### 2. Approved CDP visibility and download

- Approved CDPs appear read-only under **My CDPs** for:
  - owner / coordinator
  - scheduled faculty / lecturers
  - prepared-by / agreed-by / signature staff
- Authorized attached staff may download approved exports (DOCX).
- Non-owner attached staff cannot edit, submit, approve, or return.

### 3. Cross-module CDP usage rules

| Module | Who may use an approved CDP |
|--------|----------------------------|
| Exam Moderation | Owner / coordinator only |
| Course Audit | Owner / coordinator only |
| Course Grade Analysis | Owner / coordinator **or** scheduled faculty |
| Signature-only staff | Excluded from CGA, Exam Moderation, Course Audit |

CGA branch/section workflow for scheduled lecturers is **complete** (CGA-1–2D). See **`docs/ai/phase_reports/CGA_BRANCH_SECTION_UPGRADE_FINAL_SUMMARY.md`**.

### 4. Course-type practical / lab behavior

- Driven by catalog **`Course.course_type`** using the existing CGA scheme (`lab_total > 0`).
- No-lab courses: hide practical weekly distribution and practical assessment rows in edit UI.
- DOCX export omits practical sections when not applicable.
- AI practical evidence stage short-circuits when not applicable.

### 5. Creator AI Review governance

Staff-facing label remains **AI Review** / **Run AI Review** only.

Internal behavior (not exposed in normal staff UI):

- First successful owner **`OWNER_REVIEW`** creates an immutable internal baseline (`CDPAIReviewBaseline`).
- Later creator runs use internal follow-up comparison when a baseline exists.
- Manual creator runs limited to **3** per CDP (`trigger=manual` or legacy jobs without trigger).
- On submit for approval: if no baseline and no active creator job → enqueue **`OWNER_REVIEW`** with **`trigger=submit_auto`**.
  - Submission never blocked on AI provider or Celery failure.
  - **`submit_auto`** jobs do not count toward the manual 3-run limit.

### 6. Program Coordinator approval AI

- Approval AI remains approval-focused; v3 stages 1–4 unchanged.
- Creator context (baseline + latest completed owner/follow-up result) injected into **approver synthesis only**.
- Approver output schema unchanged.
- Readiness gating:
  - Baseline exists → proceed with creator context when available.
  - Active creator prep → neutral “being prepared” message; no approval job enqueued.
  - Failed automatic prep → degraded approval AI without creator context; PC sign/reject not blocked.
- PC task UI uses operational wording only (no baseline/snapshot/follow-up labels).

### 7. Safe purge utility

- **`manage.py purge_cdp_documents --dry-run`** — inventory only, no deletes.
- **`manage.py purge_cdp_documents --confirm-delete-all-cdps`** — destructive; requires explicit flag.
- Deletes CDPs and directly related CDP-owned records in safe order.
- Preserves users, staff profiles, catalog, templates, CGA, Exam Moderation, and Course Audit records (Course Audit `cdp_document` SET_NULL only).

---

## Key migrations (already in repo)

| Migration | Purpose |
|-----------|---------|
| `0008_cdpdocument_branch` | Branch field on CDPDocument |
| `0009_cdpaireviewbaseline` | Internal AI baseline snapshot |
| `0010_alter_cdpaireviewjob_purpose` | FOLLOW_UP_REVIEW purpose |

---

## Regression coverage (automated)

Targeted CDP upgrade suites (203 tests) — all passed:

- Branch scope, approved attached access, faculty access, cross-module usage
- Practical/lab conditional behavior
- Creator AI baseline, follow-up, manual limit, submit-time prep
- Approval AI baseline context, background jobs, permissions, wording
- Signoff flow, submitted/approved actions, purge command
- Exam Moderation create source, Course Audit workflow (CDP linkage smoke)

---

## Manual smoke-test checklist

### Branch

- [ ] Create CDP as staff with branch on profile → branch auto-scoped and read-only on edit.
- [ ] Creator without branch → create blocked with clear message.
- [ ] Duplicate same course + term + year + **same branch** → blocked.
- [ ] Same course + term + year + **different branch** → allowed.

### CDP access

- [ ] Owner sees own CDPs in list and can edit drafts.
- [ ] Scheduled lecturer sees **approved** CDP read-only; can download DOCX; cannot edit.
- [ ] Prepared-by / signature staff sees approved CDP read-only; can download DOCX; cannot edit.
- [ ] Non-owner attached staff cannot submit, approve, or return.
- [ ] Outsider cannot preview or download.

### Cross-module

- [ ] Owner uses approved CDP for Exam Moderation create.
- [ ] Scheduled lecturer **cannot** use approved CDP for Exam Moderation.
- [ ] Owner uses approved CDP for Course Audit.
- [ ] Scheduled lecturer **cannot** use approved CDP for Course Audit.
- [ ] Owner **and** scheduled lecturer can use approved CDP for Course Grade Analysis.
- [ ] Signature-only staff **cannot** use approved CDP for Course Grade Analysis.

### Practical / lab

- [ ] Type 4 / no-lab course: practical weekly distribution hidden in edit UI.
- [ ] Type 4 / no-lab DOCX: no practical weekly table.
- [ ] Lab/practical course type: practical sections visible and exported.

### Creator AI Review

- [ ] First **Run AI Review** completes and shows structured results.
- [ ] Second **Run AI Review** completes (staff UI still says AI Review only).
- [ ] Page/task HTML contains no: baseline, snapshot, follow-up review, KPI, pillar, measurement dashboard.
- [ ] Fourth manual **Run AI Review** blocked with approved operational limit message.
- [ ] No-lab course AI Review does not flag missing practical weekly distribution.

### Submit / approval AI

- [ ] Submit CDP without prior manual AI → doc reaches SUBMITTED; internal prep queued (check jobs or PC pending message).
- [ ] PC task shows neutral pending message while creator prep is running.
- [ ] After prep completes, PC **Run AI review for approval** returns approval-oriented structured output.
- [ ] PC output contains no baseline/snapshot/follow-up wording.
- [ ] PC can sign or reject while AI prep is pending or after failed prep.

### Purge

- [ ] `purge_cdp_documents --dry-run` prints counts; database unchanged.

---

## Deferred / follow-up

- **CGA branch/section upgrade:** completed — see **`CGA_BRANCH_SECTION_UPGRADE_FINAL_SUMMARY.md`** (optional polish items in **`OPEN_BACKLOG.md`**).
- **Regression:** full Django suite **3558 tests OK** (20 skipped) as of CGA checkpoint; ensure trial staff profiles have **`StaffProfile.branch`** set before manual CDP create smoke tests.

---

## Destructive purge (operators only)

**Only after backup and explicit review:**

```bash
docker compose exec web python manage.py purge_cdp_documents --confirm-delete-all-cdps
```

Always run `--dry-run` first. This permanently deletes all CDP documents and CDP-owned related records in the dev/staging database.
