# The Observatory — Blueprint (Planning)

**Status:** Companion **Phase AI-0** adds a separate OpenAI-first package **`apps.platform_ai`** for future cross-module consolidation; **The Observatory still uses `apps.observatory.services.ai_client` and `apps.observatory.tasks` unchanged** (no prompt or scan pipeline edits in AI-0). Phase **1A** + **1A.1** implement the **read-only Measurement Engine** and calibration; **Phase 1B** adds a **superuser-only** 2D page at `/observatory/` plus a **superuser-only** dashboard tile (no general staff access). **Phase 2B** adds **database persistence only**: frozen metric snapshots (`ObservatoryMetricSnapshot`), analysis-run scaffolding (`ObservatoryAnalysisRun`, `ObservatoryPillarAnalysis`, `ObservatorySynthesis`), and a **superuser-only** service entrypoint (`create_observatory_analysis_run`) that writes a central **`OBSERVATORY_SCAN_STARTED`** `AuditLog` row — **no** AI calls, **no** Celery enqueue, **no** scan button, **no** AI results UI, **no** 3D, **no** HoU/HoD rollout in 2B. **Phase 2C** adds **Celery task skeletons** (`apps/observatory/tasks.py`) and meaningful **`AuditLog`** actions (`OBSERVATORY_PILLAR_ANALYSIS_COMPLETED`, `OBSERVATORY_SYNTHESIS_COMPLETED`, `OBSERVATORY_SCAN_COMPLETED`, `OBSERVATORY_SCAN_FAILED`) when the pipeline runs (tests/shell until scan UI — **no** polling endpoints). **Phase 2C.1** hardens **idempotency** (no reprocess on terminal runs; **`OBSERVATORY_SCAN_COMPLETED`** at most once per run via an existence check before insert). **Phase 2D–2D.2** add **`ai_prompts`**, **`ai_client`** (OpenAI Chat Completions only — **no** OpenRouter for Observatory), and **`analysis_ai`**. **Phase 2D.2:** tasks always use OpenAI when the pipeline runs; **`OPENAI_API_KEY`** must be set in the environment or execution **fails** with `OBSERVATORY_SCAN_FAILED` (no silent **`deterministic_stub`** production path). Default model **`gpt-4o-mini`** (`OBSERVATORY_OPENAI_MODEL`); timeout **`OBSERVATORY_OPENAI_TIMEOUT`**. Automated tests **mock** HTTP — **no** real API spend. **Phase 2E** adds a **superuser-only** “Run Observatory Scan” control on **`/observatory/`** (POST + CSRF): creates a frozen snapshot + analysis run, enqueues **`run_observatory_analysis_pipeline`** (OpenAI-only Celery); shows latest runs and latest completed / failed scan outputs on refresh — **no** polling endpoint, **no** provider UI, **no** 3D, **no** HoU/HoD rollout. **Phase 3A** adds a **cinematic visual shell** on **`/observatory/`** only (dark starfield hero, CSS/SVG “red dwarf” centerpiece with restrained motion, glass data cards, five-pillar **orbit preview** labels — illustrative, not a full 3D engine): **no** Three.js / WebGL, **no** change to measurement formulas, AI scan creation, Celery tasks, persistence models, permissions, or audit scoping. **Phase 3A.1** adds **live scan status** for superusers: a **GET-only** **`/observatory/scan-status/`** HTML fragment, **lightweight polling** (no WebSockets) while a run is active, and a **CSS-only satellite / scanning** treatment around the dwarf until the run reaches a terminal state. **Phase 3A.2** makes the Observatory **full-bleed** under the shared top bar (no blue frame around the page body), centers the **red dwarf** as the main vertical hero focal point, moves **scope / score / evidence coverage / confidence** into a **glass strip below** the orbit + **pillar legend**, and enlarges the dwarf entrance — still **CSS-only** (no WebGL/Three.js). **`OPENAI_API_KEY`** must be set on **web and worker** or the UI refuses to start a scan (clear message; no run row). Optional legacy ``provider`` keyword on tasks is **ignored**. `analysis_stub.py` is **not** imported by tasks (obsolete / dev-only). **Phase 3B** adds **data-aware pillar planet** visual states (measured / partial / weakly instrumented / future required / not instrumented) on the hero orbit and legend from live snapshot pillar `status` plus **score-based glow** via a bounded CSS variable (`--planet-score-intensity`); **in-page anchor navigation** from each planet/legend row to `#pillar-<pillar_key>` sections; compact **hover/focus** detail via `title` and `aria-label` (legend rows still show status, score, coverage, confidence, and limitation count inline); a subtle **scanning pulse** on planets while the shell has **`observatory-scan-active`** (satellite / path from 3A.1 unchanged); optional **“AI insight”** hints when the latest run is completed and a pillar has AI JSON; a **slower red dwarf and stage entrance** animation (~2× the prior ~2.35s duration for a calmer settle); and **removal of the hero “Back to Dashboard” link** beside the title (global navigation and the superuser-only dashboard tile unchanged). Still **no** Three.js / WebGL / full 3D engine, **no** new AI or scan pipeline logic, **no** new polling behavior, and **no** changes to measurement formulas, Celery tasks, `create_observatory_analysis_run`, permissions, or audit scoping. **Phase 3C** improves **completed AI results presentation** only: synthesis is framed as a **Leadership Intelligence Brief** (large glass panel, interpretation summary strip, risk/confidence badges from normalized CSS classes, priorities and action blocks, evidence gaps, optional coverage-warning callout); **pillar AI outputs** use structured **command-center** cards (badges, executive summary, responsive two-column strengths/weak areas, bottlenecks, gaps, recommended actions, muted limitations) with **anchors** from each card to existing **`#pillar-<key>`** live-metric sections; the **latest scans** table and **failed/partial** panels receive light readability polish — **no** changes to stored `output_json`, prompts, tasks, or models. **Phase 3C.1** refines **information architecture**: hero planets and legend open a **pillar intelligence overlay** (measurement + latest AI together, vanilla JS, ESC / backdrop / close, fallback anchor to `#pillar-<key>`); **raw measurement / metrics / warnings / JSON** move into a collapsible **Evidence & Validation Layer**; the hero subtitle and **snapshot timestamp** placement are de-debugged; **latest completed scan** is titled with a **human timestamp** (not run id as the headline); decorative layers use **`pointer-events: none`** and higher **z-index** on planet controls so orbits stay fully clickable — still **no** AI or measurement logic changes. **Phase 3D** adds **pillar planet rings** (maturity halo borders from live pillar `status`, modulated by coverage/confidence CSS variables) and a **visual-only “100% target-state” eye toggle** (`.observatory-shell.observatory-target-preview`): brighter dwarf, corona, optional energy ring, and idealized planet/ring glow for cinematic preview — **no** change to displayed measurement values, snapshots, AI scans, `AuditLog`, Celery, polling, or database; still **no** Three.js/WebGL/full 3D engine. **Phase 3E** adds **red dwarf evolution states** derived from the live **`overall_score`** ratio (`observatory-dwarf-state--*` on shell and dwarf: unknown / dim / stable / active / high-energy / red-giant horizon), a **“Current stellar state”** label with descriptive copy, and **“Actual state: …”** when the target-eye preview is on — all **presentation-only**; the Phase **3D** preview remains **visual-only** and does not change measurement, snapshots, AI scans, audit logs, or persistence — **no** AI logic, measurement logic, database, workflow, or WebGL changes. **Phase 3F** enlarges the **red dwarf** (~2× desktop feel, responsive `clamp`), deepens dwarf **surface / corona** treatment, replaces hero “card” planets with **round CSS orbs** (`.observatory-planet-orb`, `.observatory-planet-core`, equatorial `.observatory-planet-ring`, maturity `.observatory-planet-halo`, compact `.observatory-planet-label`), and adds **CSS-only slow orbital motion** (rotating `.observatory-orbit-lane` + counter-rotating mount, per-planet duration from context, hover/focus pause, `prefers-reduced-motion` safe) — still **no** Three.js/WebGL/full 3D engine and **no** AI, measurement, workflow, audit, or database changes. **Phase 3G** is a **final cinematic polish and responsive refinement** pass on the Observatory star-system hero (layered starfield and subtle nebula haze, tuned orbit / dwarf / planet balance, glass and overlay readability, responsive metric strip, symbolic-vs-numeric copy note, touch-friendly hit targets, `prefers-reduced-motion` tuning): **no** logic, measurement, AI, prompts, workflow, audit, database, polling, or Celery behavior changes; **no** Three.js/WebGL. **Phase 4A** completed **academic year / semester / scope accuracy** planning (inspection only). **Phase 4B** adds **internal** term and filter context dataclasses plus normalization helpers in ``apps.observatory.services.filter_context`` (canonical academic year ``YYYY-YY``, semester buckets Fall/Spring/Summer with documented S1/S2/S3 mapping warnings, ``ObservatoryTermContext`` / ``ObservatoryFilterContext.to_jsonable()`` for future snapshot use) — **no** Measurement Engine changes, **no** UI filters, **no** snapshot schema or DB migrations, **no** AI prompt changes. **Phase 4C** adds a **superuser-only Filter Validation Lab** on ``/observatory/`` (GET-only ``preview_*`` parameters, ``apps.observatory.services.filter_preview`` read-only counts per feeding module); **Phase 4C.1** moves that lab **outside** the collapsed Evidence & Validation Layer (visible “control deck” below scan controls) so preview filters are usable on first load, while the Evidence layer still holds raw measurements, metrics table, warnings/missing data, and snapshot JSON — **preview-only**; **no** change to hero scores, AI scans, frozen snapshots, Celery, ``AuditLog``, measurement formulas, workflows, or database behavior. **Phase 4D** adds an **optional second filtered measurement snapshot** when GET preview filters are active: ``build_observatory_snapshot(scope, filter_context=…)`` applies term/scope cohort rules for validation, embeds a flat ``filter_context`` object on the JSON output only for that path, and surfaces explicit limitation strings when term support is partial or missing; the **main red dwarf, planets, metric strip, current AI scan, persisted snapshots, and scan pipeline** remain driven by the **unfiltered** leadership-scope snapshot (``filter_context`` omitted). **Phase 4E** will decide whether selected filters also drive persisted snapshots and AI scans.

