# Certificate DOCX templates

Copy the five Template Factory Word files here, using these **exact filenames**. They must match `TEMPLATE_FILES` in `apps/certificates/certificate_docx.py` (same keys and filenames as below).

| Template key (`TEMPLATE_FILES`) | Filename |
|---------------------------------|----------|
| `best_project` | `best_project_certificate_template.docx` |
| `flexible_appreciation` | `flexible_appreciation_certificate_template.docx` |
| `guest_speaker` | `guest_speaker_certificate_template.docx` |
| `event_participation` | `event_participation_certificate_template.docx` |
| `organization_visit` | `organization_visit_appreciation_template.docx` |

## Operations (Phase 3C)

- **Deploy / sanity check:** run `docker compose exec web python manage.py check_certificate_templates`.
  Report lists each key, filename, found/readable status, and exits non‑zero if any file is missing or cannot be opened as DOCX.
- If templates are missing or unreadable, staff see an operational message on the certificate request detail page instead of a server error when generating Word output.

Also keep the **Placeholder Contract JSON** and **Template Intake Report** next to this pack in documentation or version control as your source of truth.

Placeholders use `{{ name }}` style; spacing inside braces is optional — rendering uses `apps.cdp_builder.docx_template_engine`.
