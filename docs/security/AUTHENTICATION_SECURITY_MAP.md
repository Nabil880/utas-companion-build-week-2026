# Authentication security map (AUTH-SEC-1)

This document supports technical security review of UTAS Companion local authentication. It describes what is implemented, where it lives, and what is never stored or logged.

## Authentication foundation

- **Framework:** Django `django.contrib.auth` with custom backends in `apps/accounts/backends.py` (`ModelBackend`, `StaffProfileBackend`, `StaffConfigBackend`).
- **Login route:** `accounts/login/` → `apps/accounts/views.login_view` (name `login`).
- **Logout:** `accounts/logout/` → `logout_view`.
- **First-time password:** `accounts/set-password/` when the user has no usable password.
- **Staff profiles:** `apps/accounts/models.StaffProfile` linked to `User`.
- **Sessions:** Django session middleware; no Clerk or external IdP in this phase.

## Password storage

- **Preferred hasher:** `Argon2PasswordHasher` (first in `PASSWORD_HASHERS` in `utascompanion/settings.py`).
- **Fallback hashers:** PBKDF2 and others remain listed so existing password hashes continue to work; Django re-hashes on successful login when the preferred hasher changes.
- **Validators:** Django built-in validators plus optional `apps.auth_security.validators.PwnedPasswordValidator` (k-anonymity; off by default).

## Brute-force protection

| Item | Location |
|------|----------|
| App | `apps/auth_security/` |
| Event model | `apps/auth_security/models.AuthSecurityEvent` |
| Service logic | `apps/auth_security/services.py` |
| Identifier hashing | `apps/auth_security/hashing.py` |
| Login integration | `apps/accounts/views.login_view` |

### Thresholds (settings)

Configured in `utascompanion/settings.py` (overridable via environment):

- `AUTH_SECURITY_ENABLED`
- `AUTH_SECURITY_FAILURE_WINDOW_MINUTES` (default 15)
- `AUTH_SECURITY_USERNAME_FAILURE_LIMIT` (default 5)
- `AUTH_SECURITY_IP_FAILURE_LIMIT` (default 20)
- `AUTH_SECURITY_LOCKOUT_MINUTES` (default 15)
- `AUTH_SECURITY_PROGRESSIVE_LOCKOUT` (default on)
- `AUTH_SECURITY_HASH_KEY` (optional dedicated HMAC key; falls back to `SECRET_KEY`)

Counters use Django cache when available, with `AuthSecurityEvent` rows for audit and DB fallback.

### User-facing messages

- Failed login: generic — *"Unable to sign in with the provided credentials."* (same for unknown username and wrong password).
- Lockout: *"Too many sign-in attempts. Please try again later or contact the system administrator."*
- Messages never state that a username exists or is locked.

## Breached-password check

- **Validator:** `apps.auth_security.validators.PwnedPasswordValidator`
- **Setting:** `AUTH_SECURITY_PWNED_PASSWORD_CHECK_ENABLED` (default `False`)
- **Method:** SHA-1 prefix to Have I Been Pwned range API (k-anonymity; full password never sent).
- **Unavailable API:** fails open; records `PASSWORD_POLICY_CHECK_UNAVAILABLE` on `AuthSecurityEvent`.
- **Used on:** `set_password_view` via `validate_password()`; no new public password-reset flow in this phase.

## Session and cookie security

In `utascompanion/settings.py`:

- `SESSION_COOKIE_HTTPONLY=True`
- `SESSION_COOKIE_SAMESITE` / `CSRF_COOKIE_SAMESITE` (default `Lax`)
- `CSRF_COOKIE_HTTPONLY` (default on)
- `SESSION_COOKIE_SECURE` / `CSRF_COOKIE_SECURE` / `SECURE_HSTS_SECONDS` env-controlled; relaxed when `DEBUG=1` or test settings for local HTTP.