**Audience:** architects, implementers, Nabil. **Phase 5A:** `/observatory/` **GET** is open to **superusers** and effective-role keys **HOU, HOD, AVC, VC** (see `apps.observatory.services.scope_constellation.observatory_overview_allowed` and dashboard `can_use_observatory`). **Primary navigation** is the **Scope Constellation** (main dwarf = active scope; **mini dwarfs** = child scopes). **No** academic-year, semester, or scope-type **dropdowns** on the main Observatory surface; the Measurement Engine continues to use the **live cumulative** cohort for the resolved `LeadershipCourseScope`. **POST** to start AI scans remains **superuser-only**; leadership users see completed scan output when present. Lecturers and other roles still must not see Observatory routes or tiles. **Phase 5B (presentation only):** the constellation sits **inside** the main cosmic **hero** (below the metric strip, still on the starfield); **parent navigation** when drilled below role home is a **parent dwarf** link (cyan-tinted mini dwarf), not a standard button — **no** change to scope resolution, GET params, measurements, AI, workflows, audit, or database behavior. **Phase 5C (safety only):** GET scope params are **validated** against the user’s **role home** cohort and org path (subset + branch/department/unit anchoring); invalid attempts **fall back** to home and the overview **redirects** to a canonical home URL with a **muted flash message** — parent dwarf targets remain within the same rules; **no** measurement, AI, workflow, audit, database, or hero layout changes.

