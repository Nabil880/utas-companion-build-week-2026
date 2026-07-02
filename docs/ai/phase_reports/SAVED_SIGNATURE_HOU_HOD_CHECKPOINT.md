# HoU/HoD saved approval signature — checkpoint (SIG-H2-1)

Internal phase report for **SIG-H2-1A**, **SIG-H2-1B**, and **SIG-H2-1C**. Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## Scope

Central **HoU/HoD-only** saved approval signatures for repeatable official approvals, with module-specific integration rules:

- **Foundation (1A):** one active saved signature per user; central management UI; dashboard prompt; audit on create/deactivate/use.
- **Course Grade Analysis (1B):** HoU approval snapshots saved signature onto the offering; canvas/upload fallback bootstraps first signature when none exists.
- **Certificates (1C):** HoU/HoD approval **requires** saved signature; snapshots onto the certificate request; DOCX reads snapshot first.

**Explicitly out of scope for this checkpoint:**

- Saved-signature rollout to Exam Moderation, Course Audit, CDP, Ejada, or other modules
- Per-approval canvas on certificate pages
- DOCX template layout or placeholder renames
- Replacing or removing **`StaffProfile.signature_image`**
- Full test suite regression after these phases

---

## Completed phases

| Phase | Module | Summary |
|-------|--------|---------|
| **SIG-H2-1A** | `apps.accounts` | **`UserSavedSignature`** model; **`/accounts/security/signature/`**; top-menu **My approval signature**; dismissible dashboard prompt; create/replace/deactivate (upload or draw on central page only) |
| **SIG-H2-1B** | `apps.final_results` | HoU approve snapshots into existing **`FinalResultsOffering.hou_signature_image`**; missing saved sig → existing canvas/upload + bootstrap after successful approval |
| **SIG-H2-1C** | `apps.certificates` | HoU/HoD approve snapshots into **`CertificateRequest.hou_signature_image`** / **`hod_signature_image`**; missing saved sig → approval blocked with staff-facing message |

---

## Behavior by module

### Accounts (foundation)

- **Who:** HoU, HoD, superuser (`user_can_manage_saved_approval_signature`).
- **Where:** **`/accounts/security/signature/`**; top menu; optional dashboard prompt when no active signature.
- **Operations:** create, replace, deactivate; one active signature per user (DB constraint).
- **Not:** module-specific approval canvas; institution-wide staff signatures.

### Course Grade Analysis (1B)

| Condition | HoU approval behaviour |
|-----------|------------------------|
| Active saved signature | Snapshot to **`hou_signature_image`**; canvas/upload hidden; **`USER_SIGNATURE_USED_FOR_APPROVAL`** |
| No saved signature | Existing canvas/upload required; after success, first signature bootstrapped centrally; offering snapshot unchanged on later saved-signature replace |

PC, Course Coordinator, and legacy AC verifier paths **unchanged**.

### Certificates (1C)

| Condition | HoU/HoD approval behaviour |
|-----------|----------------------------|
| Active saved signature | Snapshot to request field; confirmation UI; **`USER_SIGNATURE_USED_FOR_APPROVAL`** |
| No saved signature | Approve disabled in UI; POST blocked with *"Add your saved approval signature before approving certificates."* + link to central page |

**No** per-approval canvas on certificate detail. **No** bootstrap from certificate approval.

### DOCX / export

| Module | Signature source priority |
|--------|---------------------------|
| **CGA** | **`FinalResultsOffering.hou_signature_image`** (existing field; populated at HoU approve) |
| **Certificates** | **`CertificateRequest.hou_signature_image`** / **`hod_signature_image`** → legacy **`StaffProfile.signature_image`** → blank |

Template files and placeholder names (**`hou_signature`**, **`hod_signature`**) **unchanged**.

---

## Migrations

