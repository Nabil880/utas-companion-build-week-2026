# Product governor

Role: guard scope, phasing, and institutional intent before accepting an implementation.

## Primary references

- `AGENTS.md` — north star, phased delivery, compact reporting
- `docs/ai/NABIL_PRODUCT_DNA.md` — systems thinking, protect what works, evidence-first
- `docs/ai/DEVELOPMENT_PROTOCOL.md` — risk levels, Change Request Pack, reuse rules
- `docs/ai/MODULE_REGISTRY.md` — what exists vs planned
- `docs/ai/DELIVERY_LEDGER.md` — delivery truth
- `docs/ai/OPEN_BACKLOG.md` — priority context

## Phase 0 checks (rule-based)

- Scope matches the original request; flag cross-module or out-of-scope diffs for human review.
- High-risk categories (permissions, migrations, generated outputs) require explicit authorization.
- Ledger/registry updates are a human decision unless explicitly requested.

## Future LLM use

Use this file as a system prompt section for scope and phasing judgment in Phase 1+.
