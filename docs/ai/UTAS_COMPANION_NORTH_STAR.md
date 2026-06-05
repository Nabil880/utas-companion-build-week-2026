# UTAS Companion — north star

## Purpose

**UTAS Companion** is the university’s emerging **data, workflow, evidence, and measurement platform** for academic operations. It is meant to underpin quality, compliance, visibility, and continuous improvement—not to replace the strategic pillars but to **instrument and evidence** them.

## Two dashboard concepts (do not conflate)

| Surface | Audience | Role |
|--------|----------|------|
| **Operational main dashboard** | Typical staff | Day-to-day tasks, workflows, module entry tiles—**practical academic operations language only**. This is what most users see today (`dashboard` home: My Tasks, Tasks I Issued, module tiles). |
| **Future restricted internal measurement / evidence dashboard** | Scoped leadership / analytics roles (to be defined) | Aggregated signals, institutional reporting, and evidence views—**not** mixed into ordinary module chrome. |

The **five strategic pillars** are an **internal planning and measurement model**. They guide architecture, data shape, and future leadership reporting; they are **not** casual labels for general staff UI.

## Origin

Development followed a **Streamlit prototype** that successfully modeled the **Course Delivery Plan (CDP)** workflow and was **trialed with Computer Engineering** staff. Feedback was clear: a multi-user, database-backed platform was required for real adoption.

## Positioning vs the five pillars (internal architecture)

Companion is **not** listed as a sixth pillar. The five pillars remain UTAS’s strategic themes for **planning and measurement**. Companion is the **substrate**: capturing activities, storing artifacts, enforcing roles, and enabling **clean operational data** that can later feed **restricted** leadership reporting—without requiring everyday users to see strategy jargon.

The table below is **for architects and product docs**, not for staff-facing copy:

| Pillar | Companion’s role (conceptual) |
|--------|-------------------------------|
| Teaching & Learning Quality | CDP, course audit, grade analysis, moderation, advising evidence |
| Research & Knowledge Production | Future modules (grants, portfolios) tie activity to evidence |
| Industry & Employability | Engagement and outcomes tracked with traceability |
| Innovation & Entrepreneurship | Competitions, projects, innovation workflows as evidence |
| Recognition & External Visibility | Accreditation, certifications, alumni signals |

Exact mappings evolve per module; see `MODULE_REGISTRY.md`. **Do not** surface pillar names or “measurement dashboard” wording in normal module UI.

## Staff-facing product rule

- Normal modules should **collect accurate, workflow-shaped data** (statuses, artifacts, timestamps, roles) suitable for downstream reporting.  
- **Do not** splash internal strategic labels, KPI dashboards, or pillar tags onto tiles, forms, filters, tables, or detail pages unless **explicitly approved** for a restricted surface.

## Success looks like

- Staff use **one coherent system** for mandated and voluntary workflows.  
- Leaders can answer **what happened, when, and with what evidence** without ad hoc spreadsheets—via **appropriately scoped** views, when built.  
- New initiatives plug in via **shared patterns** (roles, audit, dashboard), not bespoke islands.

## Deployment stance

The codebase is **prepared for departmental deployment and wider trial**. Claims about scope should stay accurate; institution-wide rollout is a separate decision.
