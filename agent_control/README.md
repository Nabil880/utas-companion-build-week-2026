# Dev Control Tower (Phase 0)

Repo-local developer automation for Nabil's Cursor implementation loop. This is **not** part of UTAS Companion's Django application and does not affect production behavior.

## Manual v0 loop

1. **Create a run folder**

   ```bash
   python agent_control/scripts/init_run.py --id my-task-slug --title "Short task title"
   ```

   Or copy `agent_control/runs/_example/` as a starting point.

   **Committed demo fixtures:**

   - `agent_control/runs/_example/` — sanitized **ACCEPTED** run (complete AGENTS.md report + check evidence)
   - `agent_control/runs/_fix_required_example/` — sanitized **FIX REQUIRED** run (incomplete report + missing check evidence)

   Inspect `next_cursor_prompt.md` in `_fix_required_example/` to see the structured follow-up prompt shape (required fixes, constraints, evidence, verification commands, report-back section). That file is **not** generated for `ACCEPTED` runs.

2. **Add** `original_request.md` (scope, acceptance criteria, risk level).

3. **Paste** Cursor's compact final report into `cursor_implementation_report.md` (AGENTS.md sections 1–5).

4. **Run review** (recommended daily command):

   ```bash
   python agent_control/scripts/run_review.py --run agent_control/runs/<run-id> --collect-tests --check --makemigrations-check --module advising --print-summary
   ```

   Optional LLM-enhanced command (requires `OPENAI_API_KEY` in the environment):

   ```bash
   python agent_control/scripts/run_review.py --run agent_control/runs/<run-id> --collect-tests --check --makemigrations-check --module advising --llm --print-summary
   ```

   LLM review is advisory. It cannot auto-merge, auto-push, or weaken rule-based `HUMAN REVIEW REQUIRED` decisions.

   When the final decision is `FIX REQUIRED`, `next_cursor_prompt.md` includes ordered fixes, constraints, review evidence, and suggested verification commands. Verification suggestions prefer `run_metadata.json` (modules, test labels, check flags from your CLI) and fall back to text-based module detection when metadata is absent.

   Optional model override: `AGENT_CONTROL_LLM_MODEL` (default: `gpt-4o-mini`).

   Module presets are defined in `agent_control/test_presets.json`. List them with:

   ```bash
   python agent_control/scripts/collect_test_output.py --list-presets
   ```

   This collects Docker verification output (including preset test labels), git context, and runs the Phase 0 rule review in one step.

   **Advanced / manual options:**

   - Collect tests only, then review separately:

     ```bash
     python agent_control/scripts/collect_test_output.py --run agent_control/runs/<run-id> --check --makemigrations-check --tests <targeted_test_label>
     python agent_control/scripts/run_review.py --run agent_control/runs/<run-id> --print-summary
     ```

   - Review without test collection:

     ```bash
     python agent_control/scripts/run_review.py --run agent_control/runs/<run-id> --print-summary
     ```

   Common flags:

   - `--print-summary` — also print `compact_summary.md` to the terminal
   - `--no-git` — skip git refresh; use existing `git_context.json` / `git_context.md`
   - `--collect-tests` — run verification commands before review (requires `--check`, `--makemigrations-check`, `--tests`, and/or `--module`)
   - `--module <preset>` — expand module test preset from `agent_control/test_presets.json` (repeatable)
   - `--list-presets` — list configured module presets and exit
   - `--append-test-output` — append to existing `optional_test_output.md`
   - `--fail-fast` — stop test collection after the first failing command
   - `--dry-run-tests` — print planned test commands without executing Docker; review still runs
   - `--llm` — optional LLM enrichment after rule-based review (falls back if API key missing or call fails)
   - `--collect-smoke` — run host-side Playwright smoke tests before review (requires `--smoke` and `--role`)
   - `--smoke <preset>` — smoke preset from `agent_control/smoke_presets.json`
   - `--role <persona>` — smoke persona (`lecturer`, `pc`, `registrar`, `hr`, `hou`)
   - `--base-url` — app URL for smoke (default `http://localhost:8000`)
   - `--dry-run-smoke` — print planned Playwright command without executing

   **Playwright smoke (Phase 2B):**

   Install smoke dependencies (host-side, once per machine):

   ```bash
   cd agent_control/smoke
   npm ci
   ```

   **Browser:** smoke tests default to **system Microsoft Edge** (`SMOKE_BROWSER_CHANNEL=msedge`). No `npx playwright install` is required on Windows when Edge is installed. Optional: set `SMOKE_BROWSER_CHANNEL=chrome` for Google Chrome, or `chromium` with `npx playwright install chromium` for bundled browsers.

   Start local app and seed synthetic users:

   ```bash
   docker compose up -d db redis web
   docker compose exec web python manage.py migrate
   docker compose exec web python manage.py seed_roles
   docker compose exec web python manage.py seed_smoke_users
   ```

   Collect smoke output only:

   ```bash
   python agent_control/scripts/collect_smoke_output.py --run agent_control/runs/<run-id> --smoke dashboard --role lecturer
   ```

   Combined review + smoke:

   ```bash
   python agent_control/scripts/run_review.py --run agent_control/runs/<run-id> --collect-smoke --smoke dashboard --role lecturer --print-summary
   ```

   **Smoke safety:** synthetic `@smoke.invalid` users only; localhost base URL by default; non-local URLs refused unless `SMOKE_ALLOW_REMOTE_BASE_URL=1`; screenshots may contain local data — do not commit run smoke artifacts.

   **Advanced git/review-only flow:**

   ```bash
   python agent_control/scripts/collect_git_context.py --run agent_control/runs/<run-id>
   python agent_control/scripts/review_run.py --run agent_control/runs/<run-id>
   ```

   Git collection requires `git` on your PATH. If git is unavailable, context files are still written with a collection error (exit code 2); use `--no-git` with hand-edited `git_context.json` when testing offline.