Production TLS termination uses existing `SECURE_PROXY_SSL_HEADER` and `SECURE_SSL_REDIRECT` blocks.

## Logging: what is stored vs never stored

### `AuthSecurityEvent` (high-volume safe store)

May include: `event_type`, salted hashes of username/IP/user-agent, optional `user` FK on success, `request_path`, safe `metadata_json` (e.g. lock scope, `locked_until` ISO timestamp, failure counts).

**Never stored:** plaintext passwords, password length, session IDs, CSRF tokens, cookies, raw IP by default (hashed only).

### Central `AuditLog` (low-volume)

Written for major auth security events only, e.g. `LOGIN_LOCKED`, `PASSWORD_BREACH_BLOCKED`. Routine `LOGIN_FAILED` rows stay in `AuthSecurityEvent` only.

Dashboard labels: `apps/dashboard/audit_display.py` (`_ACTION_LABEL_OVERRIDES`, `AuthSecurity` module mapping).

## Demo: brute-force lockout (safe)

1. Use a test user in dev with a known password.
2. Set low limits temporarily, e.g. `AUTH_SECURITY_USERNAME_FAILURE_LIMIT=3` in env.
3. Submit wrong passwords at `/accounts/login/` until the lockout message appears.
4. Confirm correct password is rejected while locked.
5. Wait for `AUTH_SECURITY_LOCKOUT_MINUTES` or clear cache / delete recent `LOGIN_LOCKED` events in admin for reset.
6. Confirm successful login clears counters.

## AUTH-SEC-2 — Local MFA / TOTP

| Item | Location |
|------|----------|
| Models | `UserMFASetting`, `UserMFARecoveryCode` in `apps/auth_security/models.py` |
| Crypto | `apps/auth_security/mfa_crypto.py` (AES-GCM secret wrap, recovery code HMAC) |
| Services | `apps/auth_security/mfa_services.py` |
| Account UI | `apps/accounts/views_mfa.py`, templates under `templates/accounts/` |
| Login step-up | `apps/accounts/views.login_view` → `mfa_verify_login` |

### Flow

1. **Password** remains the first factor (with AUTH-SEC-1 brute-force protection).
2. **TOTP** (authenticator app) is the second factor when MFA is enabled for that user.
3. **Recovery codes** (one-time, shown once at setup/regeneration) unlock sign-in if the app is lost.

### Storage

- TOTP secrets: **encrypted at rest** (`encrypted_totp_secret`), never plaintext in DB.
- Recovery codes: **HMAC-SHA256 hashes only** (`code_hash`); plaintext shown once in session then discarded.
- Pending setup secret: **session only** until confirm (`auth_mfa_pending_totp_secret`).
- Pending login: `pending_mfa_user_id` in session until MFA verify (15-minute expiry); user is **not** fully logged in until verify succeeds.

### Settings

- `AUTH_SECURITY_MFA_ENABLED` (default on)
- `AUTH_SECURITY_MFA_ISSUER` (default `UTAS Companion`)
- `AUTH_SECURITY_MFA_RECOVERY_CODE_COUNT` (default 8)
- `AUTH_SECURITY_MFA_REQUIRED_FOR_SUPERUSERS` / `AUTH_SECURITY_MFA_REQUIRED_FOR_STAFF` (default off — no global mandate in this phase)

### MFA routes

- `/accounts/security/` — account security overview
- `/accounts/security/mfa/setup/` — enable MFA
- `/accounts/security/mfa/recovery-codes/` — view/regenerate recovery codes
- `/accounts/security/mfa/disable/` — disable MFA (POST + TOTP or recovery proof)
- `/accounts/login/mfa/` — complete sign-in after password

### Never logged

- TOTP secret, submitted 6-digit codes, recovery codes, `otpauth` URI contents in audit payloads or `AuthSecurityEvent.metadata_json`.

### Leadership comparison note

