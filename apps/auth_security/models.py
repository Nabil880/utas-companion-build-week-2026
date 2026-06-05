from django.conf import settings
from django.db import models


class AuthSecurityEvent(models.Model):
    """Authentication security events (no passwords or secrets)."""

    EVENT_LOGIN_SUCCESS = "LOGIN_SUCCESS"
    EVENT_LOGIN_FAILED = "LOGIN_FAILED"
    EVENT_LOGIN_LOCKED = "LOGIN_LOCKED"
    EVENT_LOGIN_BLOCKED_LOCKOUT = "LOGIN_BLOCKED_LOCKOUT"
    EVENT_PASSWORD_POLICY_BLOCKED = "PASSWORD_POLICY_BLOCKED"
    EVENT_PASSWORD_BREACH_BLOCKED = "PASSWORD_BREACH_BLOCKED"
    EVENT_PASSWORD_POLICY_CHECK_UNAVAILABLE = "PASSWORD_POLICY_CHECK_UNAVAILABLE"
    EVENT_MFA_SETUP_STARTED = "MFA_SETUP_STARTED"
    EVENT_MFA_ENABLED = "MFA_ENABLED"
    EVENT_MFA_SETUP_FAILED = "MFA_SETUP_FAILED"
    EVENT_MFA_VERIFICATION_REQUIRED = "MFA_VERIFICATION_REQUIRED"
    EVENT_MFA_VERIFICATION_SUCCESS = "MFA_VERIFICATION_SUCCESS"
    EVENT_MFA_VERIFICATION_FAILED = "MFA_VERIFICATION_FAILED"
    EVENT_MFA_RECOVERY_CODE_USED = "MFA_RECOVERY_CODE_USED"
    EVENT_MFA_RECOVERY_CODES_REGENERATED = "MFA_RECOVERY_CODES_REGENERATED"
    EVENT_MFA_DISABLED = "MFA_DISABLED"
    EVENT_EMAIL_OTP_CREATED = "EMAIL_OTP_CREATED"
    EVENT_EMAIL_OTP_SENT = "EMAIL_OTP_SENT"
    EVENT_EMAIL_OTP_RESENT = "EMAIL_OTP_RESENT"
    EVENT_EMAIL_OTP_VERIFIED = "EMAIL_OTP_VERIFIED"
    EVENT_EMAIL_OTP_FAILED = "EMAIL_OTP_FAILED"
    EVENT_EMAIL_OTP_EXPIRED = "EMAIL_OTP_EXPIRED"
    EVENT_EMAIL_OTP_RATE_LIMITED = "EMAIL_OTP_RATE_LIMITED"
    EVENT_EMAIL_OTP_SEND_FAILED = "EMAIL_OTP_SEND_FAILED"
    EVENT_PASSWORD_RESET_REQUESTED = "PASSWORD_RESET_REQUESTED"
    EVENT_PASSWORD_RESET_VERIFIED = "PASSWORD_RESET_VERIFIED"
    EVENT_PASSWORD_RESET_COMPLETED = "PASSWORD_RESET_COMPLETED"
    EVENT_PASSWORD_RESET_FAILED = "PASSWORD_RESET_FAILED"
    EVENT_AUTH_EMAIL_TEST_SENT = "AUTH_EMAIL_TEST_SENT"
    EVENT_AUTH_EMAIL_TEST_FAILED = "AUTH_EMAIL_TEST_FAILED"
    EVENT_AUTH_EMAIL_TEST_BLOCKED = "AUTH_EMAIL_TEST_BLOCKED"
    EVENT_MFA_SETUP_REQUIRED = "MFA_SETUP_REQUIRED"
    EVENT_MFA_DISABLE_BLOCKED_BY_POLICY = "MFA_DISABLE_BLOCKED_BY_POLICY"

    EVENT_TYPE_CHOICES = [
        (EVENT_LOGIN_SUCCESS, "Login success"),
        (EVENT_LOGIN_FAILED, "Login failed"),
        (EVENT_LOGIN_LOCKED, "Login locked"),
        (EVENT_LOGIN_BLOCKED_LOCKOUT, "Login blocked (lockout)"),
        (EVENT_PASSWORD_POLICY_BLOCKED, "Password policy blocked"),
        (EVENT_PASSWORD_BREACH_BLOCKED, "Password breach blocked"),
        (EVENT_PASSWORD_POLICY_CHECK_UNAVAILABLE, "Password policy check unavailable"),
        (EVENT_MFA_SETUP_STARTED, "MFA setup started"),
        (EVENT_MFA_ENABLED, "MFA enabled"),
        (EVENT_MFA_SETUP_FAILED, "MFA setup failed"),
        (EVENT_MFA_VERIFICATION_REQUIRED, "MFA verification required"),
        (EVENT_MFA_VERIFICATION_SUCCESS, "MFA verification success"),
        (EVENT_MFA_VERIFICATION_FAILED, "MFA verification failed"),
        (EVENT_MFA_RECOVERY_CODE_USED, "MFA recovery code used"),
        (EVENT_MFA_RECOVERY_CODES_REGENERATED, "MFA recovery codes regenerated"),
        (EVENT_MFA_DISABLED, "MFA disabled"),
        (EVENT_EMAIL_OTP_CREATED, "Email OTP created"),
        (EVENT_EMAIL_OTP_SENT, "Email OTP sent"),
        (EVENT_EMAIL_OTP_RESENT, "Email OTP resent"),
        (EVENT_EMAIL_OTP_VERIFIED, "Email OTP verified"),
        (EVENT_EMAIL_OTP_FAILED, "Email OTP failed"),
        (EVENT_EMAIL_OTP_EXPIRED, "Email OTP expired"),
        (EVENT_EMAIL_OTP_RATE_LIMITED, "Email OTP rate limited"),
        (EVENT_EMAIL_OTP_SEND_FAILED, "Email OTP send failed"),
        (EVENT_PASSWORD_RESET_REQUESTED, "Password reset requested"),
        (EVENT_PASSWORD_RESET_VERIFIED, "Password reset verified"),
        (EVENT_PASSWORD_RESET_COMPLETED, "Password reset completed"),
        (EVENT_PASSWORD_RESET_FAILED, "Password reset failed"),
        (EVENT_AUTH_EMAIL_TEST_SENT, "Security test email sent"),
        (EVENT_AUTH_EMAIL_TEST_FAILED, "Security test email failed"),
        (EVENT_AUTH_EMAIL_TEST_BLOCKED, "Security test email blocked"),
        (EVENT_MFA_SETUP_REQUIRED, "MFA setup required by policy"),
        (EVENT_MFA_DISABLE_BLOCKED_BY_POLICY, "MFA disable blocked by policy"),
    ]

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    event_type = models.CharField(max_length=64, choices=EVENT_TYPE_CHOICES, db_index=True)
    username_hash = models.CharField(max_length=64, blank=True, db_index=True)
    ip_hash = models.CharField(max_length=64, blank=True, db_index=True)
    user_agent_hash = models.CharField(max_length=64, blank=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="auth_security_events",
    )
    request_path = models.CharField(max_length=255, blank=True)
    metadata_json = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["event_type", "created_at"], name="authsec_evt_type_at"),
            models.Index(fields=["username_hash", "created_at"], name="authsec_user_hash_at"),
            models.Index(fields=["ip_hash", "created_at"], name="authsec_ip_hash_at"),
        ]

    def __str__(self):
        return f"{self.event_type} @ {self.created_at:%Y-%m-%d %H:%M}"


