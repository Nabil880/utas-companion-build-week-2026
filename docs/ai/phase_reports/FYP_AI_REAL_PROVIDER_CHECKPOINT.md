# FYP-AI-REAL-H1 — Real platform_ai provider enablement checkpoint

Documentation checkpoint for production enablement and hardening of the existing FYP **`platform_ai`** proposal review path. Prepared for **departmental deployment and wider trial**.

**Status:** Implemented. Mock remains local/dev default.

---

## Summary

Phase **C5E** already integrated `apps.platform_ai.client.call_openai_chat_json` for FYP proposal review. **FYP-AI-REAL-H1** hardens configuration, audit/privacy, output normalization, and staff UI—without changing LPC decisions, HoU package, student assignment, workspace creation, proposal statuses, or supervisor submission.

---

## Provider configuration

| Setting | Default | Notes |
|---------|---------|-------|
| `FYP_AI_REVIEW_PROVIDER` | `mock` | Set to `platform_ai` for real guidance |
| `OPENAI_API_KEY` | — | **Required** when provider is `platform_ai` |
| `FYP_AI_MODEL` | `PLATFORM_AI_MODEL` | Optional override |
| `FYP_AI_TIMEOUT` | `PLATFORM_AI_TIMEOUT` (60) | Optional override |
| `FYP_AI_MAX_PREVIOUS_PROJECT_MATCHES` | 5 | Bounded bank matches in prompt |
| `FYP_AI_INCLUDE_PREVIOUS_PROJECTS_LOOKBACK` | 4 | Spring/Fall FYP semesters |

**Behavior:**

- **`mock`** — unchanged deterministic advisory guidance for local/dev.
- **`platform_ai`** — `validate_fyp_ai_provider_ready()` requires `OPENAI_API_KEY` **before** any HTTP call; missing key raises a retry-safe staff error.
- **Invalid provider** (e.g. `openrouter`) — `FYPProviderConfigurationError`; **does not** silently fall back to mock.
- Settings preserve the raw env value; validation is in `ai_review_provider.configured_fyp_ai_provider()`.

---

## Runtime flow (unchanged semantics)

```
request_proposal_ai_review()
  → validate_fyp_ai_provider_ready()
  → FYPProposalAIReview(PENDING) + audit REQUESTED
  → complete_proposal_ai_review()
      → mock or platform_ai (synchronous)
      → COMPLETED → AWAITING_COORDINATOR_DECISION + LPC task
      → FAILED → proposal status unchanged, no LPC task
```

AI remains **advisory only** — never sets `COORDINATOR_APPROVED` / `COORDINATOR_REJECTED`.

---

## Output contract

Uses existing **`FYPProposalAIReview`** fields (no migration).

Optional provider JSON keys folded into staff-facing text via `normalize_provider_output()`:

- `feasibility_guidance`, `scope_guidance`, `clarity_guidance` → appended to `summary`
- `coordinator_focus_areas` → prepended to `suggested_improvements`

`ethics_or_safety_notes` rendered on the AI guidance card when present.

---

## Similarity / privacy

Unchanged hybrid model:

- Rule-based `find_similar_previous_titles()` (token overlap, 4-semester lookback, top 5 matches)
- Bounded `previous_completed_projects` in prompt (title, specialization, level, semester, similarity label, reason snippet only)
- No student names, supervisor names, full reports, or raw audit data in prompts or audit payloads

---

## Audit payloads

`FYP_AI_PROPOSAL_REVIEW_REQUESTED` / `COMPLETED` / `FAILED` include:

- `proposal_id`, `cycle_id`, `specialization`, `level`, `requested_by_id`, `provider`, `status`
- `recommendation` (completed) or `error_code` (failed)

Excluded: raw proposal body, prompts, model JSON, correlation IDs.

---

## UI

- AI guidance card: ethics/safety notes when present; advisory copy unchanged.
- Proposal list cards: hide AI/coordinator review lines for **Draft** proposals.

---

## Tests (targeted)

```bash
docker compose exec web python manage.py check
docker compose exec web python manage.py test \
  tests.test_fyp_ai_proposal_review_provider_c5e \
  tests.test_fyp_ai_proposal_review_c5b \
  tests.test_fyp_ai_proposal_review_ui_c5c \
  --noinput
```

---

## Trial enablement

1. Set `FYP_AI_REVIEW_PROVIDER=platform_ai` on **web** and **worker** services.
2. Set `OPENAI_API_KEY` in **`.env`** (shared by web + worker via `env_file`).
3. Ensure **Redis** and **celery worker** are running (`docker compose up web worker redis db`).
4. Keep `FYP_ENABLE_AI_PROPOSAL_REVIEW=1` and `FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW=1`.
5. Verify one proposal end-to-end: request AI → queued → worker completes → guidance → LPC decision.

**Note:** H1 described synchronous execution; **H2** moved `platform_ai` to background. Mock remains synchronous.

---

## Remaining risks

- **`platform_ai` requires worker + Redis** — web alone is insufficient after H2.
- OpenAI latency handled off-request; monitor `FYP_AI_TIMEOUT` and worker health.
- Sparse previous-projects bank weakens similarity context — run `sync_fyp_previous_titles` as needed.
- Real OpenAI smoke tests are **manual**, not CI.