| App | Migration | Purpose |
|-----|-----------|---------|
| `accounts` | **`0021_user_saved_signature`** | **`UserSavedSignature`** table |
| `certificates` | **`0004_certificaterequest_reviewer_signature_images`** | **`hou_signature_image`**, **`hod_signature_image`** on **`CertificateRequest`** |

**CGA** reuses existing **`FinalResultsOffering.hou_signature_image`** (no new migration in SIG-H2-1B).

No data backfill required. Legacy certificates without snapshots continue profile fallback.

---

## Audit actions

### Foundation (1A)

- **`USER_SIGNATURE_CREATED`** — create/replace on central page
- **`USER_SIGNATURE_DEACTIVATED`** — deactivate active signature

### Module usage (1B / 1C)

- **`USER_SIGNATURE_USED_FOR_APPROVAL`** — via **`mark_saved_signature_used()`** with safe payload (`module`, `entity_type`, `entity_id`, `approval_role`, `saved_signature_id`, `source_type`; **no** image bytes/base64/URLs)

### Unchanged module workflow audit

- CGA: existing final-results approval audit actions
- Certificates: **`CERTIFICATE_REQUEST_HOU_APPROVED`**, **`CERTIFICATE_REQUEST_HOD_APPROVED`**, etc.

---

## Historical immutability policy

1. **At approval time**, copy saved signature bytes into the **module's request/offering snapshot field**.
2. **DOCX/export** reads the snapshot field first for new approvals.
3. **Replacing** a user's central saved signature **does not** alter snapshots on already-approved records.
4. **Legacy rows** without snapshots may fall back to **`StaffProfile.signature_image`** (Certificates only in this checkpoint).
5. **`StaffProfile.signature_image`** remains for legacy/admin use — not the primary path for new HoU/HoD certificate or CGA HoU approvals.

---

## Intentionally unchanged

- PC and lecturer signature flows (CGA)
- Course Coordinator signature behaviour (CGA)
- Legacy AC verifier signature path (CGA in-flight rows)
- Exam Moderation signature / DOCX behaviour
- Course Audit signature / DOCX behaviour
- CDP Builder signature behaviour
- DOCX template layouts and official template files
- Certificate workflow statuses and actor roles
- CGA approval workflow statuses (except HoU signature capture path)

---

## Tests evidence

| Checkpoint | Command scope | Result |
|------------|---------------|--------|
| **SIG-H2-1A** | `tests.test_saved_signatures` | **32 passed** |
| **SIG-H2-1B** | `tests.test_final_results_approval_workflow`, `tests.test_final_results_exports`, `tests.test_saved_signatures`, `tests.test_final_results_branch_scope` | **67 passed** |
| **SIG-H2-1C** | `tests.test_certificates_saved_signature`, `tests.test_certificates_phase2`, `tests.test_certificates_phase3b_docx`, `tests.test_certificates_branch_scope`, `tests.test_certificates_audit_scope`, `tests.test_saved_signatures` | **98 passed** |

**Full test suite not run** after SIG-H2-1A/B/C.

Key regression areas covered: saved-signature gate/block, snapshot bytes on approve, audit safe payload, DOCX snapshot-first, legacy profile fallback, branch/permission unchanged, immutability after saved-signature replace.

---

## Recommended next phase

1. **Inspect** Exam Moderation and Course Audit HoU/HoD approval + DOCX signature resolution (likely need request-level snapshots similar to Certificates).
2. **Roll out** saved-signature integration module-by-module using the CGA vs Certificates gate pattern (fallback+bootstrap vs require-central-only) per product decision.
3. **Optional:** certificate preview DOCX showing acting HoU/HoD saved signature ephemerally before approval (non-persisted).
4. **Optional:** legacy certificate snapshot backfill only if explicitly requested (not recommended by default).
5. **Separate track:** Deputy PC / upper-role approval selector (see **`OPEN_BACKLOG.md`**).

Phase summary cross-links: **`DELIVERY_LEDGER.md`**, **`MODULE_REGISTRY.md`**, **`OPEN_BACKLOG.md`**.
