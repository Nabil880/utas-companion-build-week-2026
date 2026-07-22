# Smoke test protocol

Reusable checklist for **new or materially changed modules**. Adapt rows that do not apply (e.g. modules without approvals).

## Attendance QA Verification (H2C-B2)

- [ ] Open a queued staff/course row as in-scope QA Head, HoU, or superuser; confirm cf04-cf08 and staff self-assessment values are visible.
- [ ] Save a draft with QA values and remarks; reopen and confirm values persist while the entry remains Pending and Courses QA is unchanged.
- [ ] Confirm all five rows; confirm status, reviewer/time, Courses QA source wording, and current evidence score use QA-confirmed attendance.
- [ ] Edit and reconfirm; confirm no duplicate item rows and the latest confirmed values appear.
- [ ] Confirm cf04-cf07 reject N/A, cf08 accepts N/A, and validation failures create no audit event.
- [ ] Confirm owner view is read-only and unrelated/cross-unit/QA MEMBER/course-coordinator users cannot edit.
- [ ] Confirm removed entries disappear from the active queue.

## Full Evidence QA Review (H2C-B3)

- [ ] Open a queued entry and confirm cf01-cf15 appear with current status/source; cf16 is absent.
- [ ] Confirm attendance B2 values/remarks remain intact after opening the full review.
- [ ] Save a draft and reopen; confirm all QA values/remarks persist and no Final QA result appears yet.
- [ ] Confirm final review rejects blanks and applicable N/A, while cf08 and Instructor cf09-cf12 accept N/A.
- [ ] Confirm the 100-point Final QA score uses reviewer values and the existing Exceed/Meet/Below bands.
- [ ] Reconfirm changed values; confirm score/result/time update without duplicate items.
- [ ] On Courses QA Compliance, confirm Current evidence remains and Final QA result plus row notes appear separately.
- [ ] On review listing/queue, confirm Queued, Attendance confirmed, and Final confirmed states plus final reviewer/time.
- [ ] Confirm draft/final audit actions occur once and page opens/calculations/validation failures create no audit.
- [ ] Confirm the Course File Audit Checklist remains disabled and no DOCX is generated.

## Docker command defaults

Companion uses **Docker Compose** for development and testing. Prefer these forms (service name `web` assumed—match `docker-compose.yml` if your compose file differs):

| Action | Command |
|--------|---------|
| System check | `docker compose exec web python manage.py check` |
| All tests | `docker compose exec web python manage.py test` |
| Targeted tests | `docker compose exec web python manage.py test <test_label>` |
| Make migrations (after model changes) | `docker compose exec web python manage.py makemigrations` |
| Apply migrations | `docker compose exec web python manage.py migrate` |

Use host-based `python manage.py …` only when the user explicitly requests it.

---

## Module metadata

| Field | Value |
|--------|--------|
| Module / feature | |
| Phase / PR | |
| Tester | |
| Date | |
| Environment | |

---

## Checklist

### Visibility & access

- [ ] **Dashboard:** Entry tile or card appears when expected; hidden when permission denies.  
- [ ] **Permission gates:** Unauthorized users cannot reach deep URLs (403 or redirect as designed).  
- [ ] **Role matrix:** Spot-check at least two roles (e.g. staff vs coordinator vs admin if relevant).

### CRUD & navigation

- [ ] **List page:** Loads; pagination/filters if present; empty state copy is sensible.  
- [ ] **Create form:** Submit validation works; success path leads to detail or list.  
- [ ] **Detail page:** Core fields render; links to related objects work.  
- [ ] **Edit / update:** Changes persist; optimistic UI does not mask errors.

### Workflow-specific

- [ ] **Approval / status path:** State transitions match spec; badges/status text consistent.  
- [ ] **Evidence / artifact upload:** Files attach; storage errors handled; download/view if applicable.

### Observability / central audit log

- [ ] **Central scoped Audit Log:** Meaningful workflow actions (e.g. create, update, submit, return, approve, complete, major status changes, generated documents, uploaded artifacts as applicable) **appear** in the central Audit Log when the module should be traceable. For **Course Grade Analysis**, **Advising**, **Department Resources**, or **Academic operations**, spot-check that an in-scope user sees a representative row and an out-of-scope user does not (`apps/dashboard/audit_scope.py`).
- [ ] **Module detail page:** Does **not** expose **raw** activity logs or technical event timelines **unless** that UI was explicitly requested for the module.
- [ ] **Scope / permissions:** Audit entries respect existing **scope and permission** rules (who can see which events).
- [ ] **Adjacent audit-log behavior:** Dashboard Audit Log entry points, filters, and existing modules’ audit behavior still work for a known scenario (regression).

