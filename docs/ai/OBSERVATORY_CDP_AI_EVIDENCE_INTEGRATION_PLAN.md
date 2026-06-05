# Observatory × CDP AI Review v3 — Evidence Integration Plan (Phase AI-6A)

**Status:** Planning only (AI-6A). **No** metrics implemented, **no** schema migrations, **no** Observatory UI changes, **no** CDP AI pipeline/prompt changes.

**Goal:** Use **`CDPAIReviewJob.output_json`** (v3 bundle) as **Teaching & Learning Quality** evidence signals in The Observatory—coverage and conservative quality proxies—not as automated staff judgment.

**References:** `docs/ai/CDP_AI_REVIEW_V3_GOLDEN_STANDARD.md`, `apps/observatory/services/measurement.py`, `apps/catalog/leadership_course_scope.py`.

---

## 1. Current CDP AI v3 data inventory

### 1.1 Job record (`CDPAIReviewJob`)

| Field | Observatory relevance |
|-------|------------------------|
| `cdp_document_id` | Join to `CDPDocument` (course_code, semester, academic_year, status, revision) |
| `purpose` | `OWNER_REVIEW` (creator) or `APPROVAL_REVIEW` (PC) |
| `status` | Only **`COMPLETED`** jobs are evidence; ignore QUEUED/RUNNING/FAILED/CANCELLED |
| `requested_by_id` | **Do not** expose in leadership metrics (staff identity) |
| `input_payload_json` | Snapshot of CDP at run time (weekly rows, assessments, refs)—use for row counts, not re-display |
| `input_fingerprint` | Dedup hint if same payload re-run |
| `full_review_text` | Rendered prose; **avoid** parsing for metrics (use structured JSON) |
| `output_json` | Primary source when `schema_version == cdp_ai_review_v3_bundle` |
| `quick_verdict` | Approver summary line (duplicate of synthesis on approval jobs) |
| `suggested_rejection_reasons` | Approver return draft (text/list) |
| `model_used`, `correlation_id` | Ops/debug only—not Observatory |
| `admin_diagnostic_json` | **Never** expose to Observatory |
| `workflow_task_id` | Optional link to approval task (traceability) |
| `created_at`, `started_at`, `completed_at` | Term windows, “before submission” ordering |

**Legacy jobs:** `output_json` without v3 bundle (plain text era, failed partial JSON) → treat as **no structured evidence** for AI-6B metrics.

### 1.2 Bundle root (`output_json` when v3)

```text
schema_version: "cdp_ai_review_v3_bundle"
purpose: OWNER_REVIEW | APPROVAL_REVIEW
course_code, course_title
model_used
stages: { theory_evidence, practical_evidence, assessment_alignment, resource_suitability, synthesis }
```

`course_code` / `course_title` on the bundle should match `CDPDocument`; prefer **document** fields for scoping joins.

### 1.3 Stage: `theory_evidence` (`cdp_ai_theory_row_evidence_v1`)

- `overall_theory_judgement` (string)
- `row_reviews[]` per theory week: `row_index`, `week_no`, `topic`, `claimed_clos`, `claimed_gas`, `clo_alignment`, `ga_alignment`, `methods_evidence`, `assessment_evidence`, `overclaim_risk`, `row_verdict`, `specific_issue`, `required_improvement`, `evidence_reasoning`
- `theory_priority_rows[]`: `week_no`, `topic`, `reason`

**Signals:** weekly topic quality, CLO/GA alignment strength, overclaim risk, row-level verdict (`acceptable` / `needs_clarification` / `needs_revision`).

### 1.4 Stage: `practical_evidence` (`cdp_ai_practical_row_evidence_v1`)

- Same shape as theory with `hands_on_activity_evidence`, `theory_practical_connection`, `practical_priority_rows[]`

**Signals:** practical gaps, hands-on evidence weakness.

### 1.5 Stage: `assessment_alignment` (`cdp_ai_assessment_alignment_v1`)

