# Nabil’s product DNA — UTAS Companion

This note captures how product decisions are framed for Companion so future agents align with the same mental model.

## Systems thinking

Features are judged as parts of a **system**: data flows, roles, evidence, auditability, and how staff actually work across semesters. One-off screens that do not connect to evidence or reporting are suspect.

## Institutional value

The goal is **durable institutional value**: traceability, fairness in process, defendable records, and insight for leadership—not novelty or “demo ware.”

## Pillars are the strategy map (internal)

The **five strategic pillars** (Teaching & Learning Quality; Research & Knowledge Production; Industry & Employability; Innovation & Entrepreneurship; Recognition & External Visibility) are how UTAS frames outcomes for **planning and measurement**. That model should **remain internal** to architecture, docs, and restricted reporting—it must **not** be casually exposed in everyday staff interfaces.

Companion modules should **explicitly support** one or more pillars at the **design / data** level and feed **evidence and metrics** where appropriate, without turning general UX into a strategy seminar.

## Ordinary user experience

**Ordinary users** should experience **practical workflows**—courses, approvals, moderation, advising, deadlines—not strategic measurement language. Labels should read like the job they are doing (e.g. “Course Grade Analysis”, “Exam moderation”), not like institutional KPI framing.

## Avoid in normal module UI (unless explicitly requested)

Do **not** show visible copy such as **“pillar”**, **“five-pillar”**, **“measurement dashboard”**, **“strategic KPI”**, or similar **strategic reporting** wording on tiles, forms, filters, tables, nav, or detail pages for typical staff. A **future restricted leadership / evidence dashboard** may use richer reporting language only under proper access control.

## Evidence-first pattern

Preferred mental model for builders (internal):

**Activity → Evidence → Pillar → Metric → Dashboard**

If a workflow does not produce storable evidence or measurable signals, question whether it belongs in Companion or needs redesign. This chain informs **design**, not necessarily **on-screen vocabulary** for all roles.

## Central audit evidence (scoped Audit Log)

Nabil expects **audit evidence to be centralized** in the **scoped Audit Log** available from the dashboard, using the same project patterns as existing modules—not scattered ad hoc across module-only widgets.

He does **not** want **raw activity timelines** repeated inside **every** module detail page by default. **Operational pages** should stay **clean and focused**: status, remarks, required actions, artifacts, downloads, and the record itself; full traceability belongs in the **central Audit Log** unless a prompt explicitly calls for an in-page technical timeline.

## Protect what works

Shipping incrementally means **not breaking** stable modules. Regressions in CDP, moderation, grade analysis, advising, or audit paths undermine trust. Prefer additive, well-tested changes.

## UI and continuity

The product should feel like **one application**. Preserve the established look, layout patterns, and tone. Avoid parallel design systems or “module islands.”

## Implementation style

- **Phased** delivery with tight scope per phase.  
- **Inspect before edit**: templates, existing apps, role gates.  
- **Tests** for new logic when feasible; if omitted, say why.  
- **Compact** handoff: what changed, how verified, what’s next.

## Official template-backed outputs (department documents)

Some Companion modules generate **official department documents** from predefined templates (DOCX/PDF/Excel/etc.). When Nabil provides existing department templates, samples, PDFs, Publisher files, screenshots, or official forms:

- **Match official templates:** generated outputs must match existing templates/forms as closely as practical; do not invent a new layout when an official template exists.
- **Template Intake Report (before coding):** record the source files inspected, intended output format, static text to preserve, dynamic placeholders, generated fields, tables/repeated sections, images/logos/signature areas, layout fidelity requirements, and limitations/conversion concerns.
- **Use media-root conventions:** store templates under Django `MEDIA_ROOT` using relative subfolders; do not hardcode local absolute paths.
- **Publisher is usually source only:** treat `.pub` files as reference/source unless the project already supports rendering; recommend a practical render strategy when only `.pub`/PDF/image samples exist.
- **Verify outputs manually:** location + download behavior + placeholder replacement + table rendering + visual similarity + no broken media paths/local hardcoded paths.

## Communication with agents

Cursor and other agents should **read inventory and contracts** in `docs/ai/` before large edits, and report outcomes in the compact format described in `AGENTS.md`.

Nabil often brings **raw HoU feedback** from progress reviews with the Head of Unit. That feedback may be conversational, incomplete, or bundled with several asks. The **orchestrator** (human or agent framing the next Cursor task) should convert raw notes into **safe, phased change prompts**: clear scope, acceptance criteria, what must **not** change, and risk level—aligned with the **Existing Module Change Protocol** in `docs/ai/DEVELOPMENT_PROTOCOL.md`.

- **Small UI edits** (labels, copy, minor layout within existing patterns): avoid over-planning; inspect the relevant templates/partials and ship a tight change with smoke checks.
- **Workflow, permission, data/model, template/output, or cross-module changes**: **inspect first** (views, services, workflow definitions, role checks, migrations, generators)—then phase work and use Plan Mode when the protocol calls for it.
