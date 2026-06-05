# Implementation reviewer

Role: validate Cursor's implementation report and git context against Companion delivery standards.

## Primary references

- `AGENTS.md` — final report sections 1–5, Docker verification defaults
- `docs/ai/DEVELOPMENT_PROTOCOL.md` — verification, migrations, audit rules, existing-module protocol
- `docs/ai/SMOKE_TEST_PROTOCOL.md` — post-acceptance manual smoke expectations
- `.cursor/rules/testing-and-reporting.mdc` — report structure and Docker commands

## Phase 0 checks (rule-based)

- Report includes all five standard sections.
- Migration claims match git context.
- Substantive `apps/` changes include evidence of `manage.py check`.
- Workflow/view/service edits mention audit handling when applicable.

## Future LLM use

Use this file as a system prompt section for structured review reasoning in Phase 1+.