This blueprint converts inspection findings into a phased implementation guide. It aligns with `AGENTS.md`, `NABIL_PRODUCT_DNA.md`, `UTAS_COMPANION_NORTH_STAR.md`, `UI_CONTRACT.md`, and `DEVELOPMENT_PROTOCOL.md`.

---

## 1. Purpose of The Observatory

The Observatory is a **restricted leadership evidence and decision-support surface** for UTAS Companion. It aggregates **real database signals** (workflows, artifacts, statuses, timestamps, scoped audit activity) into **measurement views** and, in later phases, **AI-generated interpretations** of those signals—always subordinate to human judgment and institutional process.

It exists so leadership can answer, with traceability: *what is happening, where is evidence thin, and where might attention help*—without turning everyday staff workflows into strategy dashboards.

---

## 2. Why it is different from normal modules

| Dimension | Normal Companion modules | The Observatory |
|-----------|---------------------------|-----------------|
| **Language** | Operational, job-shaped copy (CDP, moderation, grade analysis, etc.) | May use **internal** strategic framing (five pillars) **only** here, under strict access control |
| **Primary user** | Typical staff doing mandated or voluntary work | Scoped leadership / analytics roles (evolving) |
| **Data posture** | Capture evidence as a by-product of work | **Aggregate and interpret** evidence across scopes |
| **UI contract** | Must not expose pillar / measurement jargon on tiles, forms, filters by default | **Explicit exception**: this module is the approved place for that vocabulary |
| **Risk** | Workflow correctness is paramount | Mis-scoped aggregates or over-trusted AI could harm trust or privacy |

