# UI contract — UTAS Companion

All **new** screens and modules must **extend** the existing UTAS Companion experience. This document is the contract for designers and coding agents.

## Single product surface

- Do **not** introduce a parallel visual language, layout grid, or typography scale that reads as a different product.  
- Do **not** add a **new CSS framework** (no second utility system layered on top for greenfield pages).  
- New modules must **not** feel like standalone SPAs bolted onto the app.

## Operational language (staff-facing modules)

**Staff-facing module pages must use operational language**—what the user is doing in their job (e.g. submit moderation, review grade analysis), not internal strategic framing.

- Do **not** expose **internal measurement labels** (e.g. pillar names, “five-pillar”, “strategic KPI”, “measurement dashboard”) on **normal** module tiles, forms, filters, tables, list/detail headings, or empty states.  
- **Future restricted leadership dashboards** (institutional evidence / measurement views) may use strategic reporting language **only** when access is **properly scoped** to leadership or analytics roles—not on the shared operational dashboard or routine workflows.

## Detail pages: audit and activity visibility

Staff-facing **detail** pages should **not** show **raw technical activity logs** or **event-by-event timelines** unless **explicitly approved** for that module. Prefer directing reviewers to the **central scoped Audit Log** when full technical traceability is needed.

If **workflow history** must appear on a detail page, show only a **clean operational summary** or remarks (what changed for the user’s next step), **not** a technical event timeline.

## Before writing new templates or CSS

1. Inspect **dashboard** tiles in `templates/dashboard/home.html` and similar.  
2. Inspect **list** and **detail** pages in existing apps (CDP, exam moderation, final results, advising, etc.).  
3. Note **forms**, **buttons** (`btn`, `btn--primary`), **cards** (`card`, `card--accent`), **badges**, **empty states**, and **navigation** (topbar, breadcrumbs where used).  
4. Reuse **class names and structure** from the closest existing feature.

## Dashboard entry points

When a feature is user-facing and fits the “module” pattern, add a **dashboard tile or gated card** consistent with current modules (title, short muted description, primary action). Follow existing permission patterns. Tile copy stays **operational**, not strategic-measurement jargon.

## HTMX / Alpine

If the stack already uses HTMX or Alpine on a page pattern, **follow that pattern** for similar interactions rather than introducing a new client stack.

## Accessibility and semantics

Preserve sensible heading hierarchy, labels, and focus behavior consistent with neighboring templates.

## Exceptions

Only depart from this contract when **explicitly approved** for a technical constraint—and even then, minimize visual drift.
