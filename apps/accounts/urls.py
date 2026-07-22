from django.urls import path
from . import views
from . import views_email_otp
from . import views_mfa
from . import views_password_reset
from . import views_saved_signature
from . import views_staff_reset
from . import views_manage_program_coordination

urlpatterns = [
    path("login/", views.login_view, name="login"),
    path("login/mfa/", views_mfa.mfa_verify_login, name="mfa_verify_login"),
    path("login/email-otp/", views_email_otp.email_otp_verify_login, name="email_otp_verify_login"),
    path("login/email-otp/resend/", views_email_otp.email_otp_resend_login, name="email_otp_resend_login"),
    path("login/email-otp/cancel/", views_email_otp.email_otp_cancel_login, name="email_otp_cancel_login"),
    path("password-reset/", views_password_reset.password_reset_request, name="password_reset_request"),
    path("password-reset/verify/", views_password_reset.password_reset_verify, name="password_reset_verify"),
    path("password-reset/verify/resend/", views_password_reset.password_reset_resend, name="password_reset_resend"),
    path("password-reset/confirm/", views_password_reset.password_reset_confirm, name="password_reset_confirm"),
    path("security/", views_mfa.account_security, name="account_security"),
    path("security/signature/", views_saved_signature.saved_approval_signature_view, name="saved_approval_signature"),
    path(
        "security/signature/dismiss-prompt/",
        views_saved_signature.saved_approval_signature_dismiss_prompt,
        name="saved_approval_signature_dismiss_prompt",
    ),
    path("security/overview/", views_mfa.auth_security_overview, name="auth_security_overview"),
    path(
        "security/overview/send-test-email/",
        views_mfa.auth_security_send_test_email,
        name="auth_security_send_test_email",
    ),
    path("security/mfa/setup/", views_mfa.mfa_setup, name="mfa_setup"),
    path("security/mfa/recovery-codes/", views_mfa.mfa_recovery_codes, name="mfa_recovery_codes"),
    path("security/mfa/disable/", views_mfa.mfa_disable, name="mfa_disable"),
    path("set-password/", views.set_password_view, name="set_password"),
    path("logout/", views.logout_view, name="logout"),
    path("committees/", views.committee_management_view, name="committee_management"),
    path(
        "manage-program-coordination/",
        views_manage_program_coordination.manage_program_coordination_view,
        name="manage_program_coordination",
    ),
    path("staff-passwords/", views_staff_reset.staff_password_reset_list, name="staff_password_reset"),
    path("staff-passwords/<str:username>/force-set/", views_staff_reset.staff_password_reset_force, name="staff_password_reset_force"),
    path("staff-passwords/<str:username>/set-temp/", views_staff_reset.staff_password_reset_set_temp, name="staff_password_reset_set_temp"),
]
