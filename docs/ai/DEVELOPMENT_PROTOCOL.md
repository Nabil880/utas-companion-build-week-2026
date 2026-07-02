# Development protocol

Rules of engagement for changing UTAS Companion safely and sustainably.

Companion is **developed and tested through Docker**. Run Django management commands **via Docker Compose** unless the user explicitly prefers the host environment—defaults live in `AGENTS.md`.

## Scope and phasing

- Do **not** build full modules in one giant change set.  
- **Phase** work: each phase has a clear goal, exit criteria, and review surface.  
- Avoid **cross-module rewrites** unless explicitly required and justified.

## Prefer reuse

Before inventing:

- **StaffProfile**, roles, and permission helpers (`role_policy`, `role_resolution`, etc.).  
- **Workflows** and **tasks** (`apps.workflows`) where the domain is process-shaped.  
- **Artifacts** and catalog patterns where files and versioning matter.  
- **Dashboard** aggregation and **audit log** patterns for traceability.

## Central Audit Log Rule

Companion exposes a **central scoped Audit Log** from the dashboard. Future **workflow modules** must **inspect and reuse** existing central audit-log patterns (helpers, scopes, permissions)—not invent parallel “activity feeds” unless explicitly authorized.

- **Record meaningful actions** in the scoped Audit Log, including (when applicable): **created**, **updated**, **submitted**, **returned**, **approved**, **completed**, **generated document**, **uploaded artifact**, and other **major status changes**.
- **Normal module detail pages** must **not** show **raw technical activity logs** or **event timelines** unless **Nabil explicitly requests** that surface for the module. Traceability for staff belongs in the **central Audit Log**; operational screens stay focused on the job.
- **Detail pages should emphasize** current **status**, **review remarks**, **required next actions**, **document/download** sections, and **user-facing record details**—not replaying every low-level event.
- **Avoid noisy audit entries** by default: repeated **preview** or **download** clicks, trivial navigation, or other high-volume, low-signal actions should **not** be written to the audit log unless **explicitly requested** or **required by an established project convention**.

See `docs/ai/UI_CONTRACT.md`, `docs/ai/NABIL_PRODUCT_DNA.md`, and `docs/ai/SMOKE_TEST_PROTOCOL.md`.

## Operational UI vs internal measurement

- **Operational UI** (what most staff see): practical labels and flows—tasks, courses, approvals, artifacts. It must **not** reveal internal pillar taxonomy or “measurement dashboard” concepts in headings, filters, or tiles unless **explicitly approved** for a narrow audience.  
- **Internal measurement / leadership reporting**: data may be **structured** in models and services so it can roll up to strategic views later; that does **not** mean exposing pillar logic or KPI language in routine screens.  
- **Reporting-oriented fields** (tags, rollups, internal codes): keep them **hidden**, **computed server-side only**, or visible **only under restricted roles**—not surfaced by default to ordinary users.  
- A **future restricted evidence dashboard** for leadership is separate from the **main operational dashboard**; build toward it with clean data, not with strategy jargon in everyday UX. See `docs/ai/UI_CONTRACT.md` and `docs/ai/UTAS_COMPANION_NORTH_STAR.md`.

## Data and migrations

- Create **Django migrations only when the data model changes**—not for documentation-only or cosmetic edits.  
- Generate migrations inside the app container:

  ```bash
  docker compose exec web python manage.py makemigrations
  ```

- Apply migrations inside the app container:

  ```bash
  docker compose exec web python manage.py migrate
  ```

- Keep migrations focused and reversible where possible.

## Verification

- After substantive edits, run:

  ```bash
  docker compose exec web python manage.py check
  ```

- Add **targeted tests** for new logic (services, permissions, edge cases). Run the full suite or a slice:

  ```bash
  docker compose exec web python manage.py test
  ```

  For a **targeted** module or test case:

  ```bash
  docker compose exec web python manage.py test <test_label>
  ```

  Examples of `<test_label>`: `tests.test_dashboard_home`, `apps.accounts.tests`, `tests.test_dashboard_home.DashboardHomeTests.test_login_required`.

