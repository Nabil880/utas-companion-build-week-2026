# CDP Approved By Deputy path for PC submitters — checkpoint (CDP-PC-OWNER-H1)

Internal phase report for **CDP-PC-OWNER-H1** (implementation) and **CDP-PC-OWNER-H1-DOCS** (documentation). Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## Problem observed

When logged in as **Demo Program Coordinator**, creating and signing a CDP, section **12) Approved By** showed:

- the demo coordinator themself
- test/smoke Program Coordinator users

**Demo Deputy Coordinator** (same branch/unit/specialization) did **not** appear.

PC self-approval was possible by selecting oneself in the dropdown.

---

## Root cause

CDP **Approved By** used **`program_coordinator_candidates_for_record()`** only.

**ROLE-H2-1D** Deputy PC support applied to **post-submit delegation** on the **`CDP_APPROVAL_SIGN`** task page (`reassign_cdp_pc_approval_to_deputy`), not to the initial **Approved By** selector at submit.

---

## Implemented rule

| Submitter | Approved By candidates |
|-----------|------------------------|
| Normal lecturer/coordinator | Scoped **Program Coordinators** (unchanged) |
| Scoped **Program Coordinator** (owner) | Scoped **Deputy Program Coordinators** only; submitter excluded |

**PC submitter constraints:**

- Cannot select self
- Cannot select another Program Coordinator
- Must select an in-scope Deputy PC
- If no Deputy exists → block submit with setup message:
  > “No Deputy Program Coordinator is available for this specialization. Ask the Head of Unit to update Program Coordination.”

**No name-based filtering** — test/smoke PCs appear only if **`StaffProfile`** still has valid PC role + scope. Fix via **Manage Program Coordination** or admin.

**Data source:** **`StaffProfile.role`** / effective role, branch, unit, specialization. No new model.

---

## Files changed

| File | Change |
|------|--------|
| `apps/accounts/approval_candidates.py` | **`deputy_pc_candidates_for_record(record, exclude_user_id=None)`** |
| `apps/cdp_builder/cdp_pc_approval.py` | Submitter detection, candidate/validation helpers, delegation skip when assignee already Deputy |
| `apps/cdp_builder/views.py` | Context, submit validation, audit **`selected_role`** |
| `templates/cdp_builder/cdp_edit.html` | Conditional label, helper, empty state |
| `tests/test_cdp_signoff_flow.py` | **`CdpPcOwnerApproveByTests`** |
| `tests/test_approval_candidates.py` | Tests for **`deputy_pc_candidates_for_record`** |

**No migrations.** **No DOCX template changes.**

---

## UI behavior

Section **12) Approved By** on CDP edit:

**Normal submitter**

- Label: Program Coordinator
- Helper: existing branch-scoped PC guidance
- Options: scoped PCs

**Scoped PC submitter**

- Label: Deputy Program Coordinator
- Helper: *“Because you are the Program Coordinator for this CDP, select the Deputy Program Coordinator to avoid self-approval.”*
- Options: scoped Deputy PCs (not self, not PCs)

**No candidates (PC path)**

- Existing “No Program Coordinator…” message

**No candidates (Deputy path)**

- Setup-required message; submit disabled when supported; server validation authoritative

Existing **`form__select`** / card patterns preserved.

---

## Validation behavior

**`validate_cdp_approve_by_selection(doc, submitter, selected_user_id)`** and **`cdp_approve_by_submit_error()`** enforce:

- Selected user ∈ **`cdp_approve_by_candidates_for_submit`**
- PC submitter: reject self, reject non-Deputy, reject out-of-scope Deputy
- Normal submitter: scoped PC only (existing behavior)

Applied on **`submit_for_approval`**, **`submit`**, and **`_do_submit`**.

Deputy path adds **unit equivalence** when record scope includes unit (specialization match alone is insufficient for Deputy candidates).

---

## Task / signoff behavior

When Deputy selected at submit:

- **`doc.data["approved_by_user_id"]`** → Deputy user id
- **`CDPSignOff`** key **`PROGRAM_COORDINATOR_APPROVAL`** → **`assigned_to`** = Deputy
- **`CDP_APPROVAL_SIGN`** task → **`assigned_to`** = Deputy
- Deputy approves via existing **`user_may_act_as_cdp_pc_assignee`** (ROLE-H2)
- Workflow stage label remains **Program Coordinator Approval**
- Actual signer stored in **`signed_by`**
- Post-submit PC→Deputy delegation UI hidden when assignee is already Deputy

---

## Audit behavior

**`CDP_SUBMITTED`** payload:

- **`selected_user_id`** — chosen approver
- **`selected_role`** — **`DEPUTY_PC`** when Deputy chosen at submit; **`PROGRAM_COORDINATOR`** otherwise

Post-submit reassignment continues to use **`CDP_PC_APPROVER_REASSIGNED`**.

---

## Tests

**Targeted:** **69/69 OK**

```text
docker compose exec web python manage.py test tests.test_cdp_signoff_flow tests.test_approval_candidates --noinput
```

Coverage includes:

- Normal lecturer → PC candidates and submit
- PC owner → Deputy in dropdown; not self; not other PCs
- Submit assigns signoff + task to Deputy; Deputy can approve
- Reject self, other PC, cross-branch/wrong-unit/wrong-spec Deputy POST
- No Deputy → setup message + blocked submit
- **`CDP_SUBMITTED`** audit **`selected_role: DEPUTY_PC`**
- Existing ROLE-H2 post-submit delegation tests unchanged

**Full test suite not run** after H1.

---

## Manual smoke test

1. Log in as **lecturer/coordinator** → create/sign CDP → **12) Approved By** shows scoped **Program Coordinators** (not Deputies).
2. Log in as **scoped demo PC** → same section shows the scoped **demo Deputy** — not self, not other PCs.
3. Submit → Deputy receives **My Tasks** CDP approval item; can sign and approve.
4. If no Deputy for that specialization → setup message on page; submit blocked server-side.
5. HoU: use **Manage Program Coordination** to assign **`DEPUTY_PC`** + matching specialization when missing.
6. Confirm lecturer-submitted CDP → PC assignee → optional post-submit delegation still works.

---

## Related docs

- **`docs/ai/DELIVERY_LEDGER.md`** — completed checkpoint entry
- **`docs/ai/MODULE_REGISTRY.md`** — CDP Builder section
- **`docs/ai/OPEN_BACKLOG.md`** — completed + backlog notes
- **`docs/ai/phase_reports/ROLE_H2_DEPUTY_PC_CHECKPOINT.md`** — post-submit delegation baseline
- **`docs/ai/phase_reports/SPEC_LEAD_RESET_B1_CHECKPOINT.md`** — Manage Program Coordination
