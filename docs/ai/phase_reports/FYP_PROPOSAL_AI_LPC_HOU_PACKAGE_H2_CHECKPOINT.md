# FYP-DOCS-CHECKPOINT-H2 — Proposal AI / LPC / HoU package flow checkpoint

**Date:** 2026-07-08
**Scope:** Documentation checkpoint for the **cycle-first** FYP proposal path from supervisor submission through AI-assisted review, Level Project Coordinator (LPC) decision, Head of Unit (HoU) package approval, and PC/UPC routing after HoU return. Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

**Status:** Product flow implemented and targeted-tested through **FYP-HOU-PACKAGE-H2D** and **FYP-AI-RUN-POLICY-H1**. This document records behavior for humans and agents.

**Related phase reports:**
`FYP_AI_LPC_REDESIGNED_PROPOSAL_REVIEW_CHECKPOINT.md` · `FYP_AI_REAL_PROVIDER_CHECKPOINT.md` · `FYP_AI_REAL_H2_BACKGROUND_CHECKPOINT.md` · `FYP_AI_REAL_H3_PROMPT_AND_POLLING_CHECKPOINT.md`

---

## A. Cycle-first proposal flow (end-to-end)

```
Supervisor submits proposal (cycle-first specialization proposals page)
    → PC / Level PC / UPC / superuser requests AI-assisted review (advisory)
    → AI guidance ready → proposal Awaiting Coordinator Decision
    → Assigned Level Project Coordinator records official decision
        (Approve · Approve with modifications · Reject)
    → Coordinator-approved proposals eligible for HoU package inclusion
    → PC / UPC compile package (select proposals) and submit to HoU
    → HoU reviews package: per-proposal approve or return (with remarks)
    → Package state resolves when all selected proposals are decided
    → If HoU returns a proposal → PC/UPC routing task
        → Return to Level Project Coordinator (re-review)
        OR Request replacement proposal (archive + fresh DRAFT slot)
```

**Runtime flags (local/dev trial defaults):**

| Setting | Local/dev value |
|---------|-----------------|
| `FYP_ENABLE_SUPERVISOR_PROPOSALS` | `True` |
| `FYP_ENABLE_AI_PROPOSAL_REVIEW` | `True` |
| `FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW` | `True` |
| `FYP_ENABLE_HOU_APPROVAL` | `True` |
| `FYP_ENABLE_PANEL_REVIEW` | `False` |
| `FYP_AI_REVIEW_PROVIDER` | `mock` (use `platform_ai` + worker for real AI) |

Panel review remains behind **`FYP_ENABLE_PANEL_REVIEW`** and is **not** the normal cycle-first path when AI+coordinator flags are on.

---

## B. AI-assisted review behavior

| Topic | Behavior |
|-------|----------|
| **`platform_ai` path** | When **`FYP_AI_REVIEW_PROVIDER=platform_ai`**, web request creates **PENDING** review, enqueues **`run_fyp_proposal_ai_review_task`** (Celery + Redis); LPC task only after worker **COMPLETED**. Requires **`OPENAI_API_KEY`** on web + worker. |
| **`mock` path** | Default local/dev provider; synchronous completion; title heuristics for calibration smoke proposals (see §H). |
| **One review per content version** | **`ProposalAIReviewRequestPolicy`** / **`resolve_proposal_ai_review_request_policy()`** — at most one completed AI review per proposal **`input_hash`**. Repeat request blocked when guidance is ready for the current version. |
| **Retry allowed when** | Latest review **FAILED**; **STALE**; proposal content changed (new hash); new **replacement** draft after HoU-return archive flow. Revision submit marks prior review **STALE** via **`mark_ai_review_stale_if_content_changed()`**. |
| **Blocked when** | Review **PENDING**/**PROCESSING**; HoU-returned proposal awaiting PC routing; ineligible proposal status. |
| **Advisory only** | AI **`suggested_action`** (**Approve** / **Request modifications** / **Reject**) is guidance only. **LPC decision remains official.** AI must not assign official approval/rejection. |
| **Auto-refresh** | Proposal detail polls while **PENDING**/**PROCESSING** and no LPC decision yet (see H3 checkpoint). |
| **UI** | No “Request updated AI-assisted review” for same version; cycle cards show **Review guidance ready** / **Being prepared** / **Failed** / **Stale** as appropriate. |