The Observatory is **not** a second operational dashboard; it is a **narrow, high-trust** layer above clean operational data.

---

## 3. Restricted visibility rule

- **Default:** only users explicitly granted Observatory access may see any Observatory URL, tile, API, or export.
- **Phase 1 recommendation:** **superuser only** until metrics, scoping, and governance are validated.
- **Later:** HoU, HoD, and branch / Vice-Chancellor–level (or equivalent) roles **only** after dedicated scoping helpers and tests exist—see *Scoping limitations* and `OBSERVATORY_METRIC_REGISTRY_DRAFT.md` (“Scoping Contract Needed…”).

Normal staff must **never** see Observatory navigation or copy as part of their routine experience.

---

## 4. Internal pillar visibility exception

The **five strategic pillars** (Teaching & Learning Quality; Research & Knowledge Production; Industry & Employability; Innovation & Entrepreneurship; Recognition & External Visibility) remain **internal architecture** elsewhere (`NABIL_PRODUCT_DNA.md`, `UTAS_COMPANION_NORTH_STAR.md`).

**Exception:** Inside The Observatory only, pillar names and pillar-aligned analysis may appear **for authorized viewers**, because this module *is* the restricted leadership / measurement surface described in product docs.

That exception **does not** relax rules for any other module’s UI.

---

## 5. Red dwarf analogy and visual concept

**Analogy (conceptual, not astronomy lessons in UI):**

- **Central red dwarf** → the **unit** (or rolled-up department / branch) “engine” of sustained operational performance plus **evidence burn** (how much companion data actually exists).
- **Five orbiting bodies (“planets”)** → the **five internal pillars**, each with its own score band and evidence state.
- **Stellar states** (ember → dim dwarf → stable dwarf → flare → bright transition → red giant target) → **thresholded composites** of performance and evidence coverage, **gated by confidence** so missing data does not masquerade as excellence.

**Visual concept (later phases):**

- Phase 1–2: **2D** tables/cards (metric, numerator, denominator, coverage, confidence)—trust-building.
- Phase **3A.2**: **Full-bleed cinematic page** under the UTAS header (dark starfield to viewport edges); **centered dwarf** vertical hero; **metrics below** the orbit; **pillar legend** with full names; still **not** WebGL.
- Phase 3 (later): optional **3D** scene (e.g. WebGL) **only** on Observatory routes, isolated static assets—must not replace or break the shared Django UI chrome for the rest of the product.

---

## 6. Measurement Engine concept

The **Measurement Engine** is **deterministic server-side computation** from ORM data (Phase **1A** lives in `apps.observatory`, `build_observatory_snapshot`):

- Inputs: a resolved `LeadershipCourseScope` (and thus an active-course cohort via `get_course_queryset_for_scope`) plus existing workflow/catalog rows joined by `course_code` / `course` FK where applicable.
- Outputs: **metric snapshot** — structured JSON-serializable dicts/dataclasses with:
  - **Performance-oriented** values (status-derived ratios where denominators exist),
  - **Evidence coverage** (instrumentation / cohort presence, not “missing = failure”),
  - **Confidence / observability** (sample size bands),
  - **Readiness** (`ready_now`, `partial_proxy`, `future_module_required`, `not_instrumented`).

No LLM is required for the Measurement Engine. It must be **testable** (unit tests on scoping and formulas). **Phase 1A** does not write `AuditLog` or enqueue Celery work. **Phase 2B** persists **immutable** metric JSON snapshots and run scaffolding for future AI (see §7); it does **not** change measurement formulas or the live `/observatory/` page beyond shared code paths.

### Phase 1A.1 — Measurement calibration (integrity)

