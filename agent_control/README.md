# Dev Control Tower (Phase 0)

Repo-local developer automation for Nabil's Cursor implementation loop. This is **not** part of UTAS Companion's Django application and does not affect production behavior.

## Manual v0 loop

1. **Create a run folder**

   ```bash
   python agent_control/scripts/init_run.py --id my-task-slug --title "Short task title"
   ```

   Or copy `agent_control/runs/_example/` as a starting point.

2. **Add** `original_request.md` (scope, acceptance criteria, risk level).

3. **Paste** Cursor's compact final report into `cursor_implementation_report.md` (AGENTS.md sections 1–5).

4. **Collect verification output** (optional but recommended when `apps/` changed):

   ```bash
   python agent_control/scripts/collect_test_output.py --run agent_control/runs/<run-id> --check --makemigrations-check --tests <targeted_test_label>
   ```

   Or paste Docker/test output into `optional_test_output.md` manually.

5. **Run review** (recommended daily command):

   ```bash
   python agent_control/scripts/run_review.py --run agent_control/runs/<run-id> --print-summary
   ```

   This collects git context and runs the Phase 0 rule review in one step.

   Options:

   - `--print-summary` — also print `compact_summary.md` to the terminal
   - `--no-git` — skip git refresh; use existing `git_context.json` / `git_context.md`

   **Advanced / manual two-step flow** (same outputs):

   ```bash
   python agent_control/scripts/collect_git_context.py --run agent_control/runs/<run-id>
   python agent_control/scripts/review_run.py --run agent_control/runs/<run-id>
   ```

   Git collection requires `git` on your PATH. If git is unavailable, context files are still written with a collection error (exit code 2); use `--no-git` with hand-edited `git_context.json` when testing offline.

6. **Read outputs**

   - `compact_summary.md` — quick decision and finding counts
   - `review_decision.md` — full findings and governance index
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

**Included:** git context collection, deterministic rule checks, markdown outputs, `init_run.py`, `run_review.py` one-command wrapper (Phase 0A), `collect_test_output.py` Docker verification collector (Phase 0B).

**Not included:** OpenAI/LLM calls, Cursor CLI, Playwright, GitHub Actions, Docker auto-run, Django integration.

## Tests

```bash
python -m unittest discover -s agent_control/tests -p "test_*.py" -v
```
