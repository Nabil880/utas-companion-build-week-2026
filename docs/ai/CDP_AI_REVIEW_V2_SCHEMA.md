# CDP AI Review v2 — JSON schemas (AI-4A.1 + final contracts)

This document defines **two** structured outputs for CDP AI review. **Phase AI-4A.1** added schemas and Python validators. **Final contracts:** **`OWNER_REVIEW`** jobs always use **`call_openai_chat_json`**, **`validate_creator_review_v2`**, store validated JSON in **`CDPAIReviewJob.output_json`**, and store **`render_creator_review_v2_to_text`** output in **`full_review_text`**. **`APPROVAL_REVIEW`** jobs use **`call_openai_chat_json`**, **`validate_approver_review_v2`**, the same **`output_json`** / **`full_review_text`** fields, and on success populate **`CDPAIApprovalReview`** (`quick_verdict`, `full_review`, `suggested_rejection_reasons`) from the structured approver payload. There is **no** feature flag for creator vs approver mode; **neither** job type uses **`call_openai_chat_text`**.

---

## Checklist keys (creator vs approver)

Each checklist value must be one of: `pass`, `partial`, `fail` (lowercase in JSON; validators accept common casing and normalize).

### Creator (`validate_creator_review_v2`)

| Key | Meaning |
|-----|--------|
| `theory_weekly_plan_coherence` | Theory weekly table internal coherence and progression |
| `practical_weekly_plan_coherence` | Practical weekly table internal coherence and progression |
| `clo_coverage_clarity` | CLO references in weekly/assessment rows are clear and evidenced |
| `ga_mapping_realism` | GA references in rows are realistic relative to methods/activities/assessment |
| `methods_activities_assessment_alignment` | Methods/activities align with stated assessment approaches |
| `assessment_plan_consistency` | Assessment plan matches weekly claims and weights |
| `reference_resource_suitability` | References/resources fit topics and assessment |

### Approver (`validate_approver_review_v2`)

Same seven slots; **`clo_coverage_sufficiency`** and **`ga_realism`** replace the creator’s **`clo_coverage_clarity`** and **`ga_mapping_realism`**.

| Key | Meaning |
|-----|--------|
| `theory_weekly_plan_coherence` | Theory weekly table internal coherence and progression |
| `practical_weekly_plan_coherence` | Practical weekly table internal coherence and progression |
| `clo_coverage_sufficiency` | Weekly/assessment evidence supports claimed CLO coverage |
| `ga_realism` | GA claims are realistic relative to methods/activities/assessment |
| `methods_activities_assessment_alignment` | Methods/activities align with stated assessment approaches |
| `assessment_plan_consistency` | Assessment plan matches weekly claims and weights |
| `reference_resource_suitability` | References/resources fit topics and assessment |

---

## 1. Creator Review v2

**Purpose:** Supportive, improvement-focused guidance for **faculty/creators** before sign-off. **Not** PC decision support.

**`schema_version` (required):** `"cdp_ai_creator_review_v2"`

### Required top-level fields

| Field | Type | Description |
|-------|------|-------------|
| `schema_version` | string | Must be exactly `cdp_ai_creator_review_v2` |
| `quick_summary` | string | Short summary of editable-section quality |
| `improvement_priority` | string (enum) | `low` \| `medium` \| `high` — **not** approval risk |
| `creator_guidance` | string | Coaching tone; actionable orientation |
| `strengths` | array of string | Concrete positives |
| `improvement_findings` | array of object | See below |
| `checklist` | object | Exactly the seven **creator** keys in the table above; values `pass` \| `partial` \| `fail` |
| `next_steps_for_creator` | array of string | What to do next before submission |
| `final_note` | string | Closing note; must align with priority/checklist (no PC/workflow decision language) |

### `improvement_findings[]` object shape

| Field | Type | Description |
|-------|------|-------------|
| `area` | string | e.g. "Theory week 4" |
| `issue` | string | What is weak or unclear |
| `why_it_matters` | string | Teaching/learning rationale |
| `suggested_fix` | string | Concrete fix; do not rewrite institutional CLO/GA/objective text |
| `severity` | string (enum) | `improvement` \| `important` only (**not** `critical`) |

