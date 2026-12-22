"""The page editor's Users screens, closed to everyone (see `wagtail_users.py`)."""
from wagtail.permission_policies.base import BasePermissionPolicy
from wagtail.users.views.users import UserViewSet


class NobodyPermissionPolicy(BasePermissionPolicy):
    """Says no to every action for every person, superusers included. Nobody is listed as holding any permission."""

    def user_has_permission(self, user, action):
        return False

    def user_has_any_permission(self, user, actions):
        return False

    def users_with_any_permission(self, actions):
        return self.model._default_manager.none()

    def users_with_permission(self, action):
        return self.model._default_manager.none()


class NoUsersViewSet(UserViewSet):
    """Wagtail's Users screens with every permission refused: no menu entry, and the addresses under /cms/users/ answer 403."""

    @property
    def permission_policy(self):
        return NobodyPermissionPolicy(self.model)