- If tests are genuinely impractical in a phase, **document why** in the change description—not silently skip.

## Quality bar

- Protect **existing behavior** unless the task is explicitly to change it.  
- Match **style and structure** of surrounding code (imports, naming, template patterns).

## Existing Module Change Protocol

Head of Unit (HoU) review feedback often targets **already-shipped modules**: UI buttons and labels, dashboard tiles, workflow routing, permissions, generated outputs (e.g. DOCX/PDF/Excel), and approval behavior—not only new greenfield work. AI/Cursor sessions must support **safe changes to existing modules**, not only new module development.

### Change Request Pack vs Module Definition Pack

Convert HoU feedback into a **Change Request Pack**: concise scope, acceptance criteria, affected URLs/templates/views, explicit **in-scope vs out-of-scope** behavior, and notes on risk. Use a full **Module Definition Pack** when the work is effectively **new capability** or a **major replan** of a module; routine HoU-driven tweaks usually do **not** need that heavier artifact.

### Risk levels

Classify work to calibrate inspection, tests, and whether **Cursor Plan Mode** is required:

- **Low — UI / content:** Copy, labels, help text, tile descriptions, minor spacing or hierarchy within existing UI patterns; no permission or state semantics change.
- **Medium — UI / workflow presentation:** Navigation paths, multi-step screens, HTMX/Alpine interactions that change how users move through an existing flow—still **without** altering who may act or underlying state rules.
- **High — workflow / permissions:** Role gates, approval chains, task routing, who may transition workflow states, escalation rules.
- **High — data / model:** Schema, migrations, constraints, or computed fields that other features or reports depend on.
- **High — template / output:** Generated documents, export layouts, filenames, merge fields, or department template fidelity.
- **High — cross-module:** Changes spanning apps (e.g. shared workflows, dashboard aggregates, catalog links) or audit/evidence surfaces.

### When Cursor Plan Mode is required

Use **Plan Mode** before large edits when any of the following apply: **high-risk** categories above; uncertainty about regression surface after reading relevant code; or the change could affect **audit logs**, **evidence**, or **multiple roles**. Small, localized **low-risk** UI/content edits that clearly do not alter permission or data paths may proceed **without** Plan Mode, after inspecting the touched files.

### Preserve working behavior

**Existing working behavior must be preserved** unless the Change Request Pack (or equivalent prompt) **explicitly** authorizes changing it. Treat unrelated regressions as defects—not collateral damage from a narrow tweak.

## Reporting

Keep PR/agent summaries **concise**: what changed, migrations, **exact Docker Compose commands** run, follow-ups. See `AGENTS.md`.

## Documentation

Update `DELIVERY_LEDGER.md` / `MODULE_REGISTRY.md` / `OPEN_BACKLOG.md` when delivery status or scope meaningfully changes (human or agent).

## Phase AI-0 — Shared platform AI (OpenAI-first foundation)

