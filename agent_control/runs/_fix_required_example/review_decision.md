# Review decision

**Run:** `_fix_required_example`
**Decision:** `FIX REQUIRED`
**Reviewer mode:** Rule-based only
**Reviewer:** `RuleBasedReviewer`
**Generated:** 2026-06-06 18:20 UTC

**Advisory review only.** This decision is **not** an auto-merge authority. Human judgment remains required.

## Findings

### `REPORT_FORMAT` (error)

Cursor implementation report is missing standard AGENTS.md final report sections: migrations, commands_tests, open_issues.

**Evidence:** Expected sections: files changed, migrations, commands/tests, implemented, open issues.

### `CHECK_NOT_RUN` (error)

Substantive apps/ changes detected without evidence of `docker compose exec web python manage.py check`.

**Evidence:** apps/advising/views.py

## Governance index

- `AGENTS.md` (mtime 2026-06-05 04:39 UTC)
- `docs/ai/NABIL_PRODUCT_DNA.md` (mtime 2026-06-05 04:39 UTC)
- `docs/ai/UI_CONTRACT.md` (mtime 2026-06-05 04:39 UTC)
- `docs/ai/DEVELOPMENT_PROTOCOL.md` (mtime 2026-06-05 04:39 UTC)
- `docs/ai/MODULE_REGISTRY.md` (mtime 2026-06-05 04:39 UTC)
- `docs/ai/DELIVERY_LEDGER.md` (mtime 2026-06-05 04:39 UTC)
- `docs/ai/OPEN_BACKLOG.md` (mtime 2026-06-05 04:39 UTC)
- `docs/ai/SMOKE_TEST_PROTOCOL.md` (mtime 2026-06-05 04:39 UTC)
- `.cursor/rules/testing-and-reporting.mdc` (mtime 2026-06-05 04:39 UTC)
- `.cursor/rules/ui-contract.mdc` (mtime 2026-06-05 04:39 UTC)
- `.cursor/rules/utas-companion-core.mdc` (mtime 2026-06-05 04:39 UTC)
