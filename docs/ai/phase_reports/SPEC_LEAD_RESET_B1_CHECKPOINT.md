# HoU Manage Program Coordination — checkpoint (SPEC-LEAD RESET-B1)

Internal phase report for **SPEC-LEAD RESET-B1**. Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## A. Summary

**RESET-B1** adds a HoU-facing page at **`/accounts/manage-program-coordination/`** to update **`StaffProfile.role`** and **`StaffProfile.specialization`** for active staff in the HoU's branch and unit. It is a scoped **StaffProfile management shortcut** — not a new source of truth and not a workflow change.

**Targeted tests:** **58/58 OK** (`tests.test_manage_program_coordination`, `tests.test_approval_candidates`).

**No migrations.**

---

## B. Why the assignment-model track was cancelled

**RESET-A (2026-07-05)** removed the prototype **`SpecializationLeadershipAssignment`** model, migration **`accounts/0022`**, HoU **Manage Specializations** page, and related services/tests **before any workflow module read assignment rows**.

**Reason:** CDP, CGA, Course Audit, Exam Moderation, and Deputy PC delegation already resolve Program Coordinators and Deputies from **`StaffProfile`** (`branch`, `unit`, `specialization`, `role`) via **`approval_candidates.py`** and effective-role behavior. A parallel assignment table would introduce a second source of truth without replacing existing resolution paths.

**Cancelled with RESET-A:** SPEC-LEAD **H1C–H1G**, **`reviewer_candidates_for_record`**, and any workflow integration that would read assignment rows.

**Kept:** EECE/MCE/CAE unit alias normalization in **`apps/catalog/leadership_course_scope.py`** (used by RESET-B1 staff listing and specialization choices).

---

## C. StaffProfile source-of-truth rule

All workflows continue to rely on:

- **`StaffProfile.branch`**
- **`StaffProfile.unit`**
- **`StaffProfile.specialization`**
- **`StaffProfile.role`**
- Existing effective-role resolution

The HoU page **writes these fields directly** on **`StaffProfile`**. It does **not**:

- Create or use a separate PC/Deputy assignment table
- Auto-sync **`UserRole`**
- Auto-demote existing PCs or Deputies when a new one is assigned

---

## D. Page behavior

| Area | Behavior |
|------|----------|
| **Route** | **`/accounts/manage-program-coordination/`** (`manage_program_coordination`) |
| **Scope card** | Shows branch + unit for current management scope |
| **Filters** | Name/email search, specialization, role |
| **Staff table** | Name, email, designation, current role, specialization, row-level edit |
| **Save** | Updates **`StaffProfile.role`** and/or **`specialization`** only; branch/unit unchanged |
| **Role dropdown** | All **`Role`** rows (must exist in DB); setup warning if **`DEPUTY_PC`** missing |
| **Specialization dropdown** | Distinct **`Course.specialization`** + in-scope staff values; current value retained; EECE/MCE/CAE unit aliases |
| **Warnings** | Read-only duplicate/missing PC and Deputy PC per specialization — no blocking |

Superuser: simple branch/unit selector when scope not fixed to own profile.

---

## E. Permissions

| Actor | Access |
|-------|--------|
| Superuser | Page + branch/unit selector |
| HoU with **`StaffProfile.branch`** + **`unit`** | Own branch/unit only; HoU specialization ignored |
| Lecturer, PC, Deputy PC, other staff | Denied |
| Cross-branch HoU / wrong-unit HoU | Denied (page or server-side edit rejection) |

Dashboard tile **`can_manage_program_coordination`**: true for superuser and in-scope HoU only.

---

## F. AuditLog actions

Central **`create_audit_log()`** via **`apps/workflows/audit_log.py`**:

| Action | Payload highlights |
|--------|-------------------|
| **`STAFF_PROFILE_ROLE_UPDATED_BY_HOU`** | staff_user_id, old/new role id+label, branch, unit, actor_id |
| **`STAFF_PROFILE_SPECIALIZATION_UPDATED_BY_HOU`** | staff_user_id, old/new specialization, branch, unit, actor_id |

No raw activity timeline on the management page.

---

## G. Workflow impact: none

**Unchanged:**

- CDP Builder workflow and PC delegation (**ROLE-H2-1D**)
- Course Grade Analysis workflow and **`pc_assigned_to`** (**ROLE-H2-1E**)
- Course Audit workflow and **`pc_assigned_to`** (**ROLE-H2-1C**)
- Exam Moderation PC resolution and delegation (**ROLE-H2-1F**)
- **`apps/accounts/approval_candidates.py`**

HoU edits on this page affect downstream behavior only through the same **`StaffProfile`** fields workflows already read.

---

## H. Tests

**File:** `tests/test_manage_program_coordination.py` (35 tests)

Covers: permissions (HoU, superuser, lecturer/PC/deputy denied, cross-branch/wrong-unit), display scope and filters, save validation, no **`UserRole`** change, no auto-demotion, duplicate/missing warnings, audit entries, dashboard tile visibility.

**Regression:** `tests.test_approval_candidates` — **23/23 OK**.

**Commands run:**

```text
docker compose exec web python manage.py check
docker compose exec web python manage.py test tests.test_manage_program_coordination tests.test_approval_candidates --noinput
```

Full suite **not** run for this phase.

---

## I. Deferred work (RESET-C+)

| Item | Notes |
|------|-------|
| **`report_program_coordinators`** command | `--branch`, `--unit`; PCs/deputies by spec, duplicates, gaps, alias mismatches |
| Optional CSV/export report | Read-only HoU report |
| Table pagination | If branch/unit roster grows large |
| Duplicate PC/Deputy policy | Today warnings only — no enforcement or auto-demotion |
| **`UserRole`** diagnostic | Possible cleanup report; **not** automatic sync |
| Unit alias / specialization label cleanup | Data review if catalog vs profile labels diverge |

---

## Key files

| File | Purpose |
|------|---------|
| `apps/accounts/program_coordination.py` | Scope, listing, filters, warnings, save + audit |
| `apps/accounts/views_manage_program_coordination.py` | View |
| `templates/accounts/manage_program_coordination.html` | UI |
| `apps/accounts/urls.py` | Route |
| `apps/dashboard/context_processors.py` | `can_manage_program_coordination` |
| `templates/dashboard/home.html` | Dashboard card |
