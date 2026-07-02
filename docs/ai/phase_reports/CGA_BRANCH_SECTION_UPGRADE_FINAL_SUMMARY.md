# Course Grade Analysis — branch & section upgrade (final summary)

Internal phase report for CGA-1 through CGA-2D. Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## Scope delivered

### CGA-1 — Branch-scoped offering identity

- **`FinalResultsOffering.branch`** and **`FinalResultsOffering.source_cdp`**
- Uniqueness on **course + semester + academic_year + branch** (same course/term/year allowed across branches; blocked within the same branch)
- Offerings started from an approved CDP store **`source_cdp`** and inherit **`CDPDocument.branch`**
- Management command **`report_final_results_offering_branch_backfill`** (dry-run / optional `--apply`) for legacy rows missing branch

### CGA-2A — Coordinator / section helper layer

- **`get_course_coordinator_for_offering`**: CDP owner when `source_cdp` linked; else **`created_by`** (legacy/manual)
- **`get_cdp_section_lecturer_assignments`**: normalized section → lecturer from CDP schedule (coordinator and signature-only staff excluded)
- **`user_may_manage_offering`**, **`get_user_cga_allowed_sections`**, section marks entry helpers
- **`user_may_mutate_offering`** retained as **`created_by`-only** for compatibility

### CGA-2B — Section contribution workflow

- **`FinalResultsSectionContribution`** model with statuses: DRAFT → SUBMITTED_TO_COORDINATOR → RETURNED_BY_COORDINATOR / CONFIRMED_BY_COORDINATOR
- **`sync_section_contributions`** from CDP assignments
- Section lecturers submit section to coordinator; coordinator confirm/return
- Section-scoped marks entry locks when contribution is submitted or confirmed

### CGA-2C — Coordinator formal AC submit gate

- **`user_may_submit_offering_to_ac`**: course coordinator (or superuser); section lecturers and non-coordinator creators on source-CDP offerings denied
- **`offering_sections_ready_for_coordinator_submit`**: blocks AC submit until all required sections are **CONFIRMED_BY_COORDINATOR**
- AC/PC/HoU workflow sequence unchanged

### CGA-2C.1 — Coordinator management gates

- Roster import, report metadata, Student Marks Report totals/notes, grade justification save, lab activity count, lab-entry request create → **`user_may_manage_offering`**
- Section lecturers cannot perform management actions

### CGA-2D — Report / display naming

- Course Coordinator and Course Lecturer(s) from CDP roles (not **`created_by`** on source-CDP offerings)
- Per-section lecturer mapping via normalized section labels
- Signature trail and Student Marks Report role label: **Course Coordinator**
- Exports consume corrected reporting context; layout and calculations unchanged

---

## Data model changes

| Change | Migration |
|--------|-----------|
| `FinalResultsOffering.branch`, `source_cdp`; branch-scoped unique constraint | `final_results.0012_...` |
| `FinalResultsSectionContribution` | `final_results.0013_...` |

No new migrations in CGA-2C / 2C.1 / 2D.

---

## Workflow behavior

1. Coordinator (or legacy creator) sets up offering — roster, metadata, lab configuration.
2. Section lecturers enter marks for assigned sections only.
3. Lecturers submit sections to coordinator; submitted sections lock lecturer edits.
4. Coordinator confirms or returns sections (return reopens lecturer edits).
5. When all required sections are confirmed, coordinator submits full CGA to AC verifier.
6. AC → PC → HoU approval chain proceeds as before.

Lab task delegation (offering-wide assignee via **`FINAL_RESULTS_LAB_ENTRY`** task) unchanged.

---

## Role / permission behavior

| Role | Marks entry | Section submit | Management | Formal AC submit |
|------|-------------|----------------|------------|------------------|
| Course coordinator (CDP owner) | All sections | N/A (no contribution row) | Yes | Yes (when sections confirmed) |
| Section lecturer | Assigned sections | Yes | No | No |
| Legacy creator (no `source_cdp`) | All sections | N/A | Yes | Yes |
| Signature-only CDP staff | No CGA access | No | No | No |
| AC / PC / HoU | Per existing approval rules | — | — | Sign/approve at their stage |

---

## Reports / export behavior

- **Course Coordinator** = `get_course_coordinator_for_offering`
- **Course Lecturer(s)** = distinct CDP section lecturers (coordinator-only CDP falls back to coordinator as sole lecturer)
- **Per-section lecturer** available in theory report row context
- DOCX / merged report placeholders updated via shared reporting helpers; official template structure unchanged
- Grade justification summary shows coordinator and lecturer(s) columns