### UX consistency

- [ ] **Navigation:** Topbar and in-app links consistent with `UI_CONTRACT.md`.  
- [ ] **Empty states:** Match tone/style of sibling modules.

### Regression

- [ ] **Existing modules:** Smoke one unrelated critical path (e.g. dashboard load + one existing workflow).  

### Existing module changes (HoU / Change Request Pack)

When the change updates **shipped** behavior—not only new modules—cover at least the following in addition to rows above that apply:

- [ ] **Affected pages load:** Every URL or screen touched by the change loads without server errors.
- [ ] **Requested change appears:** The HoU-requested button, label, tile, route, output, or rule behaves as specified.
- [ ] **Old related behavior still works:** Flows **adjacent** to the edit (same module, nearby actions) still succeed unless explicitly deprecated.
- [ ] **Permissions still work:** Spot-check denied vs allowed paths for roles relevant to the change.
- [ ] **Dashboard / task counts:** If dashboard tiles, task lists, or counts were touched, they still reflect expectations for a known scenario.
- [ ] **Generated outputs:** If exports or documents were touched, generate/open one sample and confirm layout and data—not only the changed field.
- [ ] **Adjacent workflow regression:** One **additional** existing workflow path outside the immediate edit (e.g. another module’s critical path) still works end-to-end.

### Automated / technical

- [ ] **`docker compose exec web python manage.py check`** passes.  
- [ ] **Targeted tests** for new logic pass; record the exact command, e.g. `docker compose exec web python manage.py test <test_label>`.

---

## Notes / failures

| Issue | Severity | Follow-up |
|--------|-----------|-----------|
| | | |

---

## Advisee Workspace (`/advising/workspace/<id>/`) — W1–W3C

Use after **Advisee Workspace W1** UI cleanup, **W2** CGPA Calculator, **W3A** official Advisory Actions, **W3B** official form DOCX generation, and **W3C** public student signing. Requires an advisor account with at least one imported advisee profile.

### Layout and collapsed reference data

- [ ] **Open workspace:** From **Academic Advising**, **Open Advisee Workspace** loads without server errors; page feels lighter (single-column stack).  
- [ ] **Collapsed by default:** **Academic Snapshot**, **Current registrations** (when present), **Projected Registration** (when present), progression/rule summaries, **CGPA Calculator**, **Advisor Notes**, and **AI Insight** render as collapsed `<details>` sections (closed on load); expand to confirm data unchanged from prior behavior.  
- [ ] **Summary hints:** Collapsed headers show compact hints where applicable (e.g. CGPA/eligibility, course count, `final_result` pill, projected term/status).  
- [ ] **Advisory Actions entry:** **Advisory Actions** card near top with three **active** links (**Academic Advising Session**, **Probation Student Undertaking**, **Mixing Higher Level Courses Undertaking**); compact table lists existing official forms with status and Continue/Open links.

### Official Advisory Actions (W3A)

- [ ] **Create each form type:** From the workspace, start **Academic Advising Session**, **Probation Student Undertaking**, and **Mixing Higher Level Courses Undertaking**; each opens a dedicated form page with prefilled student/advisor fields where available.  
- [ ] **Save draft:** Edit fields and **Save draft** without signing; reload shows saved values and status remains **Draft**.  
- [ ] **Advisor signature:** Complete required fields, draw signature or upload image, and **Sign and finalize**; action moves to **Advisor signed** with signature stored (no raw base64 on the action record).  
- [ ] **Read-only after sign:** Signed form page and action detail are read-only for advisors; student completes signing via the public link (W3C).
- [ ] **Legacy actions preserved:** **Advising Actions** dashboard and legacy action types (meeting, withdrawal, etc.) still work independently of official forms.

### Official Advisory Action DOCX (W3B)

Requires an **advisor-signed** official action and the three UTAS templates present under **`media/advising_templates/`** (Academic Advising Session, Probation Student Undertaking, Mixing Higher Level Courses Undertaking).