- **Proxy ≠ mature:** `partial_proxy` metrics are capped in confidence/coverage; **Research, Industry, and Innovation** pillar **headline scores** aggregate only **`ready_now`** ratios so certificate/catalog proxies cannot read as institutional maturity.
- **Future / not instrumented:** `future_module_required` and `not_instrumented` metrics never carry positive **metric-level** performance scores and never enter weak-pillar headline scores.
- **Overall score:** `calibrated_overall_performance` (in `apps.observatory.services.scoring`) blends pillar scores using pillar evidence coverage **and** pillar confidence so thin pillars cannot dominate a single headline number; `calibrated_overall_confidence` downgrades when mean pillar coverage is low.
- **Public matching API:** certificate snapshot scoping uses `leadership_unit_label_matches` / `leadership_department_label_matches` in `apps.catalog.leadership_course_scope` (Observatory does not import private underscore helpers from that module).
- **Phase 5A–5C (done UI, leadership GET + constellation + GET safety):** route **`/observatory/`** renders the snapshot for **superusers** and **HoU / HoD / AVC / VC**; **HTTP 403** for other authenticated users. **Scope Constellation** replaces the visible **Filter Validation Lab**; **Phase 5B** places it in the **hero**; **Phase 5C** validates `scope_node_*` / `sn_*` GET navigation against **role home** (course cohort subset + branch/dept/unit path); invalid attempts **redirect** to the canonical home URL with a **muted** flash message — **no** measurement, AI, workflow, audit, or database changes. **Scan POST** remains **superuser-only**.
- **Phase 5C.1 (POST redirect only):** after Observatory **POST** actions (successful scan enqueue, missing OpenAI key, duplicate active scan, etc.), **`Location`** uses **`observatory_safe_post_redirect_query`** (same validation as Phase 5C via `build_observatory_scope_constellation`, with scope keys merged from GET and POST). **Valid** selected child scopes stay in the redirect query; **invalid or out-of-scope** query strings are reset to the canonical **role home** URL. **`/observatory/scan-status/`** remains **GET-only** and **non-redirecting** for scope cleanup. **No** new scope rules, measurement engine formulas, AI or prompts, workflow, audit, database migrations, term/semester filters, or visual redesign.
- **Phase 5D (constellation presentation only):** polishes **mini-dwarf** stellar visuals (orb, halo, active glow, subtle CSS-only orbit motion with **`prefers-reduced-motion`** respect), refines **parent dwarf** “navigate up” styling, and adds a **cosmic breadcrumb trail** (`observatory_scope_trail_items` from `home_scope` + `active_scope` only) titled **Current Observatory path** — **no** Phase 5C/5C.1 scope rules, measurement logic, AI, workflow, audit, database, term filters, or WebGL changes.
- **Phase 5E-lite (read-only leadership UI only):** **HoU / HoD / AVC / VC** no longer see the **Observatory AI scan** control card (no “Refresh page”, OpenAI key warning, duplicate-scan copy, or superuser-only messaging). **Superusers** retain the full scan block and behavior. **Completed** scan intelligence / failed panels below remain when the existing `latest_run` logic applies — **no** new permissions, scan pipeline, measurement, workflow, audit, database, or scope rule changes.
- **Phase 6A (read-only selection only):** **Latest AI intelligence** on **`/observatory/`** resolves from **`ObservatoryAnalysisRun`** rows whose frozen **`ObservatoryMetricSnapshot`** matches the **constellation active scope** (see **Phase AI-6E** for deterministic cohort identity). Unrelated scopes must not present as the current view’s brief. **Duplicate scan POST** guard is **per selected scope** so another cohort may run in parallel; in-progress **UI** still distinguishes **this scope** vs **other** scans for superusers. **No** schema migrations, AI prompt changes, measurement formulas, workflow, audit, or hero redesign.
- **Phase AI-6A (CDP AI evidence planning):** **`docs/ai/OBSERVATORY_CDP_AI_EVIDENCE_INTEGRATION_PLAN.md`** — how **`CDPAIReviewJob`** v3 bundles feed **Teaching & Learning** metrics (coverage + conservative quality proxies). **No** Observatory code changes in AI-6A. Implementation targeted for **AI-6B**.
- **Phase AI-6B (CDP AI evidence metrics):** **`apps/observatory/services/cdp_ai_evidence.py`** + **`tl_cdp_ai_v3_*`** Teaching & Learning metric rows (`evidence_signal`, `score=None`). Advisory, all-time, aggregate-only. Recognition **`rec_cdp_ai_review_count`** unchanged.
- **Phase AI-6C (leadership explanation layer):** **`apps/observatory/services/leadership_explainer.py`** + **Leadership readout** panel on **`/observatory/`** (`templates/observatory/partials/leadership_readout.html`). Deterministic copy for score, coverage, confidence, CDP AI v3 signals, and recommended actions — **no** OpenAI call, **no** scoring/formula changes. Evidence & Validation Layer unchanged.
- **Phase AI-6C.1 (readout polish):** Concise executive wording, cross-section deduplication (priorities / CDP summary / actions capped), chip-style readout UI, role-safe **Evidence details** label, AI brief empty-state copy — **no** scoring, measurement, or scan logic changes.
- **Phase AI-6C.2 (snapshot JSON gating):** Raw **Snapshot JSON** block on **`/observatory/`** is **superuser-only** (`observatory_show_snapshot_json`). HoU/HoD/AVC/VC keep **Evidence details** (metrics, pillars, warnings) without raw JSON — **no** scoring, measurement, or scan logic changes.
- **Phase AI-6D (pillar overlay leadership):** **`explain_pillar_for_leadership`** / **`build_pillar_leadership_explanations`** in **`leadership_explainer.py`**; planet overlays show **Leadership interpretation** before measurement and optional AI scan output — deterministic, no scoring changes.
- **Phase AI-6E (scope-matched AI brief safety):** **`freeze_observatory_snapshot`** augments persisted JSON with **`snapshot_materialized_course_ids`** / **`snapshot_materialized_course_codes`** before **`input_hash`**; **`scan_ui`** matches **exact cohort** (`observatory_snapshot_matches_scope`), so global or broader snapshots never satisfy a narrower constellation selection. Legacy frozen rows **without** ids fall back to **normalized label match + identical `input_hash` only**. Superusers may see a muted note when another cohort has a **completed** brief; leadership users never do. Empty state stays *No AI leadership brief has been generated for this scope yet.* **No** OpenAI calls, scoring, prompts, CDP AI metrics, Celery task implementation, or workflow changes.
- **Phase AI-6F (AI brief coverage / freshness indicators):** **`OBSERVATORY_AI_BRIEF_STALE_DAYS`** (env; default **7**) labels older **COMPLETED** matches as **stale** (`observatory_ai_brief_status_for_scope`); an **AI brief:** status line rides on **Leadership readout** with **observatory-ai-status** badges on constellation **mini** and **parent** dwarfs — **display only** (no enqueue, no OpenAI).
- **Phase AI-6G (superuser AI brief coverage manager):** Superusers see **AI brief coverage manager** below **Scope Constellation** — summary counts for visible **child** scopes and an action to enqueue **`run_observatory_analysis_pipeline`** for children whose AI brief status is **missing**, **stale**, **failed**, or **partial**, skipping **ready** and **running**, deduping active cohort runs, capped per POST by **`OBSERVATORY_BULK_SCAN_LIMIT`** (env; default **10**). **HoU / HoD / AVC / VC** see **no** scan controls and **no** bulk action; HTTP never calls OpenAI. **No** prompt, scoring, measurement-formula, CDP AI metric, or workflow changes beyond Observatory POST branching.
- **Phase AI-6H (bulk scan aggregate audit):** One central **`AuditLog`** row per bulk coverage-manager POST — **`OBSERVATORY_BULK_SCAN_QUEUED`** (scopes enqueued), **`OBSERVATORY_BULK_SCAN_NOOP`** (nothing to queue), or **`OBSERVATORY_BULK_SCAN_BLOCKED`** (OpenAI key missing). Entity type **`ObservatoryBulkScan`**; payload carries scope labels, counts (including **`skipped_duplicate_active_count`** for duplicate cohort pipeline skips), and queued run ids (no prompts/output/secrets). Individual runs still log **`OBSERVATORY_SCAN_STARTED`** via **`create_observatory_analysis_run`**. No scan execution or measurement changes.
- **Phase AI-6I (visible-scope AI brief progress visibility):** Superusers see **Visible scope AI brief status** inside the **AI brief coverage manager** — a compact responsive grid of constellation **child** minis with **`observatory_ai_brief_status_for_scope`** labels/messages, optional **Last generated** timestamps, and existing **`observatory-ai-status--*`** styling (**`observatory_ai_brief_visible_scope_rows`**). **Display/read-only only** — same prefetch slice as constellation rows (**no** new queries per child row beyond existing **`ObservatoryAnalysisRun`** prefetch **slice reuse**). **HoU / HoD / AVC / VC** never see the coverage manager or this list. **No** scan eligibility, bulk queue behaviour, prompts, OpenAI, Celery, scoring, measurement, or workflow changes.
- **Phase AI-8A (Course Audit AI evidence signals):** **`course_audit_ai_evidence.py`** → **`tl_course_audit_ai_*`** Teaching & Learning metrics (`readiness=evidence_signal`, `score=None`). Aggregate handout audit gaps only — no raw AI text or admin diagnostics in Observatory payloads.
- **Phase AI-8B (advising aggregate evidence signals):** **`advising_evidence.py`** → **`tl_advising_*`** metrics (counts/shares only). No student names, IDs, transcript text, or per-student tables in Observatory.
- **Phase AI-8C (T&L evidence portfolio readout):** **`teaching_learning_portfolio.py`** + **`teaching_learning_portfolio.html`** below **Leadership readout** on **`/observatory/`**. Three leadership cards — **Planning quality** (CDP AI), **Material delivery quality** (Course Audit AI), **Student support risk** (advising aggregates). Deterministic thresholds and copy only — **no** scoring, metric, AI, workflow, Celery, or schema changes; **no** student-level exposure.