---

## Tests run (Docker Compose)

```bash
docker compose exec web python manage.py check

docker compose exec web python manage.py test tests.test_final_results_branch_scope
docker compose exec web python manage.py test tests.test_final_results_section_access
docker compose exec web python manage.py test tests.test_final_results_section_contributions
docker compose exec web python manage.py test tests.test_final_results_coordinator_submit_gate
docker compose exec web python manage.py test tests.test_final_results_coordinator_management
docker compose exec web python manage.py test tests.test_final_results_report_naming
docker compose exec web python manage.py test tests.test_final_results_cdp_access
docker compose exec web python manage.py test tests.test_final_results_theory_entry
docker compose exec web python manage.py test tests.test_final_results_lab_entry
docker compose exec web python manage.py test tests.test_final_results_workflow_phase3d
docker compose exec web python manage.py test tests.test_final_results_approval_workflow
docker compose exec web python manage.py test tests.test_final_results_exports
docker compose exec web python manage.py test tests.test_final_results_calculations
docker compose exec web python manage.py test tests.test_final_results_report_sheet
docker compose exec web python manage.py test tests.test_final_results_grade_justification_phase3c
docker compose exec web python manage.py test tests.test_final_results_phase1

docker compose exec web python manage.py test
```

**Targeted CGA suites:** 204 tests — **OK**  
**Full suite:** 3558 tests — **OK** (20 skipped)

---

## Backfill dry-run

```bash
docker compose exec web python manage.py report_final_results_offering_branch_backfill
```

**Result (this environment):** Offerings with missing branch: **0**; backfill candidates: **0**; unresolved: **0**; duplicate conflicts: **none**.

Before production apply on a database with legacy rows: re-run dry-run, review proposals, resolve duplicate keys, then apply with **`--apply`** only after Head review.

---

## Manual smoke checklist

### Branch identity

- [ ] Same course/term/year can exist for different branches
- [ ] Duplicate course/term/year blocked within the same branch
- [ ] CGA started from approved CDP stores `source_cdp` and CDP branch

### Coordinator and lecturer roles

- [ ] CDP owner appears as **Course Coordinator** on offering detail and reports
- [ ] Scheduled section lecturers appear as **Course Lecturer(s)**
- [ ] Signature-only staff do not gain CGA workspace or marks access

### Section workflow

- [ ] Lecturer edits assigned section only
- [ ] Lecturer submits section to coordinator
- [ ] Submitted section locks lecturer edits
- [ ] Coordinator confirms section
- [ ] Coordinator returns section with notes; section becomes editable again

### Coordinator management

- [ ] Coordinator imports roster, edits exam dates, totals, observations/recommendations
- [ ] Coordinator manages lab activity count and sends lab-entry request
- [ ] Section lecturer cannot perform management actions (UI hidden; POST returns 403)

### Formal approval

- [ ] Coordinator cannot submit to AC while a required section is not confirmed
- [ ] Section lecturer cannot submit to AC
- [ ] Coordinator submits full CGA to AC after all sections confirmed
- [ ] AC → PC → HoU workflow unchanged after coordinator submit

### Reports / exports

- [ ] Course Coordinator = CDP owner on distribution sheet and Student Marks Report preview
- [ ] Course Lecturer(s) = section lecturers (not workspace `created_by` when different)
- [ ] Signature stage shows **Course Coordinator**
- [ ] DOCX export downloads; calculations and layout match pre-upgrade expectations

---

## Remaining polish / backlog

- Optional **per-section lecturer column** on the marks distribution sheet UI (data already in report context)
- Optional cleanup of redundant **`_display_name`** in `reporting.py`
- Product decision: **coordinator override** for incomplete sections before AC submit (explicitly out of scope for CGA-2C)

---

## Deployment notes

1. Apply migrations **`final_results.0012`** and **`0013`** before enabling section workflow in production.
2. Run **`report_final_results_offering_branch_backfill`** (dry-run first) on any database with pre-CGA-1 offerings.
3. Ensure approved CDPs used for CGA have **`branch`** set (CDP Builder upgrade).
4. Trial with Engineering Department staff profiles and CDP faculty schedules before wider unit rollout.
5. No institution-wide deployment claimed — departmental trial context only.
