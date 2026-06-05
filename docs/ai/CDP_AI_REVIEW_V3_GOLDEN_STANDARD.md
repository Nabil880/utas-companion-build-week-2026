# CDP AI Review v3 — Golden Standard

**Status:** Baseline for CDP Builder AI review (Phase AI-5C).  
**Scope:** Creator (`OWNER_REVIEW`) and approver (`APPROVAL_REVIEW`) structured output, UI display, and regression expectations.

---

## 1. Purpose of CDP AI Review v3

CDP AI Review v3 gives staff **evidence-based, row-aware feedback** on Course Delivery Plans before sign-off or PC approval. It is **advisory**: it does not change the CDP, workflow state, or official catalog data. Final approval remains with authorized staff (creator sign-off chain; Program Coordinator for approval).

The system runs a **five-stage pipeline** (theory row evidence → practical row evidence → assessment alignment → resource suitability → role-specific synthesis) and stores a **`cdp_ai_review_v3_bundle`** plus rendered **`full_review_text`**.

---

## 2. Why row-level review matters

UTAS CDPs are judged week-by-week: theory topics, practical topics, CLO/GA claims, teaching methods, assessment methods, assessment plan weights, and references must **align per row**. A single generic paragraph cannot show whether week 7 over-claims a CLO or whether the assessment plan covers CLO3.

**Good reviews** cite specific weeks, sections (theory/practical), and assessment components. **Bad reviews** read like general course commentary with no weekly anchor.

---

## 3. Creator review standard

**Audience:** CDP author / preparer.  
**Tone:** Coaching and improvement — not approval authority.

**Required structured sections (UI):**

| Section | Purpose |
|--------|---------|
| Quick summary | One-paragraph lead tied to the worst weekly/evidence gap |
| Improvement priority | low / medium / high |
| Main problem | Single clearest issue |
| Creator guidance | Actionable next focus |
| Strengths | What is working |
| Priority weekly rows | Specific theory/practical weeks needing change |
| Improvement findings | Area-tagged issues (CLO, GA, assessment, resources, etc.) |
| Checklist | Seven creator dimensions (pass / partial / fail) |
| Next steps | Ordered actions for the author |
| Final note | Closing reminder |

**Must not include:** approve, reject, return for revision, PC decision language, or approval risk labels.

---

## 4. Approver review standard

**Audience:** Program Coordinator (or delegate) on an approval task.  
**Tone:** Decision support — advisory, not a substitute for PC judgment.

**Required structured sections (UI):**

| Section | Purpose |
|--------|---------|
| Quick summary | Approval-readiness headline |
| Approval recommendation | APPROVE / APPROVE_WITH_MINOR_NOTES / RETURN_FOR_REVISION |
| Risk level | low / medium / high |
| Decision rationale | Why the recommendation follows from evidence |
| Critical findings | Blockers (with evidence + required fix) |
| Important findings | Material but non-blocking issues |
| Enhancement findings | Optional improvements |
| Priority rows for PC attention | Weekly or cross-cutting rows to inspect |
| PC-enforceable actions | Concrete asks the PC can require |
| Suggested return remarks | Draft text when return is justified |
| Checklist | Seven approver dimensions |
| Final decision note | Closing advisory statement |

---

## 5. Acceptable output

- Identifies **specific weekly rows** when problems exist (week number + theory/practical topic).
- Links CLO/GA/methods/assessment claims to **evidence** (or states gap clearly).
- Distinguishes **creator coaching** from **approver decision support**.
- Uses checklist dimensions with pass / partial / fail — not vague “looks fine.”
- Assessment and resource stages reference **plan components** and **reference fit**, not only weekly prose.
- Structured JSON validates against v3 schemas; UI shows **sections**, not only a monospace block.
- Staff-safe status JSON includes **`structured_display`**; no **`admin_diagnostic_json`**.

---

## 6. Unacceptable output (regression)

- One long generic paragraph with no week numbers or row references.
- Creator text telling the PC to approve or return the CDP.
- Approver text with no recommendation, risk, or checklist structure.
- Suggesting changes to **official** course title, course code, CLO wording, GA wording, or fixed catalog fields.
- Collapsing UI to plain `<pre>` only when a v3 bundle exists.
- Checklist labels showing **“Clo”** or **“Ga”** instead of **CLO** / **GA**.
- Pipeline “success” that drops row-level stages and only runs synthesis.

