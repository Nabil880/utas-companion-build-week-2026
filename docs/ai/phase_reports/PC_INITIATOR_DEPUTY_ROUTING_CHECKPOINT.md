# PC-initiator Deputy routing — checkpoint (PC-INIT-H1)

Internal phase report for **PC-INIT-H1** across **CDP Builder** (CDP-PC-OWNER-H1), **Course Grade Analysis** (H1A), **Course Audit** (H1B), and **Exam Moderation** (H1C), plus **H1D** (this documentation). Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## A. Summary

When a **scoped Program Coordinator** initiates or owns a workflow record, the **PC review/approval stage** must not assign the same person as PC reviewer. Companion now routes that stage to a scoped **Deputy Program Coordinator** instead.

| Module | Mechanism | Phase |
|--------|-----------|-------|
| CDP Builder | Manual **12) Approved By** selector | CDP-PC-OWNER-H1 |
| Course Grade Analysis | Manual **PC reviewer** at coordinator submit | PC-INIT-H1A |
| Course Audit | Manual **Send to PC** selector | PC-INIT-H1B |
| Exam Moderation | Auto-resolve **`program_coordinator`** at create/sync | PC-INIT-H1C |

**Normal flows unchanged:** lecturer/coordinator/owner → scoped **Program Coordinator** (Exam Moderation: Owner → Moderator → PC).

**PC-initiator flow:** scoped PC submitter/owner → scoped **Deputy PC** → downstream stages unchanged.

**No migrations. No DOCX template changes.**

---

## B. Problem pattern

**ROLE-H2** added post-submit **PC → Deputy delegation** and Deputy acting permissions, but initial PC-stage assignment still used **`program_coordinator_candidates_for_record()`** only (or auto-resolution with the same candidate pool).

When the submitter/owner was also a scoped **Program Coordinator** for the record:

- Manual selectors listed the submitter (self-approval risk).
- Exam Moderation auto-resolution could assign **`program_coordinator = owner`**.

---

## C. Distinction from HoU Final Approver rule (SELF-APPROVAL-H1)

| | **SELF-APPROVAL-H1** | **PC-INIT-H1** |
|---|----------------------|----------------|
| **Stage** | CGA **final** HoU approval | **PC review/approval** stage (all four modules) |
| **Trigger** | HoU is coordinator/submitter | Scoped **Program Coordinator** is submitter/owner |
| **Mechanism** | Select alternate **Final Approver** (`final_approver_assigned_to`) | Select or auto-resolve **Deputy PC** |
| **Modules** | CGA only | CDP, CGA, Course Audit, Exam Moderation |
| **Helper** | `apps/accounts/final_approver.py` | `apps/accounts/pc_initiator_routing.py` |

These rules are independent; a user could theoretically trigger both on different stages of the same CGA offering (PC stage vs final stage).

---

## D. Shared helper

**`apps/accounts/pc_initiator_routing.py`**

| Function | Purpose |
|----------|---------|
| `submitter_is_scoped_program_coordinator(record, submitter)` | Effective PC role + in-scope for record; not Deputy-only |
| `pc_stage_requires_deputy_assignee(record, submitter)` | True when above |
| `pc_stage_candidates_for_submit(record, submitter)` | Deputy list (exclude submitter) or normal PC list |
| `validate_pc_stage_assignee(record, submitter, user_id)` | Server-side candidate validation |
| `selected_role_for_pc_stage_user(user)` | `DEPUTY_PC` vs `PROGRAM_COORDINATOR` for audit |

Reuses **`deputy_pc_candidates_for_record()`** from **`approval_candidates.py`** (behavior unchanged).

Module-specific thin wrappers/messages:

- CGA: `apps/final_results/final_results_pc_approval.py`
- Course Audit: `apps/course_audit/ui_helpers.py`
- Exam Moderation: `apps/exam_moderation/pc_resolution.py` (`initiator=` kwarg)
- CDP: `apps/cdp_builder/cdp_pc_approval.py` (parallel helpers; can converge later)

**Data source:** **`StaffProfile.role`** / effective role, branch, unit, specialization — **Manage Program Coordination** for operational fixes. **No `SpecializationLeadershipAssignment`. No new model.**

**Setup message (all modules):**

> No Deputy Program Coordinator is available for this specialization. Ask the Head of Unit to update Program Coordination.

---

## E. Module-by-module behavior

### CDP Builder (CDP-PC-OWNER-H1)

- **Submitter:** user submitting CDP for approval.
- **UI:** Section **12) Approved By** — Deputy label/helper when PC submitter.
- **Assignee:** `CDPSignOff` + `CDP_APPROVAL_SIGN` task → Deputy.
- **Audit:** `CDP_SUBMITTED` → `selected_role`.

### Course Grade Analysis (PC-INIT-H1A)

- **Submitter:** `request.user` at coordinator submit (course coordinator gate).
- **UI:** PC reviewer dropdown on offering detail — Deputy when coordinator is scoped PC.
- **Assignee:** `FinalResultsOffering.pc_assigned_to`.
- **Audit:** `FINAL_RESULTS_APPROVAL_SUBMITTED_TO_PC` → `selected_role`, `pc_assigned_to_id`.
- **Final Approver (SELF-H1):** unchanged.

### Course Audit (PC-INIT-H1B)

- **Submitter:** audit owner on **Send to PC** (`created_by`).
- **UI:** Send to PC card — Deputy label/helper when owner is scoped PC.
- **Assignee:** `CourseAuditRequest.pc_assigned_to` + `COURSE_AUDIT_PC_REVIEW_SIGN` task.
- **Audit:** `COURSE_AUDIT_SENT_PC` → `selected_role`, `pc_assigned_to_id`.
- **Curriculum Committee:** unchanged.

### Exam Moderation (PC-INIT-H1C)