class UserMFASetting(models.Model):
    """Per-user TOTP MFA configuration (AUTH-SEC-2)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="mfa_setting",
    )
    is_enabled = models.BooleanField(default=False)
    encrypted_totp_secret = models.TextField(blank=True)
    totp_secret_fingerprint = models.CharField(max_length=64, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_verified_at = models.DateTimeField(null=True, blank=True)
    recovery_codes_generated_at = models.DateTimeField(null=True, blank=True)
    recovery_codes_remaining = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "User MFA setting"
        verbose_name_plural = "User MFA settings"

    def __str__(self):
        state = "enabled" if self.is_enabled else "disabled"
        return f"MFA {state} for user {self.user_id}"


class UserMFARecoveryCode(models.Model):
    """Hashed one-time recovery codes (never store plaintext)."""

    setting = models.ForeignKey(
        UserMFASetting,
        on_delete=models.CASCADE,
        related_name="recovery_codes",
    )
    code_hash = models.CharField(max_length=128)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["setting", "used_at"], name="authsec_mfa_rcpt_used"),
        ]

    def __str__(self):
        return f"Recovery code for setting {self.setting_id}"


class AuthEmailOTPChallenge(models.Model):
    """Short-lived email OTP challenge (AUTH-SEC-4). OTP stored as HMAC hash only."""

    PURPOSE_LOGIN_STEP_UP = "LOGIN_STEP_UP"
    PURPOSE_PASSWORD_RESET = "PASSWORD_RESET"
    PURPOSE_MFA_FALLBACK = "MFA_FALLBACK"

    PURPOSE_CHOICES = [
        (PURPOSE_LOGIN_STEP_UP, "Login step-up"),
        (PURPOSE_PASSWORD_RESET, "Password reset"),
        (PURPOSE_MFA_FALLBACK, "MFA fallback"),
    ]

    STATUS_PENDING = "PENDING"
    STATUS_VERIFIED = "VERIFIED"
    STATUS_EXPIRED = "EXPIRED"
    STATUS_FAILED = "FAILED"
    STATUS_CANCELLED = "CANCELLED"

    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_VERIFIED, "Verified"),
        (STATUS_EXPIRED, "Expired"),
        (STATUS_FAILED, "Failed"),
        (STATUS_CANCELLED, "Cancelled"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="email_otp_challenges",
    )
    recipient_hash = models.CharField(max_length=64, blank=True, db_index=True)
    delivery_email = models.CharField(max_length=254, blank=True)
    purpose = models.CharField(max_length=32, choices=PURPOSE_CHOICES, db_index=True)
    otp_hash = models.CharField(max_length=128)
    otp_nonce = models.CharField(max_length=64)
    status = models.CharField(
        max_length=16,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
        db_index=True,
    )
    attempts_count = models.PositiveSmallIntegerField(default=0)
    resend_count = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    expires_at = models.DateTimeField(db_index=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    last_sent_at = models.DateTimeField(null=True, blank=True)
    ip_hash = models.CharField(max_length=64, blank=True)
    user_agent_hash = models.CharField(max_length=64, blank=True)
    correlation_id = models.CharField(max_length=64, unique=True)
    metadata_json = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "purpose", "status"], name="authsec_eotp_usr_purp"),
            models.Index(fields=["purpose", "status", "created_at"], name="authsec_eotp_purp_at"),
        ]

    def __str__(self):
        return f"Email OTP {self.purpose} ({self.status})"