- **`apps.platform_ai`** provides a **direct OpenAI** client boundary, **`PlatformAIError`** + **`AIErrorCode`**, correlation ids, and safe staff-facing vs admin diagnostic helpers. It is the **future migration target** for CDP / Course Audit / Advising AI calls; **Phase AI-0** initially did not rewire those modules.
- **Phase AI-1** introduced **`apps.platform_ai`** for CDP Builder AI review; **owner** and **approval** jobs use **`call_openai_chat_json`** with **v2** contracts, **`validate_*_review_v2`**, and **`render_*_review_v2_to_text`** for **`full_review_text`**, executed in **Celery** (after **AI-2C/AI-2D**, not in the HTTP thread). **Course Audit** AI migrated to **`platform_ai`** in **CA-AI-2B**. **Advising** AI migrated in **AI-7B** (see below). **The Observatory** remains on its dedicated client.
- **Phase AI-7B (Advising):** **`analyze_advising_profile_task`** still queues after transcript ZIP import (cards appear before AI completes). Outbound calls use **`apps.advising.ai_privacy`** — de-identified transcript evidence packets (academic rows kept; names/IDs/email/phone/DOB/filenames stripped). **`OPENAI_API_KEY`** + **`ADVISING_AI_MODEL`** / **`ADVISING_AI_TIMEOUT`** on **web** + **worker**; OpenRouter-style slugs containing **`/`** are rejected. AI is decision-support only; **`evaluation_engine`** / rule results remain authoritative. Staff status JSON must not include raw unredacted transcripts or admin diagnostics.
- **Phase AI-7C (Advising):** **`AdvisingAIJob`** rows trace each background profile analysis (queued/running/completed/failed) with **`correlation_id`**, safe **`privacy_summary_json`**, and scrubbed **`admin_diagnostic_json`** (no raw prompts/transcripts/PII). **`enqueue_profile_analysis_tasks`** creates one job per profile; the Celery task accepts optional **`job_id`** (profile-only callers still work). ZIP import remains non-blocking; the HTTP upload path does not call OpenAI. Status polling adds safe job fields only; admin diagnostics stay in Django admin.
- **Phase AI-2B** adds **`CDPAIReviewJob`** (queued/running/completed/failed/cancelled) plus **`apps.cdp_builder.ai_jobs`** helpers and **`run_cdp_ai_review_job`** in **`apps.cdp_builder.tasks`**. On **successful** **`APPROVAL_REVIEW`** job completion, the task creates a **`CDPAIApprovalReview`** row. **Owner** jobs do not create that log. **Advising** and **Observatory** are unchanged by AI-2B. **Course Audit** uses **`CourseAuditAIJob`** (**CA-AI-1**) + **`run_course_audit_ai_job`**; **CA-AI-2B/2C** run **`ai_review_v2_pipeline`** + **`ai_material_coverage`** via **`OPENAI_API_KEY`** on **`web`** + **`worker`**, **`COURSE_AUDIT_AI_MODEL`** / **`COURSE_AUDIT_AI_TIMEOUT`**, optional **`COURSE_AUDIT_AI_CHUNK_*`** caps for large bundles, JSON polling **`/course-audit/request/<pk>/ai-job/<job_id>/status/`** (admin diagnostics remain server-side only). **CA-AI-2C** adds deterministic chunking + chunk-map/reduce before checklist synthesis; excluded chunks are reported in **`pipeline_outputs_json`** limitations — review is not claimed for excluded material; **no OCR** (scanned PDFs remain a known gap). **CA-AI-2E** adds **`normalize_chunk_map_batch_output`** (catalog-grounded fallback **`evidence_references`**, no invented page/slide numbers) and merge-time **`Sources checked:`** on PC/CC evidence — **restart `worker`** after deploying Course Audit AI citation changes.
- **Phase AI-2C** switches the **owner/faculty** **`cdp_ai_review`** endpoint to **HTTP 202** + **`CDPAIReviewJob`** (`OWNER_REVIEW`) + **`run_cdp_ai_review_job.delay`**, with **`cdp_ai_review_job_status`** for JSON polling. The **browser request does not call OpenAI**; Celery continues if the tab closes. **No prompt redesign**, **no standards packs**, **no workflow/audit/visual redesign** in AI-2C.
- **Phase AI-2D** switches **`cdp_ai_approval_review`** (PC / superuser) to the same **202 + background job + polling** pattern, with **`cdp_ai_approval_review_job_status`**, **`workflow_task_id`** optionally passed from the approval task page, and **`CDPAIApprovalReview`** still created **only on successful job completion** by the worker. **Authorization** remains **`user_may_run_cdp_approval_ai_review`** (AI-0). **Workflow state transitions** are unchanged.
- **Phase AI-4A.1** documents **CDP AI Review v2** as **two** JSON contracts (creator vs approver) in **`docs/ai/CDP_AI_REVIEW_V2_SCHEMA.md`** and adds **`apps/cdp_builder/ai_review_v2_schema.py`** validators plus **`render_*_review_v2_to_text`** helpers.
- **Phase AI-4 (v2 final contracts):** **`OWNER_REVIEW`** and **`APPROVAL_REVIEW`** jobs both use **`call_openai_chat_json`** (no **`call_openai_chat_text`** on these paths), **`build_cdp_ai_creator_review_v2_messages`** / **`build_cdp_ai_approver_review_v2_messages`**, **`validate_creator_review_v2`** / **`validate_approver_review_v2`**, persist **`output_json`**, set **`full_review_text`** from the matching renderer, and map approver JSON into **`CDPAIApprovalReview`** (`quick_verdict`, `full_review`, `suggested_rejection_reasons`). Validation failures use **`AI_SCHEMA_VALIDATION_FAILED`** with safe staff copy. **No** standards packs, Observatory metrics, or workflow/audit redesign in this phase.
- **Phase AI-5A (v3 pipeline):** **`run_cdp_ai_review_v3_pipeline`** runs **five** staged **`call_openai_chat_json`** calls (theory rows → practical rows → assessment alignment → resources → creator/approver synthesis), stores a **`cdp_ai_review_v3_bundle`** in **`CDPAIReviewJob.output_json`**, and renders **`full_review_text`** from synthesis. Optional **`CDP_AI_REVIEW_MODEL`** / **`CDP_AI_REVIEW_TIMEOUT`** in settings (OpenAI model id only; slash-containing slugs fall back to **`PLATFORM_AI_MODEL`**).
- **Phase AI-5B (structured UI):** **`apps/cdp_builder/ai_review_v3_display.py`** builds staff-safe **`structured_display`** on completed job status JSON; **`cdp_edit.html`** and **`workflows/task_detail.html`** render v3 sections via partials + Alpine, with optional “full text review” for legacy/plain output. Status payloads still omit **`admin_diagnostic_json`**.
- **Phase AI-5C (golden standard + label polish):** **`docs/ai/CDP_AI_REVIEW_V3_GOLDEN_STANDARD.md`** locks acceptable creator/approver output (row-level evidence, no generic-only reviews). Checklist labels use **`checklist_key_to_label`** (CLO/GA/PC capitalization). **`tests/test_cdp_ai_review_v3_display.py`** guards structured sections and legacy fallback. **Do not** change v3 prompts, pipeline, Celery, workflows, or models when doing UI-only or documentation work in this phase.
- **Phase AI-6A (Observatory planning):** **`docs/ai/OBSERVATORY_CDP_AI_EVIDENCE_INTEGRATION_PLAN.md`** defines how **`CDPAIReviewJob`** v3 bundles become **Teaching & Learning** Observatory metrics (coverage-first, AI advisory). **No** runtime changes in AI-6A.
- **Phase AI-6B (Observatory CDP AI evidence):** **`apps/observatory/services/cdp_ai_evidence.py`** extracts aggregate signals from completed **`cdp_ai_review_v3_bundle`** jobs (latest per CDP + purpose). **`measurement.py`** adds **`tl_cdp_ai_v3_*`** metrics under **Teaching & Learning** only with **`readiness=evidence_signal`** and **`score=None`** so pillar performance is not inflated. **`rec_cdp_ai_review_count`** unchanged. All-time; no staff blame fields.
- **Phase AI-6C (Observatory leadership explanations):** **`apps/observatory/services/leadership_explainer.py`** + **Leadership readout** panel on **`/observatory/`**. Deterministic decision-support copy (score, coverage, confidence, CDP AI v3 signals, actions). **No** OpenAI, **no** scoring/formula changes, **no** staff blame fields.
- **Phase AI-6C.1 (readout polish):** Deduplicated executive copy, chip layout, role-safe **Evidence details** wording, **AI leadership brief** empty state — presentation/copy only.
- **Phase AI-6C.2 (snapshot JSON gating):** **`observatory_show_snapshot_json`** — raw Snapshot JSON visible to **superusers** only; leadership users keep readable Evidence details without JSON export.
- **Phase AI-6D (pillar overlay leadership):** Deterministic **Leadership interpretation** in planet overlays via **`build_pillar_leadership_explanations`** — CDP AI v3 signals on Teaching & Learning; weak-pillar guidance on Research/Industry/Innovation/Recognition.
- **Phase AI-6E (Observatory AI brief scope matching):** Persistence embeds **`snapshot_materialized_course_ids`** on frozen metric JSON (`persistence.freeze_observatory_snapshot`); **`apps/observatory/services/scan_ui.py`** shows persisted AI brief panels only when the frozen cohort matches the active constellation (no widening to unrelated global/other-scope runs); duplicate **POST** start is gated per scope. **No** scoring, prompts, workflows, Celery pipeline, or CDP AI metric changes.
- **Phase AI-6F (AI brief status & freshness):** Read-only **AI brief:** line near the leadership readout plus **observatory-ai-status** pills on constellation minis/parent; **`OBSERVATORY_AI_BRIEF_STALE_DAYS`** controls when a completed brief is labeled **stale**. No OpenAI, no Celery enqueue, no scoring/formula/workflow changes.
- **Phase AI-6G (superuser AI brief coverage manager):** **`OBSERVATORY_BULK_SCAN_LIMIT`** caps how many visible constellation **child** scopes can be queued per POST for **`run_observatory_analysis_pipeline`** when status is missing/stale/failed/partial (server-side constellation + status only). Leadership roles remain read-only for scans; no prompt/scoring/measurement/CDP metric/workflow changes.
- **Phase AI-6H (Observatory bulk scan audit):** Superuser bulk coverage-manager POSTs write aggregate **`AuditLog`** rows (**`OBSERVATORY_BULK_SCAN_QUEUED`** / **`NOOP`** / **`BLOCKED`**, entity **`ObservatoryBulkScan`**); **`OBSERVATORY_SCAN_STARTED`** still fires per enqueued run. Dashboard **`audit_display`** maps readable labels. No prompts, scoring, formulas, workflows, or Celery task types changed. **AI-6H.1:** audit payloads include **`skipped_duplicate_active_count`** for duplicate active cohort skips (distinct from ready/running/limit counts).
- **Phase AI-6I (Observatory visible-scope AI brief progress):** Superuser-only **AI brief coverage manager** includes a compact **Visible scope AI brief status** grid: one card per visible constellation **child** mini-scope (name, scope type, **`observatory_ai_brief_status_for_scope`** label/message, last-generated timestamp when known, existing **`observatory-ai-status--*`** badges). **Read-only** presentation on data already built for constellation minis (**`observatory_ai_brief_visible_scope_rows`**); **no** scan eligibility, queueing, prompts, OpenAI calls, Celery tasks, scoring, measurement formulas, workflows, or leadership exposure changes.
- **Phase AI-8A (Observatory Course Audit AI evidence):** **`apps/observatory/services/course_audit_ai_evidence.py`** → **`tl_course_audit_ai_*`** Teaching & Learning metrics (`readiness=evidence_signal`, `score=None`). **No** scoring, prompts, workflows, or Celery changes.
- **Phase AI-8B (Observatory advising aggregate evidence):** **`apps/observatory/services/advising_evidence.py`** → **`tl_advising_*`** aggregate metrics (counts/shares only; no student names, IDs, transcript text, or AI output JSON). **No** scoring, prompts, workflows, or OpenAI from Observatory.
- **Phase AI-8C (Observatory T&L evidence portfolio readout):** **`apps/observatory/services/teaching_learning_portfolio.py`** + **`templates/observatory/partials/teaching_learning_portfolio.html`** group CDP AI, Course Audit AI, and advising evidence into **Planning quality**, **Material delivery quality**, and **Student support risk** cards on **`/observatory/`**. Deterministic display only — **no** scoring, metrics, AI calls, workflows, Celery, or schema changes; **no** student-level data exposure.
- **The Observatory** keeps **`apps.observatory.services.ai_client`** unchanged until a later consolidation phase; Observatory prompts, scan POST behavior, and Celery tasks are **not** altered by AI-0/AI-1.
- **CDP approval AI** (`cdp_ai_approval_review`) permission was hardened in AI-0: only **superusers** or the assignee on an **active** `CDP_APPROVAL_SIGN` task for that document may invoke the endpoint (see `apps.cdp_builder.access.user_may_run_cdp_approval_ai_review`).
- **Environment:** optional **`PLATFORM_AI_MODEL`** / **`PLATFORM_AI_TIMEOUT`** (defaults align with `gpt-4o-mini` / 60s). **`OPENAI_API_KEY`** is shared with Observatory for CDP AI and Observatory.
- **CDP AI background jobs (AI-2C/2D)** require **Redis** (broker) and a **Celery worker** in addition to the `web` container. If only `web` is running, jobs stay **QUEUED** and OpenAI is never called. **`OPENAI_API_KEY`** must be present in **both** `web` and **`worker`** (use the same `.env` / `env_file` as in `docker-compose.yml`). **`apps.cdp_builder.apps.CdpBuilderConfig.ready`** imports **`apps.cdp_builder.tasks`** so workers **register** `run_cdp_ai_review_job` (otherwise Redis receives tasks that the worker **discards** as “unregistered” and jobs never leave **QUEUED**). After changing task modules, **`docker compose restart worker`**.
- **Local checks:** `docker compose ps` should list **`worker`** as running. Inspect worker logs: `docker compose logs worker -f`. To run a worker interactively (same image as Compose): `docker compose run --rm worker celery -A utascompanion worker -l INFO` (or `docker compose exec worker …` if the service is already up). The default Compose file defines a **`worker`** service (`celery -A utascompanion worker -l INFO`); start the full stack with `docker compose up` (or `docker compose up -d`) so **`db`**, **`redis`**, **`web`**, and **`worker`** are all healthy.
- **Advising** and **Course Audit** AI use **`OPENAI_API_KEY`** via **`apps.platform_ai`** (**AI-7B** / **CA-AI-2B**). **OpenRouter** env vars may remain for other legacy tooling but are not used by Advising AI after AI-7B. **`CDP_AI_REVIEW_MODEL`** remains OpenAI-only for CDP v3 jobs.