---

## 7. Required evidence anchors

Every v3 review path must remain grounded in:

1. **Theory weekly topics** — topic, CLO/GA, methods, assessment methods per week  
2. **Practical weekly topics** — hands-on activity, CLO/GA, assessment linkage  
3. **CLO evidence** — coverage and assessment mapping  
4. **GA evidence** — realistic mapping to activities  
5. **Teaching methods / activities** — named, assessable where claimed  
6. **Assessment methods** — weekly vs plan consistency  
7. **Assessment plan consistency** — components, weights, CLO coverage  
8. **Resource suitability** — references/software/hardware vs topics  

Synthesis (stage 5) must **consume** stages 1–4, not replace them with invented summaries.

---

## 8. UI display expectations

- **Creator:** `cdp_edit.html` + `ai_review_creator_structured.html` via Alpine `structuredDisplay`.
- **Approver:** `task_detail.html` + `ai_review_approver_structured.html`.
- Labels use **`apps/cdp_builder/ai_review_v3_display.py`** (`checklist_key_to_label`, `synthesis_area_to_label`).
- Legacy jobs: optional “Show full text review” using `full_review_text` only when no v3 bundle.
- Operational copy only — no pillar/measurement-dashboard jargon on these pages.

---

## 9. Regression warning signs

- New failures: `AI_SCHEMA_VALIDATION_FAILED` spikes after prompt/schema edits.
- Completed jobs with empty `priority_weekly_rows` / `priority_rows` when input has many weeks.
- All checklist items “pass” while quick summary lists serious misalignment.
- Approver recommendation `APPROVE` with non-empty `critical_findings`.
- UI shows only quick summary + hidden sections (Alpine/`structured_display` wiring broken).
- Tests in `tests/test_cdp_ai_review_v3_display.py` or schema/pipeline tests removed or weakened.

---

## 10. Manual verification checklist

After material changes to CDP AI (not UI-only polish):

1. Run **creator** AI review on a CDP with ≥10 theory weeks and practical rows.  
2. Confirm **Priority weekly rows** lists real week/topic pairs when issues exist.  
3. Confirm checklist shows **CLO** / **GA** labels correctly.  
4. Run **approver** AI review on the same CDP from an approval task.  
5. Confirm **Approval recommendation**, **Risk level**, **Decision rationale**, and findings sections render.  
6. Confirm **PC-enforceable actions** and return remarks (if RETURN) are usable.  
7. Toggle **Show full text review** — plain text still available.  
8. Open a **legacy** completed job (no v3 bundle) — plain text fallback only.  
9. Confirm no admin diagnostic fields in browser network status JSON.  
10. Run targeted Docker tests (see `DEVELOPMENT_PROTOCOL.md`).

---

## Computer Networks golden example (characteristics)

When trialed on a full **Computer Networks**–style CDP (many theory weeks, labs, assessment components, references), acceptable reviews exhibited:

- **Creator:** Called out specific weeks where protocol/CLO claims lacked a named formative check; priority rows named week + topic; checklist showed partial/fail on methods/assessment alignment while strengths cited clear early-week structure.
- **Approver:** Recommendation matched checklist (minor notes vs return); important findings referenced **assessment plan** or **resources** without inventing textbook titles; priority rows mixed theory weeks and assessment-plan rows; return remarks draft was professional and actionable when risk was medium+.
- **Both:** No request to change course code/title or official CLO/GA statements; language stayed advisory.

Do not paste full production AI text into tickets; use job id + correlation id for support.

---

## Related code & docs

| Item | Location |
|------|----------|
| Pipeline | `apps/cdp_builder/ai_review_v3_pipeline.py` |
| Schemas / validators | `apps/cdp_builder/ai_review_v3_schema.py` |
| Display payloads | `apps/cdp_builder/ai_review_v3_display.py` |
| Status JSON | `apps/cdp_builder/ai_jobs.py` |
| Regression tests | `tests/test_cdp_ai_review_v3_display.py`, `tests/test_cdp_ai_review_v3_schema.py`, `tests/test_cdp_ai_review_v3_pipeline.py` |

**Future changes** must not weaken row-level evidence review or structured UI without updating this document and tests.
