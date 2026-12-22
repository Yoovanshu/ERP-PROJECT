from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = "core"
    label = "core"
    verbose_name = "Core: accounts, roles, audit, notifications"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from django.contrib.auth.signals import user_login_failed

        from . import checks, handlers_passkeys, module  # noqa: F401  module registers core nav items; checks registers the system check; handlers_passkeys subscribes to events
        from .admin_audit import install_wagtail_hook
        from .signin_guard import on_login_failed

        # A failed password check from anywhere (our sign-in page, or any code that calls authenticate()) is counted and logged.
        user_login_failed.connect(on_login_failed, dispatch_uid="fcb_login_failed")
        # Every action in the website editor (/cms/) also becomes a `cms_change` audit event.
        install_wagtail_hook()
