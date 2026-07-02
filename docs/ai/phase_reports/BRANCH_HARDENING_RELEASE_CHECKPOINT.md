# Branch scope hardening — release checkpoint

Internal release checkpoint for **BS-1 through BS-6**, legacy fixture alignment **LF-1** / **LF-2**, and full-suite regression. Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## Scope

Cross-cutting **branch isolation** across six modules. Standing rule throughout: **branch is mandatory operational isolation** — same unit, department, specialization, course code, committee name, or role title in another branch does **not** grant access.

| Phase | Module | Summary |
|-------|--------|---------|
| **BS-1** | Committees (`apps.accounts`) | Branch normalization; **`branch__iexact`** reuse/management; **`report_committee_branch_backfill`** |
| **BS-2A–BS-2C** | Central Audit Log (`apps.workflows`, `apps.dashboard`) | Denormalized **`scope_*`** fields; **`create_audit_log()`**; branch-first visibility; legacy scope backfill command |
| **BS-3A–BS-3D** | Academic Operations (`apps.academic_operations`) | **`target_branch`** on tasks/templates; visibility/management/notifications; central audit; backfill command |
| **BS-4A–BS-4D** | Department Resources (`apps.department_resources`) | **`DepartmentResourceSection.branch`**; scoped permissions; central audit; backfill command |
| **BS-5A–BS-5D** | Certificates & Recognition (`apps.certificates`) | **`branch_snapshot`**; HoU/HoD scoped review; central audit; backfill command |
| **BS-6A–BS-6C** | Final Year Projects (`apps.final_year_projects`) | Permission polish; **`log_fyp()`** → **`create_audit_log()`**; export direct-URL regression (no new migration) |
| **LF-1** | Legacy test fixtures | Academic Operations pre-BS-3 tests aligned with **`StaffProfile.branch`** + **`target_branch`** |
| **LF-2** | FYP + Course Audit cleanup | FYP populated-scope audit guard; cross-branch create fixtures; Course Audit CDP **`branch`** fixture |

Phase summaries per module: **`docs/ai/phase_reports/*_BRANCH_*_SUMMARY.md`**, **`FYP_BRANCH_ISOLATION_POLISH_SUMMARY.md`**.

---

## Test evidence

| Checkpoint | Result |
|------------|--------|
| Targeted branch-hardening bundle (BS-1–BS-6) | **277/277 passed** |
| **LF-1** — Academic Operations legacy fixtures (8 modules + BS-3 regressions) | **148/148 passed** |
| **LF-2** — FYP audit guard + fixtures + Course Audit admin-delete | **158/158 passed** |
| **Full suite** | **3852 passed**, **20 skipped**, **0 failures**, **0 errors** (~854s) |
| `manage.py check` | Passed |
| `makemigrations --check --dry-run` | **No changes detected** |

Representative targeted labels:

- `tests.test_committee_branch_normalization`, `tests.test_audit_log_branch_scope`, `tests.test_academic_operations_branch_scope`, `tests.test_department_resources_branch_scope`, `tests.test_certificates_branch_scope`, `tests.test_fyp_branch_scope`, `tests.test_fyp_audit_scope`, `tests.test_fyp_export_branch_scope`
- LF-1: `tests.test_academic_operations_phase3` … `tests.test_academic_operations_template_batch_feedback`
- LF-2: `tests.test_final_year_projects`, `tests.test_course_audit_admin_delete`

---

## Migrations

Branch-hardening migrations shipped in prior BS phases (e.g. Academic Operations **`0005`**, Department Resources **`0002`**, Certificates **`0003`**). **This checkpoint added no new migrations.** `makemigrations --check --dry-run` clean at release.

---

## Backfill

**No `--apply` was run** as part of this release checkpoint. All reports were dry-run only.

| Command | Dev dry-run snapshot |
|---------|---------------------|
| `report_audit_log_scope_backfill` | 1,212 scanned · 564 candidates · 648 unresolved · 0 conflicts |
| `report_academic_operations_branch_backfill` | 1 task candidate |
| `report_department_resources_branch_backfill` | 2 sections blank · **2 manual review** · 0 auto |
| `report_certificates_branch_backfill` | 2 requests blank · **2 manual review** · 0 auto |
| `report_committee_branch_backfill` | 8 committees · 4 canonical · 4 blank skipped |

---

## Deployment ops checklist

Complete **before** any production **`--apply`** on backfill commands:

1. **Department Resources** — manually set **`branch`** on **2** legacy blank sections (superuser section edit); re-run **`report_department_resources_branch_backfill --verbose`** to confirm.
2. **Certificates** — manually set **`branch_snapshot`** on **2** legacy blank requests (superuser request edit); re-run **`report_certificates_branch_backfill --verbose`** to confirm.
3. **Academic Operations** — review **`report_academic_operations_branch_backfill --verbose`**; apply only after confirming creator-branch candidates are correct.
4. **Audit Log** — after entity branch data is corrected, review **`report_audit_log_scope_backfill --verbose`** (large candidate set; many entity types unresolved without safe resolvers — expected).
5. **Committees** — **`report_committee_branch_backfill`** dry-run only unless normalization candidates appear.
6. **FYP (optional)** — legacy FYP **`AuditLog`** rows with blank **`scope_branch`** may use **`report_audit_log_scope_backfill`** after ops data review; does not rewrite FYP entity data.

**Not required for code release:** backfill **`--apply`** is ops-controlled and separate from the green test checkpoint.

---

## Intentionally unchanged

- Official DOCX templates and export layouts (Certificates, FYP, etc.)
- FYP workflow statuses and leadership exceptions (HoD monitoring, VC previous-title browse)
- Superuser all-branch access
- UI redesign beyond existing branch display/stamping

---

## LF-2 product note (single targeted fix)

**`apps/dashboard/audit_scope.py`:** populated-scope FYP audit rows return **`_fyp_populated_scope_audit_visible()`** directly — no fall-through to generic PC/HoU specialization matching when FYP entity helpers deny (preserves advanced-disabled proposal audit hiding after BS-6B).

---

## Recommended next phase

**Evidence Readiness Matrix** — cross-module readiness view for deployment evidence maturity (see **`OPEN_BACKLOG.md`**). Parallel optional tracks: Certificates supporting evidence routed download; Ejada committee integration / system evidence adapters (later).

---

## Related documents

- **`docs/ai/DELIVERY_LEDGER.md`** — BS-1–BS-6 + release checkpoint entry
- **`docs/ai/MODULE_REGISTRY.md`** — module rows marked branch-scope hardening complete
- **`docs/ai/OPEN_BACKLOG.md`** — programme marked complete; deployment ops notes