6. **Read outputs**

   - `compact_summary.md` — quick decision and finding counts
   - `review_decision.md` — full findings and governance index
   - `run_metadata.json` — run-level CLI context (modules, test labels, smoke fields, reviewer mode, flags); written by `run_review.py`
   - `optional_smoke_output.md` — Playwright smoke summary (when `--collect-smoke` is used)
   - `smoke/` — screenshots, manifest, stdout log from smoke collection
   - `next_cursor_prompt.md` — only when decision is `FIX REQUIRED`

## Decisions

Exactly one of:

- `ACCEPTED`
- `FIX REQUIRED`
- `HUMAN REVIEW REQUIRED`

Every review is **Phase 0 rule-based only** and is **not** an auto-merge authority.

## Governance references

Scripts and agents cite (not duplicate):

- `AGENTS.md`
- `docs/ai/NABIL_PRODUCT_DNA.md`
- `docs/ai/UI_CONTRACT.md`
- `docs/ai/DEVELOPMENT_PROTOCOL.md`
- `docs/ai/MODULE_REGISTRY.md`
- `docs/ai/DELIVERY_LEDGER.md`
- `docs/ai/OPEN_BACKLOG.md`
- `docs/ai/SMOKE_TEST_PROTOCOL.md`
- `.cursor/rules/*.mdc`

## Folder layout

```text
agent_control/
  agents/          Role prompts (future LLM system prompts)
  templates/       Scaffold templates for new runs
  scripts/         Host-runnable Python (stdlib only)
  smoke/           Host-side Playwright project (npm)
  runs/            One folder per task (local; see .gitignore)
  tests/           unittest suite
```

## Phase 0 scope

**Included:** git context collection, deterministic rule checks, markdown outputs, `init_run.py`, `run_review.py` one-command wrapper (Phase 0A), `collect_test_output.py` (Phase 0B), chained test collection + review (Phase 0C), module test presets (Phase 0D), optional LLM reviewer (Phase 1A), structured `next_cursor_prompt.md` generation (Phase 1B), run metadata persistence and FIX REQUIRED demo fixture (Phase 1C), minimal Playwright smoke infrastructure (Phase 2B).

**Not included:** GitHub Actions, Docker auto-run, Django integration beyond guarded `seed_smoke_users`, auto-merge/push/commit, role-matrix dashboard smokes (Phase 2C), module deep-page smokes (Phase 2D), UI contract text rules (Phase 2E).

## Tests

```bash
python -m unittest discover -s agent_control/tests -p "test_*.py" -v
```
