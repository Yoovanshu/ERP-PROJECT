"""Accounts, notifications, files and platform settings."""
from django.urls import path

from . import views, views_account_requests, views_google, views_lifecycle, views_passkeys, views_password, views_people, views_public, views_recovery, views_session, views_settings, views_two_step

app_name = "core"

urlpatterns = [
    # Reporting a security problem (public)
    path(".well-known/security.txt", views_public.security_txt, name="security_txt"),
    path("security/", views_public.security_page, name="security"),
    # Signing in
    path("accounts/login/", views.login_view, name="login"),
    path("accounts/demo-login/", views.demo_login, name="demo_login"),
    path("accounts/google/", views_google.google_start, name="google_start"),
    path("accounts/google/callback/", views_google.google_callback, name="google_callback"),
    path("accounts/logout/", views.logout_view, name="logout"),
    path("accounts/welcome/<uidb64>/<token>/", views.welcome, name="welcome"),
    path("accounts/two-step/", views_two_step.two_step_verify, name="two_step_verify"),
    path("accounts/two-step/setup/", views_two_step.two_step_setup, name="two_step_setup"),
    path("accounts/two-step/off/", views_two_step.two_step_disable, name="two_step_disable"),
    path("accounts/two-step/recovery/", views_recovery.recovery_sign_in, name="recovery_sign_in"),
    path("accounts/two-step/lost/", views_account_requests.two_step_lost, name="two_step_lost"),
    path("accounts/confirm-email/<uuid:pk>/<token>/", views_account_requests.confirm_email, name="confirm_email"),
    path("accounts/password/", views_password.PasswordChange.as_view(), name="password_change"),
    path("accounts/password-reset/", views_password.PasswordReset.as_view(), name="password_reset"),
    path("accounts/password-reset/sent/", views_password.PasswordResetSent.as_view(), name="password_reset_sent"),
    path("accounts/password-reset/<uidb64>/<token>/", views_password.PasswordResetConfirm.as_view(), name="password_reset_confirm"),
    path("accounts/sessions/end-others/", views.end_other_sessions, name="end_other_sessions"),
    path("accounts/session/extend/", views_session.extend_session, name="session_extend"),
    # Passkeys (adding needs a fresh confirmation; the JSON endpoints are used by ui/static/ui/js/passkeys.js)
    path("accounts/confirm/", views_passkeys.reauth_view, name="reauth"),
    path("accounts/passkeys/add/", views_passkeys.passkey_add, name="passkey_add"),
    path("accounts/passkeys/<uuid:pk>/remove/", views_passkeys.passkey_remove, name="passkey_remove"),
    path("accounts/passkeys/register/options/", views_passkeys.passkey_register_options, name="passkey_register_options"),
    path("accounts/passkeys/register/verify/", views_passkeys.passkey_register_verify, name="passkey_register_verify"),
    path("accounts/passkeys/sign-in/options/", views_passkeys.passkey_sign_in_options, name="passkey_sign_in_options"),
    path("accounts/passkeys/sign-in/verify/", views_passkeys.passkey_sign_in_verify, name="passkey_sign_in_verify"),
    path("accounts/passkeys/two-step/options/", views_passkeys.passkey_two_step_options, name="passkey_two_step_options"),
    path("accounts/passkeys/two-step/verify/", views_passkeys.passkey_two_step_verify, name="passkey_two_step_verify"),
    # Me
    path("portal/account/", views.account, name="account"),
    path("portal/account/recovery-codes/", views_recovery.recovery_codes_new, name="recovery_codes_new"),
    path("portal/account/email/", views_account_requests.email_change_ask, name="email_change"),
    path("portal/account/requests/<slug:kind>/<uuid:pk>/cancel/", views_account_requests.cancel, name="account_request_cancel"),
    path("portal/switch/<slug:key>/", views.switch_portal, name="switch_portal"),
    path("portal/notifications/", views.notifications, name="notifications"),
    path("portal/notifications/menu/", views.notifications_menu, name="notifications_menu"),
    path("portal/notifications/read-all/", views.notifications_read_all, name="notifications_read_all"),
    path("portal/notifications/<uuid:pk>/", views.notification_open, name="notification_open"),
    path("files/<uuid:pk>/", views.stored_file, name="stored_file"),
    # Platform settings (office console)
    path("portal/settings/", views_settings.settings_home, name="settings"),
    path("portal/settings/modules/", views_settings.modules, name="settings_modules"),
    path("portal/settings/people/", views_people.people, name="settings_people"),
    path("portal/settings/people/invite/", views_people.invite, name="settings_invite"),
    path("portal/settings/people/<int:pk>/", views_people.person, name="settings_person"),
    path("portal/settings/people/<int:pk>/ask/<slug:kind>/", views_account_requests.ask_for_person, name="settings_ask_for_person"),
    path("portal/settings/roles/<uuid:pk>/end/", views_people.end_role, name="settings_end_role"),
    path("portal/settings/account-requests/", views_account_requests.queue, name="account_requests"),
    path("portal/settings/account-requests/<slug:kind>/<uuid:pk>/decide/", views_account_requests.decide, name="account_request_decide"),
    path("portal/settings/approvals/", views_settings.approval_policies, name="settings_approvals"),
    path("portal/settings/approvals/<uuid:pk>/", views_settings.approval_policy, name="settings_approval_policy"),
    path("portal/settings/audit/", views_settings.audit_log, name="settings_audit"),
    path("portal/settings/leavers/", views_lifecycle.leavers, name="settings_leavers"),
]