- [ ] **Generate advisor DOCX (advisor signed):** On action detail for an **Advisor signed** official form, **Generate advisor DOCX** is visible; first click downloads a `.docx` file and creates **`AdvisingActionGeneratedDocument`** (`**OFFICIAL_FORM_DOCX**`) linked to an **`ADVISING_ACTION_OFFICIAL_FORM_DOCX`** **`Artifact`**.
- [ ] **Checkbox rendering:** Open the generated advisor DOCX for a form with mixed checkbox values (e.g. department/unit and semester selections); checked boxes show ☑ and unchecked show ☐ (not raw `true`/`false` text).
- [ ] **Advisor signature image (advisor DOCX):** Advisor-only DOCX includes the advisor signature image in the **`advisor_signature`** placeholder; **student signature** area is blank.
- [ ] **Idempotent advisor download:** Repeat **Download advisor DOCX**; same file is served with **no second** advisor **`AdvisingActionGeneratedDocument`** row and **no duplicate** central audit for advisor DOCX generation.
- [ ] **Central audit (first generation only):** After first DOCX generation, central audit log shows **`ADVISING_ACTION_DOCUMENT_GENERATED`** with `action_id`, `action_type`, `form_template_key`, and `artifact_id`; repeat downloads do not add another row.
- [ ] **Before advisor sign:** Draft or unsigned official actions do **not** offer DOCX generation (403 or permission message if URL is forced).
- [ ] **Missing template:** If a template file is absent from **`media/advising_templates/`**, generation shows a clear staff-facing error (not a server traceback); no partial or corrupt download.
- [ ] **All three form types:** Spot-check advisor DOCX generation for **Academic Advising Session**, **Probation Student Undertaking**, and **Mixing Higher Level Courses Undertaking** (each resolves the correct template).

### Public student signing (W3C)

Requires an **advisor-signed** official action. Test in a private/incognito browser window for the student path (no login).

- [ ] **Create public link:** On action detail (**Advisor signed**, no student signature yet), click **Create student signing link**; copyable URL appears (shown once; `/advising/public/sign/<token>/` shape with no numeric action ID).
- [ ] **Token URL without login:** Open the link in an incognito/private window without staff login; page loads with form label, student name/ID, advisor name, advisor signed date, and read-only form summary (no workspace links, audit log, or staff controls).
- [ ] **Student signs:** Draw or upload signature and submit; success message **Form signed successfully. You may close this page.** Action status becomes **Completed** on staff action detail; **Student signed on …** shown.
- [ ] **Final DOCX both signatures:** From action detail, **Download final DOCX**; open file and confirm **`advisor_signature`** and **`student_signature`** images and both signature dates are present.
- [ ] **Token not reusable:** Re-open the same public URL or POST again; page shows already signed / link unavailable (no second signature, no duplicate final document).
- [ ] **Advisor-only DOCX preserved:** Previously generated advisor-only DOCX (**`OFFICIAL_FORM_DOCX`**) still available and unchanged after student sign; final DOCX is a separate **`OFFICIAL_FORM_DOCX_FINAL`** record.
- [ ] **Idempotent final download:** Repeat **Download final DOCX**; no duplicate final **`AdvisingActionGeneratedDocument`**, no duplicate central audit for final DOCX generation.
- [ ] **Central audit (once):** After link create, student sign, and first final DOCX: **`ADVISING_ACTION_PUBLIC_LINK_CREATED`**, **`ADVISING_ACTION_STUDENT_SIGNED`**, and **`ADVISING_ACTION_DOCUMENT_GENERATED`** with `student_signed=true` / `document_kind=OFFICIAL_FORM_DOCX_FINAL` each appear once (repeat GETs/downloads do not add rows).
- [ ] **Revoke link (optional):** With an active unused link, **Revoke link** prevents signing; expired/revoked/invalid tokens show a generic safe message (not internal errors).

### CGPA Calculator (W2)

