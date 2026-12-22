"""Wagtail's `wagtail.users` app with its user list switched off.

`config/settings/base.py` lists `modules.website.wagtail_users.UsersAppConfig` in place of `wagtail.users`. The app is still needed
(Wagtail keeps each editor's own preferences in it), but its Users screens are not: accounts, passwords and roles are managed
in Settings, which writes the audit log. The class is kept apart from the viewset so that Django can load it before any model exists.
"""
from wagtail.users.apps import WagtailUsersAppConfig


class UsersAppConfig(WagtailUsersAppConfig):
    user_viewset = "modules.website.wagtail_viewsets.NoUsersViewSet"
