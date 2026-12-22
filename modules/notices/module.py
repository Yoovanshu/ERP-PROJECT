"""Plugs Notices into the portals and the public site."""
from django.urls import reverse

from core.modules import FCBModule, NavItem, SearchResult, Widget, register


def _unread(user):
    from .models import NoticeReceipt

    return NoticeReceipt.objects.filter(user=user, read_at__isnull=True, notice__delivered_at__isnull=False).count() or None


def _inbox_card(request):
    from .models import NoticeReceipt
    from .services import inbox

    rows = list(inbox(request.user)[:4])
    receipts = NoticeReceipt.objects.filter(user=request.user, notice__in=rows)
    return {"rows": rows, "unread": {r.notice_id for r in receipts if not r.read_at},
            "to_confirm": NoticeReceipt.objects.filter(user=request.user, notice__requires_ack=True, acknowledged_at__isnull=True).count()}


@register
class NoticesModule(FCBModule):
    key = "notices"
    title = "Notices"
    description = "Public notices as proper pages, targeted portal notices with read receipts and confirmations."
    depends_on = ("core", "academics", "people")

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def nav_items(self):
        return [NavItem("Notices", "notices:inbox", "megaphone", portal, order=50, badge=_unread) for portal in ("student", "faculty")] + [
            NavItem("Notices", "notices:manage", "megaphone", "office", order=360, section="Desk"),
        ]

    def widgets(self):
        return [Widget("notices/widgets/inbox.html", portal, order=45, context=_inbox_card) for portal in ("student", "faculty")]

    def public_search(self, query):
        from django.db.models import Q
        from django.utils import timezone

        from .models import Notice

        rows = Notice.objects.filter(Q(title__icontains=query) | Q(summary__icontains=query), is_public=True, publish_at__lte=timezone.now())[:6]
        return [SearchResult(n.title, n.get_absolute_url(), "Notice", n.summary or n.get_category_display(), n.tone) for n in rows]

    def portal_search(self, query, request):
        from django.db.models import Q

        from .services import inbox

        rows = inbox(request.user).filter(Q(title__icontains=query) | Q(summary__icontains=query))[:4]
        return [SearchResult(n.title, reverse("notices:read", args=[n.slug]), "Notice", n.get_category_display(), n.tone) for n in rows]

    def events_emitted(self):
        return ["notice.published"]

    def scheduled_jobs(self):
        from .services import deliver_due

        return [deliver_due]

    def seed_demo(self, ctx):
        from .seed import seed_demo

        return seed_demo(ctx)