This does not claim to replace enterprise SSO, but it provides **local defense-in-depth** comparable to controls leadership asked about: brute-force protection, hardened password hashing, optional leaked-password checks, **optional MFA**, and safe audit logging—without Clerk, Auth0, or other third-party identity providers.

## AUTH-SEC-3 — Authentication Security Center & demo evidence

| Item | Location |
|------|----------|
| Staff account page | `/accounts/security/` — `account_security` |
| Superuser overview | `/accounts/security/overview/` — `auth_security_overview` |
| Overview context | `apps/auth_security/overview.py` |
| Discoverability | Topbar menu + dashboard “Account Security” card |

### Visible to all authenticated staff

- MFA status, recovery codes remaining, last verification time
- Actions: set up MFA, regenerate recovery codes, disable MFA
- Short “Authentication protections active” summary (hashing, rate limits, encryption, logging)

### Visible to superusers only

- Authentication Security Overview: posture cards, brute-force thresholds (configured limits only), MFA aggregate counts, last 20 `AuthSecurityEvent` rows (safe metadata), implementation file map
- “Recommended before production” warnings when secure cookies, pwned check, or superuser MFA gaps are detected

### Intentionally never displayed

- Raw IP addresses, user agents, session IDs, CSRF tokens
- Passwords, TOTP secrets, recovery codes, encrypted secret blobs
- Username/IP hashes from `AuthSecurityEvent`
- `SECRET_KEY` or other key material

### Demo talking points (AVC / VC)

1. **Defense in depth:** brute-force limits → Argon2 passwords → optional breached-password check → optional MFA step-up.
2. **No third-party IdP required** for these controls; suitable for departmental trial and technical review.
3. **Evidence without leakage:** `AuthSecurityEvent` + central `AuditLog` for major MFA changes; overview page shows posture and file map for auditors.
4. **Staff self-service:** `/accounts/security/` for MFA lifecycle without admin intervention.
5. **Production checklist:** overview warnings highlight secure cookies, pwned check, and privileged-account MFA before go-live.

## AUTH-SEC-4 — Email OTP & password reset

| Item | Location |
|------|----------|
| Model | `AuthEmailOTPChallenge` in `apps/auth_security/models.py` |
| Services | `apps/auth_security/email_otp.py` |
| Login step-up | `apps/accounts/views.py` → `apps/accounts/views_email_otp.py` |
| Password reset | `apps/accounts/views_password_reset.py` |

### Deployment model

