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

   **Advanced git/review-only flow:**

   ```bash
   python agent_control/scripts/collect_git_context.py --run agent_control/runs/<run-id>
   python agent_control/scripts/review_run.py --run agent_control/runs/<run-id>
   ```

   Git collection requires `git` on your PATH. If git is unavailable, context files are still written with a collection error (exit code 2); use `--no-git` with hand-edited `git_context.json` when testing offline.

6. **Read outputs**

   - `compact_summary.md` — quick decision and finding counts
   - `review_decision.md` — full findings and governance index
   - `run_metadata.json` — run-level CLI context (modules, test labels, reviewer mode, flags); written by `run_review.py`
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
  runs/            One folder per task (local; see .gitignore)
  tests/           unittest suite
```

## Phase 0 scope

**Included:** git context collection, deterministic rule checks, markdown outputs, `init_run.py`, `run_review.py` one-command wrapper (Phase 0A), `collect_test_output.py` (Phase 0B), chained test collection + review (Phase 0C), module test presets (Phase 0D), optional LLM reviewer (Phase 1A), structured `next_cursor_prompt.md` generation (Phase 1B), run metadata persistence and FIX REQUIRED demo fixture (Phase 1C).

**Not included:** OpenAI Python SDK dependency (uses existing `requests`), Playwright, GitHub Actions, Docker auto-run, Django integration, auto-merge/push/commit.

## Tests

```bash
python -m unittest discover -s agent_control/tests -p "test_*.py" -v
```
