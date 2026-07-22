# FYP-AI-LPC-DOCS-H1 — Redesigned proposal review checkpoint

Documentation checkpoint for **FYP-AI-LPC-H1/H2** and related **FYP-SUPERVISOR-ROUTE-H1** work. Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

**Status:** Product flow implemented and targeted-tested. This document records behavior for humans and agents.

---

## A. Summary

The **cycle-first** Final Year Projects proposal path now uses **AI-assisted review (advisory)** followed by an official **Level Project Coordinator (LPC)** decision. The legacy **proposal panel** workflow remains in code behind **`FYP_ENABLE_PANEL_REVIEW`** but is **not** the normal cycle-first path when AI+coordinator flags are on.

Local/dev configuration enables AI+coordinator review and disables panel review for normal trials:

| Setting | Local/dev value |
|---------|-----------------|
| `FYP_ENABLE_AI_PROPOSAL_REVIEW` | `True` |
| `FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW` | `True` |
| `FYP_ENABLE_PANEL_REVIEW` | `False` |
| `FYP_AI_REVIEW_PROVIDER` | `mock` |

**No migrations** in these phases. **No HoU package**, student assignment, or workspace creation changes.

---

## B. Redesigned proposal review flow

```
Supervisor submits proposal (cycle-first specialization proposals page)
    → PC / LPC / UPC / superuser requests AI-assisted review
    → Mock (or configured) provider generates advisory guidance
    → Proposal status → Awaiting Coordinator Decision
    → Assigned Level Project Coordinator receives FYP_COORDINATOR_PROPOSAL_DECISION task
    → LPC records decision on proposal detail page
```

**Template-open gate removed** for the AI/LPC path: submitted proposals can request AI review when the template is **DRAFT** ( **`LOCKED`** still blocks). **“Open template”** is not shown as a staff-facing requirement on cycle-first AI/LPC pages.

**FYP-SUPERVISOR-ROUTE-H1:** supervisor assignment uses cycle-first URL
`/final-year-projects/cycles/<cycle_pk>/specializations/<template_pk>/supervisors/`
(legacy `/final-year-projects/<pk>/supervisors/` retained for cycle-linked templates).

---

## C. Permissions

| Action | Who |
|--------|-----|
| Submit supervisor proposal | Assigned supervisor (level-scoped assignment) |
| Request AI-assisted review | PC, assigned Level PC, UPC, superuser (level/specialization scoped) |
| View AI guidance | Same scope as request + coordinator decision viewers |
| Record LPC decision | Assigned **Level Project Coordinator** for proposal level |
| Assign proposal requests (slots) | Level PC for assigned level on cycle-first Proposals page |

AI output is **advisory only**. The LPC decision is the **official** proposal review outcome for the coordinator path.

---

## D. Runtime flags

| Flag | Role |
|------|------|
| `FYP_ENABLE_SUPERVISOR_PROPOSALS` | Supervisor assignment + proposal submission (Phase 2) |
| `FYP_ENABLE_AI_PROPOSAL_REVIEW` | AI-assisted proposal review backend + UI |
| `FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW` | LPC decision backend + UI + coordinator tasks |
| `FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION` | Optional gate: completed non-stale AI review before LPC can decide |
| `FYP_ENABLE_PANEL_REVIEW` | Legacy panel path (requires supervisor proposals flag) |
| `FYP_AI_REVIEW_PROVIDER` | `mock` (local/dev default) or `platform_ai` (C5E integration) |

**`proposal_review_display.prefer_ai_coordinator_on_cycle_pages()`** returns true when both AI and coordinator flags are on; cycle-first proposal cards and detail use AI/LPC copy and suppress panel send actions.

---

## E. Cycle-first UI behavior

- **Specialization proposals list:** AI review status, coordinator status, **Request AI-assisted review** when eligible; panel send suppressed when AI+coordinator active.
- **Proposal detail:** **AI-assisted guidance** card (advisory risks, improvements, recommendation); **Your Level Project Coordinator decision** form when LPC and proposal awaiting decision.
- **Supervisor assignments page:** minimal, specialization/level scoped (cycle-first route).
- **Proposals page:** Level PC can manage proposal request assignment for assigned level.
- **No “Open template”** action on cycle-first AI/LPC workflow (removed in H1A-FIX2).

---

## F. Task / dashboard behavior

**Task type:** `FYP_COORDINATOR_PROPOSAL_DECISION`

**Enriched payload** (`apps/final_year_projects/task_display.py`):

