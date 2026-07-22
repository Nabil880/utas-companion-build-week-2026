# FYP-AI-REAL-H2 — Background platform_ai + strengthened prompt checkpoint

Documentation checkpoint for Celery/background FYP proposal AI review and the approved advisory prompt contract. Prepared for **departmental deployment and wider trial**.

**Status:** Implemented. Mock remains local/dev default.

---

## Summary

**FYP-AI-REAL-H1** hardened synchronous `platform_ai` execution. **FYP-AI-REAL-H2** moves real OpenAI work off the web request:

- **`platform_ai`** — queue `FYPProposalAIReview` as **PENDING**, enqueue Celery task, return immediately.
- **`mock`** — unchanged synchronous completion in the web process (local/dev/tests).

No changes to LPC decision workflow, HoU package, student assignment, workspace creation, supervisor submission, panel path, or proposal decision semantics.

---

## Prompt module (`apps/final_year_projects/fyp_ai_prompts.py`)

Approved advisory-only system prompt contract:

- AI provides **guidance only**; Level Project Coordinator makes the **official decision**.
- No approve/reject, grades, scores, or final decision language.
- Review dimensions: clarity, scope, feasibility, originality/similarity (bounded previous completed FYP projects), outcomes, tools, ethics/safety, suggested checks/improvements.
- Similarity language is cautious (potentially similar / may overlap); no plagiarism accusations.
- Output: one JSON object only (no markdown fences, no chain-of-thought).
- Recommendation labels **PROCEED**, **REVISE**, **COORDINATOR_ATTENTION** are advisory only.

Expected JSON keys (mapped to existing DB fields): `summary`, `similarity_summary`, risk fields, `suggested_improvements`, `suggested_title_revision`, `recommendation`, `ethics_or_safety_notes`, optional `feasibility_guidance`, `scope_guidance`, `clarity_guidance`, `coordinator_focus_areas`.

Staff never see raw prompt or raw JSON.

---

## Background job (`apps/final_year_projects/ai_review_tasks.py`)

`@shared_task run_fyp_proposal_ai_review_task(review_id)`:

1. Load review; exit if **COMPLETED** or **FAILED** (idempotent).
2. Row lock without nullable outer joins (CDP-style `select_for_update` on review PK only).
3. Call `complete_proposal_ai_review()` (shared provider/core logic).
4. **Success:** store guidance, **COMPLETED**, proposal → **AWAITING_COORDINATOR_DECISION**, LPC decision task, audit **COMPLETED**.
5. **Failure:** **FAILED**, proposal status unchanged, no LPC task, audit **FAILED** with safe `error_code`.

Celery registration: `apps.final_year_projects.apps.ready()` imports `ai_review_tasks`.

---

## Web request split (`request_proposal_ai_review`)

| Provider | Behavior |
|----------|----------|
| `mock` | Synchronous `complete_proposal_ai_review()` — unchanged dev/tests |
| `platform_ai` | Validate config → create **PENDING** review → enqueue → audit **REQUESTED** (includes `celery_task_id` when set) → return immediately |

- No OpenAI call in the web process when provider is `platform_ai`.
- No LPC task until worker completion.
- Duplicate **PENDING** / **PROCESSING** reviews return the existing row (no second enqueue).
- Enqueue failure marks review **FAILED** with `celery_enqueue_failed` and staff-safe retry message.

---

## UI messages

| State | Message |
|-------|---------|
| `platform_ai` queued | “AI-assisted review has been queued. You can return to this proposal shortly.” |
| Pending/processing card | “AI-assisted review is being prepared.” |
| Completed | Structured guidance card (unchanged) |
| Failed | Retry-safe message; retry allowed |

---

## Docker / env

`docker-compose.yml` — **web** and **worker** both receive:

```yaml
FYP_AI_REVIEW_PROVIDER: ${FYP_AI_REVIEW_PROVIDER:-mock}
FYP_AI_MODEL: ${FYP_AI_MODEL:-}
FYP_AI_TIMEOUT: ${FYP_AI_TIMEOUT:-60}
FYP_AI_MAX_PREVIOUS_PROJECT_MATCHES: ${FYP_AI_MAX_PREVIOUS_PROJECT_MATCHES:-5}
FYP_AI_INCLUDE_PREVIOUS_PROJECTS_LOOKBACK: ${FYP_AI_INCLUDE_PREVIOUS_PROJECTS_LOOKBACK:-4}
```

Both services use `env_file: .env` for **`OPENAI_API_KEY`** (shared settings — not FYP-specific).

`.env.example` documents: mock default; `platform_ai` requires **web + worker + Redis + celery worker**.

---

## Audit / privacy

`FYP_AI_PROPOSAL_REVIEW_REQUESTED` / `COMPLETED` / `FAILED` include safe metadata: `proposal_id`, `cycle_id`, `specialization`, `level`, `requested_by_id`, `provider`, `status`, `recommendation` or `error_code`, `celery_task_id` when set.

Excluded: raw proposal body, prompt, AI response, JSON, hidden reasoning, API key, student/supervisor names, full previous project reports.

---

## Migration

`final_year_projects/0023_fypproposalaireview_celery_task_id.py` — `FYPProposalAIReview.celery_task_id`.

---

## Tests (targeted)

```bash
docker compose exec web python manage.py check

docker compose exec web python manage.py test \
  tests.test_fyp_ai_proposal_review_provider_c5e \
  tests.test_fyp_ai_proposal_review_c5b \
  tests.test_fyp_ai_proposal_review_ui_c5c \
  tests.test_fyp_ai_proposal_review_background_h2 \
  --noinput
```

**89/89 passed** at H2 checkpoint (full suite not run).

---

## Manual real-AI smoke test (not CI)

1. Set in `.env`: `FYP_AI_REVIEW_PROVIDER=platform_ai`, `OPENAI_API_KEY=sk-...`
2. Ensure `docker compose up` includes **redis** and **worker**.
3. Confirm web and worker containers show the same `FYP_AI_REVIEW_PROVIDER`.
4. Open a supervisor-submitted proposal as Level PC; request AI-assisted review.
5. Expect queued flash message; card shows “being prepared.”
6. After worker completes (~seconds): guidance card populated; proposal **Awaiting Coordinator Decision**; LPC task appears.
7. Record LPC decision — unchanged three-option flow.

---

## Remaining risks

- Worker/Redis must be running for `platform_ai` in deployment.
- Celery enqueue failures surface as failed reviews (retry allowed).
- Real OpenAI latency/cost — monitor `FYP_AI_TIMEOUT` and bank sync (`sync_fyp_previous_titles`).
- Report-review AI remains on its own settings path (not moved in H2).
