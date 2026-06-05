# Cursor implementation report — _example

## 1. Files changed

- `apps/advising/views.py` — pass updated label context for returned rows
- `templates/advising/advisory_audit_run_detail.html` — display "Action needed" badge text

## 2. Migrations (if any)

None.

## 3. Commands/tests run

```bash
docker compose exec web python manage.py check
docker compose exec web python manage.py test tests.test_advisory_audit
```

## 4. What was implemented

Updated the Advisory Audit run detail returned-row badge copy from "Returned" to "Action needed". No workflow transitions, permissions, or audit logging changes (label-only UI/content change; central audit unchanged).

## 5. Open issues / next phase

- Optional manual smoke on a returned row in trial data.
