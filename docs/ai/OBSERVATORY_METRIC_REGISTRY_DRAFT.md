# The Observatory — Metric Registry (Draft)

**Status:** draft registry; **Phase 1A / 1A.1** implement the read-only engine + calibration in `apps.observatory`; **Phase 1B** adds the **`/observatory/`** page and dashboard entry (initially superuser-only for validation). **Phase 5A** expands **GET** access to **superusers** plus **HOU, HOD, AVC, VC**; **Phase 5B** moves the **Scope Constellation** UI into the **cosmic hero**; **Phase 5C** hardens **GET scope** navigation (reject out-of-home selections; overview redirects to canonical home with muted message). **Primary** hero measurements remain **`build_observatory_snapshot(active_scope)`** without visible term controls. **POST** to start scans remains **superuser-only**. **Phase 6A:** the **latest completed / failed / in-progress** AI panels on **`/observatory/`** resolve against the **active constellation scope** via frozen snapshot metadata (`ObservatoryMetricSnapshot.scope_type`, `scope_label`, `input_hash` match to live cohort hash) — not “latest run globally” alone. **Phase 2B** adds **persisted frozen snapshots** (`ObservatoryMetricSnapshot`) and **analysis-run scaffolding** (`ObservatoryAnalysisRun`, pillar/synthesis shells) via `apps.observatory.services.persistence` — **no** real AI, **no** scan UI, **no** 3D, **no** HoU/HoD rollout. **Phase 2C** adds **Celery tasks** and audit hooks for analysis runs. **Phase 2D–2D.2** wire **OpenAI Chat Completions only** (`ai_client.py`, `ai_prompts.py`, `analysis_ai.py`); **`OPENAI_API_KEY`** is required for pipeline execution; default model **`gpt-4o-mini`** (`OBSERVATORY_OPENAI_MODEL`); **no** OpenRouter path for Observatory; automated tests **mock** HTTP — **no** real external calls. Older **`deterministic_stub`** / `analysis_stub.py` material is **not** used by production tasks after 2D.2. **Phase 2E** adds the **superuser-only** scan control on **`/observatory/`** (POST): preflight **`OPENAI_API_KEY`**, guard against concurrent active runs, enqueue OpenAI-only Celery pipeline, display latest runs and results on refresh (no polling API yet). Other registry rows remain design targets until promoted.

This registry lists **candidate metrics** with explicit **numerator / denominator / formula / coverage / confidence** fields. It is honest about **thin pillars** (Research, Industry, Innovation) until future modules add real instrumentation.

## Calibration rules (Phase 1A.1)

These align with the current `build_observatory_snapshot` implementation:

1. **Proxy metrics are not mature measurement** — they may appear in the snapshot for transparency but must not inflate headline pillar performance for Research, Industry, or Innovation.
2. **`future_module_required` metrics do not inflate performance** — they carry `score: null` and are excluded from weak-pillar headline scores.
3. **Phase 1B / Phase 5A–5B (implemented):** the **`/observatory/`** page and dashboard entry show **score + evidence coverage + confidence** together; no headline-only percentages. **Phase 5A** removes the visible **Filter Validation Lab** in favor of **Scope Constellation** navigation; **Phase 5B** places that constellation **inside** the cosmic hero (still the same `LeadershipCourseScope` / snapshot pipeline).
4. **Phase 2B (implemented, persistence only):** frozen **`ObservatoryMetricSnapshot`** rows store the full `to_jsonable()` output; **`ObservatoryAnalysisRun`** (status `SNAPSHOT_READY` when created via the service) links pillar/synthesis placeholder rows for future AI.
5. **Phase 2D.2 (implemented, OpenAI-only tasks):** `apps/observatory/tasks.py` processes a `SNAPSHOT_READY` run via **OpenAI** (`OPENAI_API_KEY`, `OBSERVATORY_OPENAI_MODEL` default `gpt-4o-mini`) — **no** Observatory OpenRouter path, **no** silent stub fallback; tests mock HTTP. **Phase 2E (implemented):** superuser POST on **`/observatory/`** starts a scan (same pipeline); **no** polling endpoint yet.
6. **Phase 4B (implemented, internal helpers):** `apps/observatory/services/filter_context.py` provides `ObservatoryTermContext`, `ObservatoryFilterContext`, academic year / semester normalization, and read-only module term extractors.
7. **Phase 4C (implemented, internal / legacy lab):** `apps/observatory/services/filter_preview.py` — GET preview helpers; the **dropdown lab** is **no longer on the main Observatory page** as of **Phase 5A** (constellation navigation instead).
8. **Phase 4D (implemented, preview-only measurement):** When preview filters are used programmatically, a **second** `build_observatory_snapshot(..., filter_context=…)` path supports validation; the **primary** Observatory hero is driven by the **role + constellation** `LeadershipCourseScope` without visible term controls. **Phase 4E+** may align persisted snapshots and AI scans with additional filters.

