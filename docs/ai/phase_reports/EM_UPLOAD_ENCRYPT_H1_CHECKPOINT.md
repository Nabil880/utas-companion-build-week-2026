# Exam Moderation — Upload and Encrypt workflow checkpoint (EM-UPLOAD-ENCRYPT-H1)

Internal phase report for **H1A** (implementation) and **H1B** (docs/copy cleanup). Prepared for **departmental deployment and wider trial** — not institution-wide production rollout.

---

## A. Problem

The owner edit page combined **Save**, **Generate shared package key**, and **I have copied the secure package key** into a confusing three-step flow. Staff were told to **Save** to encrypt files, then generate a key, then acknowledge copying before submit — too many buttons with overlapping meaning.

---

## B. Previous flow

1. Select PDFs in upload slots.
2. Click **Save** → files encrypted via `process_edit_secure_uploads_from_post`.
3. Click **Generate shared package key** → one-time key in session.
4. Click **I have copied the secure package key** → `owner_key_revealed_at` set.
5. **Submit to Moderator** allowed only after acknowledgement.

Submit with new file inputs in the same POST could encrypt then block, adding further confusion.

---

## C. New flow

1. **Save** — draft/save for form fields (CLOs, matrix, enrolled count, etc.). May still encrypt selected files on save to avoid data loss; UI does not instruct Save for encryption.
2. **Upload and Encrypt** — primary path: encrypt selected files + generate package key if missing + show one-time key.
3. **Copy key** — client-side copy button when key is shown in session.
4. **Submit to Moderator** — allowed when encrypted uploads + shared package key exist. No acknowledgement step.

Secondary: **Rotate shared package key** unchanged; **Generate shared package key** kept as secondary fallback if files were encrypted via Save only.

---

## D. Backend behavior

| Action | POST name | Behavior |
|--------|-----------|----------|
| Upload and Encrypt | `upload_and_encrypt=1` | Early exit: validate file inputs → `process_edit_secure_uploads_from_post` (flash suppressed) → `generate_package_secret` if needed → session stash → audit → redirect |
| Save | (default submit) | Full edit save; may encrypt files if selected |
| Submit / Resubmit | `submit_to_moderator` / `resubmit_to_moderator` | Does **not** run secure upload processing; blocks if POST includes new file inputs |

**Removed:** `acknowledge_package_secret` early-exit handler.

**Submit gate (`package_secret.py`):** requires active secure uploads + package key where applicable; **`owner_key_revealed_at` does not block submit**.

Unified blocker when package path incomplete or new files on submit:

> Upload and encrypt the exam files first before submitting to the moderator.

---

## E. UI behavior

- **Upload and Encrypt** button + helper below exam upload slots (`edit.html`).
- Package secret panel: key helper *Copy this key and store it securely…*; no acknowledgement button; Generate de-emphasized (secondary).
- **Copy key** button unchanged (`data-copy-target="package-shared-access-key"`).
- Save-first / acknowledge-before-submit copy removed from templates.

---

## F. Submit validation

- Encrypted uploads + shared package key required (secure path).
- No copied-key acknowledgement.
- New file inputs on submit/resubmit POST → unified upload-and-encrypt message (files not auto-encrypted on submit).
- Enrolled count / v1 / v2 / key-answers checks unchanged for incomplete secure packages.
- Legacy artifact-only drafts unchanged (no package key gate when no secure uploads).

---

## G. Security / audit impact

- **No change** to AES-256-GCM encryption, rotation, moderator/PC unlock, final export, or purge.
- Plaintext key **never** stored in DB or audit.
- Key generation still audited: `EXAM_PACKAGE_SECRET_CREATED`, `EXAM_MODERATION_PACKAGE_KEY_GENERATED`.
- `EXAM_MODERATION_SECURE_KEY_REVEALED` no longer emitted from UI (legacy helper retained).
- **`owner_key_revealed_at`** / **`owner_key_revealed_by`** retained on `ExamModerationPackageSecret` (migration `0028`); cleared on rotate; not submit-gating.

---

## H. Tests

**H1A targeted (Docker):**

```bash
docker compose exec web python manage.py test \
  tests.test_exam_moderation_package_secret \
  tests.test_exam_moderation_upload_requirements \
  --noinput
```

**Result:** **54/54 OK**

Coverage includes: Upload and Encrypt encrypts + generates key; no submit on that action; Save draft + save-with-files; submit without package blocked; submit with package without ack; rotation; copy button; old ack/Save-first strings absent; no plaintext key in audit payloads.

**Full suite not run** per phase scope.

---

## I. Remaining backlog

- Optional: remove unused `package_secret_needs_acknowledgement` template context after live trial.
- Optional: migration to drop `owner_key_revealed_*` only if explicitly requested (not needed today).
- Broader secure-package UX review after departmental trial.
- Unrelated Exam Moderation work remains in separate tracks (EM-R4B templates, invigilation, etc.).

---

## Files touched (H1A + H1B)

| Area | Files |
|------|--------|
| Views | `apps/exam_moderation/views.py` |
| Gates | `apps/exam_moderation/package_secret.py` |
| Upload helper copy | `apps/exam_moderation/view_helpers_secure.py` |
| Templates | `templates/exam_moderation/edit.html`, `partials/package_secret_panel.html` |
| Tests | `tests/test_exam_moderation_package_secret.py`, `tests/test_exam_moderation_upload_requirements.py` |
| Docs | `docs/ai/DELIVERY_LEDGER.md`, `MODULE_REGISTRY.md`, `OPEN_BACKLOG.md`, this report |

**Migrations:** none.
