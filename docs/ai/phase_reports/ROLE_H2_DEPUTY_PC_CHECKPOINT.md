# Deputy Program Coordinator — checkpoint (ROLE-H2)

Internal phase report for **ROLE-H2-1A** through **ROLE-H2-1F**. Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## Scope

Branch-scoped **Program Coordinator** selection and **Deputy Program Coordinator** delegation across four PC-stage workflow modules, with shared accounts foundation:

- **Foundation (1A/1B):** `DEPUTY_PC` role, `user_is_deputy_pc()`, and `approval_candidates.py` branch-scoped candidate helpers.
- **Course Audit (1C):** branch-scoped PC selector on send-to-PC; PC delegates via `pc_assigned_to`.
- **CDP Builder (1D):** branch-scoped PC selector on submit; PC delegates via `CDPSignOff` + `CDP_APPROVAL_SIGN` task.
- **Course Grade Analysis (1E):** explicit `pc_assigned_to` on coordinator submit; PC delegation; assigned-only PC behavior.
- **Exam Moderation (1F):** branch-safe PC auto-resolution; PC delegates by reusing `program_coordinator`; sync guard for delegated Deputy PC.

**Explicitly out of scope for this checkpoint:**

- Workflow status changes
- DOCX template edits
- Secure package save/key/acknowledgement gate changes (Exam Moderation)
- Moderator assignment logic changes
- HoU approval stage changes
- Saved-signature behavior changes
- Full test suite regression
- Upper-role (HoU/HoD) approver selector UI beyond shared helper readiness

---

## Completed phases

| Phase | Module | Summary |
|-------|--------|---------|
| **ROLE-H2-1A** | `apps.accounts` | **`DEPUTY_PC`** role seeded; **`user_is_deputy_pc()`** helper |
| **ROLE-H2-1B** | `apps.accounts` | **`approval_candidates.py`**: **`program_coordinator_candidates_for_record()`**, **`candidate_staff_for_workflow_selection()`**, branch/scope extraction |
| **ROLE-H2-1C** | `apps.course_audit` | Branch-scoped PC dropdown on send-to-PC; Deputy PC delegation; **`COURSE_AUDIT_PC_REVIEW_SIGN`** task reassignment |
| **ROLE-H2-1D** | `apps.cdp_builder` | Branch-scoped PC on CDP submit; Deputy PC delegation on **`CDP_APPROVAL_SIGN`** via **`CDPSignOff`** + task |
| **ROLE-H2-1E** | `apps.final_results` | **`FinalResultsOffering.pc_assigned_to`**; coordinator submit PC selector; Deputy PC delegation; dashboard assigned-only PC behavior |
| **ROLE-H2-1F** | `apps.exam_moderation` | Branch-safe PC resolution; Deputy PC delegation via **`program_coordinator`**; **`EXAM_MODERATION_PC_REVIEW`** task reassignment; sync guard |

---

## Module-by-module behavior

### Accounts (1A / 1B)

- **`DEPUTY_PC`** role available via role seeding; detected with **`user_is_deputy_pc()`**.
- **`approval_candidates.py`** derives record scope from delivery branch (request branch, CDP branch, creator profile fallback where applicable).
- PC candidates: branch + specialization/unit/department match within **`PROGRAM_COORDINATOR`** role holders.
- Deputy candidates: branch-scoped **`DEPUTY_PC`** role holders matching record org scope.
- Non-superusers assigning approvers must share the record's delivery branch.

### Course Audit (1C)

| Step | Behavior |
|------|----------|
| Owner send-to-PC | Branch-scoped PC dropdown; POST validated against candidates |
| PC delegation | Assigned PC selects in-scope Deputy PC; **`pc_assigned_to`** updated |
| Task | Open **`COURSE_AUDIT_PC_REVIEW_SIGN`** TODO reassigned to Deputy |
| Deputy acts | Exact **`pc_assigned_to`** match; ToS/sign/return unchanged |
| Original PC | Blocked after delegation |

### CDP Builder (1D)

| Step | Behavior |
|------|----------|
| Owner submit | Branch-scoped PC required; removed global first-PC fallback |
| PC delegation | On **`CDP_APPROVAL_SIGN`** task page; **`CDPSignOff.assigned_to`** + task updated |
| Deputy acts | Exact assignee on signoff + open task |
| DOCX | Signer name from assignee; designation from profile (no template changes) |

### Course Grade Analysis (1E)

| Step | Behavior |
|------|----------|
| Coordinator submit | Branch-scoped PC via **`pc_reviewer_user_id`** → **`pc_assigned_to`** |
| PC delegation | Assigned PC delegates to Deputy; **`pc_assigned_to`** + dashboard filtering updated |
| Legacy rows | Null **`pc_assigned_to`** keeps implicit scoped-PC behavior |
| AC path | Legacy AC verifier path unchanged for in-flight rows |

### Exam Moderation (1F)

| Step | Behavior |
|------|----------|
| PC resolution | **`program_coordinator_candidates_for_record()`** when branch scope known; specialization → unit priority within branch |
| Create / sync | Legacy global fallback only when branch unknown; sync skips delegated Deputy PC |
| PC delegation | Assigned PC on review page; **`program_coordinator`** FK reused for Deputy assignee |
| Task | Open **`EXAM_MODERATION_PC_REVIEW`** TODO reassigned |
| Secure package | Unchanged — gates use **`program_coordinator_id == user.id`** |
| Moderator assignment | Unchanged — separate global PC role screen |

---

## Branch-isolation rules

