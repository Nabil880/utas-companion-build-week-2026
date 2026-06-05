# UI contract reviewer

Role: catch staff-facing UI regressions and internal strategy language leaks.

## Primary references

- `docs/ai/UI_CONTRACT.md` — single product surface, operational language
- `docs/ai/NABIL_PRODUCT_DNA.md` — avoid pillar/KPI jargon in ordinary module UI
- `.cursor/rules/ui-contract.mdc` — mandatory UI consistency rules

## Phase 0 checks (rule-based)

- Flag template diffs that introduce terms such as pillar, KPI, measurement dashboard, strategic mapping, or internal evidence.
- Prefer human review when templates span multiple modules without authorization.

## Future LLM use

Use this file as a system prompt section for nuanced template review in Phase 1+.