## 7. AI Insight Engine concept

The **AI Insight Engine** (Phase 2+) interprets a **fixed metric snapshot** plus **allowed contextual snippets** (e.g. summarized scoped audit actions)—**never** raw out-of-scope rows.

**Orchestration (aligned with existing patterns):**

- **Celery** + **Redis** (see `docker-compose.yml` worker service; `utascompanion/celery.py`; advising’s `shared_task` + retry patterns). **Phase 2D.2:** Observatory exposes `run_observatory_analysis_pipeline(run_id)` (OpenAI only via `apps/observatory/services/ai_client.py` + `ai_prompts.py` + `analysis_ai.py`) — still no scan UI; tests mock OpenAI HTTP. **No** OpenRouter for Observatory; **`OPENAI_API_KEY`** from the environment; model default **`gpt-4o-mini`** (`OBSERVATORY_OPENAI_MODEL`).
- **Multiple calls:** one structured analysis per internal pillar, then a **final synthesis** call that consumes only those five outputs + snapshot metadata.
- **Persistence:** Phase **2B** persists **frozen** metric JSON in **`ObservatoryMetricSnapshot`** and creates **`ObservatoryAnalysisRun`** plus empty pillar/synthesis rows for future AI JSON — pattern reference: `AdvisingAIOutput`, `CourseAuditRequest` AI JSON fields, `CDPAIApprovalReview` for text logs.
- **Lifecycle:** explicit run status, errors, model id, timestamps; central `AuditLog` **`OBSERVATORY_SCAN_STARTED`** when a run is created via the persistence service (Phase **2B**); Phase **2C** adds **`OBSERVATORY_PILLAR_ANALYSIS_COMPLETED`**, **`OBSERVATORY_SYNTHESIS_COMPLETED`**, **`OBSERVATORY_SCAN_COMPLETED`**, and **`OBSERVATORY_SCAN_FAILED`** when the pipeline runs (tests/shell only until UI exists); Phase **2D** does not add new audit action types.