- [ ] **Visibility and placement:** **CGPA Calculator** card appears between **Advisory Actions** and **Advisor Notes**; advisory-only disclaimer visible (*“This calculator is for advising scenarios only and does not update official grades or transcript records.”*).  
- [ ] **Current registration rows:** With timetable-imported current registrations, calculator lists GPA-counting courses (code, title, credits) in a compact table; theory/lab pairs show as a **single merged row** (not separate P-suffix duplicate).  
- [ ] **Practical-only exclusion:** Standalone practical-only or P-only registrations do **not** appear as calculator rows (spot-check a practical-only course if available).  
- [ ] **Expected grade calculation:** Select expected grades (A through F) for all listed courses and click **Calculate**; **Expected Semester GPA**, **Expected Level CGPA**, and **Expected Overall CGPA** display (2 decimals) without server error.  
- [ ] **No official GPA mutation:** Before and after **Calculate**, advisee profile official GPA fields on **Academic Snapshot** (when expanded) are unchanged on reload; no new projection, registration, or advisory-action records created from the calculator alone.  
- [ ] **Incomplete transcript baseline:** For an advisee with thin or missing transcript baseline, calculator still shows semester GPA when possible and displays a warning that level/overall estimates may be limited (do not treat as official CGPA).

### Active advisor work preserved

- [ ] **Advisor Notes CRUD:** Add, edit, pin/unpin, and delete a note; changes persist on reload.

### Removed from main UI (backend unchanged)

- [ ] **Not visible on workspace:** What-if Simulation, Prerequisite & Co-registration Summary, Transcript History, Curriculum & Progression Context, Student Action Composer, Rule Check, Student Action History, Quick Actions.  
- [ ] **Actions still reachable:** Existing advising actions list on **Advising Actions dashboard** (not removed from product).  
- [ ] **Advisory Audit integration (W3D):** After official forms exist for an advisee, generate a fresh **Advisory Audit** run and confirm evidence fields (see **`SMOKE_TEST_PROTOCOL.md` — Advisory Audit — W3D evidence integration**).

---

## Advisory Audit (`/advising/audit/`)

Use for **Phases 1–4B** and **W3D** trial-ready registrar/advisor workflow checks. Requires unit **REGISTRAR** (or superuser) and advisor accounts with advisee profiles in scope.

### Entry and navigation

- [ ] **Main Advising entry:** Unit registrar (or superuser) sees **Advisory Audit** card on **Academic Advising** with **Open Advisory Audit**; normal advisor does not.  
- [ ] **Collapsed run page:** Registrar run detail shows **collapsed advisor sections** by default; expand to review A–G table and comments; **returned** rows open by default with action-needed indicator.  
- [ ] **Advisor file checklist:** Registrar run and advisor review show the three official header items; policy **Yes**; probation **Yes**, **No**, or **—** (blank when no probation advisees in pool) based on official undertaking evidence.  
- [ ] **Returned-row highlight:** Returned advisor section uses warm action-needed styling (not error styling); shows return time and evidence count when present.  
- [ ] **G Withdrawal:** New runs use transcript **NA** / **Review** rules; old stored G values with **Limited** / **Not allowed** normalize in UI and **preview DOCX** (completed signed artifacts unchanged).

### W3D evidence integration

Prepare at least one advisor with advisees in the audit semester. Use the workspace to create/sign official forms, then generate a **fresh** audit run (existing signed audit artifacts must not be retro-edited).

- [ ] **Academic Advising Session:** Create and advisor-sign (or student-sign via public link) an **Academic Advising Session** for a sampled advisee in the audit term; confirm **`ADVISOR_SIGNED`** or **`COMPLETED`** status with advisor signature present.  
- [ ] **Probation Undertaking:** For a probation advisee in the advisor pool, create and advisor-sign a **Probation Student Undertaking** in the audit term.  
- [ ] **Mixing Undertaking:** For a sampled advisee with level-mixing status, create and advisor-sign a **Mixing Higher Level Courses Undertaking** in the audit term.  
- [ ] **Generate fresh audit:** Registrar generates a new **Advisory Audit** run for that advisor; preview DOCX and run detail load without error.  
- [ ] **`meeting_records_status`:** Preview DOCX shows non-blank **`meeting_records_status`** — advisor-signed wording when only advisor-signed sessions exist; student-signed wording when a **COMPLETED** session exists; missing/partial wording when sampled advisees lack term-matched sessions.  
- [ ] **Probation checklist:** Header checklist **`probation_yes`** / **`probation_no`** — blank (—) when no probation advisees; **Yes** (✓) when all probation advisees have valid undertaking evidence; **No** (X) when any probation advisee lacks evidence.  
- [ ] **Mixing undertaking comments:** System auditor comments mention missing mixing undertaking only when a sampled mixing advisee lacks term-matched undertaking evidence; no false missing comment when undertaking exists.  
- [ ] **F Mapping unchanged:** Sample **F Mapping** values still follow PT-prefix and existing mapping heuristics; level-mixing undertaking does **not** change **F** to Yes/No.  
- [ ] **G Withdrawal unchanged:** Sample **G Withdrawal** still uses **NA** / **Review** rules (not Yes/No); prior-term or draft/cancelled official actions do not count as audit evidence.