### Forbidden keys (must not appear on creator payload)

If any of these keys exist at the **top level** of the JSON object, validation **fails**:

- `approval_recommendation`
- `approval_risk_level`
- `decision_rationale`
- `critical_findings`
- `important_findings`
- `enhancement_findings`
- `pc_enforceable_actions`
- `suggested_return_remarks`
- `final_decision_note`

### Forbidden language (best-effort text scan)

Validators perform a **case-insensitive** substring scan over **all string values** in the payload (including nested strings). If any match, validation **fails**:

- `approval recommendation`
- `return for revision`
- `suggested return remarks`
- `reject` *(as standalone risk of false positives on "rejection" — see also `rejection`)*
- `rejection`
- `approve this cdp`
- `pc should`

*(Tuning note: `"reject"` may appear inside innocent words in rare locales; adjust allowlist in a later phase if needed.)*

### Consistency (creator)

- `final_note` must not contradict `improvement_priority` and checklist in a **hard** way in AI-4A.1 (soft checks deferred); validators only enforce **structural** rules and forbidden language/keys.

---

## 2. Approver Review v2

**Purpose:** Decision-support for **PC/approver**; advisory only — final decision remains human.

**`schema_version` (required):** `"cdp_ai_approver_review_v2"`

### Required top-level fields

| Field | Type | Description |
|-------|------|-------------|
| `schema_version` | string | Must be exactly `cdp_ai_approver_review_v2` |
| `quick_summary` | string | Summary with approval-readiness lens |
| `approval_recommendation` | string (enum) | `APPROVE` \| `APPROVE_WITH_MINOR_NOTES` \| `RETURN_FOR_REVISION` |
| `approval_risk_level` | string (enum) | `low` \| `medium` \| `high` |
| `decision_rationale` | string | Why the recommendation |
| `critical_findings` | array of object | See below |
| `important_findings` | array of object | See below |
| `enhancement_findings` | array of object | See below |
| `pc_enforceable_actions` | array of string | Advisory PC actions |
| `suggested_return_remarks` | string | Paste-ready; required when returning |
| `checklist` | object | Exactly the seven **approver** keys in the approver table above; values `pass` \| `partial` \| `fail` |
| `final_decision_note` | string | Must align with recommendation and checklist |

### `critical_findings[]`

| Field | Type |
|-------|------|
| `area` | string |
| `issue` | string |
| `evidence` | string |
| `required_fix` | string |

### `important_findings[]`

| Field | Type |
|-------|------|
| `area` | string |
| `issue` | string |
| `suggested_fix` | string |

### `enhancement_findings[]`

| Field | Type |
|-------|------|
| `area` | string |
| `issue` | string |
| `optional_improvement` | string |

---

## 3. Approver consistency rules (enforced by validators)

1. **Checklist vs APPROVE:** If **any** checklist value is `fail`, `approval_recommendation` **must not** be `APPROVE`.
2. **Critical findings:** If `critical_findings` is **non-empty**, `approval_recommendation` **must** be `RETURN_FOR_REVISION`.
3. **High risk:** If `approval_risk_level` is `high`, `approval_recommendation` **must not** be `APPROVE`.
4. **Return remarks:** If `approval_recommendation` is `RETURN_FOR_REVISION`, `suggested_return_remarks` must be **non-empty** and at least **20** characters after strip (meaningful paste-ready text).

---

## 4. Versioning and compatibility

- **v2 (CDP AI review jobs):** Validated JSON per this document in **`output_json`**; **`full_review_text`** is the renderer snapshot for staff UI and logs.
- **Legacy v1 prose** may still exist on **older** `CDPAIReviewJob` rows created before v2 was mandatory; new jobs are always v2 JSON + rendered text.

---

## 5. References

- Validators: `apps/cdp_builder/ai_review_v2_schema.py`
- Tests: `tests/test_cdp_ai_review_v2_schema.py`
