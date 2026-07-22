# Course Workspace official templates

Place official Staff Timetable DOCX templates here (under `MEDIA_ROOT`).

Expected file:

- `utas_timetable_template_sem2_2025_26.docx`

Runtime code resolves templates only via `settings.MEDIA_ROOT / course_workspace_templates / …`.
Do not hardcode absolute Windows paths.

Generated staff timetable DOCX files are stored under:

- `MEDIA_ROOT / course_workspace_timetables /`
