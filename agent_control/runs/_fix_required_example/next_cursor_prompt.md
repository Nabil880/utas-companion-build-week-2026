# Next Cursor prompt — _fix_required_example

## Context
- Original request: **Run ID:** `_fix_required_example`
- Current review decision: FIX REQUIRED
- Reviewer mode: Rule-based only
- Run folder: `agent_control/runs/_fix_required_example`

## Required fixes
1. **[REPORT_FORMAT]** Cursor implementation report is missing standard AGENTS.md final report sections: migrations, commands_tests, open_issues. (Evidence: Expected sections: files changed, migrations, commands/tests, implemented, open issues.)
2. **[CHECK_NOT_RUN]** Substantive apps/ changes detected without evidence of `docker compose exec web python manage.py check`. (Evidence: apps/advising/views.py)

## Important constraints
- Do not touch unrelated modules.
- Do not change production behavior unless explicitly requested.
- Preserve existing UI patterns.
- Keep staff-facing wording operational.
- Keep central audit-log expectations in mind for workflow changes.

## Evidence from review

### Rule-based findings
- **[REPORT_FORMAT]** (error) Cursor implementation report is missing standard AGENTS.md final report sections: migrations, commands_tests, open_issues. — Evidence: Expected sections: files changed, migrations, commands/tests, implemented, open issues.
- **[CHECK_NOT_RUN]** (error) Substantive apps/ changes detected without evidence of `docker compose exec web python manage.py check`. — Evidence: apps/advising/views.py

## Verification commands

```bash
docker compose exec web python manage.py test tests.test_advisory_audit
docker compose exec web python manage.py test tests.test_advising_dashboard
```

## Report back

Use the standard compact final report:

1. Files changed
2. Migrations created
3. Docker commands/tests run
4. What was implemented/fixed/updated
5. Open issues / next phase
