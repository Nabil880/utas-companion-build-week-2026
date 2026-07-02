# Department Resources — branch-scope hardening summary

Internal phase report for **BS-4A**, **BS-4B**, **BS-4C**, and **BS-4D**. Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## Standing rule

**Branch is mandatory operational isolation.** Same section title, category, department, unit, committee name, or role title in another branch is **not** enough for resource visibility, management, download, or audit access.

---

## BS-4A — Section branch field, stamping, display

**Migration:** `department_resources.0002_departmentresourcesection_branch` — nullable **`DepartmentResourceSection.branch`** (`UtasBranch` choices).

**Stamping:**

- Non-superuser section create stamps from creator **`StaffProfile.branch`**.
- Superuser must select branch explicitly.
- Documents inherit branch from parent section (no per-document branch field).

**UI / admin:** branch badge on list/manage; branch in section admin list/filter.

---

## BS-4B — Branch-scoped visibility and permissions

**Module:** `apps/department_resources/services.py`

- **`user_can_view_section`**, **`user_can_manage_section`**, **`user_can_view_document`**, **`user_can_manage_document`**
- **`visible_sections_for_user`**, **`manageable_sections_for_user`**, **`manageable_section_queryset_for_user`**
- List/manage/upload/edit/archive/download enforce same-branch access via **`branch__iexact`**
- Legacy blank **`branch`** hidden from normal staff and non-superuser managers; superuser-only
- Inactive behavior preserved within branch (managers may access inactive same-branch records)

**Intentionally unchanged:** `can_manage_department_resources()` coarse gate; file storage paths; uploaded file contents.

---

## BS-4C — Central Audit Log scope integration

**Writers:** `_audit_department_resource()` → **`create_audit_log()`** in `apps/department_resources/views.py`.

**Resolvers:** `apps/workflows/audit_log.py` — **`DepartmentResourceSection`**, **`DepartmentResourceDocument`** → **`scope_branch`** from section branch only.

**Dashboard visibility:** after BS-2 branch match, same-branch resource managers only; normal staff do not gain audit access; legacy blank-scope rows remain conservative.

**No inference** from uploader, actor profile, title, or file path.

---

## BS-4D — Legacy section branch backfill command

**Module:** `apps/department_resources/branch_backfill.py`

**Command:** **`report_department_resources_branch_backfill`**

- Dry-run by default; **`--apply`** updates **automatic candidates only**
- **`--verbose`**, **`--limit`**
- Never changes documents, files, file paths, or audit rows

**Classification:**

| Bucket | Meaning |
|--------|---------|
| `already_populated` | Recognized `section.branch` already set |
| `manual_review_candidate` | Blank branch + creator profile branch (reported, **not** auto-applied) |
| `candidate` | Explicit trusted source on section model only (none in current schema) |
| `unresolved` | Blank branch, no safe source |
| `invalid_existing_branch` | Non-blank unrecognized branch (not overwritten) |

**Important:** Creator **`StaffProfile.branch`** is **not** used as an automatic apply source. Ops must correct legacy sections manually (superuser section edit or approved data policy).

**After section.branch is corrected:** legacy **`AuditLog.scope_branch`** rows may be updated separately using existing **`report_audit_log_scope_backfill`** (BS-2C) if appropriate.

**Dev dry-run (illustrative):** total sections inspected 2 · already populated 0 · blank/null 2 · automatic candidates 0 · manual review 2 · unresolved 0 · documents affected indirectly 2.

**Targeted tests:** **95 passed** (includes BS-4B, BS-4C, BS-2 regressions, backfill tests).

---

## What was intentionally not changed in BS-4

- UI redesign
- Uploaded files and storage paths
- Audit log rewrite by the Department Resources backfill command
- Global role policy broadening

---

## Next phase

**BS-5 — Certificates branch visibility** (see **`OPEN_BACKLOG.md`**).

**Manual data cleanup (deployment):**

1. Run **`report_department_resources_branch_backfill --verbose`**
2. Manually set **`section.branch`** for manual-review sections (superuser section edit)
3. Optionally run **`report_audit_log_scope_backfill`** for legacy audit rows after section data is corrected