- `proposal_title`
- `specialization`, `level_display`, `cycle_display_name`, `description` (context line)
- `ai_requested_by_id`, `ai_requested_by_name` (from latest `FYPProposalAIReview`, not workflow creator)

**My Tasks** and **FYP pending tasks** show:

- Proposal title as object label (not `Final Year Projects #<id>`)
- Context line (specialization · level · cycle)
- `AI review requested by: <name>`

Dashboard task filtering shows coordinator decision tasks when AI+coordinator flags are on (without requiring `FYP_ENABLE_ADVANCED_WORKFLOW`).

---

## G. LPC decision semantics

**Form options** (`CoordinatorProposalDecisionForm`):

| UI label | Service decision | Proposal outcome |
|----------|------------------|------------------|
| **Approve** | `APPROVED` | `COORDINATOR_APPROVED` — eligible for downstream HoU package path |
| **Approve with modifications** | `RETURNED_FOR_REVISION` | `REVISION_REQUESTED` — same proposal/slot returns to supervisor for revision/resubmission (**not** approved) |
| **Reject** | `REJECTED` | `COORDINATOR_REJECTED` — see slot behavior below |

**Audit actions:**

- `FYP_COORDINATOR_PROPOSAL_APPROVED`
- `FYP_COORDINATOR_PROPOSAL_MODIFICATIONS_REQUESTED`
- `FYP_COORDINATOR_PROPOSAL_REJECTED`
- `FYP_PROPOSAL_SLOT_REOPENED` (on reject slot reopen)

Legacy C5B path **`APPROVED_WITH_TITLE_MODIFICATION`** retained for service/tests compatibility; cycle-first form maps “Approve with modifications” to **`RETURNED_FOR_REVISION`**.

---

## H. Slot behavior after rejection

On **Reject**, `reopen_proposal_slot_after_coordinator_rejection()` (`services.py`):

1. Rejected proposal archived to slot **`FYP_ARCHIVED_PROPOSAL_SLOT_BASE + pk`** (base **9000**).
2. Fresh **`DRAFT`** proposal created at the **original slot** on the same supervisor assignment.
3. Supervisor proposal task ensured for resubmission.
4. Rejected record and coordinator review history **preserved** on archived row.

---

## I. Panel / template legacy separation

| Path | When active | Cycle-first behavior |
|------|-------------|----------------------|
| **AI + LPC** | `FYP_ENABLE_AI_PROPOSAL_REVIEW` + `FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW` | **Normal** proposal review on cycle-first pages |
| **Panel review** | `FYP_ENABLE_SUPERVISOR_PROPOSALS` + `FYP_ENABLE_PANEL_REVIEW` | Legacy; panel send + `template.status == OPEN` messaging when panel flag on and AI path off |
| **Legacy template detail** | Advanced / legacy routes | Template open action unchanged on old template detail |

When both paths could apply, **AI+coordinator wins** on cycle-first pages (`build_proposal_card_review_fields`).

---

## J. Tests

| Checkpoint | Count | Modules |
|------------|-------|---------|
| **FYP-AI-LPC-H1A-FIX2** | 73 OK | `test_fyp_specialization_proposals`, `test_fyp_ai_proposal_review_ui_c5c` |
| **FYP-AI-LPC-H2** | 81 OK | above + `test_fyp_coordinator_task_display_h2` |
| **C5B legacy services** | 19 OK | `test_fyp_ai_proposal_review_c5b` |
| **FYP-SUPERVISOR-ROUTE-H1** | OK | supervisor/proposals filtered tests in `test_fyp_specialization_proposals` |

Full suite **not** run for this documentation checkpoint.

```bash
docker compose exec web python manage.py check
```

---

## K. Remaining backlog

| Item | Description |
|------|-------------|
| **FYP-AI-REAL-H1** | Real AI-assisted proposal review provider as default for trial (beyond mock) |
| **FYP-HOU-PACKAGE-H2** | Cycle-first per-proposal HoU package + PC routing after return — **completed** (see **`FYP_PROPOSAL_AI_LPC_HOU_PACKAGE_H2_CHECKPOINT.md`**) |
| **FYP-AI-RUN-POLICY-H1** | One AI review per proposal content version — **completed** |
| **FYP proposal card polish** | Hide AI/coordinator review lines for **Draft** proposals (partially addressed in REAL-H1) |
| **Optional** | Legacy template dependency cleanup (open-template remnants on non-cycle-first paths) |
| **Existing deferred** | Remaining official DOCX templates, mark-sheet generation, student portal, PDF generation |

See **`docs/ai/OPEN_BACKLOG.md`** and **`docs/ai/DELIVERY_LEDGER.md`**.