**Conventions**

- **Metric key:** `snake_case`, stable identifier for code and snapshots.
- **Confidence:** `high` | `medium` | `low` — reflects data quality and definitional sharpness, not statistical p-values unless later specified.
- **Readiness:**
  - **ready now** — computable from existing models with clear scope join.
  - **partial / proxy** — computable but weak, sparse, or not a true pillar measure.
  - **future module required** — needs a module or schema that does not exist yet.

---

## Scoping Contract Needed Before Leadership Rollout

### Why superuser-only Phase 1 is safe

- **Contained audience (Phase 1B → 5A):** during early validation, only **superusers** saw `/observatory/`; **Phase 5A** intentionally exposes **GET** to **HOU, HOD, AVC, VC** with **constellation-scoped** course sets and tests — **scan start** remains superuser-only until governance expands it.
- **Scoping bugs are contained:** incorrect course sets or string-matching errors do not expose partial institution views to HoU/HoD/branch users.
- **Iterates formulas without pressure:** N, denominators, and “expected evidence” rules can be revised before any leadership narrative exists.

### Why HoU / HoD / branch rollout must wait until scoping helpers are tested

- **Strings, not FKs:** `StaffProfile.unit`, `StaffProfile.department`, and `Course.unit` / `Course.department` require **normalization and tests** (edge cases: renamed units, punctuation, multiple spellings).
- **HoD ≠ current audit HoD path:** inspection noted that **audit course visibility** for HoD may follow **unit-style** matching today, while Observatory **intends department-wide** HoD rollups. **Reusing audit helpers without a verified Observatory scoping module risks wrong rows** (under- or over-inclusive).
- **Least privilege:** leadership views must use **dedicated queryset builders** with unit tests mirroring real org labels from seed/config data.

### Why branch rollup needs a reliable branch mapping strategy

- **`Course.branch`** now exists on the catalog model (`UtasBranch`, default Muscat). **`apps/catalog/leadership_course_scope.py`** uses it for HoU/HoD leadership course sets. **Branch-wide (VC-level) resolver rules** are not implemented yet—no seeded branch-leadership role—so institution-wide branch dashboards remain **future work** until policy and roles exist.

- Branch-level KPIs still depend on **accurate `Course.branch` data** (admin/YAML) and agreed rules when a course serves multiple campuses—document limitations per deployment.

Until branch-leadership scope is implemented, **branch-only rollups** should stay marked **partial / proxy** or deferred in metrics that assume VC-level access.

---

## AI Snapshot Contract Draft (for Phase 2+)

When the AI Insight Engine runs, the web worker / Celery task should receive a **single versioned JSON document** (the “snapshot”) produced only by the Measurement Engine. **Suggested contents:**

| Section | Description |
|--------|-------------|
| `snapshot_version` | Semantic version string for schema evolution |
| `scope` | `level` (`UNIT` \| `DEPARTMENT` \| `BRANCH` \| `GLOBAL`), identifiers, normalization fingerprint |
| `term` | Semester label, academic year, optional catalog term id |
| **Computed metrics** | Map of metric_key → `{ value, display_unit }` where `value` may be ratio, count, or median |
| **Raw counts** | Integer facts (e.g. approved CDPs, open tasks) to prevent LLM from inventing N |
| **Denominators** | Explicit fields per metric (or cohort definition hash) |
| **Coverage** | Per-metric or per-domain [0,1] “expected evidence present” |
| **Confidence** | Overall and per-pillar; human-readable `notes[]` (e.g. “branch mapping assumed”) |
| **Missing data** | List of metric_keys skipped and why (`not_instrumented`, `denominator_zero`, `policy_suppressed`) |
| **Workflow delays** | Median/p90 days in key states where timestamps exist |
| **Recent audit summaries** | Small list of `{ action, entity_type, coarse_summary, created_at }` **already scoped**—no out-of-scope actor PII |
| **Previous snapshot comparison** | Optional: keyed deltas if a prior snapshot id exists for same scope+term |

