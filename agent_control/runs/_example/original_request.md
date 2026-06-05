# Original request — Advisory Audit returned-row label

**Run ID:** `_example`

## Goal

Update a staff-facing label on the Advisory Audit run detail page in **Advising** so returned rows read "Action needed" instead of "Returned".

## In scope

- `apps/advising/` views/templates related to the run detail label only
- Copy change only; no workflow or permission changes

## Out of scope

- Workflow state machine changes
- Audit log schema changes
- Other modules

## Risk level

Low — UI/content only (`docs/ai/DEVELOPMENT_PROTOCOL.md`).

## Verification expectations

- `docker compose exec web python manage.py check`
- Targeted: `docker compose exec web python manage.py test tests.test_advisory_audit`
