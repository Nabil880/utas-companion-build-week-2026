# Codex Collaboration

## Role In This Release

Codex worked inside the existing UTAS Companion repository as an engineering collaborator. The objective was not to generate a separate demonstration application, but to make the real platform cloneable, seeded, testable, and understandable for Build Week judges.

## Repository-Led Inspection

Before implementation, Codex inspected:

- Git branch, local status, history, and remotes.
- Docker Compose services and settings loading.
- Identity, role, profile, scope, term, course, and offering models.
- CDP, advising, transcript import, Course Audit, Course Workspace QA, Exam Moderation, Course Grade Analysis, FYP, certificates, and Observatory models.
- Existing OpenAI clients, schemas, mock providers, and background jobs.
- Runtime template lookups and the real `media/` directory structure.
- Existing migrations, tests, and project knowledge in `docs/ai/`.

This inspection prevented a parallel demo schema. For example, the application has no separate campus, unit, department, or specialization tables: branch is validated, while the other scope values are stored on real records. The seed follows that model.

## Engineering Work

Codex contributed:

1. Environment aliases and component-based PostgreSQL configuration suitable for Docker cloning.
2. Explicit deterministic AI routing through the existing provider boundaries.
3. Schema-valid demo responses for multi-stage CDP review and Course Audit.
4. An idempotent management command with stable ownership markers and safe reset ordering.
5. Cross-module data using actual foreign keys, workflow states, sign-offs, assignments, and media paths.
6. Curated source control rules for required templates while retaining privacy for generated uploads.
7. Automated release-contract tests.
8. Judge, Devpost, data, media, and architecture documentation.

## Human Direction

Nabil supplied the product principles and release requirements: preserve existing modules and visual language, treat the platform as evidence infrastructure, use official templates, keep delivery phased, and protect real local data. Those instructions are represented in `AGENTS.md` and `docs/ai/`.

The human retained product scope and release ownership. AI output did not establish institutional facts or production readiness.

## Validation Style

Codex validated generated demo objects against production schemas rather than storing arbitrary prose. It ran the real CDP v3 five-stage validator and the Course Audit direct-review normalizer before seeding those outputs.

The release tests use a newly migrated PostgreSQL test database. Demo-mode tests patch the network boundary and assert that `requests.post` is never called. A second test confirms that live mode with no key raises `AI_NOT_CONFIGURED` instead of falling back.

## Git Safety

The existing `.git` directory and local commit history were retained. The old remote was inspected and removed without fetch, pull, push, merge, or rebase. Only the Build Week destination remote was configured. Local generated documents, archives, database content, `.env`, and historical uploads were excluded from release staging.

## Project Knowledge

The development system used the repository's real knowledge files:

- `docs/ai/NABIL_PRODUCT_DNA.md`
- `docs/ai/UTAS_COMPANION_NORTH_STAR.md`
- `docs/ai/CURRENT_SYSTEM_INVENTORY.md`
- `docs/ai/UI_CONTRACT.md`
- `docs/ai/DEVELOPMENT_PROTOCOL.md`
- `docs/ai/MODULE_REGISTRY.md`
- `docs/ai/DELIVERY_LEDGER.md`
- `docs/ai/OPEN_BACKLOG.md`
- `docs/ai/SMOKE_TEST_PROTOCOL.md`

The named modes **UTAS Companion Orchestrator - Nabil Mode** and **UTAS Template Factory** describe the planning and template-first working practices. They are not runtime services, API credentials, or claims that private custom-GPT configuration is included in the public repository.

## Limits Of The Collaboration Record

This document describes work evidenced by the repository and verification commands. It does not claim that Codex authored the pre-existing platform, that a live OpenAI model evaluated real student data, or that this judging build is an institution-wide deployment.
