# UTAS Companion

UTAS Companion is a Django-based academic operations and evidence platform. It connects routine staff work to durable records, accountable approvals, and leadership measurement while keeping human decision-makers in control.

This repository is the self-contained, fictional judging environment prepared for OpenAI Build Week 2026. It contains no production database and no real student dataset.

## Why It Exists

Academic work is often split across email, spreadsheets, forms, uploaded documents, and disconnected approval chains. The result is duplicated effort, weak traceability, and evidence that is difficult to reuse for quality review or institutional learning.

UTAS Companion treats each workflow as part of a larger evidence system:

**Activity -> Evidence -> Strategic signal -> Metric -> Dashboard**

## The Problem

Staff need practical tools for planning courses, advising students, moderating assessments, verifying course files, analyzing results, and managing projects. Leaders need trustworthy evidence from those same activities. A useful platform must support both without turning ordinary work screens into abstract reporting tools.

## What the Platform Does

- Role-aware dashboards, assignments, issued work, and approval tasks.
- Course Delivery Plan creation, sign-off, document generation, and review.
- Transcript-backed academic advising, rules, projections, and follow-up records.
- Course material audit against an approved CDP.
- Staff Course QA Compliance and final evidence verification.
- Exam moderation and Course Grade Analysis workflows.
- Final-Year Project proposal, review, assignment, and workspace flows.
- Department operations, certificates, committees, resources, and audit records.
- The Observatory, a restricted leadership view over five strategic evidence areas.

## Featured OpenAI Workflows

### CDP AI Review

The CDP review pipeline analyzes weekly theory and practical rows, assessment alignment, resource suitability, and creator or approver synthesis. Results use validated structured schemas and remain advisory.

### Advising Transcript Processing

The advising module imports transcript and registration evidence, builds student profiles, and preserves completed import records. AI summaries support advisor preparation; they do not make registration decisions.

### Advising AI Summaries

Structured student insights and talking points surface GPA movement, failed attempts, risk indicators, and follow-up prompts for human advisors.

### Course Audit Chunked Document Analysis

Course Audit parses current and previous theory and laboratory materials, chunks large documents, maps evidence to the approved CDP, and produces structured Program Coordinator and Course Coordinator findings.

### Human Approval And Accountability

AI output is evidence for a person to review. CDP sign-off, Course Audit decisions, moderation, grade approval, advising action, and QA confirmation remain attached to accountable users and workflow states.

## The Observatory

The Observatory turns scoped operational evidence into five strategic views:

1. Teaching and Learning Quality
2. Research and Knowledge Production
3. Industry and Employability
4. Innovation and Entrepreneurship
5. Recognition and External Visibility

The demo deliberately leaves Research and Knowledge Production under-evidenced. This makes the interface's small or low-confidence strategic area meaningful and demonstrates that missing evidence is shown rather than invented.

All Observatory results in this repository are fictional and must not be interpreted as UTAS institutional performance.

## Architecture

- **Django 5:** server-rendered application, permissions, forms, services, migrations, and tests.
- **PostgreSQL 16:** relational workflow, evidence, identity, and audit storage.
- **Redis 7:** broker infrastructure and asynchronous coordination.
- **Celery:** background AI and document-processing jobs.
- **Docker Compose:** reproducible `web`, `worker`, `db`, and `redis` services.
- **OpenAI APIs:** configurable live structured review through a shared HTTP boundary.
- **Permissions and scope:** `User`, `StaffProfile`, roles, branch, department, unit, specialization, and course assignments.
- **Auditability:** workflow tasks, sign-offs, persisted AI jobs, immutable baselines, and scoped audit records.
- **Tests:** module tests plus a Build Week release-contract suite.

## How Codex Was Used

Codex was used as an engineering collaborator over the existing repository. It inspected models, migrations, service boundaries, templates, media conventions, role checks, and tests before editing. It then implemented the release environment, validated the real AI schemas, built the connected seed graph, added tests and documentation, and exercised the Docker workflow.

Codex did not replace the application with a showcase shell. The work stays inside existing Django apps and storage paths.

See [docs/CODEX_COLLABORATION.md](docs/CODEX_COLLABORATION.md) for the detailed collaboration record.

## GPT-5.6 And OpenAI APIs

The runtime integration is model-configurable; it does not hardcode or falsely assume access to a particular model. A GPT-5.6 deployment can be selected through the relevant model environment variables when that model identifier is available to the API account. The repository's verified local path uses deterministic demo responses, while live mode uses the normal OpenAI Chat Completions boundary and requires a user-supplied key.

No OpenAI key is included in this repository. Live provider failures do not silently fall back to demo results.

## Custom GPT Development System

The project has been shaped with two named development modes:

- **UTAS Companion Orchestrator - Nabil Mode:** systems-oriented planning grounded in product principles, module boundaries, and staged delivery.
- **UTAS Template Factory:** template-first inspection and generation for official department DOCX, PDF, and spreadsheet outputs.

They are development practices, not runtime Django services or bundled credentials. The repository's actual project knowledge is maintained in:

