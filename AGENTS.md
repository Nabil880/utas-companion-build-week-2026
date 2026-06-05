# Agent guidance — UTAS Companion

This repository is **UTAS Companion**, a Django-based academic operations and evidence platform for UTAS. Use this file as the primary orientation before editing code.

## Runtime & commands (Docker)

Companion is **developed and tested through Docker**. Unless the user explicitly asks to run Django on the host, treat **Docker Compose** as the default way to run Django management commands (inside the `web` service).

Examples:

- `docker compose exec web python manage.py check`
- `docker compose exec web python manage.py makemigrations`
- `docker compose exec web python manage.py migrate`
- `docker compose exec web python manage.py test`
- Targeted: `docker compose exec web python manage.py test <test_label>`

## Vision (short)

Companion is intended to become **measurement and evidence infrastructure** for UTAS: workflows, artifacts, traceability, and dashboards—not only a task app. It grew from a Streamlit prototype that digitized the Course Delivery Plan workflow and was trialed with Computer Engineering staff; feedback drove a serious, database-backed, multi-user platform.

## Five strategic pillars

Companion is **not** a pillar. It is the platform that feeds them:

1. Teaching & Learning Quality  
2. Research & Knowledge Production  
3. Industry & Employability  
4. Innovation & Entrepreneurship  
5. Recognition & External Visibility  

Every substantive module should map to one or more pillars and support evidence → metrics → dashboards.

## Product principles (Nabil)

- Think in **full systems**, not isolated features.  
- Build **institutional value**, not gimmicks.  
- Prefer the chain: **Activity → Evidence → Pillar → Metric → Dashboard**.  
- **Protect** working modules; avoid unnecessary rewrites.  
- **Preserve** the current UI look and feel.  
- Implement in **small, testable phases**.  
- **Inspect** existing patterns before editing (templates, roles, workflows).  
- Each phase should **include tests** or document why not.  
- End-of-task reports should stay **compact** (see below).

## Where to read more

| Topic | Document |
|--------|-----------|
| Product voice and patterns | `docs/ai/NABIL_PRODUCT_DNA.md` |
| North star and pillars | `docs/ai/UTAS_COMPANION_NORTH_STAR.md` |
| What exists in the codebase today | `docs/ai/CURRENT_SYSTEM_INVENTORY.md` |
| UI consistency rules | `docs/ai/UI_CONTRACT.md` |
| How to implement safely | `docs/ai/DEVELOPMENT_PROTOCOL.md` |
| Module list (existing + planned) | `docs/ai/MODULE_REGISTRY.md` |
| Delivery status | `docs/ai/DELIVERY_LEDGER.md` |
| Prioritized ideas | `docs/ai/OPEN_BACKLOG.md` |
| Smoke testing | `docs/ai/SMOKE_TEST_PROTOCOL.md` |

## UI contract (summary)

Reuse existing UTAS Companion templates, CSS classes, cards, badges, and navigation. Do not introduce a second visual language or a new CSS framework. New modules should feel native and usually expose **dashboard entry points** consistent with current tiles.

## Development protocol (summary)

- Phased delivery with clear scope per phase.  
- Reuse **StaffProfile**, roles, permissions, workflows, artifacts, dashboard, and audit patterns where they fit.  
- Migrations only when models change; create and apply them via Docker Compose (see `docs/ai/DEVELOPMENT_PROTOCOL.md`).  
- After substantive changes, run **`docker compose exec web python manage.py check`** (and tests as needed).  
- Add targeted tests for new logic using **`docker compose exec web python manage.py test …`**.

## Official department templates & generated outputs

Some modules generate **official department outputs** (e.g. DOCX/PDF/Excel exports) using **predefined templates**. When Nabil provides existing department templates, samples, PDFs, Publisher files, screenshots, or official forms:

- **Template fidelity first:** do not invent a new document layout if an official template/sample exists; match it as closely as practical.
- **Inspect before planning:** inspect existing samples and existing template-generation patterns already in the codebase before proposing an approach.
- **Template Intake Report (required before coding):** identify the source files inspected, intended output format, static text to preserve, dynamic placeholders, generated fields, tables/repeated sections, images/logos/signature areas, layout fidelity requirements, and any limitations/conversion concerns.
- **Storage paths:** reuse existing **media / template** conventions where appropriate (Django `MEDIA_ROOT` + relative subfolders). Do **not** hardcode absolute local paths such as `C:\Users\...`.
- **Source vs renderable:** treat Microsoft Publisher (`.pub`) as a **source/reference** format unless the project already supports rendering it; recommend a practical render strategy when only `.pub`/PDF/image samples exist.
- **Verification:** include manual verification for generated output location, download behavior, placeholder replacement, table rendering, visual similarity to the official sample, and no broken media paths or hardcoded local paths.

## Final report format (agents)

Keep the closing report brief:

1. Files changed  
2. Migrations (if any)  
3. Tests/commands run (list **exact** Docker Compose commands, e.g. `docker compose exec web python manage.py check`)  
4. What was implemented  
5. Open issues / next phase  

---

Deployment note: the codebase has been **prepared for departmental deployment and wider trial** (including many Engineering Department staff profiles/users). Do **not** assume institution-wide production rollout unless separately verified.