### Registrar path

- [ ] **Generate audit:** Open Advisory audit from registrar hub or main Advising entry; eligible advisors listed; HoU/HoD/VC/AVC excluded; deselect advisors; generate run opens run detail.  
- [ ] **Run status summary:** Run page shows counts for review ready, sent, returned, completed/signed, and total advisors.  
- [ ] **Edit comments before send:** Save registrar comments on review-ready rows; preview DOCX downloads.  
- [ ] **Send to advisors:** Send selected (review-ready only); row status and My Tasks task created.  
- [ ] **Comments lock after send:** Registrar cannot edit comments on sent rows until advisor returns.  
- [ ] **Advisor return:** Returned row shows remarks; evidence downloads when uploaded; empty evidence copy when none.  
- [ ] **Resend:** Resend on returned row only; new open task; row sent again.  
- [ ] **Sample correction:** Registrar can **Edit** sample A–G while **review ready** or **returned**; cannot edit while **sent** or **completed**; **`ADVISORY_AUDIT_SAMPLE_CORRECTED`** in central audit log.  
- [ ] **Corrected values after resend:** Advisor review shows registrar-corrected sample values on the new task.  
- [ ] **Preview DOCX:** Preview export reflects corrected sample values and normalized G (not legacy allowance wording).  
- [ ] **Signed DOCX download:** Per-advisor **completed** DOCX only when signed artifact exists (frozen; not regenerated after later corrections).  
- [ ] **Bulk ZIP:** Download includes **completed signed forms only**; summary shows completed vs not completed; incomplete rows skipped (not failed); empty ZIP shows message when none completed.

### Advisor path

- [ ] **My Tasks:** Advisory audit sign task appears for assigned advisor only.  
- [ ] **Open own task:** Task link opens advisor review; wrong advisor denied.  
- [ ] **Sign as is:** Signature completes row; **signed DOCX** download; no remarks/uploads required.  
- [ ] **Return:** Mandatory remarks; optional multiple evidence files.  
- [ ] **Superseded task:** Old returned/rejected task cannot sign; message on inactive task; latest resent task can sign.  
- [ ] **Returned state:** After return, sign/return controls hidden until registrar resends.

### Permissions

- [ ] **Registrar page:** Normal advisor cannot open registrar audit or run pages.  
- [ ] **Wrong advisor:** Cannot open another advisor’s review URL.  
- [ ] **Registrar cannot sign:** POST sign/return on advisor review returns forbidden for registrar.  
- [ ] **Advisor cannot bulk export:** Bulk ZIP URL forbidden for advisor.

### Central audit log (spot-check)

- [ ] **`ADVISORY_AUDIT_GENERATED`** on run create.  
- [ ] **`ADVISORY_AUDIT_COMMENTS_UPDATED`** on comment save.  
- [ ] **`ADVISORY_AUDIT_SENT_TO_ADVISOR`** on send.  
- [ ] **`ADVISORY_AUDIT_RETURNED_BY_ADVISOR`** on advisor return.  
- [ ] **`ADVISORY_AUDIT_RESENT_TO_ADVISOR`** on resend.  
- [ ] **`ADVISORY_AUDIT_ADVISOR_SIGNED`** / **`ADVISORY_AUDIT_COMPLETED`** on sign-off.  
- [ ] **`ADVISORY_AUDIT_EXPORTED`** (`signed=true`) on signed DOCX download (once per row).  
- [ ] **`ADVISORY_AUDIT_BULK_EXPORTED`** on bulk ZIP when at least one completed form exported.  
- [ ] **`ADVISORY_AUDIT_SAMPLE_CORRECTED`** on registrar manual sample edit.

---

## Final Year Projects — cycle-first smoke (`/final-year-projects/`)

