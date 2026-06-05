# Current system inventory

High-level map of what exists in this Django project **today** (conceptual + app alignment). Use `MODULE_REGISTRY.md` for a concise module list.

## Stack and layout

- **Framework:** Django (templates, server-rendered UI; HTMX/Alpine used where present).  
- **Core apps** (non-exhaustive): `accounts`, `dashboard`, `workflows`, `artifacts`, `catalog`, `cdp_builder`, `exam_moderation`, `final_results`, `course_audit`, `advising`, `academic_operations`, `department_resources`, plus supporting configuration under `utascompanion/`.

## Dashboard

- **Landing:** `dashboard` home aggregates **My Tasks** (workflow tasks, exam moderation returns for revision, Course Grade Analysis approval steps where applicable) and **Tasks I Issued** (active workflows created by the user).  
- **Role-gated cards:** audit log link, committees, academic operations management, department resources management, academic operations board/notifications, advising, course audit—depending on permissions and staff profile.  
- **Always-visible module tiles** (for typical users): Department Resources, CDP Builder, Course Grade Analysis, Exam Moderation.  
- **Context:** Dashboard permissions partly come from `apps.dashboard.context_processors.dashboard_context`.

## Workflows and audit

- **`apps.workflows`:** Workflow instances and tasks (CDP approval and other workflow types).  
- **`apps.dashboard` + `audit_scope`:** Scoped **audit log** for eligible roles (e.g. PC / HoU / HoD style access per implementation).

## Domain modules (implemented areas)

| Area | Role |
|------|------|
| **CDP Builder** | Create/edit CDPs, sign-off and coordinator approval paths. |
| **Exam Moderation** | Requests (e.g. MID/FINAL), moderator flow, return-for-revision surfaced on dashboard. |
| **Course Grade Analysis** | Per course/term workspace; PDF import and approval chain (AC verifier / PC / HoU) integrated with tasks/dashboard. |
| **Course Audit** | Teaching materials vs CDP with acknowledgement roles. |
| **Advising** | Transcript-backed profiles; **projections engine** supports advising scenarios. |
| **Academic operations** | Department/unit tasks, templates, batch generation; board and notifications for staff. |
| **Department Resources** | Curated forms and reference documents; management for authorized users. |
| **Committees** | Committee membership and roles (e.g. head/member) for authorized managers. |

## Identity and access

- **Staff profiles** and **role resolution** gate dashboard sections and features.  
- Large **Engineering Department** staff profile/user preparation exists for **departmental deployment** (not a claim of institution-wide live deployment).

## Testing

- Tests live under `tests/`; coverage varies by app. New work should follow `DEVELOPMENT_PROTOCOL.md` and `SMOKE_TEST_PROTOCOL.md`.

This inventory is descriptive; authoritative behavior remains in code, migrations, and tests.