- **Render** hosts the Django app; **GoDaddy / Microsoft 365 / any SMTP provider** can host the mailbox and DNS for `no-reply@utascompanion.com` (or your domain).
- Configure **`EMAIL_*`** and **`AUTH_SECURITY_EMAIL_OTP_*`** via environment variables on Render (or `.env` locally). **No SMTP credentials in the database** and no admin UI to edit them.
- **Local dev:** `EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend` (default in settings when unset).
- **Production:** `django.core.mail.backends.smtp.EmailBackend` with `EMAIL_HOST`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL`.

### OTP storage & safety

- OTPs are **HMAC-hashed** (challenge `correlation_id` + `otp_nonce`); **never stored or logged in plaintext**.
- Short-lived challenges (`AUTH_SECURITY_EMAIL_OTP_TTL_SECONDS`, default 600).
- Resend cooldown, max verify attempts, daily limits per user and IP.
- `delivery_email` cleared after successful verify; only `recipient_hash` retained for correlation.

### Routes

- `/accounts/login/email-otp/` — complete sign-in after password (when login email OTP enabled)
- `/accounts/password-reset/` — request code (generic response, no enumeration)
- `/accounts/password-reset/verify/` — verify OTP
- `/accounts/password-reset/confirm/` — set new password

### Settings (defaults)

- `AUTH_SECURITY_EMAIL_OTP_ENABLED` — **off** until you enable email infrastructure
- `AUTH_SECURITY_EMAIL_OTP_LOGIN_ENABLED` — **off** (optional login step-up)
- `AUTH_SECURITY_EMAIL_OTP_PASSWORD_RESET_ENABLED` — **on** when email OTP is enabled

### Login order

1. Password + brute-force (AUTH-SEC-1)
2. **TOTP MFA** if enabled for user (AUTH-SEC-2) — takes precedence over email OTP
3. **Email OTP** if login email OTP enabled and user has email
4. Otherwise complete login

Users **without email** are not forced through email OTP unless login email OTP is enabled; then they see a safe admin-contact message (no enumeration before password).

### Never logged

- OTP code, email body, SMTP credentials, session keys, passwords.

## AUTH-SEC-4.1 — Email OTP production readiness

| Item | Location |
|------|----------|
| Readiness helper | `apps/auth_security/email_readiness.py` → `get_email_otp_readiness()` |
| Test email | `apps/auth_security/email_test.py` (superuser POST from overview) |
| Production env example | `.env.production.example` |
| System checks | `apps/auth_security/checks.py` (warnings only) |

### Operations

- **Render** hosts the app; **SMTP/mailbox/DNS** (GoDaddy, Microsoft 365, etc.) via `EMAIL_*` environment variables only.
- **No SMTP credentials in the database** or admin UI; overview shows **masked** host/from/user and readiness only.
- **Send test email:** superuser-only, POST to `/accounts/security/overview/send-test-email/`, delivers only to `request.user.email`, no OTP in body.
- Enable `AUTH_SECURITY_EMAIL_OTP_ENABLED` after SMTP test succeeds; enable **login OTP** only when staff emails are complete.

### Audit

- `AUTH_EMAIL_TEST_SENT`, `AUTH_EMAIL_TEST_FAILED`, `AUTH_EMAIL_TEST_BLOCKED` on `AuthSecurityEvent` + central `AuditLog` (recipient hash only, no body/password/SMTP secret).

## AUTH-SEC-5 — Mandatory MFA policy rollout

| Item | Location |
|------|----------|
| Policy service | `apps/auth_security/mfa_policy.py` |
| Enrollment middleware | `apps/auth_security/middleware.py` |
| Settings | `AUTH_SECURITY_MFA_REQUIRED_FOR_SUPERUSERS`, `_FOR_STAFF`, `_FOR_ALL_USERS` (default **off**) |

### Rollout order (recommended)

1. Keep optional MFA available (`AUTH_SECURITY_MFA_ENABLED=1`).
2. Ask superusers to enroll voluntarily via `/accounts/security/`.
3. Set `AUTH_SECURITY_MFA_REQUIRED_FOR_SUPERUSERS=1` on Render; restart.
4. Later `AUTH_SECURITY_MFA_REQUIRED_FOR_STAFF=1` when staff emails and training are ready.
5. Use `AUTH_SECURITY_MFA_REQUIRED_FOR_ALL_USERS=1` only for institution-wide mandate.

### Emergency rollback

Set policy env flags to `0` and restart the web service. No per-user bypass in this phase.

### Login behavior

| User state | Behavior |
|------------|----------|
| MFA enabled | Existing TOTP step-up at `/accounts/login/mfa/` |
| Policy applies, MFA not set up | Logged in; restricted to security/MFA routes until enrollment |
| No policy | Unchanged |

### Disable

Users covered by policy **cannot disable MFA** (`MFA_DISABLE_BLOCKED_BY_POLICY`).

### Audit

- `MFA_SETUP_REQUIRED` — mandatory user enters enrollment after password login
- `MFA_DISABLE_BLOCKED_BY_POLICY` — disable attempt blocked

No secrets, recovery codes, or TOTP values in payloads.

## Future optional hardening (out of scope)

- Institutional SSO (SAML/OIDC)
- WebAuthn / passkeys
- CAPTCHA after threshold
- Email OTP
- Mandatory MFA for all staff (policy flag exists but defaults off)