Key modules: **`ai_review_services.py`**, **`ai_review_tasks.py`**, **`fyp_ai_prompts.py`**, **`proposal_review_display.py`**.

---

## C. Previous completed projects / similarity bank

| Topic | Behavior |
|-------|----------|
| **When populated** | **`FYPPreviousTitle`** bank (C5D) checked during AI review context build; deterministic token-overlap similarity; default **4 FYP-semester lookback** (Spring/Fall). |
| **Bank empty wording** | Staff-facing message: **“No previous completed project records are available for comparison.”** |
| **Checked, no matches** | **“The previous completed projects bank was checked for the last N FYP semesters. No close matches were found.”** |
| **Matches found** | Advisory originality note with closest title; cautious language only (no plagiarism accusations). |
| **Population** | Idempotent backfill via **`manage.py sync_fyp_previous_titles`** (see C5D). |
| **Diagnostics** | **`manage.py report_fyp_previous_titles`** — bank coverage + optional **`--proposal-id`** similarity diagnostics. |

Sparse bank weakens similarity context — ops should run **`sync_fyp_previous_titles`** when historical workspace-ready projects exist.

---

## D. Level Project Coordinator decisions

**Initial decision form** (assigned LPC, proposal awaiting decision):

| UI label | Service decision | Proposal outcome |
|----------|------------------|------------------|
| **Approve** | `APPROVED` | `COORDINATOR_APPROVED` — eligible for HoU package inclusion |
| **Approve with modifications** | `RETURNED_FOR_REVISION` | `REVISION_REQUESTED` — supervisor revision task; **not** approved |
| **Reject** | `REJECTED` | `COORDINATOR_REJECTED` — archive to slot **`9000+pk`**, fresh **DRAFT** at original slot |

**Audited correction** (**FYP-LPC-DECISION-CORRECTION-H1**): assigned LPC (or PC/UPC escalation) may **Correct Level Project Coordinator decision** with mandatory **correction reason** when not blocked. Blocked after HoU package submit/approve/return, student assignment, or workspace creation. Audit: **`FYP_COORDINATOR_PROPOSAL_DECISION_CORRECTED`**.

**After HoU return → route to LPC**: LPC receives **`FYP_COORDINATOR_PROPOSAL_DECISION`** task (**Review HoU-returned FYP proposal**); may re-approve, approve with modifications, or reject using the same three-option semantics; coordinator review round increments to preserve history constraints.

---

## E. HoU package (cycle-first, per-proposal)

| Topic | Behavior |
|-------|----------|
| **Who compiles/submits** | **Program Coordinator** and **Unit Project Coordinator** only — **`user_may_toggle_select_for_hou_phase4`**, **`user_may_submit_hou_package_phase4`**. **LPC cannot submit the package.** |
| **Inclusion** | Coordinator-approved proposals; returned / pending-routing proposals blocked from inclusion. |
| **Submit** | PC/UPC select proposals → submit package → template **`hou_package_state`** = submitted; HoU **`FYP_HOU_APPROVAL`** task. |
| **HoU review** | HoU review page: **Return proposal** via modal (remarks required); per-proposal approve; view proposal details. |
| **Partial approval** | One approved + one pending keeps package **submitted** until all selected proposals decided. |
| **Package resolution** | All decided with ≥1 approved → package **approved**; all returned → package **returned**. |
| **Per-proposal HoU approval gates** | **`proposal_hou_approved`** required for student assignment eligibility and workspace readiness; returned proposals ineligible until re-approved through correction loop. |
| **History** | **`FYPHoUProposalDecision`** per proposal + **`hou_package_round`**; resubmission after correction uses new round; prior decisions preserved. |

Migrations: **`0024_fyp_hou_proposal_decision_h2a`**, **`0025_fyp_hou_return_routing_h2d`**.

Sub-phases: **H2A** per-proposal decision model + gates · **H2B** HoU review page + return modal · **H2C** PC/UPC returned-proposal tasks + list badges · **H2D** PC routing after return.

---

## F. Returned proposal routing (H2D)

After HoU returns a proposal, PC/UPC see **Action required after HoU return** on proposal detail:

