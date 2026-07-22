# CGA Final Approver self-approval prevention — checkpoint (SELF-APPROVAL-H1)

Internal phase report for **SELF-APPROVAL-H1A** (shared helper), **SELF-APPROVAL-H1B** (CGA integration), and **SELF-APPROVAL-H1C** (documentation). Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## A. Summary

When the **Course Grade Analysis coordinator/submitter is HoU**, the system requires selection of a separate **Final Approver** at coordinator submit. That assignee alone completes the final approval step after PC review. Normal coordinator submissions are unchanged.

**Phases:**

| Phase | Scope |
|-------|--------|
| **H1A** | Shared helpers in **`apps/accounts/final_approver.py`** + **`tests/test_final_approver.py`** |
| **H1B** | CGA integration only — model, submit validation, permissions, dashboard queue, audit |
| **H1C** | Documentation checkpoint (this report) |

**Targeted tests:** **79/79 OK** — `tests.test_final_approver` **21/21** + `tests.test_final_results_approval_workflow` **58/58**.

**Migration:** **`final_results/0018_finalresultsoffering_final_approver_assigned_to`**.

**Full test suite not run** after H1B.

---

## B. Why this applies to CGA first

Only **Course Grade Analysis** currently has a real **HoU / final approval** stage in the approval chain:

**Coordinator → PC → HoU (final approval)**

**Exam Moderation**, **Course Audit**, and **CDP Builder** do **not** have an equivalent HoU final approval stage today. Integrating **`final_approver.py`** into those modules would be premature without a defined final approver step. H1B therefore scoped integration to CGA only.

---

## C. Workflow before / after

### Normal coordinator (unchanged)

```
Coordinator/Lecturer → PC review/sign → in-scope HoU final approval
```

- **`final_approver_assigned_to`** remains **null**.
- Existing HoU permission, dashboard queue, and signature behavior preserved.

### HoU-as-coordinator (new)

```
HoU coordinator submit → PC review/sign → assigned Final Approver approval
```

At coordinator submit:

1. Resolve submitter via **`get_workflow_submitter(offering)`** (CDP owner / course coordinator for CGA).
2. If **`record_requires_alternate_final_approver(offering, submitter)`** → show **Final Approver** dropdown.
3. Validate and save **`offering.final_approver_assigned_to`**.

**Rejected assignees:** submitter, selected PC, cross-branch, wrong-unit, inactive users.

---

## D. Data model

**Field added on `FinalResultsOffering`:**

```python
final_approver_assigned_to = ForeignKey(
    User,
    null=True,
    blank=True,
    on_delete=SET_NULL,
    related_name="final_results_final_approvals_assigned",
)
```

| Value | Meaning |
|-------|---------|
| **Null** | Legacy/default — in-scope HoU may final-approve |
| **Set** | Only that user (or superuser per existing pattern) may final-approve |

**Unchanged:** **`hou_approved_by`**, **`hou_approved_at`**, **`hou_signature_image`**, approval status names. Acting final approver is recorded in existing HoU approval fields.

---

## E. Permissions / queue behavior

**`user_may_final_approve_final_results_offering(user, offering)`** (`apps/final_results/services.py`):

1. Workflow submitter **never** approves own offering.
2. If **`final_approver_assigned_to`** set → only assignee (+ superuser).
3. If null → legacy **`user_may_hou_act_on_final_results_offering`**.

**View access:** assigned final approver may view offering workspace (**`user_may_view_offering`**).

**Dashboard / My Tasks:** final-stage CGA items filtered with **`user_may_final_approve_final_results_offering`**. Label **Approve Course Grade Analysis (Final Approver)** when assignee set; **(Head of Unit)** when null. Other HoUs do not see assigned items as actionable.

**UI copy:** stage labeled **Final Approver** when assignee set — non-HoU assignees are not labeled as HoU.

---

## F. Signature / DOCX impact

- Final approval uses existing **`attach_hou_signature_for_approval`** — canvas/upload for any assignee; saved **`UserSavedSignature`** when active (HoU/HoD assignees with saved signature).
- Signature stored in **`hou_signature_image`**; approver in **`hou_approved_by`**.
- **No DOCX template changes** — exports already resolve approver name from **`hou_approved_by`** dynamically.
- **Known cosmetic debt:** audit **`USER_SIGNATURE_USED_FOR_APPROVAL`** may still log **`approval_role="HOU"`** for non-HoU assignees.

---

## G. Audit actions

| Action | When | Key payload fields |
|--------|------|-------------------|
| **`FINAL_RESULTS_FINAL_APPROVER_ASSIGNED`** | HoU coordinator submit with assignee | `offering_id`, `submitter_id`, `pc_assigned_to_id`, `final_approver_assigned_to_id`, branch, unit, `course_code`, `actor_id` |
| **`FINAL_RESULTS_APPROVAL_HOU_APPROVED`** (enriched) | Final approval | `final_approver_assigned_to_id`, `approved_by_id`, `approval_status` |

No student names in audit payloads.

---

## H. Tests

**`tests/test_final_approver.py` (H1A — 21 tests):** submitter detection, HoU-as-submitter requirement, candidate scoping, validation rejects (self, PC, cross-branch, wrong-unit, inactive).

**`tests/test_final_results_approval_workflow.py` — `FinalResultsFinalApproverIntegrationTests` (H1B):**

- Normal coordinator submit — no Final Approver field
- HoU coordinator — requires / validates / saves assignee
- Approval gate — assignee can approve; submitter and other HoU cannot when assignee set
- Legacy null assignee — HoU behavior preserved
- Dashboard queue — assignee sees item; other HoU does not
- Audit — assignment + enriched approval payload
- Regression — PC assignment and Deputy PC delegation unchanged

**Commands run:**

```text
docker compose exec web python manage.py makemigrations final_results
docker compose exec web python manage.py migrate
docker compose exec web python manage.py check
docker compose exec web python manage.py test tests.test_final_approver tests.test_final_results_approval_workflow --noinput
```

---

## I. Deferred work

| Item | Reason |
|------|--------|
| **EM / Course Audit / CDP integration** | No HoU final approval stage in those workflows today |
| **Rename `hou_approved_by` / `hou_signature_image`** | Semantic cleanup only; existing fields work for any assignee |
| **Audit `approval_role` label** | Cosmetic — log may say HOU when assignee is HoD/other |
| **Separate initiator≠PC/CC rule for EM/CA/CDP** | Only if Nabil requests or those modules gain final approval stages |
| **Explicit superuser override test** | Behavior follows existing `is_superuser` check; low risk |

---

## Recommendation for EM / Course Audit / CDP

Do **not** integrate **`final_approver.py`** until a module has a defined **final approval** step comparable to CGA's HoU stage. When that exists:

1. Call shared helpers at **submit/initiation** when submitter is HoU.
2. Persist assignee on the module's delivery record.
3. Gate **approve action + dashboard queue** on assignee (not HOU role alone).
4. Reuse existing signature/approver actor fields where possible before adding new columns.
5. Add module-specific audit action names following **`FINAL_RESULTS_FINAL_APPROVER_ASSIGNED`** pattern.

**CDP** ends in PC approval — self-approval risk there is a different workflow shape, not a missing final approver field.
