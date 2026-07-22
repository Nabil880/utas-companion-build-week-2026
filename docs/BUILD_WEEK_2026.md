# OpenAI Build Week 2026

## Submission Scope

This repository packages the existing UTAS Companion platform as a complete, fictional, locally runnable judging environment. Judges can clone it, start four Docker services, migrate a clean PostgreSQL database, create one connected demo cohort, and explore AI-supported academic workflows without an API key.

No PostgreSQL volume or database dump is committed. The demonstration is rebuilt from migrations, the `seed_build_week_demo` command, and required files at their real `media/` paths.

## What Predated Build Week

UTAS Companion already contained the core Django platform and its operational modules: identity and roles, dashboard and workflow tasks, CDP Builder, advising, Course Audit, Course Workspace QA, Exam Moderation, Course Grade Analysis, Final-Year Projects, certificates, document generation, and Observatory measurement.

Its design principles and current inventory are recorded in `docs/ai/`.

## Build Week Work

The Build Week contribution makes the platform independently judgeable:

- A complete `.env.example` for Docker, PostgreSQL, Redis, Celery, media, and AI settings.
- Explicit `AI_DEMO_MODE=True` behavior at the shared AI boundary.
- Deterministic, schema-valid outputs for CDP, advising, Course Audit, Observatory, and FYP demo selection.
- No silent demo fallback in live mode.
- An idempotent `seed_build_week_demo` command and namespace-scoped `--reset`.
- Three fictional staff accounts with real application roles.
- A connected cohort spanning all requested major workflows.
- Curated required templates and fictional handouts under the existing `media/` hierarchy.
- Automated release-contract tests and judge documentation.

## Demonstration Boundary

Every seeded identity, course, student, event, result, and finding is fictional. Stable identifiers make that boundary inspectable:

- Namespace: `build_week_2026_demo`
- Users: `faculty_demo`, `coordinator_demo`, `leader_demo`
- Courses: `DEMO1101`, `DEMO2202`, `DEMO3303`
- Students: `DEMO-STU-001` through `DEMO-STU-003`
- Certificate references: `DEMO-CERT-*`
- FYP reference: `BW26-FYP-001`

The reset path deletes only these owned records and their marked dependencies.

## AI Safety Contract

When `AI_DEMO_MODE=True`, the shared platform client returns deterministic local objects before reading credentials or invoking HTTP. Observatory's separate provider and FYP provider selection honor the same setting. Automated tests patch `requests.post` and prove it is not called.

When `AI_DEMO_MODE=False`, the normal live provider path is used. A blank key raises the application's `AI_NOT_CONFIGURED` error; it does not substitute demo output.

## Human Accountability

The fictional data preserves actual workflow semantics:

- CDP creator and Program Coordinator sign-offs are persisted.
- AI jobs and the immutable CDP baseline remain visible.
- Course Audit has assigned lecturer, Program Coordinator, and Course Coordinator roles.
- QA has staff self-assessment and separate final verifier decisions.
- Exam moderation and grade analysis retain named human approvals.
- Advising output remains guidance for an advisor.
- Observatory outputs carry explicit evidence gaps and scope warnings.

## Verification Contract

The release is accepted only after these commands complete:

```bash
docker compose config
docker compose up -d --build
docker compose exec web python manage.py check
docker compose exec web python manage.py migrate
docker compose exec web python manage.py seed_build_week_demo
docker compose exec web python manage.py seed_build_week_demo
docker compose exec web python manage.py test tests.test_build_week_demo --verbosity 2
```

See `docs/JUDGE_TESTING_GUIDE.md` for the complete journey and expected states.

## Known Boundaries

- The application models branch as a validated value and hierarchy below it as scoped text. `Muscat` is therefore used as the real branch value; `Build Week Demonstration Campus` is demo metadata.
- A pre-existing database may already contain the unique `(2026, SUMMER)` term key. The command preserves the visible `Build Week 2026 Demo` label and 2026 dates while choosing an isolated internal sequence year. A clean judging database does not need that fallback.
- Demo output is representative and deterministic, not a live-model quality benchmark.
- Research measurement is intentionally incomplete so evidence coverage and uncertainty remain visible.