## Exam Moderation secure exam papers (EM-SEC-1)

- **At rest:** new exam paper uploads use **AES-256-GCM** (`apps/exam_moderation/secure_papers.py`) into private storage (`exam_moderation/secure_papers/…`), not public `MEDIA_URL` links.
- **Access keys:** high-entropy **shared package secret** is shown **once** to the lecturer; **never** stored in the database or audit log. The lecturer shares it manually with moderator and Program Coordinator (EM-SEC-4B).
- **Unlock:** moderators and Program Coordinators enter the shared key on the package unlock screen before view/download. **No superuser bypass** of key entry.
- **Approved export:** signed PDF export after **`MODERATION_APPROVED`** uses server-side storage wrapping (derived from **`SECRET_KEY`**) only for that export path—not a substitute for reviewer unlock during moderation.
- **Legacy:** existing plaintext **`Artifact`** exam papers keep working until replaced by a new encrypted upload.
- **Worker:** not required for EM-SEC-1 (Django request/response only).
- **Tests:** `tests/test_exam_moderation_secure_papers.py` plus targeted existing Exam Moderation tests.

## Exam Moderation final export and purge (EM-SEC-4C / EM-SEC-4E)

- **Upload model unchanged:** lecturers upload to **structured slots only**—Exam Paper Version 1, Version 2 (when enrollment rules require), and Answer Key. **No** generic ZIP upload or supporting-documents slot in this phase.
- **Final package:** after **`MODERATION_APPROVED`**, the system opens a **24-hour** download window (`final_export_available_until`) for the **lecturer (owner)** and **Head of Unit** (unit/course scope). The ZIP is **generated in memory** (streamed response)—not stored persistently.
- **Package contents:** stamped exam PDFs (where supported), answer key, ToS/moderation form DOCX when generators succeed, and **`MANIFEST.txt`** (no secrets or exam content).
- **Dual one-time download:** lecturer and HoU each download **once** within the window. **`select_for_update`** guards concurrent requests. Secure uploads purge **immediately after the second successful download** (`purged_reason=both_downloaded`).
- **Automatic expiry purge:** if the window passes without both downloads, secure uploads are **auto-purged** lazily (page load, download attempt) or via **`python manage.py purge_expired_exam_exports`** (idempotent scheduled cleanup—not manual staff purge). Audit **`EXAM_FINAL_EXPORT_EXPIRED`** once; purge audit **`EXAM_SECURE_UPLOADS_PURGED_AFTER_EXPIRY`** with `purged_reason=expired_window`.
- **No manual purge UI** in this phase; audit logs and workflow metadata are **retained**.
- **Legacy signed-PDF export:** blocked for requests with secure uploads; use final package instead. Non-secure legacy artifact requests keep the old route.
- **Handoff / deprecated UX cleanup:** **EM-SEC-4D** (complete)—in-app key handoff retired; `SecureExamPaperAccessGrant` and `SecureExamPaperKeyHandoff` models retained read-only for historical audit. Active model is `ExamModerationPackageSecret`.
- **Tests:** `tests/test_exam_moderation_final_export.py` plus regression suites for package secret, secure papers, workflow semantics, handoff retirement, and audit display.

