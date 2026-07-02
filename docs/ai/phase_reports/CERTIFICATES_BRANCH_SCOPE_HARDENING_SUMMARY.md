# Certificates & Recognition — branch-scope hardening summary

Internal phase report for **BS-5A**, **BS-5B**, **BS-5C**, and **BS-5D**. Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## Standing rule

**Branch is mandatory operational isolation.** Same unit, department, activity title, certificate type, or role title in another branch is **not** enough for HoU/HoD visibility, review, dashboard counts, DOCX access, or audit access.

---

## BS-5A — Request branch field, stamping, display

**Migration:** `certificates.0003_certificaterequest_branch_snapshot` — nullable **`CertificateRequest.branch_snapshot`** (`UtasBranch` choices).

**Stamping:**

- Non-superuser create stamps from creator **`StaffProfile.branch`**.
- Superuser must select branch explicitly.
- Edit preserves existing **`branch_snapshot`**; unit/department snapshots still refresh from profile.

**UI / admin:** branch badge on list, metadata on detail, branch hint on form.

---

## BS-5B — Branch-scoped visibility and permissions

**Module:** `apps/certificates/policy.py`

- **`request_branch_matches_user`**, **`user_is_request_hou_reviewer`**, **`user_is_request_hod_reviewer`**
- HoU: branch + unit; HoD: branch + department
- Legacy blank **`branch_snapshot`**: hidden from HoU/HoD queues; owner + superuser preserved
- **`queryset_visible_to_user`**, review permissions, dashboard helpers, DOCX preview/final access branch-scoped

**Intentionally unchanged:** DOCX templates/layout; branch placeholders on official outputs; file storage paths; generated file contents.

**Supporting evidence:** still linked on detail page; protected via detail access only (no routed download view in BS-5B).

---

## BS-5C — Central Audit Log scope integration

**Writers:** `_audit_workflow()` and `_audit_docx()` → **`create_audit_log()`** in `apps/certificates/services.py` and `apps/certificates/views.py`.

**Resolvers:** `apps/workflows/audit_log.py` — **`CertificateRequest`** → **`scope_branch`** / **`scope_unit`** / **`scope_department`** from request snapshots only.

**Dashboard visibility:** after BS-2 branch match, **`_certificate_request_audit_visible`** reuses BS-5B **`user_can_view_certificate_request`**; cross-branch HoU/HoD blocked; superuser all-branch; legacy blank-scope rows conservative.

**No inference** from created_by profile, recipient, certificate type, activity title, file path, or document metadata.

**Targeted tests:** **94 passed** (includes BS-5B + BS-2 audit visibility regressions).

---

## BS-5D — Legacy branch_snapshot backfill command

**Module:** `apps/certificates/branch_backfill.py`

**Command:** **`report_certificates_branch_backfill`**

- Dry-run by default; **`--apply`** updates **automatic candidates only**
- **`--verbose`**, **`--limit`**
- Never changes recipients, statuses, unit/department snapshots, generated files, file paths, **`CertificateActionLog`**, or **`AuditLog`** rows

**Classification:**

| Bucket | Meaning |
|--------|---------|
| `already_populated` | Recognized **`branch_snapshot`** already set |
| `manual_review_candidate` | Blank branch + creator profile branch (reported, **not** auto-applied) |
| `candidate` | Explicit trusted source on request model only (none in current schema) |
| `unresolved` | Blank branch, no safe source |
| `invalid_existing_branch` | Non-blank unrecognized branch (not overwritten) |
| `conflicts_skipped` | Conflicting trusted sources if any |

**Important:** Creator **`StaffProfile.branch`** is **not** used as an automatic apply source. Ops must correct legacy requests manually (superuser edit or approved data policy).

**After `branch_snapshot` is corrected:** legacy **`AuditLog.scope_*`** rows may be updated separately using existing **`report_audit_log_scope_backfill`** (BS-2C) if appropriate:

```bash
docker compose exec web python manage.py report_audit_log_scope_backfill
docker compose exec web python manage.py report_audit_log_scope_backfill --apply
```

Review dry-run/**`--verbose`** output before **`--apply`**.

---

## What was intentionally not changed in BS-5

- DOCX templates, layout, and branch placeholders on official outputs
- Generated files and storage paths
- Certificates visibility/review/DOCX permission weakening
- Audit Log branch-first rules weakening
- Audit log rewrite by the Certificates backfill command

---

## Manual data cleanup (deployment)

1. Run **`report_certificates_branch_backfill --verbose`**
2. Manually set **`branch_snapshot`** for manual-review requests (superuser request edit)
3. Optionally run **`report_audit_log_scope_backfill`** for legacy certificate audit rows after request data is corrected

**Future backlog:** supporting evidence routed-download improvement (detail-page link only today).

---

## Next phase

**BS-6 — FYP branch polish** (see **`OPEN_BACKLOG.md`**).