- `overall_assessment_judgement`
- `assessment_plan_findings[]`: component, weightage, CLOs, `assessment_type`, `alignment_status`, issue, required_improvement
- `weekly_assessment_gaps[]`: week, topic, `gap_type`, issue
- `clo_assessment_coverage[]`: clo, `coverage_status`, evidence, gap
- `assessment_priority_actions[]`

**Signals:** plan vs weekly misalignment, CLO not assessed, vague assessment.

### 1.6 Stage: `resource_suitability` (`cdp_ai_resource_suitability_v1`)

- `overall_resource_judgement`, `resource_fit` (strong | adequate | weak | missing)
- `resource_findings[]` by area (textbooks, web, software, hardware, references, …)
- `topics_with_resource_gaps[]`, `resource_priority_actions[]`

**Signals:** weak/missing resources for technical delivery.

### 1.7 Stage: `synthesis` — creator (`cdp_ai_creator_review_v3`)

- `quick_summary`, `improvement_priority` (low | medium | high)
- `main_problem`, `creator_guidance`, `strengths[]`
- `priority_weekly_rows[]`: section, week_no, topic, problem, suggested_fix
- `improvement_findings[]`: area, issue, why_it_matters, suggested_fix, severity
- `checklist` (7 keys, pass | partial | fail)
- `next_steps_for_creator[]`, `final_note`

**No** approval recommendation / return language.

### 1.8 Stage: `synthesis` — approver (`cdp_ai_approver_review_v3`)

- `quick_summary`, `approval_recommendation`, `approval_risk_level`, `decision_rationale`
- `critical_findings[]`, `important_findings[]`, `enhancement_findings[]` (area, issue, evidence, fixes)
- `priority_rows_for_pc_attention[]`: section, week_no, topic, reason, required_fix
- `pc_enforceable_actions[]`, `suggested_return_remarks`
- `checklist` (7 approver keys), `final_decision_note`

### 1.9 Parallel log: `CDPAIApprovalReview`

Created on **successful** `APPROVAL_REVIEW` jobs only. Today Observatory uses **`rec_cdp_ai_review_count`** (Recognition pillar) counting these rows—not v3 bundle depth.

**AI-6B note:** Prefer **`CDPAIReviewJob`** with v3 bundle as source of truth; keep or deprecate `CDPAIApprovalReview` count deliberately (see §11).

---

## 2. Relationship to Observatory

### 2.1 Teaching & Learning Quality only (this phase)

CDP AI v3 directly measures **course delivery plan quality and alignment**—core **Teaching & Learning Quality** (`teaching_learning` pillar).

| Pillar | AI-6A stance |
|--------|----------------|
| **Teaching & Learning** | **Primary** — new `tl_cdp_ai_*` metrics |
| Research | No mapping (no research content in CDP AI) |
| Industry | No mapping unless later: industry guest refs in resources (too weak) |
| Innovation | No mapping |
| Recognition | Existing `rec_cdp_ai_review_count` is **tooling adoption**, not T&L outcome—consider relabeling/moving in AI-6B+ |

### 2.2 Evidence vs performance (principle)

- **Evidence coverage** may increase when a scoped CDP has a **completed v3** creator and/or approver job (instrumentation exists).
- **Performance score** must **not** rise merely because AI was run.
- Quality/risk metrics should use **conservative** readiness (`partial_proxy`), **low** confidence at small N, and **must not** enter weak-pillar-style suppression incorrectly—`teaching_learning` is **not** in `WEAK_PROXY_PILLARS`, so AI-6B must **explicitly** gate which metrics affect `score` vs coverage-only.

---

## 3. Candidate Observatory metrics

**Cohort unit (recommended):** one **CDP document row** (`CDPDocument`) within Observatory scope, not “per job” and not “per course_code across all time” unless metric definition says so.

**Scoped denominator (default):** CDP documents whose `course_code` ∈ `LeadershipCourseScope.course_codes`, optionally filtered by term (see §6).

### 3.1 Coverage metrics

