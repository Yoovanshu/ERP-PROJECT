"""Core plugs its own pages (settings, notifications) into the portals like any module.

The Settings pages belong to two portals: office staff and the Dean see the people, approval chains and audit log pages in the
Office portal; the super admin sees the same pages plus Modules in the Admin portal. Each sidebar entry is listed for exactly the
portals whose views open it, so the menu never shows a page the view refuses (the test `test_admin_portal.py` checks this).
"""
from .modules import FCBModule, NavItem, Widget, register


def _unread(user):
    return user.notifications.filter(read_at__isnull=True).count()


def _requests_waiting(user):
    """How many account requests (two-step resets, sign-in email changes) wait for this Dean or super admin to decide."""
    from .account_requests import waiting_count

    return waiting_count(user) or None


# The cards on the admin home page: title, text, address (a URL name, or a path starting with /), icon.
ADMIN_CARDS = [
    ("People and roles", "Invite people, give and end roles, switch accounts off or on, resend sign-in links.", "core:settings_people", "users"),
    ("Modules", "Switch whole features on or off. Menus update by themselves.", "core:settings_modules", "blocks"),
    ("Approval chains", "See who approves what. Only the Dean changes a chain.", "core:settings_approvals", "route"),
    ("Audit log", "Every change, approval and export. Read only: nobody can change it.", "core:settings_audit", "scroll"),
    ("Website editor", "Edit the public pages, images and documents.", "/cms/", "square-pen"),
]


def _admin_card(index):
    """The context of one admin card, built when the page is drawn (so the addresses are looked up then)."""
    def context(request):
        from django.urls import reverse

        title, text, target, icon = ADMIN_CARDS[index]
        return {"title": title, "text": text, "url": target if target.startswith("/") else reverse(target), "icon": icon}

    return context


@register
class CoreModule(FCBModule):
    key = "core"
    title = "Core"
    description = "Accounts, roles, approval chains, audit log, notifications and private files."

    def nav_items(self):
        items = []
        for portal in ("student", "faculty", "office", "admin"):
            items.append(NavItem("Notifications", "core:notifications", "bell", portal, order=900, section="You", badge=_unread))
            items.append(NavItem("My account", "core:account", "user-round", portal, order=910, section="You"))
        for portal in ("office", "admin"):
            items += [
                NavItem("People and roles", "core:settings_people", "users", portal, order=800, section="Settings"),
                NavItem("Approval chains", "core:settings_approvals", "route", portal, order=810, section="Settings"),
                NavItem("Leavers", "core:settings_leavers", "door-open", portal, order=825, section="Settings"),
                NavItem("Audit log", "core:settings_audit", "scroll", portal, order=830, section="Settings"),
            ]
        items.append(NavItem("Modules", "core:settings_modules", "blocks", "admin", order=820, section="Settings", roles=("super_admin",)))
        # Two-person requests about a sign-in: only the Dean (office portal) and the super admin (admin portal) decide them.
        items.append(NavItem("Account requests", "core:account_requests", "shield-check", "office", order=805, section="Settings", roles=("dean",), badge=_requests_waiting))
        items.append(NavItem("Account requests", "core:account_requests", "shield-check", "admin", order=805, section="Settings", roles=("super_admin",), badge=_requests_waiting))
        return items

    def widgets(self):
        return [Widget("core/widgets/admin_card.html", "admin", order=10 * (n + 1), context=_admin_card(n)) for n in range(len(ADMIN_CARDS))]

    def events_emitted(self):
        return ["role.changed", "account.two_step_reset", "account.email_changed", "personal_data.anonymised"]

    def scheduled_jobs(self):
        from . import audit, invitations, lifecycle, retention

        from .account_requests import expire_job

        return [
            audit.anchor_job,  # once a day: checks the audit chain and writes an FCB-AUDIT-ANCHOR line to the server log
            expire_job,  # drops account requests (two-step reset, email change) that nobody decided in time
            invitations.send_job,  # sends the next INVITES_PER_RUN waiting sign-in links, a few at a time, in the background
            lifecycle.run_due_offboardings,  # switches off the accounts whose leaving day has come
            retention.retention_review,  # every 30 days: lists the records past their retention period for the data protection officer; changes nothing
        ]

    def personal_data(self):
        from .personal_declarations import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal_declarations import EXEMPT

        return EXEMPT

    def anonymise_personal_data(self, user, reason, by):
        """The generic way, then the sign-in state that no declared column holds: two-step off, so the stand-in account cannot be half set up."""
        from .models import User

        summary = super().anonymise_personal_data(user, reason, by)
        User.objects.filter(pk=user.pk).update(two_step_enabled=False, two_step_last_counter=None)
        return summary

    def portal_search(self, query, request):
        from .models import User
        from .modules import SearchResult
        from .permissions import is_office, is_platform_admin

        if not (is_office(request.user) or is_platform_admin(request.user)):
            return []
        rows = User.objects.filter(email__icontains=query)[:5] if "@" in query else User.objects.filter(first_name__icontains=query)[:5]
        from django.urls import reverse

        return [SearchResult(u.full_name or u.email, reverse("core:settings_person", args=[u.pk]), "Account", u.email) for u in rows]

    def seed_reference(self):
        from .seed import seed_policies

        seed_policies()
        return "Approval chains ready"

    def seed_demo(self, ctx):
        from .seed import seed_demo

        return seed_demo(ctx)