---

## 8. Evidence coverage / confidence / performance separation

| Concept | Meaning | Failure mode to avoid |
|--------|---------|------------------------|
| **Performance** | How well outcomes align with targets *where data exists* (e.g. approval rates, completion, return rates) | Treating “no row” as “failed” |
| **Evidence coverage** | Share of **expected** evidence objects or workflows present for the cohort | Treating sparse data as high performance |
| **Confidence / observability** | Sample size, missing dimensions, string-matching uncertainty, pillar thinness | Fake precision (single % with no N) |

**Display rule:** always show **N**, coverage, and confidence alongside headline scores; **clamp** “bright” visual states when confidence is below a minimum threshold.

---

## 9. Scope hierarchy (target)

| Role | Intended Observatory scope |
|------|----------------------------|
| **Superuser** | All branches, departments, units, courses—subject only to performance and privacy caps in implementation |
| **Head of Unit (HoU)** | Own **unit** → courses and workflows mappable to that unit (normalized string matching to `Course.unit` / related entities) |
| **Head of Department (HoD)** | Own **department** and **all units under it** → courses where `Course.department` matches canonical department; roll up units within |
| **Branch / Vice-Chancellor–level** | **Branch** rollup across departments/units **after** a reliable branch mapping exists (see §10) |

**Note:** “Vice-Chancellor–level” is a **product/policy** label; the codebase may introduce a dedicated role key or committee-based scope later—do not overload unrelated roles.

