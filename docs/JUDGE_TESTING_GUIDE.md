# Judge Testing Guide

## 1. Clone And Configure

Prerequisite: Docker Desktop or Docker Engine with Docker Compose v2.

```bash
git clone https://github.com/Nabil880/utas-companion-build-week-2026.git
cd utas-companion-build-week-2026
cp .env.example .env
docker compose config
```

The supplied `.env.example` enables local deterministic AI and contains no real credential.

## 2. Build And Start

```bash
docker compose up -d --build
docker compose ps
```

Expected services:

| Service | Purpose | Expected state |
|---|---|---|
| `web` | Django application | Running on port 8000 |
| `worker` | Celery background worker | Running |
| `db` | PostgreSQL 16 | Running |
| `redis` | Redis 7 | Running |

## 3. Migrate And Seed

```bash
docker compose exec web python manage.py check
docker compose exec web python manage.py migrate
docker compose exec web python manage.py seed_build_week_demo
docker compose exec web python manage.py seed_build_week_demo
```

Both seed runs should end with the same summary:

```text
users=3, courses=3, offerings=3, students=3, course_audit_files=4, observatory_pillars=5
```

The command never prints the account passwords.

Open [http://localhost:8000](http://localhost:8000).

## 4. Demonstration Accounts

| Persona | Username | Password | Primary scope |
|---|---|---|---|
| Faculty | `faculty_demo` | `FacultyDemo2026!` | Assigned teaching and evidence work |
| Coordinator | `coordinator_demo` | `CoordinatorDemo2026!` | Program review and verification |
| Leader/Admin | `leader_demo` | `LeaderDemo2026!` | Full judging visibility and Observatory |

These credentials are exclusively for the fictional local database.

## 5. Faculty Journey

1. Sign in as `faculty_demo`.
2. Confirm the dashboard shows assigned, pending, and completed work.
3. Open **Courses** and confirm the three `DEMO*` offerings are assigned.
4. Open **CDP Builder** and select `DEMO1101`.
5. Inspect its approved state, 12 theory rows, 12 practical rows, three CLOs, assessment plan, resources, and references.
6. Open the completed owner AI review. Confirm it is marked as deterministic demonstration guidance.
7. Open **Course Audit** for `DEMO1101`.
8. Confirm four files resolve: current theory, previous theory, current lab, previous lab.
9. Inspect the structured AI checklist and action item.
10. Open **Staff Course QA Compliance** and inspect mixed available, pending, missing, actionable, and approved evidence.

## 6. Coordinator Journey

1. Sign out and sign in as `coordinator_demo`.
2. Review the `DEMO1101` CDP approval evidence and AI approver synthesis.
3. Open the Course Audit Program Coordinator queue.
4. Inspect the 16-row Course File Audit and final verification record.
5. Open Academic Advising and inspect:
   - `DEMO-STU-001`: stable progress.
   - `DEMO-STU-002`: declining GPA and a failed course.
   - `DEMO-STU-003`: probation and intervention.
6. Confirm each profile has deterministic AI insight and talking points.
7. Open Exam Moderation and inspect the approved `DEMO1101` final-paper record.
8. Open Course Grade Analysis and inspect the approved three-student result set.
9. Open Final-Year Projects and inspect `BW26-FYP-001`.

## 7. Leader Journey

1. Sign out and sign in as `leader_demo`.
2. Confirm broad cross-module visibility.
3. Open **The Observatory**.
4. Confirm five strategic areas and a completed AI scan are visible.
5. Inspect Teaching and Learning evidence derived from connected operational records.
6. Inspect Research and Knowledge Production. It should remain low-confidence and under-evidenced by design.
7. Confirm warnings state that the data is fictional and not institutional performance.

## 8. Verify Reset

The reset command removes only records owned by the stable Build Week namespace, then rebuilds them:

```bash
docker compose exec web python manage.py seed_build_week_demo --reset
```

Expected final counts remain unchanged. Existing unrelated users, courses, terms, and uploads are not reset targets.

## 9. Run Release Tests

```bash
docker compose exec web python manage.py test tests.test_build_week_demo --verbosity 2
```

The suite verifies idempotency, reset isolation, authentication, roles, staff profiles, media, CDP, advising, Course Audit, QA, moderation, grade analysis, FYP, Observatory, demo-provider selection, and zero demo-mode network calls.

## 10. Optional Live OpenAI Test

Edit `.env` locally:

```dotenv
AI_DEMO_MODE=False
OPENAI_API_KEY=<valid-key-supplied-by-the-judge>
```

Set model variables to identifiers available to the account, then restart:

```bash
docker compose up -d --build web worker
```

Live mode requires network access and does not silently fall back to demo output. Never commit the edited `.env`.

## Troubleshooting

Inspect status and logs:

```bash
docker compose ps
docker compose logs --tail=100 web
docker compose logs --tail=100 worker
```

Re-run migrations and seed safely:

```bash
docker compose exec web python manage.py migrate
docker compose exec web python manage.py seed_build_week_demo
```

Stop the environment without deleting the database volume:

```bash
docker compose down
```
