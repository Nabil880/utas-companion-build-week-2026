# FYP stabilization H2 — stale test cleanup (2026-07-10)

**Checkpoint ID:** `FYP-STABILIZATION-H2`
**Purpose:** Align full-suite FYP tests with post-redesign product rules (HoU-gated assignment, draft→finalize workspace, AI run policy, compact workspace hub). **Test-only** — no product behavior changes, no migrations.

---

## Before (checkpoint 2026-07-09)

| Gate | Result |
|------|--------|
| Targeted FYP regression | **283 / 283 OK** |
| Full suite | **4766 passed**, **10 failed**, **282 errors**, **20 skipped** |

Dominant cause: stale fixtures calling `add_student_to_proposal_phase4` without per-proposal HoU approval / with PC as assigner; secondary AI unpacking + run-policy mismatches; UI copy expecting pre-H2A hub text.

---

## After (this phase)

| Gate | Result |
|------|--------|
| `manage.py check` | **Pass** (auth OTP config warning only) |
| Focused FYP + CGA groups | **224 / 224 OK** (lock softening, AI H2, specialization proposals/dashboard, dashboard progress, C6A workspaces, H2A control, export branch scope, phase3d) |
| C6B–C6J export/component modules | **230 / 230 OK** (after hub UI assertion updates) |
| **Full suite** | **5068 passed**, **0 failed**, **0 errors**, **20 skipped** (~19.4 min) |

---

## What was fixed (tests only)

1. **Shared helpers** — `tests/fyp_workspace_test_helpers.py`
   - `hou_approve_proposal_for_student_assignment` — select → submit package → per-proposal HoU approve
   - `add_student_for_workspace_fixture(..., finalize_workspace=True)` — allowed actor (supervisor/LPC) + optional explicit finalize (workspace is not auto-created on first student)

2. **C6 / export / dashboard fixtures** — HoU helper + supervisor actor; finalize when tests need `project_workspace`

3. **AI background H2** — provider context 3-tuple; duplicate pending raises; same-content completed rerun returns existing row (run policy)

4. **Workflow / permission assertions** — lock softening (draft manage until workspace; PC cannot direct-correct; HoU selection locked after approval); specialization metrics/copy; panel create requires panel flag; dashboard keeps revision tasks when panel flag off; supervisor AI request → 302

5. **CGA phase3d** — SMR notes editable through approval until `APPROVED` (assert 302 while submitted, 403 after approved)

6. **Workspace hub UI** — C6B–C6J assertions updated for compact H2A documents/components/next-actions copy

---

## Commands run

```bash
docker compose exec web python manage.py check
docker compose exec web python manage.py test tests.test_fyp_lock_softening tests.test_fyp_ai_proposal_review_background_h2 tests.test_fyp_specialization_proposals tests.test_fyp_specialization_dashboard tests.test_fyp_dashboard_progress_h1 tests.test_fyp_project_workspaces_c6a tests.test_fyp_workspace_control_h2a tests.test_fyp_export_branch_scope tests.test_final_year_projects.FYPPhase1HTTPTests.test_pc_can_create_and_coords_and_panel tests.test_final_year_projects.FYPPhase3PanelReviewTests.test_dashboard_links_panel_and_revision tests.test_final_results_workflow_phase3d --noinput
docker compose exec web python manage.py test tests.test_fyp_document_exports_c6j2 tests.test_fyp_document_exports_c6j3 tests.test_fyp_document_exports_c6j4 tests.test_fyp_document_exports_c6j5 tests.test_fyp_supervisor_assessment_c6c tests.test_fyp_project_logbook_c6b tests.test_fyp_interim_presentation_c6d tests.test_fyp_final_presentation_c6e tests.test_fyp_report_review_c6f tests.test_fyp_final_assessment_summary_c6g tests.test_fyp_logbook_assessment_c6h tests.test_fyp_final_assessment_record_c6i --noinput
docker compose exec web python manage.py test --noinput
```

---

## Recommendation

**Release-green for full suite** (5068 OK / 20 skipped). Safe to treat FYP redesign + suite parity as stabilized for further module work. No open FYP stale-fixture blockers from the 2026-07-09 checkpoint remain.

**Audit:** N/A — test-only; no workflow transition changes.