- **Initiator:** `ExamModerationRequest.owner` at create; `sync_program_coordinator_for_request` uses `initiator=req.owner`.
- **UI:** No manual dropdown; create blocked with form error when no Deputy.
- **Assignee:** `ExamModerationRequest.program_coordinator` + `EXAM_MODERATION_PC_REVIEW` task.
- **Audit:** `EXAM_MODERATION_CREATED` → `selected_role`, `program_coordinator_id`, `initiator_id`, scope fields.
- **Moderator / secure package / Step 5:** unchanged (assignee checks use `program_coordinator_id`).

---

## F. Data model impact

**No new fields or migrations.**

Existing FKs store Deputy users (ROLE-H2 precedent):

| Module | Field |
|--------|-------|
| CGA | `FinalResultsOffering.pc_assigned_to` |
| Course Audit | `CourseAuditRequest.pc_assigned_to` |
| Exam Moderation | `ExamModerationRequest.program_coordinator` |
| CDP | `CDPSignOff.assigned_to` / `doc.data["approved_by_user_id"]` |

Field names retain “Program Coordinator” semantics; assignee may be Deputy PC by design.

---

## G. UI impact

| Module | Manual selector? | PC-owner UX |
|--------|-------------------|-------------|
| CDP | Yes | Deputy label + helper on **12) Approved By** |
| CGA | Yes | Deputy label + helper on coordinator submit |
| Course Audit | Yes | Deputy label + helper on Send to PC |
| Exam Moderation | No | Create error only; assigned user shown normally on review |

Post-submit **Delegate to Deputy PC** hidden when assignee is already Deputy (all modules).

Existing UTAS card/form/select patterns only.

---

## H. Task / dashboard impact

Deputy assignee receives existing PC-stage tasks/queues:

- CDP: `CDP_APPROVAL_SIGN`
- CGA: PC review via `pc_assigned_to` + dashboard filters
- Course Audit: `COURSE_AUDIT_PC_REVIEW_SIGN`
- Exam Moderation: `EXAM_MODERATION_PC_REVIEW`

Deputy acts via existing ROLE-H2 permissions (`user_may_act_as_*` / exact assignee ID checks).

Workflow **stage labels** remain Program Coordinator review/approval; **actual signer** is the Deputy user.

---

## I. Audit impact

| Module | Action | Payload notes |
|--------|--------|---------------|
| CDP | `CDP_SUBMITTED` | `selected_role`, `selected_user_id` |
| CGA | `FINAL_RESULTS_APPROVAL_SUBMITTED_TO_PC` | `selected_role`, `pc_assigned_to_id` |
| Course Audit | `COURSE_AUDIT_SENT_PC` | `selected_role`, `pc_assigned_to_id`, branch/unit/course scope |
| Exam Moderation | `EXAM_MODERATION_CREATED` | `selected_role`, `program_coordinator_id`, `initiator_id`, branch/unit/specialization |

Post-submit reassignment audits unchanged (`*_PC_APPROVER_REASSIGNED`).

No student names or secure package key data in audit payloads.

---

## J. Test results

| Module | Test label | Result |
|--------|------------|--------|
| CDP | `tests.test_cdp_signoff_flow` + `tests.test_approval_candidates` | **69/69 OK** |
| CGA | `tests.test_final_results_approval_workflow` | **90/90 OK** |
| Course Audit | `tests.test_course_audit_workflow` | **49/49 OK** |
| Exam Moderation | `tests.test_exam_moderation_pc_routing` | **48/48 OK** |

```text
docker compose exec web python manage.py check
```

**Full test suite not run** after PC-INIT-H1 phases (per phase spec).

Key regression classes:

- `CdpPcOwnerApproveByTests`
- `FinalResultsPcInitiatorDeputyRoutingTests`
- `CourseAuditPcInitiatorDeputyRoutingTests`
- `ExamModerationPcInitiatorDeputyRoutingTests`

Existing ROLE-H2 post-submit delegation tests preserved in each module.

---

## K. Remaining backlog

**Operational**

- Clean test/smoke PC users via **Manage Program Coordination** / admin — not name-based code filters.

**Optional product/tech**

- Stricter **unit gate** on normal **`program_coordinator_candidates_for_record`** if approved separately.
- **Superuser-specific** regression tests (Exam Moderation create path, etc.).
- Semantic rename/documentation for **`program_coordinator`** / **`pc_assigned_to`** holding Deputy assignees.
- CDP DOCX designation label for Deputy PC signers (ROLE-H2 follow-up).
- Refactor CDP `cdp_pc_approval.py` to call shared `pc_initiator_routing` directly (cosmetic DRY).

**Out of scope (completed program)**

- PC-initiator rules for modules without a PC stage.
- SELF-APPROVAL-H1 expansion to EM/Course Audit/CDP (no HoU final stage today).

---

## Related docs

- **`docs/ai/DELIVERY_LEDGER.md`** — completed checkpoint entry
- **`docs/ai/MODULE_REGISTRY.md`** — CDP, CGA, Course Audit, Exam Moderation entries
- **`docs/ai/OPEN_BACKLOG.md`** — completed + backlog notes
- **`docs/ai/phase_reports/CDP_PC_OWNER_APPROVE_BY_DEPUTY_CHECKPOINT.md`** — CDP leg detail
- **`docs/ai/phase_reports/SELF_APPROVAL_H1_CGA_FINAL_APPROVER_CHECKPOINT.md`** — HoU final stage (distinct)
- **`docs/ai/phase_reports/ROLE_H2_DEPUTY_PC_CHECKPOINT.md`** — post-submit delegation baseline
- **`docs/ai/phase_reports/SPEC_LEAD_RESET_B1_CHECKPOINT.md`** — Manage Program Coordination