| Metric key (proposed) | Label | Numerator | Denominator |
|----------------------|-------|-----------|-------------|
| `tl_cdp_ai_creator_review_share` | CDPs with completed creator AI review (v3) | Scoped CDPs with ≥1 **COMPLETED** `OWNER_REVIEW` job with v3 bundle | Scoped CDPs in cohort |
| `tl_cdp_ai_approver_review_share` | CDPs with completed approver AI review (v3) | Scoped CDPs with ≥1 **COMPLETED** `APPROVAL_REVIEW` v3 job | Scoped CDPs in cohort |
| `tl_cdp_ai_any_review_share` | CDPs with any completed v3 AI review | Union of above | Scoped CDPs in cohort |
| `tl_cdp_ai_both_reviews_share` | CDPs with both creator and approver v3 reviews | CDPs with both purposes completed (v3) | Scoped CDPs in cohort |
| `tl_cdp_ai_no_review_share` | CDPs without v3 AI evidence | CDPs with neither completed v3 job | Scoped CDPs in cohort |

### 3.2 Quality / risk metrics (document-level, latest job)

Use **latest completed v3 job per (cdp_document_id, purpose)** unless noted.

| Metric key (proposed) | Label | Signal source |
|----------------------|-------|----------------|
| `tl_cdp_ai_high_improvement_priority_share` | CDPs with creator AI high improvement priority | synthesis.`improvement_priority == high` |
| `tl_cdp_ai_approver_high_risk_share` | CDPs with approver AI high risk | synthesis.`approval_risk_level == high` |
| `tl_cdp_ai_return_recommended_share` | CDPs with AI return-for-revision recommendation | synthesis.`approval_recommendation == RETURN_FOR_REVISION` |
| `tl_cdp_ai_critical_findings_share` | CDPs with ≥1 critical approver finding | `len(critical_findings) > 0` |
| `tl_cdp_ai_weekly_row_problem_share` | CDPs with row-level problems in theory/practical stages | Any `row_verdict != acceptable` or non-empty priority row lists in stages 1–2 |
| `tl_cdp_ai_clo_checklist_fail_share` | CDPs with creator CLO checklist fail | creator checklist `clo_coverage_clarity` or approver `clo_coverage_sufficiency` == fail |
| `tl_cdp_ai_ga_checklist_fail_share` | CDPs with GA checklist fail | `ga_mapping_realism` or `ga_realism` == fail |
| `tl_cdp_ai_practical_evidence_gap_share` | CDPs with practical evidence gaps | practical stage: weak/missing hands-on or priority rows |
| `tl_cdp_ai_assessment_alignment_gap_share` | CDPs with assessment alignment gaps | assessment stage: non-empty gaps or weakly_aligned / fail checklist |
| `tl_cdp_ai_weak_resources_share` | CDPs with weak resource suitability | `resource_fit` in (weak, missing) or resource findings |

### 3.3 Maturity metrics

| Metric key (proposed) | Label | Notes |
|----------------------|-------|-------|
| `tl_cdp_ai_creator_checklist_all_pass_share` | Creator AI checklist all pass | All 7 creator checklist values == pass |
| `tl_cdp_ai_approver_no_critical_share` | Approver AI no critical findings | `critical_findings` empty |
| `tl_cdp_ai_creator_before_submit_proxy` | Creator AI completed before terminal workflow | **Future/partial:** compare `completed_at` to first SUBMITTED/APPROVED timestamp |
| `tl_cdp_ai_pc_return_after_review_proxy` | PC return after AI review | **Future/partial:** correlate `RETURN_FOR_REVISION` AI with `CDPDocument.status=REJECTED` |
| `tl_cdp_ai_creator_approver_delta_proxy` | Improvement from creator to approver | **Future:** compare checklist/finding counts; fragile—defer |

---

## 4. Metric inclusion rules

Legend: **R** = ready now, **P** = partial proxy, **F** = future.

