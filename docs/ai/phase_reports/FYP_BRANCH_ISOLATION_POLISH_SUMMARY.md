# Final Year Projects — branch isolation polish summary

Internal phase report for **BS-6A**, **BS-6B**, and **BS-6C**. Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## Scope

Cross-cutting **branch-scope hardening polish** for `apps.final_year_projects` after BS-1–BS-5. FYP already had mature branch fields on core entities (`FYPUnitCycle`, `FYPTemplate`, `FYPProjectWorkspace`, `FYPPreviousTitle`). This work closed permission, audit, and export direct-URL gaps without schema changes or official document layout changes.

**Standing rule:** Branch is mandatory operational isolation. Same unit, specialization, role title, or committee context in another branch is **not** enough for FYP visibility, assignment, audit access, or export download.

---

## BS-6A — Permission polish

**Modules:** `permissions.py`, `scope.py`, `tasks.py`, `cycle_services.py`, `title_bank_services.py`, `services.py`, `views.py`, interim/final/report review services.

| Change | Behavior |
|--------|----------|
| Blank `StaffProfile.branch` | No longer defaults to Muscat; treated as **no branch match** (superuser all-branch unchanged) |
| UPC cycle creation | Requires explicit profile branch (`ValueError` if blank) |
| Previous-title browse | Blank branch → empty queryset (VC/superuser leadership exceptions unchanged) |
| HoU task resolution | Skips HoU profiles with blank/other branch |
| Direct POST assignment | Server-side validation for supervisor, level coordinator, template panel, interim/final panel members, report reviewer resolution |

**Tests:** `tests/test_fyp_branch_scope.py` — **44 targeted tests passed**.

**No migrations.** No official DOCX template/layout changes.

---

## BS-6B — Central Audit Log scope integration

**Writers:** `apps/final_year_projects/audit.py` — **`log_fyp()`** → **`create_audit_log()`** (signature, action names, entity types, before/after payloads preserved).

**Resolvers:** `apps/workflows/audit_log.py` — FYP entity types resolve **`scope_branch`** / **`scope_unit`** / **`scope_specialization`** from the audited entity (cycle, template, workspace, previous title, and linked child entities via template/workspace FK chains). **No inference** from actor profile, supervisor/reviewer profile, title, specialization alone, or export filename.

**Dashboard:** `apps/dashboard/audit_scope.py` — **`_fyp_populated_scope_audit_visible`** after BS-2 branch match; **`_fyp_project_workspace_audit_visible`** for workspace export audit rows; legacy blank-scope rows continue via existing entity helpers.

**Tests:** `tests/test_fyp_audit_scope.py` — **47 targeted tests passed** (includes BS-6A + BS-2 audit visibility regressions).

---

## BS-6C — Export direct-URL branch regression

**Tests:** `tests/test_fyp_export_branch_scope.py` — **no application code changes required** (existing permission chain already branch-aware).

### Routes covered

| Route name | Path pattern |
|------------|--------------|
| `export_docx` | `/final-year-projects/<pk>/export/` |
| `supervisor_mark_list_docx_export` | `.../workspaces/<pk>/exports/supervisor-mark-list/` |
| `interim_presentation_marks_docx_export` | `.../workspaces/<pk>/exports/interim-presentation-marks/` |
| `final_presentation_poster_marks_docx_export` | `.../workspaces/<pk>/exports/final-presentation-poster-marks/` |
| `report_review_committee_marks_docx_export` | `.../workspaces/<pk>/exports/report-review-committee-marks/` |
| `project_group_logbook_entry_docx_export` | `.../logbook/<entry_pk>/exports/project-group-logbook/` |
| `bulk_workspace_fyp_docx_export` | `.../workspaces/<pk>/exports/bulk-docx/` |

### Confirmed behavior

| Actor | Result |
|-------|--------|
| Cross-branch UPC (same unit/specialization) | **403** on all routes |
| Blank `StaffProfile.branch` | **403** on workspace and template export routes |
| Same-branch level PC | **200** bulk ZIP + supervisor working-copy export |
| Same-branch PC | **200** template export (DOCX) |
| Superuser | **200** bulk ZIP + template export |

**Tests:** **63 targeted tests passed** (includes `test_fyp_branch_scope`, `test_fyp_audit_scope`, `test_fyp_document_exports_c6j1`, `test_fyp_export_branch_scope`).

---

## Commands / tests run

```bash
docker compose exec web python manage.py check

# BS-6A
docker compose exec web python manage.py test tests.test_fyp_branch_scope tests.test_fyp_document_exports_c6j1 --noinput

# BS-6B
docker compose exec web python manage.py test tests.test_fyp_branch_scope tests.test_fyp_audit_scope tests.test_audit_log_branch_visibility --noinput

# BS-6C
docker compose exec web python manage.py test tests.test_fyp_branch_scope tests.test_fyp_audit_scope tests.test_fyp_document_exports_c6j1 tests.test_fyp_export_branch_scope --noinput
```

---

## Intentionally unchanged

- Official DOCX templates and layout under `media/fyp_templates/`
- Generated export file contents and storage paths
- FYP workflow statuses and feature flags
- Superuser all-branch access
- **VC** all-branch previous-title browse (leadership exception)
- **HoD** same-branch broad FYP monitoring (not department-filtered)

---

## Product notes (not blockers)

| Topic | Current behavior |
|-------|------------------|
| HoD monitoring | Same-branch HoD can monitor branch FYP broadly; not department-scoped |
| VC previous titles | VC may browse all previous completed projects (leadership exception) |

---

## Remaining optional work

1. **Legacy FYP `AuditLog` scope backfill** — use existing **`report_audit_log_scope_backfill`** (BS-2C) for pre-BS-6B rows with blank `scope_branch` after ops data review; does not change FYP entity data.
2. **Broader regression checkpoint** — optional full FYP test suite or deployment smoke when convenient.
3. **FYP feature backlog** — remaining official DOCX templates (final assessment record export), mark-sheet generation, student portal, PDF (see **`OPEN_BACKLOG.md`**).

---

## Related documents

- **`docs/ai/DELIVERY_LEDGER.md`** — BS-6 completion entry
- **`docs/ai/MODULE_REGISTRY.md`** — FYP and Audit log rows updated
- **`docs/ai/OPEN_BACKLOG.md`** — BS-6 marked complete