## Exam Moderation legacy handoff retirement (EM-SEC-4D)

- **Retired:** in-app secure key handoff (EM-SEC-2)—pickup URL returns **410 Gone**; handoff UI templates removed from edit/review.
- **Active model:** shared **package secret** (EM-SEC-4B) + **final export/purge** (EM-SEC-4C) unchanged.
- **Historical data:** `SecureExamPaperAccessGrant` and `SecureExamPaperKeyHandoff` tables, migrations, and audit log entries are **retained** (admin read-only). Audit labels prefixed with “Legacy secure key handoff …”.
- **New uploads:** do not create grants or handoffs; `issue_pc_review_access_keys()` is a no-op.
- **Legacy grant-only requests:** lecturer banner prompts migration to shared package key; per-file legacy unlock still works until package secret is generated.
- **Tests:** `tests/test_exam_moderation_secure_key_handoff.py` (retirement assertions).

## Authentication security (AUTH-SEC-1 / AUTH-SEC-2)

- **AUTH-SEC-1:** `apps/auth_security` — login brute-force protection, password hashers/validators, safe `AuthSecurityEvent` rows. See `docs/security/AUTHENTICATION_SECURITY_MAP.md`.
- **AUTH-SEC-2:** optional **TOTP MFA** + recovery codes; encrypted TOTP secrets; hashed recovery codes; login step-up at `/accounts/login/mfa/`. MFA is **optional per user** by default (no global mandate in this phase).
- **AUTH-SEC-3:** staff discoverability (dashboard card, topbar), enhanced `/accounts/security/`, superuser read-only overview at `/accounts/security/overview/` (no new audit on page view).
- **AUTH-SEC-4:** email OTP infrastructure (`AuthEmailOTPChallenge`), optional login step-up, password reset by email; SMTP via `EMAIL_*` env vars only.
- **AUTH-SEC-4.1:** `get_email_otp_readiness()`, superuser SMTP test email, production env example; no secrets in UI/audit.
- **AUTH-SEC-5:** mandatory MFA via `AUTH_SECURITY_MFA_REQUIRED_FOR_*` env flags (defaults off); `mfa_policy.py`, `MandatoryMFAEnrollmentMiddleware`.
- **Tests:** `tests/test_auth_security.py`, `tests/test_auth_mfa.py`, `tests/test_auth_mfa_policy.py`, `tests/test_auth_security_overview.py`, `tests/test_auth_email_otp.py`, `tests/test_auth_email_otp_readiness.py`.