**Rules:** no raw student identifiers in leadership snapshots unless a future policy explicitly allows a separate secured pipeline; AI must **not** see columns it cannot cite.

**Phase 2D.2 (OpenAI execution):** Celery tasks persist pillar and synthesis JSON from **OpenAI Chat Completions** (`OPENAI_API_KEY`, `OBSERVATORY_OPENAI_MODEL` default `gpt-4o-mini`), using only the frozen snapshot and saved pillar outputs as inputs. Automated tests mock HTTP — no silent **`deterministic_stub`** production path.

---

## 1. Teaching & Learning Quality

| Metric key | Display name | Source app/model | Scope field / matching logic | Numerator | Denominator | Score formula | Evidence coverage contribution | Confidence | Limitations | Readiness |
|------------|--------------|------------------|------------------------------|-----------|-------------|---------------|-------------------------------|------------|-------------|-----------|
| `tl_cdp_approved_count` | CDPs approved (term) | `cdp_builder.CDPDocument` | Join `course_code` → `catalog.Course`; filter `Course` in scope by unit/department rules; filter `semester` + `academic_year` | Count `status=APPROVED` | Count CDP rows in window for scoped courses | `numerator/denominator` if denominator > 0 else null | +1 per course-term where any CDP row exists | medium | “Expected CDP per course-term” may be policy-defined outside DB | ready now |
| `tl_cdp_submitted_pending` | CDPs submitted / in sign-off (term) | `CDPDocument` | Same | Count `status IN (SUBMITTED, IN_SIGNOFF)` | Same denominator as above | Ratio or count dashboard | Presence of submitted row | medium | Does not measure quality of content | ready now |
| `tl_cdp_rejected_count` | CDPs rejected (term) | `CDPDocument` | Same | Count `status=REJECTED` | Same | Ratio | Rejection implies workflow touched | medium | Low counts noisy | ready now |
| `tl_workflow_open_tasks` | Open workflow tasks (CDP-related) | `workflows.Task` + `WorkflowInstance` | `workflow_type=CDP_APPROVAL`; course from context / linked CDP | Count tasks `status` not in DONE/REJECTED | Scoped active workflows | Inverse score optional (backlog health) | Task row exists | high | Mixes roles; interpret with care | ready now |
| `tl_exam_mod_completed_share` | Exam moderation completed share | `exam_moderation.ExamModerationRequest` | `course_code` in scoped `Course` set; filter `semester`/`academic_year` | Count terminal success statuses | Count requests in window | `numerator/denominator` | Request record exists | high | Does not capture exam quality | ready now |
| `tl_exam_mod_returned_rate` | Exam moderation returned-for-revision rate | same | same | `status=RETURNED_FOR_REVISION` (or transitions) | Total requests | Ratio | same | high | Small N | ready now |
| `tl_grade_analysis_approved_share` | Course Grade Analysis approved share | `final_results.FinalResultsOffering` | `course` in scope; term fields | `approval_status=APPROVED` | Offerings in window | Ratio | Offering exists | high | Not all courses forced to have offering | ready now |
| `tl_grade_analysis_in_funnel` | Grade analysis in approval funnel | same | same | Count in non-terminal approval statuses | Same | Complementary to approved share | same | medium | Long dwell time needs timestamps | partial/proxy |
| `tl_course_audit_completed_share` | Course audits completed | `course_audit.CourseAuditRequest` | `course` FK in scope | `status=COMPLETED` | Requests created in window | Ratio | Handouts + CDP link when policy requires | medium | Depth of audit varies | ready now |
| `tl_course_audit_ai_ran_share` | Course audits with AI run | same | same | Count `ai_ran_at` not null | Denominator requests | Ratio | AI snapshot stored | medium | AI ran ≠ teaching quality | partial/proxy |
| `tl_acad_ops_done_share` | Academic operations tasks completed | `academic_operations.OperationsTask` | Match `target_unit` / `target_department` to scope strings | `status=done` | Active tasks in window | Ratio | Task visible to scope | medium | Tasks optional; not T&L outcome | partial/proxy |

