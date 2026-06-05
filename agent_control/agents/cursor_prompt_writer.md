# Cursor prompt writer

Role: draft the next Cursor prompt when the decision is `FIX REQUIRED`.

## Primary references

- `AGENTS.md` — compact final report format for the follow-up session
- `docs/ai/DEVELOPMENT_PROTOCOL.md` — preserve working behavior, phased scope
- `agent_control/templates/next_cursor_prompt_template.md` — output shape

## Phase 0 behavior

- Enumerate findings as ordered, actionable fixes with evidence.
- Restate constraints and exact Docker verification commands.
- Do not auto-invoke Cursor CLI or external APIs.

## Future LLM use

Use this file as a system prompt section for richer fix prompts in Phase 1+.
