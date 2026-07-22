# Demo Data Reference

## Namespace

The management command `python manage.py seed_build_week_demo` owns records through stable identifiers and the `build_week_2026_demo` namespace. `--reset` targets only these records and their marked dependencies.

## Institutional Scope

| Concept | Seeded value | Implementation note |
|---|---|---|
| Campus label | Build Week Demonstration Campus | Stored in demo metadata; no separate campus model exists |
| Branch | Muscat | Real validated `UtasBranch` value |
| Department | Engineering Demonstration Department | Scoped text field |
| Unit | Computer Engineering Demonstration Unit | Scoped text field |
| Specialization | Computer Engineering | Scoped text field |
| Academic term | Build Week 2026 Demo | Active `AcademicTermSequence` |
| Committee | Build Week Demonstration Quality Assurance Committee | Unit-scoped fictional committee; coordinator is its head |

On a clean judging database, the term uses 2026 Summer. If that unique key already exists, the visible label and 2026 dates are preserved with an isolated internal sequence year instead of altering the existing term.

## Staff Accounts

| User | Name | Application role | Django superuser | Expected access |
|---|---|---|---|---|
| `faculty_demo` | Dr. Layla Al-Harthy | `LECTURER` | No | Assigned courses, CDP ownership, Course Audit, QA self-assessment |
| `coordinator_demo` | Mr. Omar Al-Rawahi | `PROGRAM_COORDINATOR` | No | CDP approval, QA verification, advising, moderation and result review |
| `leader_demo` | Dr. Mariam Al-Balushi | `HOD` | Yes | Cross-module judging access and global Observatory scope |

Each account has one `StaffProfile` and one matching `UserRole`. MFA is disabled only for these fictional local users so judge login remains direct.

## Courses And Offerings

| Code | Title | Delivery mode | Connected use |
|---|---|---|---|
| `DEMO1101` | Introduction to Programming (Fictional Demo) | Hybrid | CDP, Course Audit, QA, moderation, grade analysis |
| `DEMO2202` | Computer Networks (Fictional Demo) | Offline | Assigned offering and prerequisite progression |
| `DEMO3303` | Data and Intelligent Systems (Fictional Demo) | Online | Assigned offering and advanced progression |

All three have active offerings in `Build Week 2026 Demo`, a faculty lecturer assignment, and a Program Coordinator assignment. `DEMO2202` and `DEMO3303` reference `DEMO1101` as a prerequisite.

## Dashboard And Tasks

Seeded workflow tasks include:

- An in-progress faculty CDP review assignment.
- A pending coordinator course-evidence verification.
- A completed leader grade-analysis approval.
- Three unit-scoped Academic Operations tasks in new, in-progress, and done states.

Workflow contexts and task payloads carry the demo namespace and fictional flag.

## Course Delivery Plan

`DEMO1101` has one approved CDP owned by `faculty_demo` and accessible to `coordinator_demo`:

- 12 theory weeks and 12 practical weeks.
- Three course objectives and three CLOs.
- Faculty schedule and contact details.
- Theory and practical assessment plans totaling 100%.
- Textbook, web, software, and hardware resources.
- Signed preparer and Program Coordinator sign-offs.
- Completed owner and approval AI jobs using `cdp_ai_review_v3_bundle`.
- One immutable owner-review baseline and one approver review record.

## Academic Advising

| Student | Scenario | Key signal |
|---|---|---|
| `DEMO-STU-001` / Aisha Noor | Stable | Consistent GPA and balanced load |
| `DEMO-STU-002` / Salim Rashid | Declining | Lower semester GPA and failed `DEMO2202` |
| `DEMO-STU-003` / Maha Khalid | Intervention | Probation, two failures, reduced-load recommendation |

Each profile includes transcript summary JSON, current registrations, a completed AI analysis job, a ready student insight, ready talking points, and an advisor note. One completed `AdvisingImportBatch` represents the equivalent of a successful fictional ZIP transcript import.

## Course Audit

The `DEMO1101` Course Audit is linked to the approved CDP and has:

- Assigned lecturer, Program Coordinator, and Course Coordinator/leader.
- Four `CourseAuditUpload` records linked to committed `Artifact` paths.
- Current and previous theory materials.
- Current and previous laboratory materials.
- A completed AI job and normalized four-row PC / eight-row CC checklist.
- A visible action to improve the current lab reference note.
- Status `SENT_TO_PC`, allowing the Program Coordinator review queue to remain meaningful.

## Staff Course QA Compliance

The `DEMO1101` offering has:

- One completed `CourseFileAudit` with all 16 official checklist rows.
- Mixed `AVAILABLE`, `PENDING`, `NOT_OK`, and `COMING_NEXT` system states.
- Mixed checked, blank, not-OK, and not-applicable reviewer states.
- One attendance self-assessment with yes, no, and N/A answers.
- One closed e-learning verification with three fictional student responses.
- One confirmed 15-row final evidence verification, score `87.5`, result `MEET_EXPECTATIONS`.

## Exam Moderation

One `DEMO1101` final-exam moderation request is `MODERATION_APPROVED`. It includes source CDP/course links, moderator assignment, PC and moderator checklists, dates, mapping summary, table-of-specification snapshot, and completion flags.

## Course Grade Analysis

One approved `DEMO1101` result workspace contains:

- Three fictional roster entries matching the advising student IDs.
- Theory marks, practical marks, and repeated lab activity marks.
- One coordinator-confirmed section contribution.
- Cohort observations, recommendations, failure and high-A justifications.
- Lecturer, verifier, Program Coordinator, and leader approval timestamps.

## Final-Year Project

The fictional FYP cycle contains:

- One approved specialization template.
- One Program Coordinator assignment and one faculty supervisor assignment.
- One approved proposal: **Evidence-Aware Laboratory Learning Companion**.
- Student `DEMO-STU-001` assigned to the proposal.
- Active workspace reference `BW26-FYP-001`.

## Observatory

Five completed pillar analyses and one completed synthesis are anchored to a frozen metric snapshot. Operational evidence comes from the demo courses, CDP, QA, audit, moderation, grade, FYP, and five fictional certificate/event signals.

Research and Knowledge Production is intentionally low-confidence and under-evidenced. All snapshots and AI outputs state that the scope is fictional and not actual institutional performance.

## Reset Ownership

Reset selectors include exact usernames, course codes, student IDs, term label, workflow JSON namespace, artifact metadata namespace, FYP cycle name, `[Build Week Demo]` task prefix, and `DEMO-CERT-` references. Shared role rows are retained.