Prepare one cycle with **`FYP_ENABLE_AI_PROPOSAL_REVIEW`**, **`FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW`**, **`FYP_ENABLE_STUDENT_ASSIGNMENT`**, **`FYP_ENABLE_HOU_APPROVAL`** on (local/dev defaults). Use **`FYP_AI_REVIEW_PROVIDER=mock`** unless testing real AI with worker + Redis.

### Proposal → HoU package

- [ ] **Supervisor submit:** Proposal submits without legacy template-open gate.
- [ ] **AI review:** Request AI-assisted review completes (mock sync or worker path); card shows advisory guidance; **one review per content version** (no redundant “request again”).
- [ ] **LPC decision:** Assigned Level PC records Approve / Approve with modifications / Reject; task shows proposal title context.
- [ ] **HoU package:** PC/UPC compiles and submits package; HoU per-proposal approve/return; returned proposal routes to LPC or replacement per H2D.
- [ ] **Similarity:** AI card shows previous-title and/or current-cycle similarity when matches exist (no student names in payload).

### Student assignment → workspace

- [ ] **Assignment gate:** Students cannot be assigned until proposal is HoU-approved per package rules.
- [ ] **Draft assignment:** Manage students on proposal works in draft mode for permitted roles.
- [ ] **Workspace:** After draft students, **Finalize student group and open workspace** creates **`FYPProjectWorkspace`**; compact workspace hub loads for supervisor / Level PC / PC / HoU (read-only for HoU).
- [ ] **Correction:** Active correction request shows indicator on workspace hub when applicable (no history dump on hub).

### Assessment plan + components

- [ ] **UPC plan:** Assessment task plan confirm/apply at specialization level; total weight 100% before submit.
- [ ] **Workspace hub:** Assessment plan summary shows Confirmed when approved; component deep links open (logbook, supervisor assessment, interim, final/poster, report review, assessment summary, exports when enabled).
- [ ] **Legacy tasks hidden:** With **`FYP_ENABLE_ADVANCED_WORKFLOW`** off, dashboard does not surface legacy template-only FYP tasks unrelated to cycle-first flow.

### Permissions / branch

- [ ] **Cross-branch:** User from another branch cannot open workspace or proposal deep URLs (**403**).
- [ ] **Dashboard tile:** FYP entry tile loads; cycle → specialization → proposals/workspaces navigation works.

### Central audit log (spot-check)

- [ ] **`FYP_AI_PROPOSAL_REVIEW_*`**, **`FYP_COORDINATOR_PROPOSAL_*`**, **`FYP_HOU_*`**, **`FYP_PROJECT_WORKSPACE_*`**, **`FYP_ASSESSMENT_PLAN_*`** as applicable to the path exercised.

---

## Course Workspace — My Courses / archive (`/course-workspace/`)

Requires a resolved **current** `AcademicTermSequence` (not a far-future seeded term).

### Assignment + CDP create

- [ ] **PC Assign Coordinators:** PC can assign a Course Coordinator within **branch + unit** (cross-specialization OK); other branch/unit denied.
- [ ] **My Courses:** Assigned staff see role badges; Archives section lists previous/archived rows.
- [ ] **CDP create:** Only current-term **COORDINATOR** assignments appear; lecturer/instructor assignment alone cannot create; archived offerings do not appear.

### HoU semester archive (H1F-A)

- [ ] **PC request:** **Request Semester Archive** submits for current term + PC unit; duplicate pending blocked.
- [ ] **HoU review:** HoU sees pending for same branch+unit; Approve archives matching ACTIVE offerings; Return with remarks does not archive; PC sees returned remarks and can resubmit.
- [ ] **After approve:** Assign Coordinators shows archived-scope message; CDP create no longer offers those courses; offerings remain visible under **Archives** with Archived badge.
- [ ] **Audit:** `COURSE_TERM_ARCHIVE_REQUESTED` / `_RETURNED` / `_APPROVED` and `COURSE_OFFERING_ARCHIVED` appear in central Audit Log; opening My Courses / review pages does not add noise.

### Staff Timetable (H2B-C / H2B-D / H2B-D-B / H2B-E / H2B-E-B / H2B-E-C / H2B-F / H2B-G / H2B-H)