Repeated across all ROLE-H2 integrations:

1. **Delivery branch is mandatory** for safe candidate lists (`scope_ok=False` → empty queryset).
2. Same **specialization**, **unit**, **department**, or **course code** in another branch does **not** grant PC or Deputy PC access.
3. **Exact assignee ID** gates PC-stage actions — Deputy PC acts only when explicitly assigned.
4. **Unassigned Deputy PCs** do not receive global PC queues.
5. **Cross-branch POST** for delegation or PC selection is rejected server-side.

---

## Migrations

| App | Migration | Purpose |
|-----|-----------|---------|
| `final_results` | **`0016_finalresultsoffering_pc_assigned_to`** | Explicit PC assignee on **`FinalResultsOffering`** |

**No migrations** for Course Audit, CDP Builder, or Exam Moderation (reuse existing assignee fields).

**No backfill** required — existing records keep current assignees; delegation applies only on new actions before PC approval completes.

---

## Audit actions

| Action | Module | When |
|--------|--------|------|
| **`COURSE_AUDIT_PC_APPROVER_REASSIGNED`** | Course Audit | PC delegates to Deputy |
| **`CDP_PC_APPROVER_REASSIGNED`** | CDP Builder | PC delegates to Deputy |
| **`FINAL_RESULTS_PC_APPROVER_REASSIGNED`** | Course Grade Analysis | PC delegates to Deputy |
| **`EXAM_MODERATION_PC_APPROVER_REASSIGNED`** | Exam Moderation | PC delegates to Deputy |

Safe payload pattern (no package/key/signature bytes):

- record id
- **`previous_assignee_id`** / **`selected_user_id`**
- **`selected_role`**: **`DEPUTY_PC`**
- **`branch`**
- **`actor_id`**

Existing module workflow audit actions unchanged. No visible raw activity timelines added.

---

## Intentionally unchanged

| Area | Notes |
|------|-------|
| Workflow statuses | All modules — delegation does not change status |
| DOCX templates | No placeholder or layout edits |
| Saved-signature behavior | HoU/HoD central signature (SIG-H2-1) unaffected |
| Moderator assignment | Exam Moderation **`assign_moderators`** unchanged |
| HoU approval stages | CGA HoU path, certificate HoU/HoD, Exam Moderation HoU final download unchanged |
| Secure package gates | Exam Moderation package secret, unlock, key handoff logic untouched |
| CC / AC paths | Course Audit CC review; CGA legacy AC verifier for in-flight rows |

---

## Test evidence

Targeted checkpoints only — **full suite not run**.

| Phase | Tests | Result |
|-------|-------|--------|
| ROLE-H2-1A | `tests.test_deputy_pc_role` | **13 passed** |
| ROLE-H2-1B | `tests.test_approval_candidates` | **35 passed** |
| ROLE-H2-1C | `tests.test_course_audit_workflow` (delegation class) | **59 passed** (module checkpoint) |
| ROLE-H2-1D | `tests.test_cdp_signoff_flow` + branch scope | **54 passed** |
| ROLE-H2-1E | `tests.test_final_results_approval_workflow` + related | **98 passed** |
| ROLE-H2-1F | `tests.test_exam_moderation_pc_routing`, package secret, secure papers, final export, deputy_pc, approval_candidates | **134 passed** |

Representative ROLE-H2-1F coverage: branch-safe PC resolution, delegation UI permissions, task reassignment, sync guard, Deputy PC ToS sign/return, audit payload safety, assign moderators unchanged, secure package regressions green.

---

## Risks / backlog

| Risk | Mitigation / follow-up |
|------|------------------------|
| Legacy Exam Moderation rows without **`branch`** may still use global PC fallback | Optional legacy review; staff path requires CDP branch at create |
| Deputy PC **`StaffProfile.designation`** may appear in DOCX exports | Optional product decision for official label vs profile designation (CDP/CGA/Exam Moderation) |
| Step 5 final PC sign for delegated Deputy not in dedicated regression test | Optional targeted test (ToS sign + return covered in 1F) |
| No ROLE-H2 full-suite checkpoint yet | Run full suite before wider rollout claim |
| Upper-role approver selector (HoU/HoD) | Helper ready (`ANY_IN_SCOPE_STAFF`); module integration deferred |

See **`OPEN_BACKLOG.md`** for optional follow-ups.

---

## Recommended next phase

1. **ROLE-H2 full-suite checkpoint** — `docker compose exec web python manage.py test --noinput` after documentation merge.
2. **Optional polish** — Exam Moderation Step 5 delegated-Deputy final-sign test; resolved PC display on create/edit.
3. **Product decision** — DOCX designation label when Deputy PC signs official outputs.
4. **SIG-H2 continuation** — saved-signature rollout to remaining HoU/HoD modules (inspect per module).
5. **Evidence Readiness Matrix** or next HoU-requested module per **`OPEN_BACKLOG.md`** priorities.

---

## Key files (reference)

| Area | Files |
|------|-------|
| Foundation | `apps/accounts/deputy_pc.py`, `apps/accounts/approval_candidates.py` |
| Course Audit | `apps/course_audit/services.py`, `permissions.py`, `ui_helpers.py` |
| CDP | `apps/cdp_builder/cdp_pc_approval.py`, `views.py` |
| CGA | `apps/final_results/final_results_pc_approval.py`, `services.py`, `views.py` |
| Exam Moderation | `apps/exam_moderation/pc_resolution.py`, `exam_moderation_pc_approval.py`, `views.py` |
