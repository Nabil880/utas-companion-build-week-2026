# Next Cursor prompt — {{RUN_ID}}

## Context

- **Original request:** {{ORIGINAL_REQUEST_SUMMARY}}
- **Decision:** {{DECISION}}
- **Run folder:** `{{RUN_FOLDER}}`

## Required fixes (ordered)

{{REQUIRED_FIXES}}

## Constraints (do not change)

- Preserve unrelated working behavior unless explicitly authorized.
- Follow `AGENTS.md`, `docs/ai/DEVELOPMENT_PROTOCOL.md`, and `docs/ai/UI_CONTRACT.md`.
- Do not modify production workflows outside the stated scope.
- Dev-only tooling under `agent_control/` must remain isolated from Django apps.

## Verification commands (exact)

```bash
docker compose exec web python manage.py check
docker compose exec web python manage.py test <targeted_label>
```

## Report back

Use the AGENTS.md compact final report format (items 1–5).
