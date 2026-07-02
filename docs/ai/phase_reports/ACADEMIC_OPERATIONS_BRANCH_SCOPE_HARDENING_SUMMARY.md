# Academic Operations — branch-scope hardening summary

Internal phase report for **BS-3A**, **BS-3B**, **BS-3C**, and **BS-3D**. Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## Standing rule

**Branch is mandatory operational isolation.** Same unit, department, or role title in another branch is **not** enough for task visibility, management, notifications, read/ack access, or duplicate-guard matching. **Superuser** remains all-branch; legacy rows with blank **`target_branch`** are hidden from normal staff/coordinators until backfilled or manually reviewed.

---

## BS-3A — `target_branch` fields, stamping, display

**Migration:** `academic_operations.0005_operationstask_target_branch_and_more` — nullable **`OperationsTask.target_branch`** and **`OperationsTaskTemplate.target_branch`** (`UtasBranch` choices).

**Stamping:**

- Non-superuser create/edit forms stamp from creator **`StaffProfile.branch`** via **`resolve_target_branch_for_creator()`**.
- Superuser must select branch explicitly.
- Batch generation copies **`template.target_branch`** → new tasks.

**UI / admin:** branch badges and list/detail display.

**Tests:** `tests/test_academic_operations_branch_scope.py` (BS-3A subset).

---

## BS-3B — Branch-scoped visibility, management, notifications, duplicates

**Module:** `apps/academic_operations/services.py`

- **`_visibility_filter_for_profile`** — requires viewer **`profile.branch`** + **`target_branch__iexact`** + dept/unit scope match.
- Legacy blank **`target_branch`** hidden from non-superusers; manageable by superuser only.
- **`user_can_view_task`**, **`user_can_manage_task`**, **`user_can_manage_template`** — branch-aware; legacy blank blocked for normal roles.
- **`validate_task_scope_for_creator`** — branch check when **`target_branch`** provided.
- **`_generation_duplicate_exists`** — includes **`target_branch`**.

**Intentionally unchanged:** workflow **`Task`** engine integration; template/task status transitions; official exports.

**Tests:** `AcademicOperationsBranchScopeBS3BTests` in `tests/test_academic_operations_branch_scope.py`.

---

## BS-3C — Central Audit Log scope integration

**Writers:** `log_academic_operations_audit()` → **`create_audit_log()`** in `apps/academic_operations/services.py` (signature/actions/JSON unchanged).

**Resolvers:** `apps/workflows/audit_log.py` — **`_resolve_operations_task`**, **`_resolve_operations_task_template`** registered in **`resolve_audit_scope`**; **`branch_from_audit_json_payload`** reads **`target_branch`** from JSON.

**Dashboard visibility:** minimal hook in **`user_may_view_scoped_audit_log`** — delegates to **`_academic_operations_task_audit_visible`** / **`_academic_operations_template_audit_visible`** after branch match (coordinators/staff see same-branch rows; not a full dashboard rewrite).

**Tests:** `tests/test_academic_operations_central_audit.py` + `AcademicOperationsCentralAuditScopeBS3CTests`.

---

## BS-3D — Legacy `target_branch` backfill command

**Module:** `apps/academic_operations/branch_backfill.py`

**Command:** **`report_academic_operations_branch_backfill`**

- Dry-run by default; **`--apply`** required to persist updates.
- **`--verbose`**, **`--limit`**, **`--model task|template|all`** optional filters.

**Safe candidate rules (blank `target_branch` only):**

- **`created_by.staff_profile.branch`** when recognized → candidate **`target_branch`**.
- Does **not** guess from **`target_unit`**, **`target_department`**, unit/department names, **`Course.branch`**, audit actors, or template branch as a write source.

**Conflict rules:**

- Already populated recognized branch → **already populated** (no overwrite).
- Unrecognized non-blank existing branch → **invalid existing** (reported, not overwritten).
- Task with **`source_template`** where template branch ≠ creator profile branch → **conflict skipped** (template branch is not used as backfill source).

**Never changes:** scope_type, target_unit, target_department, status, due dates, created_by, source_template, audit JSON, read rows, acknowledgements, updates.

**Tests:** `tests/test_academic_operations_branch_backfill.py`.

**Warning:** Review dry-run and **`--verbose`** output before **`--apply`**. Unresolved rows (missing profile, blank creator branch) remain blank and stay hidden from normal users until manually reviewed.

---

## Local dry-run (illustrative)

From **`docker compose exec web python manage.py report_academic_operations_branch_backfill`** on dev data:

| Metric | Count |
|--------|------:|
| Total scanned | 1 |
| Tasks scanned | 1 |
| Templates scanned | 0 |
| Already populated | 0 |
| Invalid existing branch | 0 |
| Candidates | 1 |
| Unresolved | 0 |
| Conflicts skipped | 0 |

By model: **OperationsTask** candidate=1.

**Targeted tests (BS-3D checkpoint):** 61 passed — `test_academic_operations_branch_backfill`, `test_academic_operations_branch_scope`, `test_academic_operations_central_audit`.

---

## Next phase

**BS-4 — Department Resources branch visibility** — complete (see **`docs/ai/phase_reports/DEPARTMENT_RESOURCES_BRANCH_SCOPE_HARDENING_SUMMARY.md`**). **Next:** **BS-5** Certificates branch visibility.

**Follow-up (not blocking BS-5):**

- Run **`report_academic_operations_branch_backfill --verbose`** in deployment; **`--apply`** after ops review.
- Manual policy for unresolved legacy rows (creator profile missing or blank branch).
- Product decision if template/creator conflict volume is high (BS-3D skips; does not infer from template).
