# Devpost Submission Notes

## Copy-Ready Private Judge Instructions

UTAS Companion is a Dockerized academic operations and evidence platform. This judging repository contains a complete fictional dataset and deterministic AI mode; no OpenAI key is required for the recommended path.

### Setup

```bash
git clone https://github.com/Nabil880/utas-companion-build-week-2026.git
cd utas-companion-build-week-2026
cp .env.example .env
docker compose up -d --build
docker compose exec web python manage.py migrate
docker compose exec web python manage.py seed_build_week_demo
```

Open: [http://localhost:8000](http://localhost:8000)

### Accounts

| Persona | Username | Password |
|---|---|---|
| Faculty | `faculty_demo` | `FacultyDemo2026!` |
| Coordinator | `coordinator_demo` | `CoordinatorDemo2026!` |
| Leader/Admin | `leader_demo` | `LeaderDemo2026!` |

These credentials are only for the local fictional database.

### Recommended 10-Minute Route

1. Sign in as `faculty_demo`.
2. Open the dashboard and the approved `DEMO1101` Course Delivery Plan.
3. Inspect its deterministic five-stage AI review.
4. Open Course Audit and inspect the four current/previous theory/lab files.
5. Open Staff Course QA Compliance and note mixed evidence states.
6. Sign in as `coordinator_demo`.
7. Review the three advising profiles, moderation record, and Course Grade Analysis.
8. Sign in as `leader_demo`.
9. Open the Observatory and inspect all five areas.
10. Note that Research and Knowledge Production is intentionally under-evidenced.

### AI Mode

The provided `.env.example` uses:

```dotenv
AI_DEMO_MODE=True
OPENAI_API_KEY=
```

This path is deterministic and makes no external OpenAI request. The UI uses the same structured schemas as the live providers. To test live processing, a judge may set `AI_DEMO_MODE=False`, provide their own valid key, select model identifiers available to their API account, and restart `web` and `worker`. The repository contains no OpenAI credential.

### What To Look For

- One platform connecting planning, advising, evidence, QA, moderation, results, projects, and leadership measurement.
- Persisted AI jobs and schema-shaped findings rather than a detached chatbot.
- Human sign-offs and approval accountability around AI guidance.
- Honest evidence gaps in the Observatory rather than invented performance.
- Official templates preserved at the application's established `media/` paths.

### Verification

```bash
docker compose exec web python manage.py seed_build_week_demo
docker compose exec web python manage.py test tests.test_build_week_demo --verbosity 2
```

The first command may be rerun without duplicates. A namespace-only rebuild is available with `seed_build_week_demo --reset`.

### Disclosure

All people, students, courses, marks, events, materials, findings, and performance signals in the judging dataset are fictional. This is a departmental-trial platform and Build Week judging environment, not a claim of institution-wide production deployment.