- `docs/ai/NABIL_PRODUCT_DNA.md`
- `docs/ai/UTAS_COMPANION_NORTH_STAR.md`
- `docs/ai/CURRENT_SYSTEM_INVENTORY.md`
- `docs/ai/UI_CONTRACT.md`
- `docs/ai/DEVELOPMENT_PROTOCOL.md`
- `docs/ai/MODULE_REGISTRY.md`
- `docs/ai/DELIVERY_LEDGER.md`
- `docs/ai/OPEN_BACKLOG.md`
- `docs/ai/SMOKE_TEST_PROTOCOL.md`

## OpenAI Build Week Contribution

**Existing before Build Week:** the multi-module Django platform, role-aware workflows, CDP Builder, advising, Course Audit, QA, moderation, Course Grade Analysis, FYP, Observatory measurement, document generation, and established interface.

**Meaningful Build Week extensions:**

- A deterministic, network-free AI mode using production response schemas.
- A complete idempotent seed command and namespace-only reset.
- Three fictional staff personas and connected cross-module evidence.
- Four committed fictional Course Audit material files.
- Curated version control for required templates at their real `media/` paths.
- A clone-to-judge environment contract in `.env.example`.
- Targeted release tests and judge-facing documentation.

## Quick Start

Prerequisite: Docker Desktop or Docker Engine with Docker Compose v2.

```bash
git clone https://github.com/Nabil880/utas-companion-build-week-2026.git
cd utas-companion-build-week-2026
cp .env.example .env
docker compose up -d --build
docker compose exec web python manage.py migrate
docker compose exec web python manage.py seed_build_week_demo
```

Open [http://localhost:8000](http://localhost:8000).

To prove idempotency, run the seed command again. To remove only Build Week-owned records and rebuild them:

```bash
docker compose exec web python manage.py seed_build_week_demo
docker compose exec web python manage.py seed_build_week_demo --reset
```

## Demonstration Accounts

| Persona | Username | Password |
|---|---|---|
| Faculty | `faculty_demo` | `FacultyDemo2026!` |
| Coordinator | `coordinator_demo` | `CoordinatorDemo2026!` |
| Leader/Admin | `leader_demo` | `LeaderDemo2026!` |

These credentials exist exclusively in the local fictional demonstration database. `leader_demo` is a Django superuser so judges can inspect every demonstrated module; the other two accounts use least-privilege application roles.

## AI Demonstration Mode

The supplied environment enables:

```dotenv
AI_DEMO_MODE=True
OPENAI_API_KEY=
```

No OpenAI key or external AI request is required. CDP, advising, Course Audit, Observatory, and FYP-supported demo paths return deterministic results shaped for their existing interfaces.

## Live OpenAI Mode

Edit `.env`:

```dotenv
AI_DEMO_MODE=False
OPENAI_API_KEY=<valid-key-supplied-by-the-user>
```

Set the model variables in `.env` to identifiers available to that API account, then restart the web and worker services:

```bash
docker compose up -d --build web worker
```

## Required Media Templates

Required application templates are committed under their established `media/` locations, including advising, CDP, certificates, Course Audit, Course Workspace, Exam Moderation, Course Grade Analysis, FYP, and invigilation templates. The four fictional handout files linked by the seed command live under `media/build_week_demo/course_audit/`.

Generated exports, signatures, private uploads, and historical runtime artifacts remain ignored. See [docs/DEMO_MEDIA_REFERENCE.md](docs/DEMO_MEDIA_REFERENCE.md).

## Recommended Judge Journey

1. Start Docker, run migrations, and seed the data.
2. Sign in as `faculty_demo` and inspect the dashboard.
3. Open CDP Builder and its completed deterministic AI review.
4. Open Course Audit and all four current/previous theory/lab materials.
5. Open Staff Course QA Compliance.
6. Sign in as `coordinator_demo` and review CDP, QA, advising, moderation, and result workflows.
7. Sign in as `leader_demo` and open the Observatory.
8. Inspect the intentionally under-evidenced research area and its explicit limitations.

The detailed route is in [docs/JUDGE_TESTING_GUIDE.md](docs/JUDGE_TESTING_GUIDE.md).

## Current Status And Limitations

- This is a departmental-trial platform and a fictional local judging environment, not an institution-wide production claim.
- The validated branch vocabulary uses `Muscat`; the fictional campus name is carried as demo metadata because the platform has no separate campus table.
- Demo AI is deterministic and intentionally cannot reproduce the variability of a live model.
- Live AI requires network access, a valid user-supplied key, and available model identifiers.
- The seed represents a focused judging cohort, not exhaustive records for every platform module.
- Docker uses Django's development server for local judging.

## Licence

Copyright retained by the project creator. No open-source licence has been granted at this stage.

## Judge Documentation

- [Build Week overview](docs/BUILD_WEEK_2026.md)
- [Judge testing guide](docs/JUDGE_TESTING_GUIDE.md)
- [Demo data reference](docs/DEMO_DATA_REFERENCE.md)
- [Demo media reference](docs/DEMO_MEDIA_REFERENCE.md)
- [Devpost submission notes](docs/DEVPOST_SUBMISSION_NOTES.md)
- [Codex collaboration](docs/CODEX_COLLABORATION.md)