| Metric | Num / Den | Data source | Ready | Confidence | Limitations | Score vs coverage |
|--------|-----------|-------------|-------|------------|-------------|-------------------|
| `tl_cdp_ai_creator_review_share` | completed creator v3 / scoped CDPs | `CDPAIReviewJob` + `CDPDocument` | R | medium | Optional AI; low N early | **Coverage only** |
| `tl_cdp_ai_approver_review_share` | completed approver v3 / scoped CDPs | same | R | medium | Not every CDP reaches PC | **Coverage only** |
| `tl_cdp_ai_any_review_share` | any v3 / scoped CDPs | same | R | medium | Double-counts purposes in numerator logic, not denominator | **Coverage only** |
| `tl_cdp_ai_both_reviews_share` | both / scoped CDPs | same | R | low–medium | Small N | **Coverage only** |
| `tl_cdp_ai_no_review_share` | inverse | same | R | medium | Policy may not require AI | **Coverage only** |
| `tl_cdp_ai_high_improvement_priority_share` | high priority / CDPs with creator v3 | synthesis | R | low–medium | AI advisory | **Coverage + cautious performance** (partial_proxy, cap weight) |
| `tl_cdp_ai_approver_high_risk_share` | high risk / CDPs with approver v3 | synthesis | R | low–medium | AI advisory | **partial_proxy performance** |
| `tl_cdp_ai_return_recommended_share` | RETURN / CDPs with approver v3 | synthesis | R | medium | ≠ actual PC return | **partial_proxy** |
| `tl_cdp_ai_critical_findings_share` | has critical / approver v3 CDPs | synthesis | R | medium | Subjective AI | **partial_proxy** |
| `tl_cdp_ai_weekly_row_problem_share` | row problems / CDPs with any v3 | stages 1–2 | R | medium | Placeholder rows possible | **partial_proxy** |
| `tl_cdp_ai_clo_checklist_fail_share` | fail / CDPs with creator or approver v3 | synthesis.checklist | R | medium | Checklist coarse | **partial_proxy** |
| `tl_cdp_ai_ga_checklist_fail_share` | fail / CDPs with v3 | synthesis.checklist | R | medium | same | **partial_proxy** |
| `tl_cdp_ai_practical_evidence_gap_share` | gap heuristics / CDPs with v3 | practical stage | R | low–medium | Labs optional per course | **partial_proxy** |
| `tl_cdp_ai_assessment_alignment_gap_share` | gaps / CDPs with v3 | assessment stage | R | medium | | **partial_proxy** |
| `tl_cdp_ai_weak_resources_share` | weak/missing / CDPs with v3 | resource stage | R | low | Refs often generic | **partial_proxy** |
| `tl_cdp_ai_creator_checklist_all_pass_share` | all pass / creator v3 CDPs | synthesis | R | low | Strict | **partial_proxy performance** |
| `tl_cdp_ai_approver_no_critical_share` | no critical / approver v3 CDPs | synthesis | R | medium | | **partial_proxy** |
| `tl_cdp_ai_creator_before_submit_proxy` | timing / creator v3 CDPs | job + document timestamps | P | low | Clock skew | **coverage only** |
| `tl_cdp_ai_pc_return_after_review_proxy` | rejected / approver v3 CDPs | AI + `CDPDocument.status` | P | low | Causation unclear | **partial_proxy** |
| `tl_cdp_ai_creator_approver_delta_proxy` | delta | two jobs same doc | F | low | Needs rules | defer |

**Registry hygiene:** Add rows to `OBSERVATORY_METRIC_REGISTRY_DRAFT.md` under §1 Teaching & Learning when implementing AI-6B.

**Existing metric:** `rec_cdp_ai_review_count` (Recognition) counts `CDPAIApprovalReview` rows—**do not** double-count as T&L performance in AI-6B; plan to document as adoption vs relabel in a later phase.

---

## 5. Scope rules

Observatory uses `LeadershipCourseScope` → `course_codes` → filter `CDPDocument.course_code__in=codes`.

| Scope level | CDP AI join | Weak links |
|-------------|-------------|------------|
| **GLOBAL** | All CDPs for codes in global course catalog subset | Very large N; term filter strongly recommended later |
| **BRANCH** | `Course.branch` → codes → CDPs | Branch leadership resolver incomplete today |
| **DEPARTMENT** | Department label match on `Course.department` | String normalization; renamed departments |
| **UNIT** | Unit label match on `Course.unit` | HoD rules differ from audit scope |
| **SPECIALIZATION** | Specialization filter on catalog | Sparse CDPs per cohort |