**Phase AI-6B (implemented):** CDP AI Review v3 → Teaching & Learning via **`tl_cdp_ai_v3_*`** keys (see **`apps/observatory/services/cdp_ai_evidence.py`**). **`readiness=evidence_signal`**, **`score=None`** — advisory shares only; does not inflate pillar performance. **`rec_cdp_ai_review_count`** (Recognition) unchanged. All-time limitation on every CDP AI metric row.

**Phase AI-6C (implemented):** **`apps/observatory/services/leadership_explainer.py`** translates snapshot metrics into leadership readout copy on the Observatory page. Deterministic only; does not alter metric values or scoring.

---

## 2. Research & Knowledge Production

**Pillar honesty:** Companion today does **not** have grants, publications, or research portfolio workflows in the core inventory. Metrics here are **placeholders, proxies, or deferred**.

| Metric key | Display name | Source app/model | Scope field / matching logic | Numerator | Denominator | Score formula | Evidence coverage contribution | Confidence | Limitations | Readiness |
|------------|--------------|------------------|------------------------------|-----------|-------------|---------------|-------------------------------|------------|-------------|-----------|
| `rs_placeholder_not_instrumented` | (Reserved) Research activity index | — | — | — | — | — | — | low | No primary research data store | future module required |
| `rs_cert_guest_speaker_count` | Guest speaker certificates (proxy) | `certificates.CertificateRequest` | `unit_snapshot` / `department_snapshot` match scope; window by dates | Count `category=GUEST_SPEAKER` and terminal states | Requests in window | Count or share of certificate volume | Certificate + evidence file when present | low | Certificates are recognition, not research output | partial/proxy |
| `rs_cert_seminar_speaker_count` | Seminar speaker certificates (proxy) | same | same | `category=SEMINAR_SPEAKER` | same | same | same | low | same | partial/proxy |

---

## 3. Industry & Employability

**Pillar honesty:** No dedicated industry engagement or employability outcomes module was identified in inspection; certificates partially reflect external interaction.

| Metric key | Display name | Source app/model | Scope field / matching logic | Numerator | Denominator | Score formula | Evidence coverage contribution | Confidence | Limitations | Readiness |
|------------|--------------|------------------|------------------------------|-----------|-------------|---------------|-------------------------------|------------|-------------|-----------|
| `ie_industry_visit_cert_count` | Industry visit certificates | `CertificateRequest` | snapshot fields match scope | `category=INDUSTRY_VISIT` | Requests in window | Count / rate | Supporting evidence upload | low | Sparse; self-selected | partial/proxy |
| `ie_sponsorship_cert_count` | Sponsorship / event support certificates | same | same | `category=SPONSORSHIP` | same | same | same | low | same | partial/proxy |
| `ie_course_delivery_mode_hybrid_share` | Courses marked hybrid/online (catalog) | `catalog.Course` | course in scope | Count non-null / hybrid or online | Active courses | Ratio | Field populated | low | Field optional; may be mostly empty | partial/proxy |
| `ie_placeholder_employability` | (Reserved) Graduate outcomes / placement | — | — | — | — | — | — | low | No module | future module required |

---

## 4. Innovation & Entrepreneurship

**Pillar honesty:** Innovation competitions, startups, and project fairs are **not** first-class workflows in the inspected system; some certificate categories are weak proxies.

| Metric key | Display name | Source app/model | Scope field / matching logic | Numerator | Denominator | Score formula | Evidence coverage contribution | Confidence | Limitations | Readiness |
|------------|--------------|------------------|------------------------------|-----------|-------------|---------------|-------------------------------|------------|-------------|-----------|
| `in_cert_project_exhibition_count` | Project exhibition certificates | `CertificateRequest` | snapshot match | `category=PROJECT_EXHIBITION` | window count | Count | evidence file | low | Proxy only | partial/proxy |
| `in_cert_best_project_count` | Best project certificates | same | same | `category=BEST_PROJECT` | same | same | same | low | same | partial/proxy |
| `in_cert_event_org_count` | Event organization certificates | same | same | `category=EVENT_ORGANIZATION` | same | same | same | low | same | partial/proxy |
| `in_placeholder_competitions` | (Reserved) Student competition / innovation pipeline | — | — | — | — | — | — | low | No module | future module required |