| Route | Effect |
|-------|--------|
| **Return to Level Project Coordinator** | Proposal → **Awaiting Coordinator Decision**; **`hou_return_route=LPC`**; LPC decision task with HoU remarks + PC routing note; completes **`FYP_HOU_PROPOSAL_RETURNED`** PC task. |
| **Request replacement proposal** | Archive current row to **`9000+pk`**; fresh **DRAFT** at original slot; **`hou_return_route=SUPERVISOR_REPLACEMENT`**; supervisor **`FYP_SUPERVISOR_PROPOSALS`** replacement task; completes PC returned task. |

LPC and supervisor do **not** see routing buttons. AI review blocked while **`proposal_hou_return_pending_pc_routing`**.

Key modules: **`hou_return_routing_services.py`**, **`hou_package_display.py`**, **`tasks.py`** (`TASK_HOU_PROPOSAL_RETURNED`).

---

## G. Permissions summary

| Action | Who |
|--------|-----|
| Request AI-assisted review | PC, assigned Level PC, UPC, superuser (scoped) |
| Record LPC decision | Assigned Level Project Coordinator |
| Correct LPC decision | Assigned LPC; PC/UPC audited escalation when permitted |
| Include in HoU package / submit package | PC, UPC, superuser — **not LPC** |
| HoU approve/return individual proposals | HoU (scoped) |
| Route HoU-returned proposal | PC, UPC, superuser |

Central audit only — no raw event timelines on proposal detail pages.

---

## H. Smoke-test status (mock / platform_ai calibration)

Manual smoke proposals (H3 rubric; mock title heuristics align):

| # | Title | Expected AI suggested action | Expected LPC decision (smoke) |
|---|--------|------------------------------|-------------------------------|
| 1 | Smart E-Cart Using Arduino and RFID | **Approve** | Approve |
| 2 | Smart Campus System Using Arduino, AI, IoT, Mobile App, Solar Power, and Cloud Dashboard | **Request modifications** | Approve with modifications |
| 3 | Online Library Website for Downloading Engineering Notes | **Reject** | Reject |

**Also targeted-tested (automated):**

- **Replacement loop** — coordinator reject slot reopen; HoU-return **Request replacement proposal** → archived row + DRAFT replacement + supervisor task (`test_fyp_hou_package_per_proposal_h2`, `test_fyp_rejection_replacement_task_h1a`).
- **HoU return / routing** — per-proposal return, PC task, route-to-LPC re-review, route-to-replacement (`FYPHouPackageH2CRoutingTests`, `FYPHouPackageH2DRoutingTests`).
- **AI run policy** — no repeat request when guidance ready; retry on failed/stale/content change (`FYPAIRunPolicyH1Tests`).

Full manual end-to-end smoke with **`platform_ai`** requires worker + Redis + **`OPENAI_API_KEY`**.

---

## I. Targeted tests (checkpoint references)

| Checkpoint | Modules | Notes |
|------------|---------|-------|
| **FYP-HOU-PACKAGE-H2A–H2D** | `test_fyp_hou_package_per_proposal_h2` | Per-proposal HoU, review UI, returned tasks, routing |
| **FYP-AI-RUN-POLICY-H1** | `test_fyp_ai_proposal_review_c5b`, `test_fyp_ai_proposal_review_ui_c5c`, `test_fyp_ai_proposal_review_provider_c5e` | One review per version |
| **FYP-LPC-DECISION-CORRECTION-H1** | `test_fyp_lpc_decision_correction_h1` | Audited correction gates |
| **FYP-AI-REAL-H3** | `test_fyp_ai_prompt_quality_h3` | Prompt + polling + calibration titles |

Full suite **not** run for this documentation checkpoint.

```bash
docker compose exec web python manage.py check
```

---

## J. Remaining backlog

| Item | Description |
|------|-------------|
| **Student assignment after HoU approval** | Phase 4 student-on-proposal wiring post per-proposal HoU approve (flags exist; end-to-end trial polish) |
| **Workspace lifecycle** | Auto-create / operational gates after assignment + assessment plan approval |
| **Correction route refinements** | Edge cases if found in wider trial (LPC correction vs HoU-return re-review boundaries) |
| **Previous title bank population ops** | Run **`sync_fyp_previous_titles`** / **`report_fyp_previous_titles`** in deployment environments |
| **Final full-suite / release checkpoint** | Regression run before wider departmental rollout |
| **Existing deferred** | Remaining official DOCX templates, mark-sheet generation, student portal, PDF generation, report-review AI background path |

See **`docs/ai/OPEN_BACKLOG.md`** and **`docs/ai/DELIVERY_LEDGER.md`**.