**Warnings for AI-6B:**

- **course_code** is the stable join; multiple `CDPDocument` rows per code (different terms/revisions) are **separate cohort members**—do not collapse to one row per code unless metric explicitly says “latest CDP per course_code.”
- **CDP owner / requested_by** must not define leadership scope (no staff blame dashboards).
- v3 bundle `course_code` should match document; mismatch → flag in extractor warnings, exclude from numerator.

---

## 6. Term / time rules

**AI-6A / AI-6B default:** **All-time** within scoped course codes (matches current primary Observatory hero when `ObservatoryFilterContext` is all-time).

**Existing hooks:** `_apply_term_to_cdp_qs` in `measurement.py` filters `CDPDocument.academic_year` + `semester` when term context is strict.

**Recommended later (AI-6C+):**

- Filter jobs by `CDPAIReviewJob.completed_at` falling in term window **and** CDP document term fields matching.
- Prefer **document term** as cohort definition; job completion date for “when reviewed.”
- Document partial application: denominator strict on CDP term, numerator may include jobs on those CDPs regardless of job date (or both strict—policy choice).

**Do not implement term filtering in AI-6B** unless `ObservatoryFilterContext` is already passed consistently into new metric functions (preview path exists).

---

## 7. Latest-job selection rules (conservative)

### 7.1 Per-document, per-purpose

For each `cdp_document_id`:

1. Consider only `status=COMPLETED` jobs.
2. Require `output_json.schema_version == cdp_ai_review_v3_bundle`.
3. Filter by `purpose` (`OWNER_REVIEW` vs `APPROVAL_REVIEW`).
4. Select **one** job: **`completed_at` DESC**, tie-break **`id` DESC**.
5. Ignore QUEUED/RUNNING/FAILED/CANCELLED and legacy non-bundle `output_json`.

### 7.2 Duplicate / inflation prevention

| Risk | Mitigation |
|------|------------|
| Multiple completed jobs per purpose (re-runs) | Latest-only selection |
| Same fingerprint re-run | Optional: dedupe by `input_fingerprint` keeping latest |
| Multiple CDPs per course_code | Each document counted once in denominator |
| Failed job after success | Failed job ignored if a later completed exists; if only failed, **no v3 evidence** |
| Owner + approver on same doc | Two purposes → two evidence streams; **both_reviews** requires both |
| Revision field changed | **AI-6B:** use document id, not revision—new revision = new doc row if new document created; if same doc row updated, latest job reflects current content |

### 7.3 Relation to `CDPAIApprovalReview`

One approval log row per successful approval job today. Extractor should read **job bundle**, not log text, for structured metrics. Log count can remain for Recognition adoption metric until consciously migrated.

### 7.4 Not in AI-6B

- Aggregating **all** historical jobs per department (inflates numerators).
- Using `requested_by` for staff leaderboards.
- Parsing `full_review_text` with regex.

---

## 8. Risk of misuse

1. **AI is advisory** — metrics describe “AI assessed …” not “PC decided …” unless explicitly tied to workflow status.
2. **Small N** — unit/department views with &lt;5 CDPs → force `confidence: low`, show limitations string.
3. **Do not punish staff** — no per-user metrics; no “worst reviewer” rankings.
4. **Do not expose raw criticism** in leadership UI — aggregate counts/shares only; no `specific_issue` text in Observatory snapshots.
5. **Aggregate first** — drill-down to course_code list optional later with tighter roles.
6. **Placeholder rows** — pipeline may insert aligned placeholder row reviews; maturity metrics should prefer synthesis/checklist over raw row counts when possible.
7. **Optional AI** — low `tl_cdp_ai_any_review_share` must not imply poor teaching—denominator interpretation must be documented on the page (later UX).

---

## 9. Recommended Phase AI-6B implementation plan

