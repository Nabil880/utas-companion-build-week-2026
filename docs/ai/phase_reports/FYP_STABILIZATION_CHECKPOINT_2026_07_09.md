# FYP stabilization checkpoint — 2026-07-09

**Checkpoint ID:** `FYP-STABILIZATION-CHECKPOINT-2026-07-09`
**Purpose:** Record FYP redesign status before Ejada / Evidence Matrix work. **No product code changes** in this checkpoint.

---

## Commands run

```bash
docker compose exec web python manage.py check
docker compose exec web python manage.py makemigrations --check --dry-run
docker compose exec web python manage.py migrate

docker compose exec web python manage.py test \
  tests.test_fyp_student_workspace_h1 \
  tests.test_fyp_student_workspace_h2 \
  tests.test_fyp_student_group_editor_h3b \
  tests.test_fyp_student_group_correction_h3 \
  tests.test_fyp_correction_requests \
  tests.test_fyp_assessment_task_plan_c6a \
  tests.test_fyp_assessment_task_plan_c6a1 \
  tests.test_fyp_assessment_task_plan_c6a2 \
  tests.test_fyp_similarity_current_cycle_h1 \
  tests.test_fyp_ai_proposal_review_provider_c5e \
  tests.test_fyp_previous_titles_bank_c5d \
  tests.test_fyp_ai_proposal_review_ui_c5c \
  tests.test_dashboard_home \
  --noinput

docker compose exec web python manage.py test --noinput
```

---

## Results

| Gate | Result |
|------|--------|
| `manage.py check` | **Pass** (1 auth config warning: OTP password-reset enabled while OTP disabled) |
| `makemigrations --check --dry-run` | **No changes detected** |
| `migrate` | **No migrations to apply** |
| **Targeted FYP regression** | **283 / 283 OK** (~57s) |
| **Full suite** | **4766 passed**, **10 failed**, **282 errors**, **20 skipped** (~19 min) |

---

## Failure classification (full suite)

### A. Stale test fixtures — dominant (~277 errors)

**Symptom:** `ValueError: You cannot assign students to this proposal.` in `setUp` via `add_student_to_proposal_phase4`.

**Cause:** **FYP-HOU-PACKAGE-H2** per-proposal HoU approval now gates student assignment. Many older FYP test modules (C6B–C6J exports, dashboard progress, component marking suites, etc.) still assign students without creating **`FYPHoUProposalDecision`** / package approval.

**Classification:** **Stale test** — not a product regression on the targeted redesign paths.

**Narrow fix prompt (do not broaden):**

> Update FYP test `setUp` helpers to HoU-approve the proposal (per-proposal package path) before `add_student_to_proposal_phase4`, reusing patterns from `tests/test_fyp_student_workspace_h1.py` or `tests/fyp_ai_review_test_helpers.py`. Touch only failing test modules; do not change assignment services.

**Affected modules (representative):** `test_fyp_document_exports_c6j1`–`c6j5`, `test_fyp_document_exports_bulk_c6j5_1`, `test_fyp_dashboard_progress_h1`, and other C6 component suites using legacy student-assignment setup.

### B. Stale tests — similarity H1 API change (3–4 errors)

**Symptom:** `ValueError: too many values to unpack (expected 2)` in `test_fyp_ai_proposal_review_background_h2`.

**Cause:** **FYP-SIMILARITY-CURRENT-CYCLE-H1** extended provider context to include current-cycle matches; tests still expect a 2-tuple.

**Classification:** **Stale test**.

**Narrow fix prompt:**

> Update `FYPAIProposalReviewBackgroundH2Tests._provider_context()` unpacking and assertions for the new return shape from `build_provider_context` / similarity services. Do not change similarity production logic.

### C. Stale tests / policy alignment (1 failure + 1 error in H2 background)

- `test_rerun_before_lpc_decision_creates_new_review_row` — conflicts with **FYP-AI-RUN-POLICY-H1** (one review per content version).
- `test_duplicate_pending_request_does_not_enqueue_duplicate_jobs` — `AI review is already being prepared` under run policy.

**Classification:** **Stale test** relative to shipped run policy.

### D. Stale assertions — workflow / UI drift (9 failures)

| Test | Likely cause |
|------|----------------|
| `test_pc_can_create_and_coords_and_panel` | Legacy panel / template expectations |
| `test_dashboard_links_panel_and_revision` | Panel tasks suppressed without `FYP_ENABLE_PANEL_REVIEW` |
| `test_pc_can_correct_hou_selection_after_approval` | HoU package / per-proposal lock semantics |
| `test_supervisor_cannot_manage_students_after_initial_assignment` | Draft-mode / post-assignment edit rules |
| `test_hou_approval_and_student_assignment_increase_progress` | Metrics path after package redesign |
| `test_hou_approved_workspace_link` | Proposals list copy / link expectations |
| `test_summary_metrics` | Same |
| `test_supervisor_cannot_request_ai_review` | Role gate / cycle-first UI |
| `test_lecturer_cannot_save_merged_notes_after_submitted` | **Course Grade Analysis** Phase 3D — investigate separately; may be unrelated flake or pre-existing |

**Classification:** Mostly **stale test**; one **needs triage** (CGA).

### E. Known deferred — workspace control H2A

Compact workspace control page (**FYP-WORKSPACE-CONTROL-H2A**) is **not in this checkpoint scope**. Implementation may exist in working tree; ledger records as **pending** until a dedicated H2A checkpoint lands.

---

## Confirmed FYP status (product)

| Area | Status |
|------|--------|
| Proposal AI / LPC review | **Complete** (cycle-first; mock default; Celery path for `platform_ai`) |
| Current-cycle similarity | **Complete** (second source alongside previous-title bank) |
| HoU proposal package flow | **Complete** (H2A–H2D per-proposal approve/return/routing) |
| Student assignment draft mode | **Complete** (post per-proposal HoU approval) |
| Workspace creation | **Complete** (auto on student assignment) |
| Student correction request | **Complete** (multi-item queue) |
| LPC-only correction apply | **Complete** |
| Assessment plan UPC confirm/apply | **Complete** (C6A.1/C6A.2) |
| Legacy FYP workflow container | **Suppressed** (`FYP_ENABLE_ADVANCED_WORKFLOW` off; dashboard filters legacy `FYP_TEMPLATE` tasks) |
| Workspace control compact H2A | **Pending** |

---

## Recommendation

| Question | Answer |
|----------|--------|
| Safe to **start Ejada / Evidence Matrix**? | **Yes, with caveats** — Ejada is module-isolated; **targeted FYP regression is green (283/283)**; DB/migrations clean. |
| Safe to call **full suite / release green**? | **No** — fix **FYP test-hardening** first (stale HoU-gated assignment fixtures + H2/similarity test updates). |
| Stop-and-fix before Ejada? | **Not required** for Ejada coding, but schedule **FYP-STABILIZATION-H2 (test fixture pass)** before departmental trial or merge claims. |

---

## Next steps (suggested)

1. **FYP-STABILIZATION-H2** — shared test helper: `hou_approve_proposal_for_student_assignment(proposal)`; apply to failing C6 export/component suites.
2. **FYP-WORKSPACE-CONTROL-H2A** — land compact hub + targeted tests when ready.
3. **Ejada / Evidence Matrix** — proceed per backlog; re-run this targeted FYP regression after major FYP touches.
