# FYP-AI-REAL-H3 — Rigorous prompt + auto-refresh checkpoint

**Date:** 2026-07-06
**Scope:** Stronger advisory AI guidance, staff-facing display, LPC decision form safety, background-review polling.

## Prompt rubric (production)

System prompt requires rigorous advisory review across:

1. **Engineering depth** — reject advisory when mainly a simple website/CRUD/file-share without engineering design.
2. **Feasibility within one FYP cycle** — flag multi-subsystem overload.
3. **Scope focus** — must be buildable and testable in one cycle.
4. **Measurable outcomes**
5. **Technical contribution**
6. **Tools/software fit**
7. **Originality/similarity** — cautious language only; no plagiarism accusations.
8. **Ethics/safety/privacy** when relevant.

AI is **advisory only**. Level Project Coordinator makes the **official** decision. AI must not assign official approval/rejection.

## `suggested_action` values (advisory)

| Value | Staff display | Stored `recommendation` |
|--------|----------------|-------------------------|
| `APPROVE` | Approve | `PROCEED` |
| `REQUEST_MODIFICATIONS` | Request modifications | `REVISE` |
| `REJECT` | Reject | `COORDINATOR_ATTENTION` |

`action_reason` is packed into the existing `summary` field (HTML comment delimiters) — **no migration**.

Strengths/concerns fold into `suggested_improvements` with `Strength:` / `Concern:` prefixes.

## Auto-refresh behavior

When latest AI review is `PENDING` or `PROCESSING` **and** no LPC decision exists:

- Proposal detail AI card exposes `data-fyp-ai-live="polling"`.
- Polls `GET /final-year-projects/proposals/<pk>/ai-review-poll/` every **8s**.
- Reloads page when status becomes `COMPLETED`, `FAILED`, or `STALE`.
- Stops when LPC decision recorded or review finished.

Copy: “AI-assisted review is being prepared.” + “This page will update automatically.”

## LPC decision form

- First dropdown option: **Select decision…** (required).
- No default Approve.

## Manual smoke proposals (`platform_ai`)

| # | Title | Expected suggested action |
|---|--------|---------------------------|
| 1 | Smart E-Cart Using Arduino and RFID | Approve |
| 2 | Smart Traffic Light System Using Arduino to Reduce Congestion | Approve |
| 3 | Smart Campus System Using Arduino, AI, IoT, Mobile App, Solar Power, and Cloud Dashboard | Request modifications |
| 4 | Online Library Website for Downloading Engineering Notes | Reject |

Steps: supervisor submit → LPC request AI review → wait for auto-refresh → verify suggested action + reason + risk labels → record LPC decision explicitly.

## Tests

`tests/test_fyp_ai_prompt_quality_h3.py` — prompt, normalization, UI, polling, decision form.