**Scope:** Read-only extraction + Teaching & Learning metrics + tests. **No** migrations unless an index is proven necessary (unlikely for first slice).

### 9.1 New module: `apps/observatory/services/cdp_ai_evidence.py` (name TBD)

Pure functions:

- `is_v3_bundle(output_json) -> bool`
- `extract_v3_bundle(job) -> CdpAiEvidenceSnapshot | None` (dataclass)
- `latest_completed_v3_jobs_by_document(qs, *, purpose) -> dict[int, CDPAIReviewJob]`
- `scoped_cdp_documents(scope, filter_context) -> QuerySet[CDPDocument]`
- Field accessors: checklist flags, recommendation, risk, critical count, row problem booleans, resource_fit, etc.
- **No** `admin_diagnostic_json`, **no** `requested_by` name in return types for Observatory.

### 9.2 Wire into `measurement.py`

- Extend `_compute_teaching_learning(...)` with new metrics from registry.
- Register keys on `PillarDefinition.metric_keys` for `teaching_learning` in `registry.py`.
- Mark quality metrics `readiness="partial_proxy"`, `limitations=("ai_advisory", "small_n_noisy")` as appropriate.
- **Performance impact:** use `score` only for a **subset** (e.g. approver no-critical + creator checklist all-pass) OR keep all new quality metrics **coverage-only** in v1 of AI-6B—**recommend coverage-only for first merge**, then promote 1–2 performance proxies after HoU review.

### 9.3 UI

- **Unchanged** except raw metric table / snapshot JSON showing new rows (existing Observatory page behavior).
- No new charts, no AI narrative, no staff names.

### 9.4 Out of scope for AI-6B

- Prompt/pipeline/Celery changes
- Moving `rec_cdp_ai_review_count` pillar (document only)
- Term-filtered hero
- Course-level drill-down pages
- OpenAI / Observatory scan consumption of CDP AI text

---

## 10. Proposed test plan (AI-6B)

| Test | Intent |
|------|--------|
| `test_extract_creator_v3_bundle` | Completed OWNER job → evidence flags |
| `test_extract_approver_v3_bundle` | APPROVAL job → recommendation, critical, checklist |
| `test_ignores_failed_queued_jobs` | FAILED not counted |
| `test_ignores_legacy_output_json` | Empty / non-bundle → None |
| `test_latest_job_wins` | Two COMPLETED creator jobs → newer `completed_at` |
| `test_no_double_count_two_purposes` | Creator + approver → two evidence streams, one doc |
| `test_scoped_course_codes` | Document outside scope excluded |
| `test_measurement_includes_tl_cdp_ai_creator_review_share` | Integration with `build_observatory_snapshot` |
| `test_checklist_fail_metric` | CLO fail detection |
| `test_snapshot_json_no_admin_diagnostics` | Status/snapshot paths |
| `test_pillar_teaching_learning_not_weak_proxy` | Scores behave per readiness flags |

Reuse fixtures from `tests/cdp_ai_v3_fixtures.py` for bundle JSON.

---

## 11. Open questions for Nabil

1. **Denominator:** For T&L AI coverage, should the denominator be **all scoped CDP documents**, only **`APPROVED`**, or **submitted+** (IN_SIGNOFF/SUBMITTED/APPROVED)?
2. **`rec_cdp_ai_review_count`:** Keep under Recognition as adoption, **move** to Teaching & Learning as coverage, or **duplicate** with clearer labels?
3. **Per course_code vs per document:** Confirm one metric row per **`CDPDocument`** (recommended) vs latest doc per code across terms.
4. **Performance score:** In AI-6B, should **all** new quality metrics be **coverage-only** (safest), or may 1–2 affect `teaching_learning` pillar score?
5. **Term filter:** Is all-time acceptable for the first HoU/HOD rollout of CDP AI metrics, with term-aware pass in AI-6C?

---

## Document history

| Phase | Change |
|-------|--------|
| AI-6A | Initial integration plan (this document) |
| AI-6B | Planned: extractor + metrics + tests (separate PR) |
