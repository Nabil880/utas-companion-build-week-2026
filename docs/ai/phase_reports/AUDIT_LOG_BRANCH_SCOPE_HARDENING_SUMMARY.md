# Central Audit Log — branch-scope hardening summary

Internal phase report for **BS-2A**, **BS-2B**, and **BS-2C**. Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## Standing rule

**Branch is mandatory operational isolation.** Same unit, department, specialization, course code, committee name, or role title in another branch is **not** enough for audit visibility, approval, or access. **Superuser** remains all-branch; role-based users (HoU, HoD, PC, StaffProfile ADMIN) are branch-scoped.

---

## BS-2A — Scope fields and central writer

**Migration:** `workflows.0008_auditlog_scope_fields` — nullable denormalized fields on **`AuditLog`**:

- `scope_branch` (indexed)
- `scope_unit`
- `scope_department`
- `scope_course_code` (indexed)
- `scope_specialization`

**Central module:** `apps/workflows/audit_log.py`

- **`AuditScopeSnapshot`** dataclass
- **`resolve_audit_scope(entity_type, entity_id, …)`** — safe resolution for `CDPDocument`, `FinalResultsOffering`, `ExamModerationRequest`, `CourseAuditRequest`, `WorkflowInstance`, `Task`, `Artifact`
- **`create_audit_log(…)`** — populates scope fields on create; preserves existing module `_audit` wrapper signatures

**Wired writers (new rows only):**

| Module | Path |
|--------|------|
| CDP Builder | `apps/cdp_builder/views.py` — `_audit` |
| Course Grade Analysis | `apps/final_results/services.py` — `_audit`, `audit_final_results_offering` |
| Exam Moderation | `apps/exam_moderation/views.py` — `_audit` |
| Course Audit | `apps/course_audit/services.py` — `_audit` |

**Resolution rules:** delivery branch from workflow entities (`CDPDocument.branch`, `FinalResultsOffering.branch`, `ExamModerationRequest.branch`, `CourseAuditRequest.audit_delivery_branch_for_scoping()`); no guessing from actor **`StaffProfile.branch`**; no **`Course.branch`** when a delivery-branch entity exists but is blank.

**No backfill in BS-2A.** Existing rows unchanged.

---

## BS-2B — Branch-first visibility enforcement

**Module:** `apps/dashboard/audit_scope.py`

- **`user_may_view_scoped_audit_log(user, log)`** — branch match first (`branches_equivalent` / `normalize_branch_value`), then role responsibility:
  - **HoU** — unit match (or branch-filtered course-code fallback)
  - **HoD** — department match (or branch-filtered course-code fallback)
  - **PC** — specialization/course within profile branch (`get_allowed_course_codes_for_user` now branch-aware via `get_courses_for_specialization` / `get_courses_for_unit`)
  - **StaffProfile ADMIN** — branch match sufficient (not institution-wide)
  - **Superuser** — all rows
- **`get_audit_logs_for_user`** — populated `scope_branch` rows use scoped helper only (**no** course-code fallback on denial); blank-scope rows use conservative legacy path (live entity branch when safe, then branch-aware course codes or existing entity helpers)
- Dashboard subtitle: *“Actions scoped to your branch and role responsibility.”*

**Targeted tests:** **48 passed**

```bash
docker compose exec web python manage.py test tests.test_audit_scope tests.test_audit_log_branch_scope tests.test_audit_log_branch_visibility --noinput
```

---

## BS-2C — Legacy scope backfill command

**Module:** `apps/workflows/audit_scope_backfill.py`  
**Command:** `apps/workflows/management/commands/report_audit_log_scope_backfill.py`

| Option | Purpose |
|--------|---------|
| *(default)* | Dry-run — no DB writes |
| `--apply` | Persist safe scope field updates |
| `--entity-type` | Limit scan to one `entity_type` |
| `--limit` | Cap rows scanned (by `id`) |
| `--verbose` | Print each candidate / unresolved / conflict |

**Apply rules:**

- Only populate **blank** `scope_*` fields
- Never change `actor`, `action`, `entity_type`, `entity_id`, `before`, `after`
- Never delete audit logs
- Use **`resolve_audit_scope(…, profile_fallback=False)`** — no actor-profile guessing
- Optional recognized `after.branch` / `before.branch` when entity resolution yields no branch
- Conflicting existing scope values → skip and report

**Commands:**

```bash
docker compose exec web python manage.py report_audit_log_scope_backfill
docker compose exec web python manage.py report_audit_log_scope_backfill --verbose
docker compose exec web python manage.py report_audit_log_scope_backfill --apply
```

> **Warning:** Review dry-run / `--verbose` output before `--apply` in production. Backfill is **ops-controlled**; do not auto-apply in deployment pipelines without human review.

**Local dev dry-run summary (illustrative):**

| Metric | Count |
|--------|------:|
| Total scanned | 1,212 |
| Already scoped | 0 |
| Candidates | 532 |
| Unresolved | 680 |
| Conflicts skipped | 0 |

**Top candidate entity types:** `CDPDocument` 188 · `ExamModerationRequest` 123 · `CourseAuditRequest` 89 · `Task` 61 · `WorkflowInstance` 24

**Targeted tests:** **61 passed** (includes BS-2A scope population, BS-2B visibility regressions, BS-2C backfill)

```bash
docker compose exec web python manage.py test tests.test_audit_log_scope_backfill tests.test_audit_log_branch_scope tests.test_audit_log_branch_visibility tests.test_audit_scope --noinput
```

---

## Intentionally unchanged

| Area | Behavior |
|------|----------|
| Module workflows | CDP, CGA, Exam Moderation, Course Audit business rules unchanged |
| Module pages | No workflow or detail-page changes |
| Official document templates / exports | No layout or generation changes |
| Non-wired audit emitters | Certificates, advising, FYP, Ejada, invigilation, observatory, auth security, etc. still use direct `AuditLog.objects.create` or module-specific writers |
| Unresolved legacy rows | ~680 rows in dev dry-run remain blank until safe resolvers exist or ops runs selective `--apply` |
| DB-level audit filtering | Python scan retained for correctness; performance optimization deferred |

---

## Next phase

**BS-5 — Certificates branch visibility** (cross-cutting; product decisions for FYP polish tracked as BS-6 in **`OPEN_BACKLOG.md`**).

**Follow-up (not blocking BS-3):**

- Wire remaining module audit emitters to **`create_audit_log()`** as each module’s branch phase lands
- Run **`report_audit_log_scope_backfill --verbose`** then **`--apply`** per environment after review
- Optional queryset-level audit filtering after backfill coverage improves

---

## Key files

| File | Role |
|------|------|
| `apps/workflows/models.py` | `AuditLog` scope fields |
| `apps/workflows/audit_log.py` | Writer + resolver |
| `apps/dashboard/audit_scope.py` | Visibility enforcement |
| `apps/workflows/audit_scope_backfill.py` | Backfill plan/apply |
| `tests/test_audit_log_branch_scope.py` | BS-2A |
| `tests/test_audit_log_branch_visibility.py` | BS-2B |
| `tests/test_audit_log_scope_backfill.py` | BS-2C |
