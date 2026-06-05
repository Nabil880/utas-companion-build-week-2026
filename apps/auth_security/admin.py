from django.contrib import admin

from .models import AuthEmailOTPChallenge, AuthSecurityEvent, UserMFARecoveryCode, UserMFASetting


@admin.register(AuthSecurityEvent)
class AuthSecurityEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "event_type", "username_hash", "ip_hash", "user", "request_path")
    list_filter = ("event_type",)
    readonly_fields = (
        "created_at",
        "event_type",
        "username_hash",
        "ip_hash",
        "user_agent_hash",
        "user",
        "request_path",
        "metadata_json",
    )
    search_fields = ("username_hash", "ip_hash")

    def has_add_permission(self, request):
        return False


@admin.register(UserMFASetting)
class UserMFASettingAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "is_enabled",
        "confirmed_at",
        "recovery_codes_remaining",
        "last_verified_at",
    )
    list_filter = ("is_enabled",)
    readonly_fields = (
        "user",
        "is_enabled",
        "totp_secret_fingerprint",
        "confirmed_at",
        "last_verified_at",
        "recovery_codes_generated_at",
        "recovery_codes_remaining",
        "created_at",
        "updated_at",
    )
    search_fields = ("user__username",)

    def has_add_permission(self, request):
        return False


@admin.register(UserMFARecoveryCode)
class UserMFARecoveryCodeAdmin(admin.ModelAdmin):
    list_display = ("setting", "used_at", "created_at")
    list_filter = ("used_at",)
    readonly_fields = ("setting", "code_hash", "used_at", "created_at")

    def has_add_permission(self, request):
        return False


@admin.register(AuthEmailOTPChallenge)
class AuthEmailOTPChallengeAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "purpose",
        "status",
        "user",
        "attempts_count",
        "resend_count",
        "expires_at",
    )
    list_filter = ("purpose", "status")
    readonly_fields = (
        "user",
        "recipient_hash",
        "purpose",
        "otp_hash",
        "otp_nonce",
        "status",
        "attempts_count",
        "resend_count",
        "created_at",
        "expires_at",
        "verified_at",
        "last_sent_at",
        "ip_hash",
        "user_agent_hash",
        "correlation_id",
        "metadata_json",
    )
    exclude = ("delivery_email",)

    def has_add_permission(self, request):
        return False