- [ ] **Semester QA card:** Not started → Create; otherwise **View timetable** only (status/helper text retained). No Revise / Generate / Download / Regenerate on the card.
- [ ] **Detail — Approved:** **Revise timetable** + **Download approved timetable** + Back. Helper: ready / will generate / will refresh before download. Pre-signature legacy warning when staff/PC signatures missing.
- [ ] **Detail — Draft/revision/returned:** Edit + Open grid + Submit (opens **Sign and submit** modal) + Back. No Official DOCX generation action while not approved.
- [ ] **Official timetable DOCX (H2B-G/H):** top workload band matches Weekly workload summary (grouped course + custom rows); no empty PROJECT SUPERVISION / COMMITTEE; **TOTAL WEEKLY WORKLOAD HOURS**; Instructor grid labels include **P** + room when present; staff + PC signature images when present; regenerate if stale (`generated_docx_version` / signatures / `reviewed_at`); plain current download does not re-audit.
- [ ] **Edit (H2B-F/G):** Role-aware course code (Instructor **P**); Theory vs Practical hours column; **Weekly workload summary** grouped by course/custom title (no Project/Committee inputs); Total contact hours + Total weekly workload hours helper; Sun–Thu **time in/out dropdowns**.
- [ ] **Revision (H2B-E-B/H):** From Approved detail, revise → Draft revision (clears working signatures); re-submit with fresh staff signature → My Tasks; re-approve with fresh PC signature unlocks Official DOCX.
- [ ] **Grid (H2B-F):** Course section requires **Room/Location**; custom optional; labels `CODE[P] // section // location`; contiguous blocks render as one **rowspan** cell; placed list shows staff-facing times + location.
- [ ] **Submit / Review (H2B-H):** grid complete; course-section locations filled; PC/Deputy routing; **Sign and submit** / **Sign and approve** modals (canvas or PNG/JPEG); Return unchanged.
- [ ] **Audit:** `STAFF_TIMETABLE_*` including **`STAFF_TIMETABLE_REVISION_STARTED`** and **`STAFF_TIMETABLE_DOCX_GENERATED`**; no page-view / plain-download audit.
- [ ] **Not yet:** Course File Audit full review UI / DOCX; PC File Audit.

### Course File Audit readiness (H2C-A)

- [ ] **Semester QA evidence rows:** Staff Timetable / Approved CDP / Marks Record / Assessment Files / Course Material / Course material is updated show Available / Pending / Yes / No from existing modules (not Coming next when evidence exists).
- [ ] **Marks Record (4):** Available only when CGA is **Approved** (not draft/submitted).
- [ ] **Assessment Files (5):** Available when required Exam Moderation is approved (Final always; Mid only if Mid EM or CDP Mid assessment exists).
- [ ] **Course Material (6) / 6.1:** Available / Yes / No from completed Course Audit + `updated_vs_previous` criterion.
- [ ] **Opening Semester QA** does not create Course File Audit rows or Audit Log noise.
- [ ] **Not yet:** CFA review/edit UI, DOCX placeholders cf01–cf16, staff acknowledgement UI, PC File Audit.

### Course Review & Reports (H2C-B1)

- [ ] **Button:** My Courses shows **Course Review & Reports** only for superuser, HoU (same unit), and Quality Assurance Committee **HEAD** (QA Unit Coordinator). Hidden for normal staff, course coordinators, and QA **MEMBER**.
- [ ] **Listing:** Current-term active offerings only; grouped by specialization → course → staff; Instructor display code uses **P** suffix; current evidence score/result shown; archived and cross-unit offerings excluded.
- [ ] **Verify Results:** POST queues a pending **`CourseReviewVerificationEntry`** (no duplicate); central audit **`COURSE_REVIEW_VERIFICATION_QUEUED`** once.
- [ ] **Results to Verify:** Shows queued rows; **Remove** soft-sets REMOVED + **`COURSE_REVIEW_VERIFICATION_REMOVED`**; Evidence Verification placeholder is read-only.
- [ ] **Coming next:** Course File Audit Checklist disabled; no DOCX generation; no hardcoded Windows template path.
- [ ] **No audit** for opening listing / verify queue / score calculation / placeholder detail.
- [ ] **Not yet:** Manual QA result editing, confirmation, final QA score, CFA Checklist DOCX (H2C-B2/B3).

---

## Sign-off

- [ ] Ready for wider trial / merge (delete as appropriate)