---

## 5. Recognition & External Visibility

**Pillar honesty:** **Certificates & Recognition** is the strongest existing signal here; CDP/course audit AI usage measures **internal tooling adoption**, not external reputation.

| Metric key | Display name | Source app/model | Scope field / matching logic | Numerator | Denominator | Score formula | Evidence coverage contribution | Confidence | Limitations | Readiness |
|------------|--------------|------------------|------------------------------|-----------|-------------|---------------|-------------------------------|------------|-------------|-----------|
| `rec_cert_completed_share` | Certificates completed share | `CertificateRequest` | snapshot match; window | `status=COMPLETED` | Created in window | Ratio | Completed implies workflow evidence | medium | Volume depends on adoption | ready now |
| `rec_cert_hou_hod_cycle_time_median_days` | HoU→HoD certificate cycle (median days) | same | same | Median delta timestamps (define from model fields) | Completed | Normalize e.g. to 0–1 with cap | Milestones populated | low | Incomplete if timestamps sparse | partial/proxy |
| `rec_cert_returned_rate` | Certificates returned rate | same | same | returned statuses | non-cancelled | Ratio | same | medium | Small N | ready now |
| `rec_cdp_ai_review_count` | CDP AI approval reviews run | `cdp_builder.CDPAIApprovalReview` | join `cdp_document` → course code in scope | count rows | window | Count / per-course rate | Review row persisted | medium | Adoption metric, not external visibility | partial/proxy |
| `rec_external_org_named_rate` | Certificates with external organization filled | `CertificateRequest` | same | count `external_organization` non-empty | denom | Ratio | Field filled | low | Does not validate org | partial/proxy |

---

## Advising (cross-cutting; use with governance)

Not assigned exclusively to one pillar; **do not** blend into Research without policy. Optional **aggregate** metrics only (suppress small N).

| Metric key | Display name | Source app/model | Scope field / matching logic | Numerator | Denominator | Score formula | Evidence coverage contribution | Confidence | Limitations | Readiness |
|------------|--------------|------------------|------------------------------|-----------|-------------|---------------|-------------------------------|------------|-------------|-----------|
| `adv_profiles_analysis_ready_share` | Advising profiles with analysis ready | `advising.AdvisingStudentProfile` | Scope by advisor org or profile unit—**define in scoping contract** | `analysis_status` ready (per code) | profiles with import | Ratio | transcript artifact present | medium | Privacy; advisor vs student unit mismatch | partial/proxy |

---

## Central audit (cross-cutting context, not always a “score”)

| Metric key | Display name | Source app/model | Scope field / matching logic | Numerator | Denominator | Score formula | Evidence coverage contribution | Confidence | Limitations | Readiness |
|------------|--------------|------------------|------------------------------|-----------|-------------|---------------|-------------------------------|------------|-------------|-----------|
| `aud_actions_per_week_scoped` | Scoped audit actions (count) | `workflows.AuditLog` | **Must reuse** `get_audit_logs_for_user` rules for leadership scope—not identical to Observatory until aligned | filtered count | time window | Count / trend | Audit row exists | medium | Volume ≠ quality; sensitive | partial/proxy |

---

## Implementation notes (for later phases)

1. **Define cohort denominator** per metric (e.g. “active courses in unit” vs “courses with at least one CDP ever”) — document in code when built.
2. **Version snapshots** with `input_hash` so AI reruns are comparable.
3. Revisit this registry when **new modules** (research, industry, innovation) land—promote metrics from `future module required` to `ready now`.

---

## Related documents

- `OBSERVATORY_BLUEPRINT.md` — purpose, phases, governance, scoping hierarchy.
- `DEVELOPMENT_PROTOCOL.md` — change safety and Docker command defaults.
- **Code (Phase 1A+):** `apps.observatory.services.measurement.build_observatory_snapshot`, `apps.observatory.services.registry`, `apps.observatory.views.observatory_overview` (Phase **1B** UI, superuser-only).