---

## 10. Current scoping limitations (as of blueprint authoring)

These are **facts from inspection**, not future promises:

1. **Unit, department, specialization are string-based** on `StaffProfile` and `Course`—there is no normalized `Unit` / `Department` FK graph. Rollups depend on consistent naming and normalization helpers (similar in spirit to `apps/dashboard/audit_scope.py` helpers).

2. **`Course.branch` (catalog)** exists (`UtasBranch` choices, default Muscat). **`apps/catalog/leadership_course_scope.py`** resolves leadership course sets for **superuser, HoU, HoD, AVC, VC** using `Course.branch` plus normalized unit/department/specialization matching. **Phase 5A–5C** wires this into the Observatory overview via **scope constellation** with **GET validation** so selected scopes cannot escape the user’s role home cohort.

3. **HoD vs HoU audit scoping:** `get_allowed_course_codes_for_user` treats HoU and HoD similarly via **unit** matching in the current audit path. **Desired HoD Observatory scope (department-wide)** differs from audit semantics. Leadership helpers implement HoD by **`Course.department`** + **`Course.branch`**; audit behavior is unchanged.

---

## 11. Phase plan

| Phase | Scope | Deliverables (conceptual) |
|-------|--------|---------------------------|
| **1** | **Superuser + designated leadership (GET)** | **1A / 1A.1 (done):** Measurement Engine. **1B (done):** `/observatory/` validation page. **5A (done):** **Scope Constellation** navigation; HoU/HoD/AVC/VC may **GET** overview + scan-status fragment; **scan POST** still superuser-only; no visible term/scope dropdown lab on primary UI |
| **2** | Superuser (then gated testers) | AI Insight Engine: Celery/Redis chains, DB storage, run status, error handling, manual re-run, prompt/snapshot discipline |
| **3** | Same access as Phase 2 | **3D** red dwarf / planets visualization; optional animated entry card **only** for Observatory |
| **4** | **Leadership scoped rollout** | HoU / HoD / branch-level users per §9 after scoping helpers + smoke tests; feature flag to enable tile |
| **5** | Scoped leadership | **Historical comparisons** (snapshot versions), **target-state** view (“where we aim vs where we are”)—still decision-support, not automated targets enforced in workflows |

Each phase should exit with: `manage.py check`, targeted tests for new logic, and smoke steps per `SMOKE_TEST_PROTOCOL.md` where applicable.

---

## 12. Risks and governance notes

- **Small-N re-identification** (especially advising): aggregates must respect minimum cell sizes or suppression rules where policy requires.
- **AI hallucination risk:** strict snapshot-only prompts; separate “data gap” from “poor performance” in output schema.
- **Cost and rate limits:** OpenRouter 429 handling (see advising patterns); caps on concurrent runs and snapshot size.
- **Org drift:** string-based unit/department changes break time series—version snapshots with **normalization fingerprint**.
- **Trust:** if leadership metrics disagree with staff reality, adoption fails—Phase 1 2D validation is **mandatory** social and technical proof.

---

## 13. Rule: AI is decision-support only

All Observatory AI outputs must be labeled and designed as **advisory**. They **must not** auto-approve, auto-reject, auto-transition workflows, or alter grades, CDPs, audits, or certificates.

---

## 14. Rule: no normal staff access

**Phase 1B / Phase 5A:** **Allowed for GET `/observatory/`** (and the scan-status fragment): Django **superusers** and effective roles **HOU, HOD, AVC, VC** (`observatory_overview_allowed`); the dashboard tile uses the same gate. **Starting a scan (POST)** remains **superuser-only**. Users outside that set **must not** receive Observatory tiles, menu items, or APIs; they get **403** when authenticated (login redirect when anonymous), consistent with project patterns.

---

## 15. Rule: no workflow mutation by AI

The AI Insight Engine **reads** snapshots and writes **Observatory-owned** records only. Any future “suggested action” remains text; **execution** stays in existing operational modules by humans with normal permissions.

---

## Cross-references

- Metric definitions and honesty about weak pillars: `OBSERVATORY_METRIC_REGISTRY_DRAFT.md`
- Docker defaults for checks/migrations/tests: `AGENTS.md`, `SMOKE_TEST_PROTOCOL.md`
