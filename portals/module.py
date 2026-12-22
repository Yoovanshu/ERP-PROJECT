"""Adds the Home entry to each portal's sidebar."""
from core.modules import FCBModule, NavItem, register


@register
class PortalsModule(FCBModule):
    key = "portals"
    title = "Portal shells"
    description = "Home pages and quick-find for the student, faculty, office and admin portals."

    def nav_items(self):
        return [
            NavItem("Home", "portals:student", "house", "student", order=0),
            NavItem("Home", "portals:faculty", "house", "faculty", order=0),
            NavItem("Home", "portals:office", "house", "office", order=0),
            NavItem("Home", "portals:admin", "house", "admin", order=0),
        ]
